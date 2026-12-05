"""Decision rules for a verified task, subtask or step.

The host supplies authoritative observations, scopes, and evidence references.
These rules read no host databases and send no messages.
"""
from dataclasses import dataclass
from hashlib import sha256
import json
import re
from uuid import UUID


SHA = re.compile(r"[a-f0-9]{64}")


def identity(value):
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_:.-]{1,160}", value):
        return value
    return None


def digest(*parts):
    raw = json.dumps(parts, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return sha256(raw.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Scope:
    recipient: str
    task: str
    claim: str
    path: tuple[str, ...]


@dataclass(frozen=True)
class Action:
    scope: Scope
    id: str
    at: int
    operation: str
    inputs: str
    result: str
    reason: str = "ordinary"


@dataclass(frozen=True)
class Hold:
    scope: Scope
    state: str
    reference: str
    until: int | None = None


@dataclass(frozen=True)
class Window:
    scope: Scope
    progress: str
    progressed_at: int
    state: str
    complete: bool
    actions: tuple[Action, ...]
    hold: Hold | None = None


def complete(window, checked_at):
    if not window.complete or not window.progress:
        return False
    if len({action.id for action in window.actions}) != len(window.actions):
        return False
    previous = window.progressed_at
    for action in window.actions:
        if (action.scope != window.scope or not previous <= action.at <= checked_at
                or not all((action.id, action.operation, action.inputs, action.result))
                or action.reason not in {"ordinary", "expected_poll", "independent_check"}):
            return False
        previous = action.at
    return True


def classify(window, *, checked_at, repetitions, minimum_span, maximum_period):
    """Return a candidate and its stable key, or a measured non-candidate reason.

    The thresholds are policy supplied by the caller. A positive result reports a
    repeated terminal pattern with no observed progress in the supplied window.
    """
    if repetitions < 2 or minimum_span < 1 or maximum_period < 1:
        raise ValueError("invalid loop policy")
    if window.state in {"waiting", "paused", "running", "blocked", "done"}:
        hold = window.hold
        if not hold or hold.scope != window.scope or hold.state != window.state or not hold.reference:
            return {"state": "unmeasured", "reason": "unverified_hold"}
        if window.state in {"waiting", "running"} and (hold.until is None or hold.until <= checked_at):
            return {"state": "unmeasured", "reason": "wait_needs_readback"}
        return {"state": "no_nudge", "reason": window.state}
    if window.state != "working" or not complete(window, checked_at):
        return {"state": "unmeasured"}

    actions = tuple(action for action in window.actions if action.reason != "expected_poll")
    signatures = [(action.operation, action.inputs, action.result) for action in actions]
    available = min(len(actions) // repetitions, maximum_period)
    for period in range(1, available + 1):
        start = len(actions) - period * repetitions
        if signatures[start:start + period] * repetitions != signatures[start:]:
            continue
        if any(action.reason != "ordinary" for action in actions[start:]):
            continue
        while (start > 0 and actions[start - 1].reason == "ordinary"
               and signatures[start - 1] == signatures[start - 1 + period]):
            start -= 1
        if actions[-1].at - actions[start].at < minimum_span:
            continue
        identity = (window.scope.recipient, window.scope.task, window.scope.claim,
                    window.scope.path, window.progress)
        key = sha256(json.dumps(identity, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()
        return {"state": "loop_candidate", "key": "agenda-loop-" + key,
                "recipient": window.scope.recipient, "task": window.scope.task,
                "path": list(window.scope.path), "period": period,
                "first_action": actions[start].id, "last_action": actions[-1].id}
    return {"state": "no_loop_observed"}


@dataclass(frozen=True)
class VerifiedProgress:
    id: str
    at: int


@dataclass(frozen=True)
class Epoch:
    scope: Scope
    episode: int
    criteria: str
    checkpoint: str
    at: int
    verified_progress: VerifiedProgress | None

    @property
    def key(self):
        value = (self.scope.recipient, self.scope.task, self.scope.claim,
                 self.scope.path, self.episode, self.checkpoint)
        return sha256(json.dumps(value, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()


def require(condition, marker):
    if not condition:
        raise ValueError(marker)


def canonical_uuid(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except ValueError:
        return False


def timestamp(value):
    return type(value) is int and 0 <= value < 2**63


def scope_key(scope):
    client, separator, sid = scope.recipient.partition(":")
    require(separator and client in ("claude", "codex") and canonical_uuid(sid)
            and identity(scope.task) is not None and SHA.fullmatch(scope.claim) is not None
            and isinstance(scope.path, tuple) and scope.path
            and all(identity(part) is not None and "/" not in part for part in scope.path),
            "EPOCH_SCOPE")
    return json.dumps((scope.recipient, scope.task, scope.claim, scope.path),
                      separators=(",", ":"), ensure_ascii=True)


STATUSES = ("active", "paused", "blocked", "usage_limited", "budget_limited", "complete")


@dataclass(frozen=True)
class GoalObservation:
    database: str
    thread_id: str
    goal_id: str
    status: str
    created_at_ms: int
    updated_at_ms: int
    started_at_ms: int
    observed_at_ms: int

    @property
    def identity(self):
        return self.database, self.thread_id, self.goal_id, self.created_at_ms

    def valid(self):
        times = (self.created_at_ms, self.updated_at_ms, self.started_at_ms, self.observed_at_ms)
        return (
            bool(self.database) and canonical_uuid(self.thread_id) and canonical_uuid(self.goal_id)
            and self.status in STATUSES and all(timestamp(value) for value in times)
            and self.created_at_ms <= self.updated_at_ms <= self.observed_at_ms
            and self.started_at_ms <= self.observed_at_ms
        )


@dataclass(frozen=True)
class Binding:
    scope: Scope
    plan_revision: int
    required_steps: tuple[str, ...]
    recorded_at_ms: int
    registry_ref: str
    active: GoalObservation


@dataclass(frozen=True)
class StepEvidence:
    step_id: str
    state: str
    since_ms: int
    reference: str


@dataclass(frozen=True)
class CardObservation:
    scope: Scope
    plan_revision: int
    revision: int
    observed_at_ms: int
    steps: tuple[StepEvidence, ...]


@dataclass(frozen=True)
class Decision:
    status: str
    reason: str
    key: str | None = None
    open_steps: tuple[str, ...] = ()


def unmeasured(reason):
    return Decision("unmeasured", reason)


def assess_goal(binding, current, card):
    if binding is None or current is None or card is None:
        return unmeasured("EVIDENCE_MISSING")
    active = binding.active
    if not binding.scope.recipient.startswith("codex:"):
        return unmeasured("BINDING_SCOPE")
    try:
        scope = scope_key(binding.scope)
    except (ValueError, TypeError):
        return unmeasured("BINDING_SCOPE")
    if (
        binding.scope.recipient != f"codex:{active.thread_id}"
        or not binding.registry_ref.strip() or not timestamp(binding.recorded_at_ms)
        or not active.valid() or active.status != "active"
        or not active.created_at_ms <= binding.recorded_at_ms <= active.started_at_ms
    ):
        return unmeasured("ACTIVE_AFTER_BINDING_REQUIRED")
    if not current.valid() or current.identity != active.identity:
        return unmeasured("EXACT_GOAL_REQUIRED")
    if current.started_at_ms <= active.observed_at_ms:
        return unmeasured("OBSERVATION_ORDER")
    if current.status != "complete":
        return Decision("no_alert", "GOAL_NOT_COMPLETE")
    if current.updated_at_ms <= active.started_at_ms:
        return unmeasured("OBSERVATION_ORDER")
    if card.scope != binding.scope:
        return unmeasured("EXACT_CARD_SCOPE_REQUIRED")
    if not (
        type(binding.plan_revision) is int and binding.plan_revision > 0
        and card.plan_revision == binding.plan_revision
        and type(card.revision) is int and card.revision > 0
        and timestamp(card.observed_at_ms) and card.observed_at_ms >= current.observed_at_ms
    ):
        return unmeasured("CURRENT_CARD_REVISION_REQUIRED")
    required = binding.required_steps
    if (
        not isinstance(required, tuple) or not all(isinstance(step, str) and step for step in required)
        or len(required) != len(set(required)) or "/".join(binding.scope.path) not in required
        or sorted(required) != sorted(step.step_id for step in card.steps)
    ):
        return unmeasured("EXACT_STEP_POPULATION_REQUIRED")

    # The current row's update time may include writes after completion. Step
    # history must establish continuity from the active sample through complete.
    covered = {
        step.step_id: step.state for step in card.steps
        if timestamp(step.since_ms) and step.since_ms <= active.started_at_ms
        and step.reference.strip()
    }
    open_steps = tuple(step for step in required if covered.get(step) == "open")
    if open_steps:
        key = digest("zanuda-goal-complete", scope, current.identity)
        return Decision("early_complete", "REQUIRED_STEP_STILL_OPEN", key, open_steps)
    if all(covered.get(step) == "accepted" for step in required):
        return Decision("no_alert", "REQUIRED_STEPS_ALREADY_ACCEPTED")
    return unmeasured("STEP_HISTORY_REQUIRED")


LIMIT_MS = 20 * 60 * 1000


@dataclass(frozen=True)
class Snapshot:
    scope: Scope
    state: str
    revision: int
    criteria: str | None = None
    own_deadline: str | None = None
    held_by_card: bool = False


@dataclass(frozen=True)
class Coverage:
    """Continuous read made by the admitted observer for this exact scan."""
    scope: Scope
    epoch_key: str
    through_ms: int
    reference: str
    window: Window
    deadline_absent_throughout: bool
    working_throughout: bool
    resume_condition: str | None = None


def outcome(state, reason, **facts):
    return {"state": state, "reason": reason, **facts}


def notice_key(episode_key, progress_id):
    return "zanuda-silence-" + digest(episode_key, progress_id)


def assess_silence(epoch, current, coverage, now_ms):
    if current is None or not timestamp(now_ms):
        return outcome("unmeasured", "current_step_unavailable")
    if current.state == "invalid_deadline":
        return outcome("unmeasured", "invalid_step_deadline")
    if current.own_deadline is not None:
        return outcome("no_alert", "step_has_own_deadline")
    if current.held_by_card:
        hold = (coverage.window.hold if isinstance(coverage, Coverage)
                and isinstance(coverage.window, Window) else None)
        if (isinstance(coverage, Coverage) and coverage.scope == current.scope and coverage.through_ms == now_ms
                and isinstance(hold, Hold) and hold.scope == current.scope and hold.state == current.state
                and isinstance(hold.reference, str) and hold.reference.strip()
                and isinstance(coverage.resume_condition, str) and coverage.resume_condition.strip()
                and (hold.until is None or timestamp(hold.until) and hold.until > now_ms)):
            return outcome("held", "verified_hold_with_resume_condition")
        return outcome("unmeasured", "hold_needs_verified_resume_condition")
    if current.state != "working":
        return outcome("no_alert", "step_not_working")
    if epoch is None or epoch.scope != current.scope or epoch.criteria != current.criteria:
        return outcome("unmeasured", "exact_epoch_unavailable")
    progress = epoch.verified_progress
    if (not isinstance(progress, VerifiedProgress) or identity(progress.id) is None
            or not timestamp(progress.at) or not timestamp(epoch.at)
            or not progress.at <= epoch.at <= now_ms):
        return outcome("unmeasured", "verified_progress_boundary_unavailable")
    if now_ms - epoch.at < LIMIT_MS:
        return outcome("waiting", "before_twenty_minutes")
    if not isinstance(coverage, Coverage) or coverage.scope != epoch.scope or coverage.epoch_key != epoch.key:
        return outcome("unmeasured", "complete_coverage_unavailable")
    window = coverage.window
    if (coverage.through_ms != now_ms or not isinstance(coverage.reference, str) or not coverage.reference.strip()
            or not isinstance(window, Window)
            or coverage.deadline_absent_throughout is not True or coverage.working_throughout is not True
            or window.scope != epoch.scope or window.state != "working"
            or window.progress != progress.id or window.progressed_at != epoch.at or window.hold is not None
            or not complete(window, now_ms)):
        return outcome("unmeasured", "complete_coverage_unavailable")
    return outcome("due", "twenty_minutes_without_verified_progress",
                   key=notice_key(epoch.key, progress.id))
