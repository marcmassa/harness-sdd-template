"""Phase and review briefs for fresh-context workers, and ready-to-edit steering files."""
import contextlib
import io
import json
import sys
import unittest

from m1_support import ROOT, RepositoryTest

sys.path.insert(0, str(ROOT / '.agents/lib'))

import work_brief  # noqa: E402

REQUIREMENTS = '''# Requirements — sample

## Requirements

### R1 — Accept
- **Pattern:** Event
- WHEN a file arrives, the service SHALL store it.

### R2 — Refuse
- **Pattern:** Unwanted
- IF the file is too large, THEN the service SHALL answer 413.

**Worker**

### R3 — Analyse
- **Pattern:** Event
- WHEN a file is stored, the worker SHALL analyse it.

### R4 — Unused here
- **Pattern:** Ubiquitous
- The service SHALL log nothing secret.

## Traceability

| Criterion | Covered by |
|---|---|
| Works | R1, R2 |
'''
DESIGN = '''# Design

## Affected Files

| File | Change |
|---|---|
| `src/intake.py` | create |

## Interfaces

Not part of a phase brief.
'''
TASKS = '''# Tasks

## Phase 1 — Intake

- [x] **T1** — Store the file _(R1)_
- [x] **T2** — Refuse large files _(R2)_

## Phase 2 — Worker

- [x] **T3** — Wire the queue _(R1)_
- [ ] **T4** — Analyse stored files _(R3)_

## Closure

- [ ] **T5** — Document traceability _(R1–R3)_
'''


class WorkBriefTest(RepositoryTest):
    def setUp(self):
        super().setUp()
        features = [{'id': 'F-1', 'name': 'sample', 'status': 'in_progress', 'title': 'Sample'},
                    {'id': 'F-2', 'name': 'other', 'status': 'pending'}]
        self.write('feature_list.json', json.dumps({'features': features}))
        self.write('specs/sample/requirements.md', REQUIREMENTS)
        self.write('specs/sample/design.md', DESIGN)
        self.write('specs/sample/tasks.md', TASKS)
        self.write('.agents/agentic.json', json.dumps({'steering': [{'name': 'c', 'file': 'steering/c.md'}]}))

    def write(self, relative, content):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')

    def test_the_default_phase_is_the_first_with_open_tasks_and_carries_only_what_it_cites(self):
        brief = work_brief.phase_brief(self.root)
        self.assertIn('phase 2/3: Phase 2 — Worker', brief)
        self.assertIn('- [x] T3', brief)
        self.assertIn('- [ ] T4 — Analyse stored files', brief)
        self.assertIn('### R3 — Analyse', brief)
        self.assertIn('the worker SHALL analyse it', brief)
        for absent in ('### R1', '### R2', '### R4', '**Worker**', 'Traceability', 'Not part of a phase brief'):
            self.assertNotIn(absent, brief)
        self.assertIn('`src/intake.py`', brief)
        self.assertIn('steering/c.md', brief)
        self.assertIn('not `./check.sh`', brief)

    def test_a_phase_is_chosen_by_number_or_title_and_ranges_of_requirements_expand(self):
        self.assertIn('phase 1/3', work_brief.phase_brief(self.root, 'F-1', '1'))
        closure = work_brief.phase_brief(self.root, 'sample', 'closure')
        for number in (1, 2, 3):
            self.assertIn('### R{} —'.format(number), closure)
        self.assertNotIn('### R4', closure)
        with self.assertRaisesRegex(ValueError, 'matches 2 phases'):
            work_brief.phase_brief(self.root, 'F-1', 'phase')

    def test_a_cited_requirement_that_does_not_exist_is_reported_not_skipped(self):
        self.write('specs/sample/tasks.md', TASKS.replace('_(R3)_', '_(R9)_'))
        self.assertIn('R9 — not found in requirements.md', work_brief.phase_brief(self.root))

    def test_a_phase_brief_is_much_smaller_than_the_spec_it_replaces(self):
        filler = ''.join('### R{0} — Filler\n- The service SHALL do thing {0}.\n\n'.format(n) for n in range(10, 80))
        self.write('specs/sample/requirements.md', REQUIREMENTS.replace('## Traceability', filler + '## Traceability'))
        self.write('specs/sample/design.md', DESIGN + 'x' * 20000)
        spec = sum((self.root / 'specs/sample' / name).stat().st_size for name in
                   ('requirements.md', 'design.md', 'tasks.md'))
        self.assertLess(len(work_brief.phase_brief(self.root)) * 8, spec)

    def test_nothing_to_brief_and_ambiguous_features_fail_clearly(self):
        self.write('specs/sample/tasks.md', TASKS.replace('[ ]', '[x]'))
        with self.assertRaisesRegex(ValueError, 'every task is checked'):
            work_brief.phase_brief(self.root)
        with self.assertRaisesRegex(ValueError, 'no feature F-9'):
            work_brief.phase_brief(self.root, 'F-9')
        with self.assertRaisesRegex(ValueError, 'has no tasks.md'):
            work_brief.phase_brief(self.root, 'F-2')

    def test_the_review_brief_lists_every_requirement_and_keeps_the_reviewer_in_its_copy(self):
        self.write('progress/impl_sample.md', '# notes\n')
        brief = work_brief.review_brief(self.root, 'F-1', '/scratch/copy')
        for expected in ('R1 — Accept', 'R4 — Unused here', 'Requirements (4)', 'Work only inside `/scratch/copy`',
                         'progress/impl_sample.md', 'by mutation', 'APPROVE or CHANGES REQUIRED', 'steering/c.md'):
            self.assertIn(expected, brief)
        self.assertNotIn('SHALL', brief, 'titles only: the reviewer reads the requirements in the file')
        self.assertNotIn('Work only inside', work_brief.review_brief(self.root, 'F-1'))

    def test_the_commands_are_wired_and_read_only(self):
        before = sorted(str(path) for path in self.root.rglob('*'))
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(work_brief.main(['phase', '--root', str(self.root), '--phase', '2']), 0)
            self.assertEqual(work_brief.main(['review', '--root', str(self.root)]), 0)
            self.assertEqual(work_brief.main(['phase', '--root', str(self.root), '--feature-id', 'F-9']), 1)
        self.assertEqual(before, sorted(str(path) for path in self.root.rglob('*')))
        shown = self.command(ROOT / '.agents/bootstrap.sh', 'phase-brief', '--help', cwd=ROOT).stdout
        self.assertIn('--phase', shown)


class SteeringScaffoldTest(RepositoryTest):
    def test_add_steering_writes_a_file_that_needs_no_cleaning_before_its_rules(self):
        consumer = self.export()
        self.command('./.agents/bootstrap.sh', 'add-steering', 'no-shortcuts', '--description',
                     'Agents take no "shortcuts"', '--applies-to', 'implementer,reviewer', cwd=consumer)
        text = (consumer / 'steering/no-shortcuts.md').read_text()
        self.assertTrue(text.startswith('---\nname: no-shortcuts\ndescription: "Agents take no \'shortcuts\'"\n'
                                        'applies_to:\n  - "implementer"\n  - "reviewer"\n---\n'), text)
        self.assertIn('# no-shortcuts', text)
        for leftover in ('Template', 'Copia', '<unique-name>', '{name}', '{description}', '<!-- TODO'):
            self.assertNotIn(leftover, text)
        entry = [item for item in json.loads((consumer / '.agents/agentic.json').read_text())['steering']
                 if item['name'] == 'no-shortcuts'][0]
        self.assertEqual(entry['applies_to'], ['implementer', 'reviewer'])


if __name__ == '__main__':
    unittest.main()
