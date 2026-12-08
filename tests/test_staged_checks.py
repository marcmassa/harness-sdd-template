"""Checks by stage with declared inputs, the CLI-agnostic edit trigger, review lenses and copies."""
import contextlib
import io
import json
import os
import subprocess
import sys
import time

from m1_support import ROOT, RepositoryTest

sys.path.insert(0, str(ROOT / '.agents/lib'))

import continuous  # noqa: E402
import quality  # noqa: E402
import work_brief  # noqa: E402

COUNT = ['python3', '-c', 'import pathlib; p = pathlib.Path("runs.log"); p.write_text(p.read_text() + "{}\\n" '
         'if p.exists() else "{}\\n")']


def counting(name):
    return [COUNT[0], COUNT[1], COUNT[2].replace('{}', name)]


class StagedChecksTest(RepositoryTest):
    def setUp(self):
        super().setUp()
        subprocess.run(['git', 'init', '-q'], cwd=str(self.root), check=True)
        self.write('.gitignore', 'runs.log\nignored/\n')
        self.write('src/app.py', 'x = 1\n')
        self.write('docs/readme.md', 'hello\n')

    def write(self, relative, content):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')

    def declare(self, *checks, hooks=()):
        self.write('.agents/agentic.json', json.dumps({'quality_checks': list(checks), 'hooks': list(hooks)}))

    def runs(self):
        log = self.root / 'runs.log'
        return log.read_text().split() if log.exists() else []

    def delivery(self, *extra):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = quality.main(['--root', str(self.root)] + list(extra))
        return code, out.getvalue()

    def test_a_check_with_paths_is_not_run_again_until_its_inputs_change(self):
        self.declare({'id': 'tests', 'command': counting('tests'), 'paths': ['src/**']},
                     {'id': 'always', 'command': counting('always')})
        self.assertEqual(self.delivery()[0], 0)
        code, said = self.delivery()
        self.assertEqual((code, self.runs()), (0, ['tests', 'always', 'always']))
        self.assertIn('[PASS] tests (required): inputs unchanged since it last passed', said)
        self.assertIn('always run, because they declare no `paths`: always', said)
        self.write('docs/readme.md', 'changed, but not an input\n')
        self.delivery()
        self.assertEqual(self.runs().count('tests'), 1)
        self.write('src/app.py', 'x = 2\n')
        self.delivery()
        self.assertEqual(self.runs().count('tests'), 2)
        self.delivery('--fresh')
        self.assertEqual(self.runs().count('tests'), 3)
        self.assertEqual((self.root / '.harness/.gitignore').read_text(), '*\n')

    def test_a_failed_check_is_never_remembered_and_a_changed_command_runs_again(self):
        failing = {'id': 'tests', 'command': ['python3', '-c', 'import sys; sys.exit(3)'], 'paths': ['src/**']}
        self.declare(failing)
        self.assertEqual(self.delivery()[0], 1)
        self.assertEqual(self.delivery()[0], 1, 'still failing: a failure is not cached')
        self.declare({'id': 'tests', 'command': counting('one'), 'paths': ['src/**']})
        self.delivery()
        self.declare({'id': 'tests', 'command': counting('two'), 'paths': ['src/**']})
        self.delivery()
        self.assertEqual(self.runs(), ['one', 'two'])

    def test_delivery_runs_only_delivery_checks_and_bad_declarations_are_refused(self):
        self.declare({'id': 'lint', 'command': counting('lint'), 'when': ['edit']},
                     {'id': 'unit', 'command': counting('unit'), 'when': ['phase']},
                     {'id': 'both', 'command': counting('both'), 'when': ['edit', 'delivery']},
                     {'id': 'plain', 'command': counting('plain')},
                     {'id': 'slow', 'command': ['python3', '-c', 'import time; time.sleep(5)'], 'timeout_seconds': 1,
                      'required': False})
        code, said = self.delivery()
        self.assertEqual((code, self.runs()), (0, ['both', 'plain']))
        self.assertIn('timed out after 1 seconds', said)
        for bad in ({'id': 'x', 'command': ['true'], 'when': ['commit']}, {'id': 'x', 'command': ['true'], 'when': []},
                    {'id': 'x', 'command': ['true'], 'paths': 'src'}, {'id': 'plain', 'command': ['true'], 'when': ['edit']}):
            self.declare({'id': 'plain', 'command': ['true']}, bad)
            with self.assertRaises(ValueError):
                self.delivery()

    def test_an_edit_runs_the_edit_checks_whose_paths_match_and_says_nothing_when_they_pass(self):
        self.declare({'id': 'lint', 'command': counting('lint:{file}'), 'when': ['edit'], 'paths': ['**/*.py']},
                     {'id': 'docs', 'command': counting('docs'), 'when': ['edit'], 'paths': ['docs/**']},
                     {'id': 'unit', 'command': counting('unit'), 'when': ['phase']},
                     {'id': 'full', 'command': counting('full')})
        passed, report = continuous.on_edit(self.root, [str(self.root / 'src/app.py'), '/elsewhere/x.py'])
        self.assertEqual((passed, report, self.runs()), (True, [], ['lint:src/app.py']))
        continuous.on_edit(self.root, ['src/app.py'])
        self.assertEqual(self.runs(), ['lint:src/app.py'], 'unchanged since it passed')
        self.write('src/app.py', 'x = 3\n')
        continuous.on_edit(self.root, ['src/app.py', 'docs/readme.md'])
        self.assertEqual(self.runs(), ['lint:src/app.py', 'lint:src/app.py', 'docs'])

    def test_findings_are_short_advisory_and_exit_two(self):
        noisy = 'import sys\nfor n in range(200): print("line", n)\nsys.exit(1)\n'
        self.declare({'id': 'lint', 'command': ['python3', '-c', noisy], 'when': ['edit'], 'paths': ['**/*.py'],
                      'required': False})
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            code = continuous.main(['on-edit', '--root', str(self.root), '--file', 'src/app.py'])
        said = errors.getvalue().splitlines()
        self.assertEqual(code, 2)
        self.assertIn('[FAIL] lint', said[0])
        self.assertIn('line 199', said)
        self.assertNotIn('line 100', said)
        self.assertLessEqual(len(said), continuous.LINES_SHOWN + 2)
        self.assertIn('advisory', said[-1])

    def test_findings_stay_pending_until_fixed_and_a_json_reply_never_fails_the_hook(self):
        self.declare({'id': 'lint', 'command': ['python3', '-c', 'import sys; sys.exit("bad" in open(sys.argv[1]).read())',
                                                '{file}'], 'when': ['edit'], 'paths': ['**/*.py']})
        self.write('src/app.py', 'bad\n')
        script = str(ROOT / '.agents/lib/continuous.py')

        def call(*arguments):
            return subprocess.run([sys.executable, script, 'on-edit', '--root', str(self.root)] + list(arguments),
                                  input='{}', text=True, capture_output=True)
        native = call('--file', 'src/app.py', '--reply-json')
        self.assertEqual((native.returncode, native.stdout.strip()), (0, '{}'))
        self.assertIn('[FAIL] lint src/app.py', native.stderr)
        call('--changed')
        again = call('--changed')
        self.assertEqual(again.returncode, 2, 'nothing changed since, yet the finding is still reported')
        self.write('src/app.py', 'good\n')
        self.assertEqual(call('--file', 'src/app.py').returncode, 0)
        self.assertEqual(call('--changed').returncode, 0)

    def test_changed_finds_what_was_written_since_the_last_call_by_any_tool(self):
        self.declare({'id': 'lint', 'command': counting('lint:{file}'), 'when': ['edit'], 'paths': ['**/*.py']})
        self.assertEqual(continuous.changed_since_last_call(self.root), [], 'the first call only starts the clock')
        later = time.time() + 5
        self.write('src/new.py', 'y = 1\n')
        self.write('ignored/skip.py', 'z = 1\n')
        for name in ('src/new.py', 'ignored/skip.py'):
            os.utime(str(self.root / name), (later, later))
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(continuous.main(['on-edit', '--root', str(self.root), '--changed']), 0)
        self.assertEqual(self.runs(), ['lint:src/new.py'])

    def test_a_native_hook_event_is_read_from_stdin_whatever_the_tool_was(self):
        self.declare({'id': 'lint', 'command': counting('lint:{file}'), 'when': ['edit'], 'paths': ['**/*.py']})
        script = str(ROOT / '.agents/lib/continuous.py')
        edit = json.dumps({'tool_name': 'Edit', 'tool_input': {'file_path': str(self.root / 'src/app.py')}})
        shell = json.dumps({'tool_name': 'Bash', 'tool_input': {'command': 'echo hi'}})
        for event in (edit, shell, 'not json'):
            result = subprocess.run([sys.executable, script, 'on-edit', '--root', str(self.root), '--hook-input'],
                                    input=event, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.runs(), ['lint:src/app.py'])

    def test_finishing_a_phase_runs_the_phase_checks_once(self):
        self.declare({'id': 'unit', 'command': counting('unit'), 'when': ['phase']})
        tasks = '# Tasks\n\n## One\n\n- [x] **T1** — a\n- [{}] **T2** — b\n\n## Two\n\n- [ ] **T3** — c\n'
        self.write('specs/feat/tasks.md', tasks.format(' '))
        continuous.on_edit(self.root, ['specs/feat/tasks.md'])
        self.assertEqual(self.runs(), [])
        self.write('specs/feat/tasks.md', tasks.format('x'))
        passed, report = continuous.on_edit(self.root, ['specs/feat/tasks.md'])
        self.assertEqual((passed, report, self.runs()), (True, ['phase complete in feat: One'], ['unit']))
        continuous.on_edit(self.root, ['specs/feat/tasks.md'])
        self.assertEqual(self.runs(), ['unit'], 'a phase is announced once')

    def test_suggestions_follow_the_stack_found_and_are_valid_declarations(self):
        self.assertEqual(continuous.suggest(self.root), [])
        self.write('Cargo.toml', '[workspace]\n')
        self.write('web/package.json', '{}\n')
        suggested = continuous.suggest(self.root)
        self.assertEqual({check['id'].split('-')[0] for check in suggested}, {'cargo', 'package'})
        self.assertEqual(len({check['id'] for check in suggested}), len(suggested))
        for check in suggested:
            quality.stages_of(check)
            self.assertTrue(quality.paths_of(check))
        self.assertTrue(all(any('edit' in c['when'] for c in suggested if c['id'].startswith(prefix))
                            for prefix in ('cargo', 'package')))


