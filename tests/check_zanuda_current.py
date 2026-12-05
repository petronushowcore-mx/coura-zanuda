'''Check exact scope, current revision and bounded display for stored v1 snapshots.'''

import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import types

from check_capsules import (COMMON, FIRST, ROOT, body, coura_capsule, event,
                            local, personal, publish)


def tasks(n, detail="Check pending task"):
    return [{"id": f"task-{i}", "summary": detail} for i in range(n)]


def check_reference(target, ref, expected, field, root):
    path = root / ref["path"]
    raw = target.read_bytes()
    wanted = {"path": target.relative_to(root).as_posix(), "field": field,
              "revision": expected["revision"], "scope": expected["scope"],
              "sha256": hashlib.sha256(raw).hexdigest()}
    if expected["scope"] == "personal":
        wanted["recipient"] = expected["recipient"]
    return ref == wanted and path == target and json.loads(path.read_bytes())[field] == expected[field]


def check_cases(call, root):
    own = root / "personal" / "codex" / f"{FIRST}.json"
    foreign = root / "personal" / "claude" / f"{FIRST}.json"
    shared = root / "shared.json"
    initial = dict(personal("codex", FIRST), open_tasks=tasks(6))
    newer = dict(initial, revision=2, state="New state", next_action="New next action", open_tasks=tasks(7))
    publish(foreign, dict(personal("claude", FIRST), revision=99))
    publish(own, initial)

    original = call(event(), "personal")
    first = body(original)["personal"]
    assert first["status"] == "available" and first["snapshot"] == initial, "V1_SIX_COMPLETE"
    assert first["current_revision"] == 1, "STARTUP_CURRENT_REVISION"
    initial_raw = own.read_bytes()

    publish(own, newer)
    resumed = call(event(source="resume"), "personal")
    shown = body(resumed)["personal"]
    assert shown["status"] == "compact" and shown["snapshot"]["open_tasks"] == tasks(7)[:6], "SEVEN_PERSONAL_COMPACTS"
    assert shown["total_open_tasks"] == 7 and shown["omitted_open_tasks"] == 1, "PERSONAL_OPEN_COUNTS"
    assert shown["snapshot"]["state"] == "New state" and shown["snapshot"]["next_action"] == "New next action", (
        "PERSONAL_STATE_SURVIVES")
    assert check_reference(own, shown["full_open_tasks_ref"], newer, "open_tasks", root), "PERSONAL_FULL_REF"
    assert shown["current_revision"] == 2 and body(original)["personal"]["current_revision"] == 1, (
        "RESUME_CURRENT_REVISION")
    assert initial_raw != own.read_bytes() and json.loads(initial_raw)["open_tasks"] == tasks(6)
    heading = resumed["hookSpecificOutput"]["additionalContext"].split("\n", 1)[0]
    assert "newest SessionStart entry for this exact recipient as current" in heading and "history" in heading, (
        "EXPLICIT_HISTORY_RULE")
    assert shown["snapshot"]["recipient"] == f"codex:{FIRST}"

    lengthy = dict(newer, open_tasks=tasks(220, "First clause of a longer task description " * 4))
    publish(own, lengthy)
    assert own.stat().st_size > 16_384, "LARGE_FIXTURE_ABOVE_LEGACY_LIMIT"
    big = body(call(event(source="resume"), "personal"))["personal"]
    assert big["status"] == "compact" and big["total_open_tasks"] == 220, "LARGE_PERSONAL_EXACT_COUNT"
    assert big["omitted_open_tasks"] == 220 - len(big["snapshot"]["open_tasks"]), "LARGE_PERSONAL_OMISSION"
    assert check_reference(own, big["full_open_tasks_ref"], lengthy, "open_tasks", root), "LARGE_PERSONAL_FULL_REF"
    assert coura_capsule.units(json.dumps(big, ensure_ascii=False)) <= 3500, "LARGE_PERSONAL_BUDGET"

    assert not check_reference(own, shown["full_open_tasks_ref"], newer, "open_tasks", root), "OLD_REF_REJECTED"
    dense = dict(newer, open_tasks=tasks(6, "a" * 590), evidence=["b" * 590] * 6)
    publish(own, dense)
    dense_view = body(call(event(source="resume"), "personal"))["personal"]
    assert dense_view["status"] == "compact" and dense_view["snapshot"]["state"] == newer["state"], (
        "DENSE_SIX_PRESERVES_STATE")
    assert dense_view["snapshot"]["next_action"] == newer["next_action"]
    assert dense_view["omitted_open_tasks"] == 6 - len(dense_view["snapshot"]["open_tasks"])

    broken = dict(newer, open_tasks=tasks(6) + [{"id": "missing-summary"}])
    publish(own, broken)
    assert body(call(event(), "personal"))["personal"] == {"status": "invalid"}, "VALIDATE_HIDDEN_TASK"
    publish(own, dict(newer, recipient=f"claude:{FIRST}"))
    refused = call(event(), "personal")
    assert body(refused)["personal"] == {"status": "invalid"}, "FOREIGN_PERSONAL_REFUSED"
    heading = refused["hookSpecificOutput"]["additionalContext"].split("\n", 1)[0]
    assert f"Personal capsule recipient codex:{FIRST}." in heading, "UNAVAILABLE_STILL_NAMES_RECIPIENT"
    assert "If the latest entry has no personal snapshot, the current state is unavailable." in heading, (
        "UNAVAILABLE_DOES_NOT_REVIVE_HISTORY")

    common = dict(COMMON, rules=[f"Public rule {i}" for i in range(6)])
    publish(shared, common)
    assert body(call(event(), "shared")) == {"shared": {"status": "available", "snapshot": common}}, (
        "V1_SHARED_SIX_COMPLETE")
    shared_overflow = dict(common, rules=common["rules"] + ["Seventh rule"],
                           navigation=[f"docs/guide-{i}.md" for i in range(8)])
    publish(shared, shared_overflow)
    shared_reply = call(event(), "shared")
    shared_view = body(shared_reply)["shared"]
    assert shared_view["status"] == "compact" and shared_view["snapshot"]["state"] == common["state"], (
        "SEVEN_SHARED_COMPACTS")
    assert (shared_view["total_rules"], shared_view["omitted_rules"],
            shared_view["total_navigation"], shared_view["omitted_navigation"]) == (7, 1, 8, 2), (
        "SHARED_RULES_NAVIGATION_COUNTS")
    assert check_reference(shared, shared_view["full_rules_ref"], shared_overflow, "rules", root)
    assert check_reference(shared, shared_view["full_navigation_ref"], shared_overflow, "navigation", root)
    assert "Read the referenced full rules" in shared_reply["hookSpecificOutput"]["additionalContext"], (
        "SHARED_RULES_PREVIEW_DECLARED")


