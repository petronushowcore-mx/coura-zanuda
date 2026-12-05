'''Check both scopes through the source and packaged Reminders.'''

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import types
from unittest.mock import patch

from check_capsules import (COMMON, FIRST, ROOT, SECOND, body, coura_capsule, event,
                            local, personal, publish)


def expected(scope, document):
    view = {"status": "available", "snapshot": document}
    if scope == "personal":
        view["current_revision"] = document["revision"]
    return {scope: view}


def check_selected_module(module, root):
    with patch.object(module, "snapshot", wraps=module.snapshot) as seen:
        got = body(module.hook_output(root, "codex", event(), scope="personal"))
        assert got == expected("personal", personal("codex", FIRST)), "ZANUDA_PERSONAL_ONLY"
        paths = [call.args[0].relative_to(root).as_posix() for call in seen.call_args_list]
        assert paths == [f"personal/codex/{FIRST}.json"], "ZANUDA_NEVER_READS_SHARED"
        seen.reset_mock()
        got = body(module.hook_output(root, "codex", event(source="resume"), scope="shared"))
        assert got == expected("shared", COMMON), "COMMON_SHARED_ONLY"
        paths = [call.args[0].relative_to(root).as_posix() for call in seen.call_args_list]
        assert paths == ["shared.json"], "SHARED_NEVER_READS_PERSONAL"


def check_cli(entrypoint, root, client, work):
    def fetch(args, payload):
        command = [entrypoint, *args, "--client", client, "--directory", root]
        return json.loads(local(command, input=json.dumps(payload), cwd=work).stdout)

    for phase in ("startup", "resume"):
        payload = event(FIRST, phase)
        assert body(fetch(["zanuda"], payload)) == expected("personal", personal(client, FIRST)), (
            "ZANUDA_PERSONAL_ONLY")
        assert body(fetch(["capsule", "--scope", "shared"], payload)) == expected("shared", COMMON), (
            "COMMON_SHARED_ONLY")
        assert body(fetch(["capsule"], payload)) == {
            **expected("personal", personal(client, FIRST)), **expected("shared", COMMON),
        }, "LEGACY_COMBINED_VIEW"
    prompt = dict(event(), hook_event_name="UserPromptSubmit")
    for args in (["zanuda"], ["capsule", "--scope", "shared"]):
        assert fetch(args, prompt) == {}, "NO_PROMPT_REMINDER"
        assert fetch(args, event(source="clear")) == {}, "NO_CLEAR_REMINDER"
    second = body(fetch(["zanuda"], event(SECOND)))
    assert second == expected("personal", personal(client, SECOND)), "EXACT_CHAT"
    third = body(fetch(["zanuda"], event("33333333-3333-4333-8333-333333333333")))
    assert third == {"personal": {"status": "missing"}}, "NO_SHARED_FALLBACK"


def main():
    with TemporaryDirectory(prefix="zanuda-check-", dir=ROOT) as folder:
        scratch = Path(folder).resolve()
        root = scratch / "snapshots"
        publish(root / "shared.json", COMMON)
        for client in ("claude", "codex"):
            for sid in (FIRST, SECOND):
                publish(root / "personal" / client / (sid + ".json"), personal(client, sid))
        check_selected_module(coura_capsule, root)
        pyz = scratch / "zanuda.pyz"
        local([ROOT / "build_zanuda_pyz.py", pyz], cwd=scratch)
        for entrypoint in (ROOT / "zanuda.py", pyz):
            for client in ("claude", "codex"):
                check_cli(entrypoint, root, client, scratch)

        source = (ROOT / "coura_capsule.py").read_text(encoding="utf-8")
        for before, after, first in (
            ('if scope != "personal":', 'if scope in ("both", "personal", "shared"):',
             "ZANUDA_PERSONAL_ONLY"),
            ('if scope != "shared":', 'if scope in ("both", "personal", "shared"):',
             "COMMON_SHARED_ONLY"),
            ('    if scope != "personal":', '    if scope == "personal":\n'
             '        snapshot(root / "shared.json")\n'
             '    if scope != "personal":', "ZANUDA_NEVER_READS_SHARED"),
            ('    if scope != "shared":', '    if scope == "shared":\n'
             '        snapshot(root / "personal" / client / (sid + ".json"), f"{client}:{sid}")\n'
             '    if scope != "shared":', "SHARED_NEVER_READS_PERSONAL"),
        ):
            assert source.count(before) == 1
            module = types.ModuleType("zanuda_regression")
            exec(compile(source.replace(before, after), "<zanuda-regression>", "exec"), module.__dict__)
            try:
                check_selected_module(module, root)
            except AssertionError as error:
                assert str(error) == first, (str(error), first)
                print("EXPECTED", first)
            else:
                raise AssertionError("Undetected reminder regression: " + first)

        cli = (ROOT / "zanuda.py").read_text(encoding="utf-8")
        before = 'scope = "personal" if args.command == "zanuda" else args.scope'
        assert cli.count(before) == 1
        mutant = scratch / "mutated_courier.py"
        mutant.write_text(
            "import sys\nsys.path.append(" + repr(str(ROOT)) + ")\n" +
            cli.replace(before, 'scope = "shared" if args.command == "zanuda" else args.scope'),
            encoding="utf-8")
        try:
            check_cli(mutant, root, "codex", scratch)
        except AssertionError as error:
            assert str(error) == "ZANUDA_PERSONAL_ONLY"
            print("EXPECTED CLI dispatch binds Zanuda to personal")
        else:
            raise AssertionError("Undetected wrong CLI dispatch")
    print("PASS personal/shared/combined, both clients and stages, no per-prompt output")


if __name__ == "__main__":
    main()
