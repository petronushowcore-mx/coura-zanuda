'''Exercise capsule publication through the CLI and under competing local writers.'''

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import types
from unittest.mock import patch

from check_capsules import COMMON, FIRST, ROOT, body, event, local, local_environment, personal, publish
import zanuda as courier


ADDRESS = f"codex:{FIRST}"
RELATIVE = f"personal/codex/{FIRST}.json"


def apply(module, root, source, after, *, address=ADDRESS):
    publish(source, after)
    return module.publish_personal_capsule(root, address, source)


def refuses(module, command, detail, name):
    try:
        command()
    except module.Refused as error:
        assert detail in str(error), (name, str(error), detail)
    else:
        raise AssertionError(name)


def check_contract(module, root):
    root.mkdir()
    source = root / "incoming.json"
    target = root / RELATIVE
    target.parent.mkdir(parents=True)
    other = root / "personal" / "claude" / f"{FIRST}.json"
    shared = root / "shared.json"
    publish(shared, COMMON)
    publish(other, personal("claude", FIRST))
    common_before, other_before = shared.read_bytes(), other.read_bytes()
    first = personal("codex", FIRST)
    second = dict(first, revision=2, state="Updated state", open_tasks=[
        {"id": f"task-{i}", "summary": "Task"} for i in range(7)])
    created = apply(module, root, source, first)
    assert created == {"status": "PUBLISHED", "recipient": ADDRESS, "path": RELATIVE,
                       "revision": 1, "sha256": hashlib.sha256(target.read_bytes()).hexdigest()}, (
        "PUBLISHED_RECEIPT_BOUND")
    before = target.read_bytes()
    after = target.stat().st_mtime_ns
    source.write_text(json.dumps(first, ensure_ascii=True, indent=4), encoding="utf-8")
    with patch.object(module.Inbox, "save_cursor", wraps=module.Inbox.save_cursor) as write:
        repeated = module.publish_personal_capsule(root, ADDRESS, source)
        assert not write.called, "EXACT_REPEAT"
    assert repeated == dict(created, status="UNCHANGED"), "EXACT_REPEAT"
    assert target.read_bytes() == before and target.stat().st_mtime_ns == after, "EXACT_REPEAT"
    applied = apply(module, root, source, second)
    assert applied["status"] == "PUBLISHED" and applied["revision"] == 2, "NEW_REVISION_PUBLISHES"
    saved = target.read_bytes()

    refuses(module, lambda: apply(module, root, source, first),
            "Stale", "STALE_VERSION_REFUSED")
    refuses(module, lambda: apply(module, root, source, dict(second, state="Conflict")),
            "Conflicting", "SAME_VERSION_CONFLICT_REFUSED")
    refuses(module, lambda: apply(module, root, source, dict(second, revision=3, recipient=f"claude:{FIRST}")),
            "recipient", "FOREIGN_RECIPIENT_REFUSED")
    refuses(module, lambda: apply(module, root, source, dict(second, scope="shared")),
            "Invalid", "SHARED_SOURCE_REFUSED")
    refuses(module, lambda: module.publish_personal_capsule(root, "codex:../shared", source),
            "canonical", "NONCANONICAL_ADDRESS_REFUSED")
    source.write_bytes(b"x" * 262_145)
    refuses(module, lambda: module.publish_personal_capsule(root, ADDRESS, source),
            "size limit", "OVERSIZE_SOURCE_REFUSED")
    source.write_text(json.dumps(second).replace('"revision": 2', '"revision": 1, "revision": 2'),
                      encoding="utf-8")
    refuses(module, lambda: module.publish_personal_capsule(root, ADDRESS, source),
            "unambiguous", "DUPLICATE_KEY_REFUSED")
    assert target.read_bytes() == saved and shared.read_bytes() == common_before and other.read_bytes() == other_before, (
        "ONLY_THE_ADDRESSED_CAPSULE_CHANGES")

    target.write_bytes(b"bad old state")
    refuses(module, lambda: apply(module, root, source, dict(second, revision=3)),
            "unambiguous", "INVALID_PREVIOUS_PRESERVED")
    assert target.read_bytes() == b"bad old state", "INVALID_PREVIOUS_PRESERVED"
    target.write_bytes(saved)

    # Model an aliased output path or lock without altering any native permissions.
    resolve = Path.resolve
    lock_path = Path(str(target) + ".lock")
    new = dict(second, revision=3)
    publish(source, new)
    for chosen in (target, lock_path):
        with patch.object(Path, "resolve", lambda path, *args, **kwargs: other if path == chosen
                          else resolve(path, *args, **kwargs)):
            refuses(module, lambda: module.publish_personal_capsule(root, ADDRESS, source),
                    "path", "REDIRECTED_TARGET_OR_LOCK_REFUSED")
    assert target.read_bytes() == saved and other.read_bytes() == other_before

    @contextmanager
    def advance_during_lock(path):
        assert path == target
        target.write_text(json.dumps(dict(second, revision=4)), encoding="utf-8")
        yield

    with patch.object(module, "file_lock", advance_during_lock):
        refuses(module, lambda: module.publish_personal_capsule(root, ADDRESS, source),
                "Stale", "RECHECK_REVISION_INSIDE_LOCK")
    assert json.loads(target.read_bytes())["revision"] == 4, "RECHECK_REVISION_INSIDE_LOCK"


