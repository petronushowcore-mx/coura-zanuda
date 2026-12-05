"""Read independently published common and session-specific context on SessionStart."""

from hashlib import sha256
import json
from pathlib import Path
from uuid import UUID


MAX_SNAPSHOT_BYTES = 16_384
MAX_PERSONAL_SNAPSHOT_BYTES = 262_144
MAX_CONTEXT_UNITS = 3500
MAX_FIELD_UNITS = 600
MAX_ITEMS = 6
SHARED_FIELDS = {"schema", "scope", "revision", "rules", "state", "navigation"}
PERSONAL_FIELDS = {"schema", "scope", "recipient", "revision", "state",
                   "next_action", "open_tasks", "evidence"}


def session_id(event):
    if (not isinstance(event, dict) or event.get("hook_event_name") != "SessionStart"
            or event.get("source") not in ("startup", "resume")):
        return None
    sid = event.get("session_id")
    return sid if canonical_session_id(sid) else None


def canonical_session_id(sid):
    try:
        return isinstance(sid, str) and str(UUID(sid)) == sid
    except ValueError:
        return False


def units(value):
    return len(value.encode("utf-16-le")) // 2


def text(value):
    return (isinstance(value, str) and bool(value.strip())
            and all(ch.isprintable() for ch in value) and units(value) <= MAX_FIELD_UNITS)


def list_of(values, predicate):
    return isinstance(values, list) and all(map(predicate, values))


def task(value):
    return (isinstance(value, dict) and set(value) == {"id", "summary"}
            and text(value["id"]) and text(value["summary"]))


def valid(snapshot, recipient):
    fields = PERSONAL_FIELDS if recipient else SHARED_FIELDS
    scope = "personal" if recipient else "shared"
    if (not isinstance(snapshot, dict) or set(snapshot) != fields
            or type(snapshot["schema"]) is not int or snapshot["schema"] != 1
            or snapshot["scope"] != scope
            or type(snapshot["revision"]) is not int or snapshot["revision"] <= 0
            or not text(snapshot["state"])):
        return False
    if recipient:
        return (snapshot["recipient"] == recipient and text(snapshot["next_action"])
                and list_of(snapshot["open_tasks"], task) and list_of(snapshot["evidence"], text))
    return list_of(snapshot["rules"], text) and list_of(snapshot["navigation"], text)


def bounded_view(body, relative_path, source_sha):
    """Keep the saved state visible and trim only the displayed lists."""
    revision = body["revision"]
    scope = body["scope"]
    full = {"status": "available", "snapshot": body}
    if scope == "personal":
        full["current_revision"] = revision
        primary, secondary = "open_tasks", "evidence"
    else:
        primary, secondary = "rules", "navigation"

    fields = (primary, secondary)
    if (all(len(body[field]) <= MAX_ITEMS for field in fields)
            and units(json.dumps(full, ensure_ascii=False)) <= MAX_CONTEXT_UNITS):
        return full

    reference = {"path": relative_path, "scope": scope, "revision": revision, "sha256": source_sha}
    if scope == "personal":
        reference["recipient"] = body["recipient"]
    sizes = {field: min(len(body[field]), MAX_ITEMS) for field in fields}
    # Retain rules or tasks before navigation or evidence.
    for field in reversed(fields):
        for size in range(sizes[field], -1, -1):
            sizes[field] = size
            preview = dict(body)
            compact = dict(full, status="compact", snapshot=preview)
            for name in fields:
                preview[name] = body[name][:sizes[name]]
                omitted = len(body[name]) - sizes[name]
                if name == primary or omitted:
                    compact["total_" + name] = len(body[name])
                    compact["omitted_" + name] = omitted
                    compact["full_" + name + "_ref"] = dict(reference, field=name)
            if units(json.dumps(compact, ensure_ascii=False)) <= MAX_CONTEXT_UNITS:
                return compact
    return {"status": "too_large"}


def snapshot(path, recipient=None, *, reference=None):
    """Read one bounded snapshot. A fault in either scope leaves the other usable."""
    try:
        if path.resolve(strict=True) != path or not path.is_file():
            return {"status": "invalid_path"}
        limit = MAX_PERSONAL_SNAPSHOT_BYTES if recipient else MAX_SNAPSHOT_BYTES
        with path.open("rb") as stream:
            raw = stream.read(limit + 1)
        if len(raw) > limit:
            return {"status": "too_large"}
        body = json.loads(raw)
        if not valid(body, recipient):
            return {"status": "invalid"}
        return bounded_view(body, reference or path.name, sha256(raw).hexdigest())
    except FileNotFoundError:
        return {"status": "missing"}
    except (OSError, RuntimeError):
        return {"status": "unavailable"}
    except ValueError:
        return {"status": "invalid"}


def hook_output(directory, client, event, *, scope="both"):
    """Render the saved scopes for the exact admitted event recipient."""
    sid = session_id(event)
    if not sid or client not in ("claude", "codex"):
        return {}
    root = Path(directory).resolve()
    if scope not in ("both", "shared", "personal"):
        raise ValueError("Unknown capsule scope")
    body = {}
    if scope != "personal":
        body["shared"] = snapshot(root / "shared.json")
    heading = "Coura session capsules"
    if body.get("shared", {}).get("omitted_rules", 0):
        heading += ". The shared rules preview is partial. Read the referenced full rules."
    if scope != "shared":
        relative = Path("personal") / client / (sid + ".json")
        body["personal"] = snapshot(root / relative, f"{client}:{sid}", reference=relative.as_posix())
        heading += (f". Personal capsule recipient {client}:{sid}."
                    " Use the newest SessionStart entry for this exact recipient as current."
                    " Earlier capsule entries for the recipient are history."
                    " If the latest entry has no personal snapshot, the current state is unavailable.")
    return {"hookSpecificOutput": {
        "hookEventName": "SessionStart",
        "additionalContext": heading + "\n" + json.dumps(body, ensure_ascii=False),
    }}
