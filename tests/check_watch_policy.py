"""Run the portable observer rules on deterministic host-supplied evidence."""
from dataclasses import replace
from pathlib import Path
import sys
from types import ModuleType

def load(source, path, name):
    module = ModuleType(name)
    sys.modules[name] = module
    try:
        exec(compile(source, str(path), 'exec'), module.__dict__)
    finally:
        del sys.modules[name]
    return module


def check(condition, name):
    if not condition:
        raise AssertionError(name)


def exercise(watch):
    thread = '55555555-5555-4555-8555-555555555555'
    goal = '66666666-6666-4666-8666-666666666666'
    scope = watch.Scope(f'codex:{thread}', 'work', 'a' * 64, ('sub', 'step'))
    active = watch.GoalObservation('fixture', thread, goal, 'active', 1, 2, 3, 4)
    finished = replace(active, status='complete', updated_at_ms=5, started_at_ms=6, observed_at_ms=7)
    binding = watch.Binding(scope, 1, ('sub/step',), 2, 'registered', active)
    opened = watch.StepEvidence('sub/step', 'open', 3, 'verified-open')
    card = watch.CardObservation(scope, 1, 2, 8, (opened,))
    check(watch.assess_goal(binding, finished, card).status == 'early_complete', 'EARLY_COMPLETE')
    accepted = replace(card, steps=(replace(opened, state='accepted'),))
    check(watch.assess_goal(binding, finished, accepted).status == 'no_alert', 'ACCEPTED_GOAL_STAYS_QUIET')
    other = replace(card, scope=replace(scope, path=('other',)))
    check(watch.assess_goal(binding, finished, other).reason == 'EXACT_CARD_SCOPE_REQUIRED', 'FOREIGN_GOAL_SCOPE')

    progress = watch.VerifiedProgress('progress-1', 1)
    epoch = watch.Epoch(scope, 1, 'criteria', goal, 2, progress)
    current = watch.Snapshot(scope, 'working', 2, 'criteria')
    window = watch.Window(scope, progress.id, epoch.at, 'working', True, ())
    boundary = 1_200_002
    coverage = watch.Coverage(scope, epoch.key, boundary, 'verified-history', window, True, True)
    early = replace(coverage, through_ms=boundary - 1)
    check(watch.assess_silence(epoch, current, early, boundary - 1)['state'] == 'waiting', 'SILENCE_CLOCK_FROM_OBSERVATION')
    check(watch.assess_silence(epoch, current, coverage, boundary)['state'] == 'due', 'VERIFIED_SILENCE_DUE')
    missing = replace(coverage, working_throughout=False)
    check(watch.assess_silence(epoch, current, missing, boundary)['state'] == 'unmeasured', 'COVERAGE_GAP_IS_NOT_SILENCE')
    check(watch.assess_silence(epoch, replace(current, own_deadline='deadline'), coverage, boundary)['state'] == 'no_alert', 'EXPLICIT_DEADLINE_OWNS_THE_CLOCK')


def main():
    path = Path(__file__).with_name('zanuda_watch.py')
    if not path.is_file():
        path = Path(__file__).resolve().parents[1] / 'zanuda_watch.py'
    source = path.read_text(encoding='utf-8')
    exercise(load(source, path, 'observer_clean'))
    mutations = (
        ('if card.scope != binding.scope:', 'if False:', 'FOREIGN_GOAL_SCOPE'),
        ('now_ms - epoch.at < LIMIT_MS', 'now_ms - progress.at < LIMIT_MS', 'SILENCE_CLOCK_FROM_OBSERVATION'),
        ('coverage.working_throughout is not True', 'False', 'COVERAGE_GAP_IS_NOT_SILENCE'),
    )
    for index, (old, new, marker) in enumerate(mutations):
        check(source.count(old) == 1, 'AMBIGUOUS_MUTATION')
        mutant = load(source.replace(old, new), path, f'observer_mutation_{index}')
        try:
            exercise(mutant)
        except AssertionError as fault:
            check(str(fault) == marker, f'FIRST_RED_{marker}: {fault}')
            print('FIRST_RED', marker)
        else:
            raise AssertionError(f'NO_RED_{marker}')
    print('Observer policy: 7/7 checks, 3/3 named first-reds')


if __name__ == '__main__':
    main()