def check_atomic_failure(root):
    root.mkdir()
    source = root / "incoming.json"
    target = root / RELATIVE
    first = personal("codex", FIRST)
    apply(courier, root, source, first)
    saved = target.read_bytes()
    names = {path.name for path in target.parent.iterdir()}
    publish(source, dict(first, revision=2))
    failure = OSError("fixture: atomic replacement unavailable")
    with patch.object(courier.os, "replace", side_effect=failure):
        try:
            courier.publish_personal_capsule(root, ADDRESS, source)
        except OSError as error:
            assert error is failure
        else:
            raise AssertionError("Atomic replacement failure did not propagate")
    assert target.read_bytes() == saved and {path.name for path in target.parent.iterdir()} == names, (
        "REPLACE_FAILURE_PRESERVES_PREVIOUS")


def check_failure_receipt(module, root):
    root.mkdir()
    target = root / RELATIVE
    source = root / "incoming.json"
    initial = personal("codex", FIRST)
    argv = ["capsule-publish", "--directory", str(root), "--recipient", ADDRESS, "--source", str(source)]
    publish(source, initial)
    native_lock = module.file_lock

    @contextmanager
    def lock_release_fails(path):
        with native_lock(path):
            yield
        raise OSError("fixture: lock release failed after publication")

    with patch.object(module, "file_lock", lock_release_fails):
        with patch.object(sys, "stderr", io.StringIO()) as err:
            rc = module.main(argv)
    report = json.loads(err.getvalue())
    assert rc == 1 and report["status"] == "CAPSULE_LOCK_RELEASE_FAILED", "LOCK_RELEASE_REPORTS_SAVED"
    assert report["capsule_receipt"]["sha256"] == hashlib.sha256(target.read_bytes()).hexdigest(), (
        "LOCK_RELEASE_REPORTS_SAVED")
    assert report["capsule_receipt"]["revision"] == 1 and report["capsule_receipt"]["status"] == "PUBLISHED"
    assert module.publish_personal_capsule(root, ADDRESS, source)["status"] == "UNCHANGED"

    class BrokenOutput:
        def write(self, text):
            raise BrokenPipeError("fixture: stdout was closed")

    publish(source, dict(initial, revision=2))
    with patch.object(sys, "stdout", BrokenOutput()), patch.object(sys, "stderr", io.StringIO()) as err:
        rc = module.main(argv)
    report = json.loads(err.getvalue())
    assert rc == 1 and report["status"] == "CAPSULE_OUTPUT_FAILED", "OUTPUT_FAILURE_REPORTS_SAVED"
    assert report["capsule_receipt"]["sha256"] == hashlib.sha256(target.read_bytes()).hexdigest(), (
        "OUTPUT_FAILURE_REPORTS_SAVED")
    assert report["capsule_receipt"]["revision"] == 2 and report["capsule_receipt"]["status"] == "PUBLISHED"