class ReviewToolsTest(RepositoryTest):
    def test_the_shipped_lenses_say_when_to_use_them_and_join_the_brief_on_request(self):
        found = work_brief.lenses(ROOT)
        self.assertGreaterEqual(set(found), {'security', 'contract', 'architecture', 'tests', 'performance', 'operability'})
        for name, (use_when, body) in found.items():
            self.assertTrue(use_when and body.startswith('- '), name)
            self.assertLess(len(body), 1600, name + ' stays short')
        listed = work_brief.lens_list(ROOT)
        self.assertEqual(len(listed.splitlines()), len(found))

    def test_a_project_adds_its_own_lens_and_an_unknown_one_is_refused(self):
        root = self.root
        for relative, content in (
                ('feature_list.json', json.dumps({'features': [{'id': 'F-1', 'name': 'sample', 'status': 'in_progress'}]})),
                ('specs/sample/tasks.md', '- [ ] **T1** — a _(R1)_\n'),
                ('specs/sample/requirements.md', '### R1 — Accept\n- The service SHALL accept.\n'),
                ('.agents/reviews/licences.md', '---\nname: licences\nuse_when: Dependencies change.\n---\n- Every new dependency has a licence we accept.\n')):
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        brief = work_brief.review_brief(root, 'F-1', None, ['licences'])
        self.assertIn('## Lens: licences\n\n- Every new dependency has a licence we accept.', brief)
        self.assertNotIn('use_when', brief)
        self.assertNotIn('## Lens', work_brief.review_brief(root, 'F-1'))
        with self.assertRaisesRegex(ValueError, "no review lens 'security'; available: licences"):
            work_brief.review_brief(root, 'F-1', None, ['security'])

    def test_a_review_copy_holds_the_projects_own_files_and_stays_outside_it(self):
        project = self.root / 'project'
        project.mkdir()
        subprocess.run(['git', 'init', '-q'], cwd=str(project), check=True)
        for relative, content in (('.gitignore', 'target/\n'), ('src/a.py', 'a\n'), ('target/big.bin', 'x' * 100)):
            path = project / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        said = work_brief.review_copy(project, str(self.root / 'copy'))
        self.assertIn('(2 files)', said)
        self.assertTrue((self.root / 'copy/src/a.py').is_file())
        self.assertFalse((self.root / 'copy/target').exists())
        with self.assertRaisesRegex(ValueError, 'not empty'):
            work_brief.review_copy(project, str(self.root / 'copy'))
        with self.assertRaisesRegex(ValueError, 'outside the repository'):
            work_brief.review_copy(project, str(project / 'inside'))


if __name__ == '__main__':
    import unittest
    unittest.main()
