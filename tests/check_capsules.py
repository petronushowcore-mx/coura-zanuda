"""Exercise capsule routing through source CLI and the zipapp without launching a client."""
import json
import os
from pathlib import Path
from subprocess import run
import sys
from tempfile import TemporaryDirectory
import types

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.dont_write_bytecode = True
dependency = os.environ.get("ZANUDA_COURA_SOURCE")
if dependency:
    sys.path.append(str(Path(dependency).resolve()))
import coura_capsule

FIRST = "11111111-1111-4111-8111-111111111111"
SECOND = "22222222-2222-4222-8222-222222222222"
COMMON = {"schema": 1, "scope": "shared", "revision": 1, "rules": ["Shared rule"],
          "state": "Common state", "navigation": ["common/README.md"]}


def personal(client, sid):
    return {"schema": 1, "scope": "personal", "revision": 1, "recipient": f"{client}:{sid}",
            "state": f"{client} {sid}", "next_action": "Continue", "open_tasks": [
                {"id": "test", "summary": "Check the snapshot"}], "evidence": ["receipt.json"]}


def event(sid=FIRST, source="startup"):
    return {"hook_event_name": "SessionStart", "source": source, "session_id": sid}


def body(output):
    hook = output["hookSpecificOutput"]
    assert hook["hookEventName"] == "SessionStart"
    return json.loads(hook["additionalContext"].split("\n", 1)[1])


def publish(path, document):
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = path.with_suffix(".tmp")
    draft.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
    os.replace(draft, path)


def verify(fetch, client, first, phase):
    contexts = body(fetch(event(FIRST, phase)))
    assert contexts == {"shared": {"status": "available", "snapshot": COMMON},
                        "personal": {"status": "available", "snapshot": first,
                                     "current_revision": first["revision"]}}, "EXACT_SCOPES"
    assert body(fetch(event(SECOND, phase)))["personal"]["snapshot"] == personal(client, SECOND), "EXACT_CHAT"
    assert fetch(event("../shared")) == {}, "CANONICAL_SESSION"
    assert fetch(event(FIRST, "clear")) == {}, "START_AND_RESUME_ONLY"


def check_routing(module, store):
    fetch = lambda payload: module.hook_output(store, "codex", payload)
    first = personal("codex", FIRST)
    verify(fetch, "codex", first, "startup")
    assert body(fetch(event("33333333-3333-4333-8333-333333333333")))["personal"] == {
        "status": "missing"}, "MISSING_HAS_NO_FALLBACK"
    location = store / "personal" / "codex" / f"{FIRST}.json"
    try:
        publish(location, dict(first, recipient=f"claude:{FIRST}"))
        mismatched = body(fetch(event()))
        assert mismatched["personal"] == {"status": "invalid"}, "FOREIGN_RECIPIENT_REFUSED"
        assert mismatched["shared"]["snapshot"] == COMMON, "COMMON_SURVIVES_PERSONAL_FAULT"
        publish(location, dict(first, next_action="😀" * 301))
        assert body(fetch(event()))["personal"] == {"status": "invalid"}, "FIELD_UTF16_BOUND"
        inflated = dict(first, evidence=["😀" * 299] * 6)
        publish(location, inflated)
        preview = body(fetch(event()))["personal"]
        assert preview["status"] == "compact" and module.units(
            json.dumps(preview, ensure_ascii=False)) <= 3500, "AGGREGATE_UTF16_BOUND"
        location.write_text("x" * (module.MAX_PERSONAL_SNAPSHOT_BYTES + 1), encoding="utf-8")
        assert body(fetch(event()))["personal"] == {"status": "too_large"}, "BYTE_BOUND"
        location.unlink()
        location.mkdir()
        try:
            assert body(fetch(event()))["personal"] == {"status": "invalid_path"}, "ONLY_REGULAR_FILES"
        finally:
            location.rmdir()
        location.write_text("{", encoding="utf-8")
        assert body(fetch(event()))["personal"] == {"status": "invalid"}, "MALFORMED_SNAPSHOT"
    finally:
        publish(location, first)
    common_path = store / "shared.json"
    try:
        publish(common_path, dict(COMMON, recipient=f"codex:{FIRST}"))
        wrong_scope = body(fetch(event()))
        assert wrong_scope["shared"] == {"status": "invalid"}, "SHARED_REFUSES_PERSONAL_FIELD"
        assert wrong_scope["personal"]["snapshot"] == first, "PERSONAL_SURVIVES_SHARED_FAULT"
    finally:
        publish(common_path, COMMON)