def check_cli(pyz, folder):
    entry = ROOT / "zanuda.py"
    root = folder / "cli-capsules"
    source = folder / "author.json"
    snapshot = dict(personal("codex", FIRST), revision=10)
    publish(source, snapshot)
    cli = ["capsule-publish", "--directory", root, "--recipient", ADDRESS, "--source", source]
    written = json.loads(local([entry, *cli], cwd=folder).stdout)
    repeated = json.loads(local([pyz, *cli], cwd=folder).stdout)
    assert written["status"] == "PUBLISHED" and repeated == dict(written, status="UNCHANGED"), "SOURCE_PYZ_EQUAL"
    result = local([pyz, "zanuda", "--directory", root, "--client", "codex"],
                   input=json.dumps(event(source="resume")), cwd=folder)
    assert body(json.loads(result.stdout))["personal"]["snapshot"] == snapshot, "EXISTING_READER"
    sources = [folder / "writer-a.json", folder / "writer-b.json"]
    for index, file in enumerate(sources):
        publish(file, dict(snapshot, revision=11, state=str(index)))

    def writer(file):
        return subprocess.run([sys.executable, "-B", "-X", "utf8", str(pyz), *map(str, cli[:-1]),
                               str(file)], cwd=folder, encoding="utf-8", capture_output=True, timeout=30,
                              env=local_environment())

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(writer, sources))
    assert sorted(result.returncode for result in results) == [0, 1], "COMPETING_SAME_REVISION"
    winner = results[0 if results[0].returncode == 0 else 1]
    loser = results[1 if results[0].returncode == 0 else 0]
    assert json.loads(winner.stdout)["status"] == "PUBLISHED"
    assert "Conflicting personal capsule revision" in json.loads(loser.stderr)["detail"], (
        "COMPETING_SAME_REVISION")
    target = root / RELATIVE
    assert hashlib.sha256(target.read_bytes()).hexdigest() == json.loads(winner.stdout)["sha256"], (
        "COMPETING_WINNER_PERSISTED")


def main():
    with TemporaryDirectory(prefix="capsule-publish-check-", dir=ROOT) as temp:
        folder = Path(temp).resolve()
        check_contract(courier, folder / "contract")
        check_atomic_failure(folder / "replace-failure")
        check_failure_receipt(courier, folder / "exit-failures")
        pyz = folder / "zanuda.pyz"
        local([ROOT / "build_zanuda_pyz.py", pyz], cwd=folder)
        check_cli(pyz, folder)
        source = (ROOT / "zanuda.py").read_text(encoding="utf-8")
        cases = (
            ('if revision < previous["revision"]:', 'if False:', "STALE_VERSION_REFUSED"),
            ('if incoming != previous:', 'if False:', "SAME_VERSION_CONFLICT_REFUSED"),
            ('if status == "PUBLISHED":', 'if True:', "EXACT_REPEAT"),
            ('if not valid(document, recipient):',
             'if not valid(document, document.get("recipient")):', "FOREIGN_RECIPIENT_REFUSED"),
            ('    require_capsule_path(lock_path)\n', '', "REDIRECTED_TARGET_OR_LOCK_REFUSED"),
            ('        with file_lock(path):\n            require_capsule_path(path)\n',
             '        if True:\n            require_capsule_path(path)\n', "RECHECK_REVISION_INSIDE_LOCK"),
            ('if isinstance(error, CapsuleLockReleaseError):', 'if False:', "LOCK_RELEASE_REPORTS_SAVED"),
            ('if capsule_receipt is not None:', 'if False:', "OUTPUT_FAILURE_REPORTS_SAVED"),
        )
        for count, (before, after, first) in enumerate(cases, 1):
            assert source.count(before) == 1, before
            module = types.ModuleType(f"capsule_publish_regression_{count}")
            module.__file__ = str(ROOT / "zanuda.py")
            sys.modules[module.__name__] = module
            try:
                exec(compile(source.replace(before, after), "<publisher-regression>", "exec"),
                     module.__dict__)
                check_contract(module, folder / f"mutation-{count}")
                check_failure_receipt(module, folder / f"after-mutation-{count}")
            except AssertionError as error:
                assert str(error) == first, (str(error), first)
                print("EXPECTED", first)
            else:
                raise AssertionError("Undetected publisher regression: " + first)
            finally:
                sys.modules.pop(module.__name__, None)
    print("PASS addressed publication, existing reader, idempotency, revision ordering, concurrent conflict and atomic failure")


if __name__ == "__main__":
    main()
