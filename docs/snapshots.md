# Snapshot interface and limits

## Read interface

`coura_capsule.hook_output(directory, client, event, *, scope="both")` accepts Claude or Codex and a SessionStart startup/resume event. Scope is `both`, `shared`, or `personal`. It returns an empty object for other event types, sources, or identities. The personal scope uses the exact `client:UUID` recipient.

Shared JSON has exactly `schema, scope, revision, rules, state, navigation`. Personal JSON has exactly `schema, scope, recipient, revision, state, next_action, open_tasks, evidence`. Schema is 1 and revision is a positive integer. An open task has exactly `id` and `summary`.

The saved shared file is at most 16,384 bytes and the personal file at most 262,144 bytes. Fields are bounded to 600 UTF-16 units. Rendering uses a 3,500-unit snapshot-view budget and at most six preview items per list. Counts and references describe omitted items; the preview is not the whole source. A reference records relative path, field, scope, revision, source SHA-256, and the recipient for personal snapshots. Consumers must verify it against the current saved bytes before treating the full list as current.

## Publish interface

`zanuda.publish_personal_capsule(directory, recipient, source)` returns a receipt with `status, recipient, revision, path, sha256`. It accepts a canonical Claude/Codex address and one unambiguous UTF-8 source. It canonicalizes the document before a new write. The target revision is checked again inside Coura's existing per-file writer lock. Equal revision with equal document returns `UNCHANGED`; equal revision with different document and older revision are refused. Only the addressed personal target is changed.

Coura supplies `Refused`, `file_lock`, `unique_object`, `Inbox.save_cursor`, bounded hook-input parsing, and safe diagnostic text. The publisher preserves its confirmed receipt if lock release or stdout fails after storage confirmation. A successful write means local storage confirmation, not delivery, model readback, or task acceptance.

The trust boundary is an explicitly supplied local snapshot directory and a trusted producer. The lock coordinates cooperating local writers and uses existing OS permissions. No identity registration, private settings, Agenda source, credential, or native client is bundled. Publishing is personal-only; shared snapshots remain independently supplied.

## Observer boundary

A producer may derive a schema-1 snapshot from its own authorized assignment view, then pass only that snapshot to the publisher. This package does not import Agenda, goal-state, silence-clock, worker, mailbox, or private watch adapters. Scheduling, deadline assessment, repeat-action detection, first-notice binding, reaction deadlines, and live client integration require a separately qualified observer and host authorization.
