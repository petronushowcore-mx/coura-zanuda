# Zanuda

![Zanuda](assets/zanuda.png)

Zanuda restores addressed session context from saved snapshots. Its local publisher updates one personal snapshot while preserving revision ordering and conflict checks. Coura supplies the shared local locking and atomic storage helpers.

Python 3.10 or later is required. The `coura-zanuda` distribution pins Coura 0.2.0. Reading and publishing snapshots use local files without an agent client, account, model, or network connection.

## Commands

The installed entry point is `zanuda`; source use is `python zanuda.py`. The compatible subcommands are:

- `zanuda zanuda --directory SNAPSHOTS --client codex`: read only this session's personal capsule.
- `zanuda capsule --directory SNAPSHOTS --client claude`: read shared and personal scopes.
- `zanuda capsule --scope shared --directory SNAPSHOTS --client claude`: read only shared context.
- `zanuda capsule-publish --directory SNAPSHOTS --recipient codex:UUID --source snapshot.json`: publish one personal snapshot.

The repeated word in `zanuda zanuda` preserves the earlier personal-reader subcommand. Reading consumes one bounded JSON hook event on stdin. Only `SessionStart` with source `startup` or `resume` and a canonical session UUID produces context. Other events produce `{}`; there is no reminder on every prompt.

Reading returns native hook JSON with `hookSpecificOutput.additionalContext`. Snapshots are read from `shared.json` and `personal/<client>/<session UUID>.json` under the supplied directory. The personal command never reads shared context. A missing or invalid personal snapshot has no fallback to another session or an older entry.

## Snapshot boundary

A personal source is UTF-8 JSON with exactly these fields:

```json
{
  "schema": 1,
  "scope": "personal",
  "recipient": "codex:11111111-1111-4111-8111-111111111111",
  "revision": 1,
  "state": "Current state",
  "next_action": "Continue the current step",
  "open_tasks": [{"id": "task-1", "summary": "Finish the current step"}],
  "evidence": ["receipt.json"]
}
```

The external producer owns the meaning and revision of this snapshot. Zanuda validates and publishes the addressed document; it does not read an Agenda database. Existing private assignment projections can hand over this schema without becoming package dependencies.

Lists can exceed the display preview. The reader validates all items, exposes the current revision, and gives counts and a SHA-bound reference to the full saved list when compacting. The newest SessionStart entry for the exact recipient is current; older entries are history. See [the interface and limits](docs/snapshots.md).

## Publication outcomes

Successful publication exits 0 and prints `PUBLISHED` or `UNCHANGED`, plus recipient, revision, relative path, and SHA-256. An identical same-revision document does not rewrite the target. Stale revisions, conflicting same-revision documents, invalid recipients, ambiguous JSON, invalid old state, and redirected targets or locks are refused.

Errors exit 1 and print a JSON diagnostic to stderr. `CAPSULE_OUTPUT_FAILED` and `CAPSULE_LOCK_RELEASE_FAILED` include the already-confirmed saved receipt. Inspect it before deciding whether to repeat publication. Failure before confirmation is reported as `REFUSED`; a generic failure is not proof that no write happened.

## Local checks and packaging

The local checks exercise readers, publication, scopes, previews, source CLI and zipapp, competing writers, atomic failure, and named causal regressions. From this directory, with Coura installed:

```text
python -B -X utf8 tests/check_capsules.py
python -B -X utf8 tests/check_capsule_publish.py
python -B -X utf8 tests/check_zanuda.py
python -B -X utf8 tests/check_zanuda_current.py
python -B -X utf8 tests/check_watch_policy.py
```

For an uninstalled local Coura checkout, set `ZANUDA_COURA_SOURCE` to its root for these checks. This is a test-only source selection; the application imports its installed `courier` dependency normally.

`python build_zanuda_pyz.py PATH/zanuda.pyz` builds a reproducible zipapp. The archive still requires Coura in its Python environment. Standard Python wheel packaging uses `pyproject.toml` and installs the `zanuda` console script.

## Observation policy

The Python module `zanuda_watch` evaluates three kinds of host evidence. It can identify repeated actions in an exact scope, a goal that reaches complete while a required step remains open, or twenty minutes of confirmed silence. Silence starts at the confirmed observation boundary. Incomplete history yields an unmeasured result. Expected polling does not count as a repeated action.

A scope names the recipient, task, claim generation, and path to the exact subtask or step. The host supplies verified observations and tracks when the scope or its acceptance criteria change.

Automated monitoring of work commitments is not available in this release.

## Kura Notification Courier family

- [Coura](https://github.com/petronushowcore-mx/notification-courier)
- [Meta-Coura](https://github.com/petronushowcore-mx/meta-coura)
- [Coura Chick](https://github.com/petronushowcore-mx/coura-chick)