def local_environment():
    env = os.environ.copy()
    dependency = os.environ.get("ZANUDA_COURA_SOURCE")
    if dependency:
        env["PYTHONPATH"] = str(Path(dependency).resolve())
    else:
        env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    return env


def local(argv, **kwargs):
    return run([sys.executable, "-B", "-X", "utf8", *map(str, argv)], check=True,
               capture_output=True, encoding="utf-8", timeout=15, env=local_environment(), **kwargs)


def main():
    with TemporaryDirectory(prefix="capsules-check-", dir=ROOT) as folder:
        scratch = Path(folder)
        store = scratch / "snapshots"
        publish(store / "shared.json", COMMON)
        for client in ("claude", "codex"):
            for sid in (FIRST, SECOND):
                publish(store / "personal" / client / f"{sid}.json", personal(client, sid))
        check_routing(coura_capsule, store)
        first_site = store / "personal" / "codex" / f"{FIRST}.json"
        before = {p: p.read_bytes() for p in store.rglob("*.json")}
        pyz = scratch / "zanuda.pyz"
        local([ROOT / "build_zanuda_pyz.py", pyz], cwd=scratch)
        for entrypoint in (ROOT / "zanuda.py", pyz):
            for client in ("claude", "codex"):
                def fetch(payload):
                    answer = local([entrypoint, "capsule", "--client", client, "--directory", store],
                                   input=json.dumps(payload), cwd=scratch)
                    return json.loads(answer.stdout)

                for phase in ("startup", "resume"):
                    verify(fetch, client, personal(client, FIRST), phase)
        assert {p: p.read_bytes() for p in store.rglob("*.json")} == before, "READ_ONLY"
        updated = dict(personal("codex", FIRST), revision=2, next_action="Resume the updated task")
        publish(first_site, updated)
        answer = local([pyz, "capsule", "--client", "codex", "--directory", store],
                       input=json.dumps(event(FIRST, "resume")), cwd=scratch)
        assert body(json.loads(answer.stdout))["personal"]["snapshot"] == updated, "RESTART_RELOADS_REVISION"
        publish(first_site, personal("codex", FIRST))

        source = (ROOT / "coura_capsule.py").read_text(encoding="utf-8")
        cases = (
            ('or event.get("source") not in ("startup", "resume")', "", "START_AND_RESUME_ONLY"),
            ('str(UUID(sid)) == sid', 'bool(sid)', "CANONICAL_SESSION"),
            ('snapshot["recipient"] == recipient and ', '', "FOREIGN_RECIPIENT_REFUSED"),
            ('Path("personal") / client / (sid + ".json")', 'Path("personal") / "claude" / (sid + ".json")',
             "EXACT_SCOPES"),
            ('units(value) <= MAX_FIELD_UNITS', 'len(value) <= MAX_FIELD_UNITS', "FIELD_UTF16_BOUND"),
            (' or not path.is_file()', '', "ONLY_REGULAR_FILES"),
            ('units(json.dumps(compact, ensure_ascii=False)) <= MAX_CONTEXT_UNITS',
             'units(json.dumps(compact, ensure_ascii=False)) <= 50_000', "AGGREGATE_UTF16_BOUND"),
            ('read(limit + 1)', 'read(1)', "EXACT_SCOPES"),
            ('set(snapshot) != fields', 'not fields.issubset(snapshot)', "SHARED_REFUSES_PERSONAL_FIELD"),
        )
        for before, after, first in cases:
            assert source.count(before) == 1, before
            mutant = types.ModuleType("capsule_one_regression")
            exec(compile(source.replace(before, after), "<capsule-regression>", "exec"), mutant.__dict__)
            try:
                check_routing(mutant, store)
            except AssertionError as error:
                assert str(error) == first, (before, str(error), first)
                print("EXPECTED", first)
            else:
                raise AssertionError("Undetected capsule regression: " + before)
    print("PASS capsule routes, source/PYZ x Claude/Codex x start/resume, persisted reread")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
