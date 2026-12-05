"""Read and publish addressed SessionStart snapshots with Coura local storage."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys

from courier import Inbox, Refused, failure_detail, file_lock, read_hook_stdin, unique_object


def read_personal_capsule(path, recipient):
    from coura_capsule import MAX_PERSONAL_SNAPSHOT_BYTES, valid

    if not path.is_file():
        raise Refused("Expected a regular personal capsule file")
    with path.open("rb") as stream:
        raw = stream.read(MAX_PERSONAL_SNAPSHOT_BYTES + 1)
    if len(raw) > MAX_PERSONAL_SNAPSHOT_BYTES:
        raise Refused("Personal capsule exceeds the file size limit")
    try:
        document = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_object)
    except (ValueError, RecursionError) as error:
        raise Refused("Expected one unambiguous UTF-8 JSON snapshot") from error
    if not valid(document, recipient):
        raise Refused("Invalid personal capsule or mismatched recipient")
    return raw, document


def require_capsule_path(path):
    try:
        resolved = path.resolve()
    except RuntimeError as error:
        raise Refused("Personal capsule path cannot be resolved") from error
    if resolved != path or (path.exists() and not path.is_file()):
        raise Refused("Personal capsule path must be a regular file in its own directory")


class CapsuleLockReleaseError(OSError):
    def __init__(self, receipt):
        super().__init__("Could not release the personal capsule lock after confirming the snapshot")
        self.receipt = receipt


def publish_personal_capsule(directory, recipient, source):
    """Update an addressed capsule under the existing local writer lock."""
    from coura_capsule import MAX_PERSONAL_SNAPSHOT_BYTES, bounded_view, canonical_session_id

    client, _, sid = recipient.partition(":")
    if client not in ("claude", "codex") or not canonical_session_id(sid):
        raise Refused("Expected a canonical claude:UUID or codex:UUID recipient")
    _, incoming = read_personal_capsule(Path(source), recipient)
    serialized = json.dumps(incoming, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    incoming_bytes = serialized.encode("utf-8")
    relative = Path("personal") / client / (sid + ".json")
    location = relative.as_posix()
    revision = incoming["revision"]
    digest = hashlib.sha256(incoming_bytes).hexdigest()
    if (len(incoming_bytes) > MAX_PERSONAL_SNAPSHOT_BYTES
            or bounded_view(incoming, location, digest)["status"] == "too_large"):
        raise Refused("Personal capsule does not fit the snapshot limits")

    path = Path(directory).resolve() / relative
    lock_path = Path(str(path) + ".lock")
    require_capsule_path(path)
    require_capsule_path(lock_path)
    status = "PUBLISHED"
    confirmed = None
    try:
        with file_lock(path):
            require_capsule_path(path)
            if path.exists():
                old_bytes, previous = read_personal_capsule(path, recipient)
                if revision < previous["revision"]:
                    raise Refused("Stale personal capsule revision")
                if revision == previous["revision"]:
                    if incoming != previous:
                        raise Refused("Conflicting personal capsule revision")
                    status = "UNCHANGED"
                    digest = hashlib.sha256(old_bytes).hexdigest()
            if status == "PUBLISHED":
                Inbox.save_cursor(path, serialized)
            confirmed = {"status": status, "recipient": recipient, "revision": revision,
                         "path": location, "sha256": digest}
    except OSError as error:
        if confirmed is None:
            raise
        raise CapsuleLockReleaseError(confirmed) from error
    return confirmed


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    capsule = commands.add_parser("capsule", help="Read saved context for one SessionStart event")
    reminder = commands.add_parser("zanuda", help="Restore this chat's personal capsule")
    for reader in (capsule, reminder):
        reader.add_argument("--directory", required=True)
        reader.add_argument("--client", choices=("claude", "codex"), required=True)
    capsule.add_argument("--scope", choices=("both", "shared"), default="both")
    publish = commands.add_parser("capsule-publish", help="Publish one personal SessionStart capsule")
    publish.add_argument("--directory", required=True)
    publish.add_argument("--recipient", required=True)
    publish.add_argument("--source", required=True)
    args = parser.parse_args(argv)
    capsule_receipt = None
    try:
        if args.command == "capsule-publish":
            capsule_receipt = publish_personal_capsule(args.directory, args.recipient, args.source)
            print(json.dumps(capsule_receipt, ensure_ascii=True), flush=True)
            return 0
        from coura_capsule import hook_output
        scope = "personal" if args.command == "zanuda" else args.scope
        context = hook_output(args.directory, args.client, read_hook_stdin(), scope=scope)
        print(json.dumps(context, ensure_ascii=True), flush=True)
        return 0
    except (Refused, OSError, ValueError, TypeError) as error:
        report = dict(status="REFUSED", detail=failure_detail(error))
        if capsule_receipt is not None:
            report.update(status="CAPSULE_OUTPUT_FAILED", capsule_receipt=capsule_receipt)
        if isinstance(error, CapsuleLockReleaseError):
            report.update(status="CAPSULE_LOCK_RELEASE_FAILED", capsule_receipt=error.receipt)
        try:
            print(json.dumps(report, ensure_ascii=True), file=sys.stderr, flush=True)
        except (OSError, ValueError, TypeError):
            pass
        return 1


if __name__ == "__main__":
    sys.modules.setdefault("zanuda", sys.modules[__name__])
    raise SystemExit(main())