def main():
    with TemporaryDirectory(prefix="zanuda-current-", dir=ROOT) as folder:
        scratch = Path(folder).resolve()
        root = scratch / "snapshots"
        check_cases(lambda payload, scope: coura_capsule.hook_output(root, "codex", payload, scope=scope),
                    root)
        pyz = scratch / "zanuda.pyz"
        local([ROOT / "build_zanuda_pyz.py", pyz], cwd=scratch)

        def from_archive(payload, scope):
            command = ["zanuda"] if scope == "personal" else ["capsule", "--scope", "shared"]
            return json.loads(local([pyz, *command, "--client", "codex", "--directory", root],
                                    input=json.dumps(payload), cwd=scratch).stdout)

        check_cases(from_archive, root)
        source = (ROOT / "coura_capsule.py").read_text(encoding="utf-8")
        changes = (
            ('and list_of(snapshot["open_tasks"], task)',
             'and len(snapshot["open_tasks"]) <= MAX_ITEMS and list_of(snapshot["open_tasks"], task)',
             "SEVEN_PERSONAL_COMPACTS"),
            ('if scope == "personal":\n        full["current_revision"] = revision',
             'if scope == "personal":\n        full["current_revision"] = 1', "RESUME_CURRENT_REVISION"),
            ('as current."', 'as data."', "EXPLICIT_HISTORY_RULE"),
            ('compact["omitted_" + name] = omitted',
             'compact["omitted_" + name] = len(body[name])', "PERSONAL_OPEN_COUNTS"),
            ('"sha256": source_sha}', '"sha256": "stale"}', "PERSONAL_FULL_REF"),
            ('all(map(predicate, values))', 'all(map(predicate, values[:MAX_ITEMS]))', "VALIDATE_HIDDEN_TASK"),
            ('snapshot["recipient"] == recipient and ', '', "FOREIGN_PERSONAL_REFUSED"),
            ('return list_of(snapshot["rules"], text) and',
             'return len(snapshot["rules"]) <= MAX_ITEMS and list_of(snapshot["rules"], text) and',
             "SEVEN_SHARED_COMPACTS"),
            ('Personal capsule recipient {client}:{sid}.', 'Personal capsule.',
             "UNAVAILABLE_STILL_NAMES_RECIPIENT"),
            ('If the latest entry has no personal snapshot, the current state is unavailable.',
             'If the latest entry is missing, use the earlier capsule.', "UNAVAILABLE_DOES_NOT_REVIVE_HISTORY"),
            ('Read the referenced full rules.', 'Read more.', "SHARED_RULES_PREVIEW_DECLARED"),
        )
        for before, after, first in changes:
            assert source.count(before) == 1
            module = types.ModuleType("capsule_one_regression")
            exec(compile(source.replace(before, after), "<current-capsule-regression>", "exec"), module.__dict__)
            try:
                check_cases(lambda payload, scope: module.hook_output(root, "codex", payload, scope=scope),
                            root)
            except AssertionError as error:
                assert str(error) == first, (str(error), first)
                print("EXPECTED", first)
            else:
                raise AssertionError("Undetected regression: " + first)
    print("PASS 6/7 and oversized previews, exact counts and references, scope and resume")


if __name__ == "__main__":
    main()
