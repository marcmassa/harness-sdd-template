#!/usr/bin/env python3
"""Checks while building: on an edit and at the end of a phase. Standard library only.

Any agent CLI can call it; nothing here knows which one is running.

  on-edit --file PATH     the checks whose `when` has "edit" and whose `paths` match PATH
  on-edit --changed       the same for every project file changed since the last call
  on-edit --hook-input    read a tool-call event as JSON on stdin (CLIs with native hooks)
                          findings stay pending and are reported again until they are fixed
  phase                   the checks whose `when` has "phase"
  suggest                 print checks to declare for the stack found in the project

Silent when everything passes. Findings are advisory: a few lines and exit 2, never a
blocked edit. Finishing a phase of tasks.md, seen as an edit, runs the phase checks.
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import quality

STAMP = '.harness/edit-stamp'
PHASES = '.harness/phase-state.json'
PENDING = '.harness/pending-edits.json'
LINES_SHOWN = 15
FILES_AT_ONCE = 25
TASKS = re.compile(r'^(?:specs|\.kiro/specs)/([^/]+)/tasks\.md$')
TASK = re.compile(r'^\s*(?:[-*+]|\d+[.)])\s*\[( |x|X)\]\s')
HEADING = re.compile(r'^#{1,6}\s+(.*\S)')
SUGGESTIONS = (
    ('Cargo.toml', [
        {'id': 'lint-on-edit', 'command': ['cargo', 'clippy', '--quiet', '--all-targets', '--', '-D', 'warnings'],
         'when': ['edit'], 'paths': ['**/*.rs', '**/Cargo.toml'], 'required': False},
        {'id': 'unit-tests', 'command': ['cargo', 'test', '--quiet', '--workspace', '--lib', '--bins'],
         'when': ['phase'], 'paths': ['**/*.rs', '**/Cargo.toml', 'Cargo.lock']},
        {'id': 'tests', 'command': ['cargo', 'test', '--quiet', '--workspace'],
         'when': ['delivery'], 'paths': ['**/*.rs', '**/Cargo.toml', 'Cargo.lock']}]),
    ('pyproject.toml', [
        {'id': 'lint-on-edit', 'command': ['ruff', 'check', '{file}'], 'when': ['edit'], 'paths': ['**/*.py'],
         'required': False},
        {'id': 'unit-tests', 'command': ['python3', '-m', 'pytest', '-q', '-x', '-m', 'not integration'],
         'when': ['phase'], 'paths': ['**/*.py', 'pyproject.toml']}]),
    ('go.mod', [
        {'id': 'lint-on-edit', 'command': ['go', 'vet', './...'], 'when': ['edit'], 'paths': ['**/*.go'],
         'required': False},
        {'id': 'unit-tests', 'command': ['go', 'test', '-short', './...'], 'when': ['phase'],
         'paths': ['**/*.go', 'go.mod', 'go.sum']}]),
    ('package.json', [
        {'id': 'lint-on-edit', 'command': ['npx', '--no-install', 'eslint', '{file}'], 'when': ['edit'],
         'paths': ['**/*.ts', '**/*.tsx', '**/*.js', '**/*.jsx'], 'required': False},
        {'id': 'unit-tests', 'command': ['npm', 'test', '--silent'], 'when': ['phase'],
         'paths': ['**/*.ts', '**/*.tsx', '**/*.js', '**/*.jsx', 'package.json']}]),
)


def _state(root, relative):
    try:
        return json.loads((root / relative).read_text())
    except (OSError, ValueError):
        return {}


def _keep(root, relative, data):
    quality.save_cache(root, quality.load_cache(root))  # makes .harness/ with its .gitignore
    try:
        (root / relative).write_text(json.dumps(data, indent=1, sort_keys=True) + '\n')
    except OSError:
        pass


def changed_since_last_call(root):
    """Project files modified after the stamp left by the previous call; then move the stamp."""
    stamp = root / STAMP
    try:
        since = stamp.stat().st_mtime
    except OSError:
        since = None
    quality.save_cache(root, quality.load_cache(root))
    try:
        stamp.write_text('')
    except OSError:
        return []
    if since is None:
        return []
    changed = []
    for relative in quality.project_files(root):
        try:
            if (root / relative).stat().st_mtime > since:
                changed.append(relative)
        except OSError:
            continue
    return changed


def finished_phases(root, relative):
    """Phases of a tasks.md that are complete now and were not at the previous look."""
    feature = TASKS.match(relative).group(1)
    phases, title = {}, None
    try:
        text = (root / relative).read_text(encoding='utf-8', errors='replace')
    except OSError:
        return feature, []
    for line in text.splitlines():
        heading = HEADING.match(line)
        if heading:
            title = heading.group(1)
            continue
        task = TASK.match(line)
        if task and title:
            phases.setdefault(title, []).append(task.group(1) != ' ')
    done = [name for name, marks in phases.items() if marks and all(marks)]
    state = _state(root, PHASES)
    new = [name for name in done if name not in state.get(feature, [])]
    if state.get(feature) != done:
        state[feature] = done
        _keep(root, PHASES, state)
    return feature, new


def _run(root, checks, files_for, report):
    """Run each check once, or once per matching file when its command names {file}."""
    cache = quality.load_cache(root)
    project = quality.project_files(root) if checks else []
    passed = True
    for check in checks:
        per_file = any('{file}' in part for part in check['command'])
        targets = files_for(check) if per_file else [None]
        for target in targets:
            command = [part.replace('{file}', target) for part in check['command']] if target else check['command']
            one = dict(check, command=command, id=check['id'] if target is None else '{} {}'.format(check['id'], target))
            scope = dict(one, paths=[target]) if target else one
            digest = quality.input_digest(root, scope, project)
            ok = _quiet(lambda: quality.run_check(dict(one, required=True), root, cache, digest, True, 4000), report)
            passed = passed and ok
    quality.save_cache(root, cache)
    return passed


def _quiet(call, report):
    """Capture what a check prints and keep its last lines for the report."""
    import contextlib
    import io
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        ok = call()
    lines = buffer.getvalue().strip().splitlines()
    if not ok and lines:
        report.append(lines[0])
        report.extend(lines[1:][-LINES_SHOWN:])
    return ok


def _fire(root, event, environment):
    """Projects may also hang their own hooks on these events."""
    manifest = _state(root, '.agents/agentic.json')
    if not any(isinstance(hook, dict) and hook.get('event') == event for hook in manifest.get('hooks') or []):
        return True, ''
    runner = root / 'hooks/run-hooks.sh'
    if not runner.is_file():
        return True, ''
    result = subprocess.run([str(runner), event], cwd=str(root), env=dict(os.environ, **environment),
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
    return result.returncode == 0, '\n'.join(result.stdout.strip().splitlines()[-LINES_SHOWN:])


def on_edit(root, files):
    root = Path(root).resolve()
    relatives = []
    for name in files:
        path = Path(name)
        path = path if path.is_absolute() else root / path
        try:
            relatives.append(path.resolve().relative_to(root).as_posix())
        except ValueError:
            continue
    relatives = sorted(set(relatives))[:FILES_AT_ONCE]
    report, passed = [], True
    declared = quality.declared_checks(root)
    edit = [check for check in declared if 'edit' in quality.stages_of(check)]
    code = [name for name in relatives if not TASKS.match(name)]
    wanted = [check for check in edit
              if any(quality.matches(name, quality.paths_of(check) or ['*']) for name in code)]
    if wanted:
        passed = _run(root, wanted, lambda check: [name for name in code if quality.matches(
            name, quality.paths_of(check) or ['*'])], report)
    for name in code:
        ok, said = _fire(root, 'on_code_edit', {'HOOK_FILE': str(root / name)})
        if not ok:
            passed = False
            report.append(said)
    for name in relatives:
        if TASKS.match(name):
            feature, new = finished_phases(root, name)
            if new:
                report.append('phase complete in {}: {}'.format(feature, '; '.join(new)))
                passed = phase(root, feature, report) and passed
    return passed, report


def phase(root, feature=None, report=None):
    root = Path(root).resolve()
    report = report if report is not None else []
    checks = [check for check in quality.declared_checks(root) if 'phase' in quality.stages_of(check)]
    passed = _run(root, checks, lambda check: [], report) if checks else True
    ok, said = _fire(root, 'on_phase_complete', {'FEATURE_NAME': feature or ''})
    if not ok:
        passed = False
        report.append(said)
    return passed


def suggest(root):
    root = Path(root).resolve()
    found = []
    for marker, checks in SUGGESTIONS:
        if (root / marker).is_file() or any(root.glob('*/' + marker)):
            found.extend(dict(check, id='{}-{}'.format(marker.split('.')[0].lower(), check['id'])) for check in checks)
    return found


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('action', choices=('on-edit', 'phase', 'suggest'))
    parser.add_argument('--root', default='.')
    parser.add_argument('--file', action='append', default=[])
    parser.add_argument('--changed', action='store_true')
    parser.add_argument('--hook-input', action='store_true')
    parser.add_argument('--feature-name')
    parser.add_argument('--reply-json', action='store_true', help='print {} on stdout and exit 0, for CLIs whose hooks expect it')
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    if args.action == 'suggest':
        print(json.dumps(suggest(root), indent=2))
        return 0
    report = []
    if args.action == 'phase':
        passed = phase(root, args.feature_name, report)
    else:
        files = list(args.file)
        if args.hook_input:
            try:
                event = json.load(sys.stdin)
            except ValueError:
                event = {}
            edited = (event.get('tool_input') or {}).get('file_path') if isinstance(event, dict) else None
            if edited:
                files.append(edited)
            else:
                args.changed = True
        if args.changed:
            files.extend(str(root / name) for name in changed_since_last_call(root))
        files.extend(str(root / name) for name in _state(root, PENDING).get('files', []) if (root / name).is_file())
        passed, report = on_edit(root, files)
        inside = [(Path(name) if Path(name).is_absolute() else root / name).resolve() for name in files]
        unsettled = [] if passed else sorted({path.relative_to(root).as_posix() for path in inside
                                               if root in path.parents})
        if unsettled or _state(root, PENDING):
            _keep(root, PENDING, {'files': unsettled})
    if report:
        print('\n'.join(line for line in report if line), file=sys.stderr)
    if not passed:
        print('advisory: fix when convenient; ./check.sh enforces it at delivery', file=sys.stderr)
    if args.reply_json:
        print('{}')
        return 0
    return 0 if passed else 2


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError, KeyError, TypeError, OSError) as error:
        print('[FAIL] continuous checks: {}'.format(error), file=sys.stderr)
        sys.exit(1)
