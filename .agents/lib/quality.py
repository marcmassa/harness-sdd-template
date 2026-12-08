"""Project checks by stage, skipped while their inputs are unchanged. Standard library only.

A check runs at the stages its `when` names: `edit` (after a file changes), `phase` (when a
phase of tasks.md is finished) and `delivery` (`./check.sh`, the default). A check that
declares `paths` is not run again while the files matching them, and its command, are the
same as the last time it passed. So the cost of a run follows what changed, not the size
of the project.
"""
import argparse
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

EXCLUDED = {'.git', '.venv', 'venv', 'node_modules', '__pycache__', '.terraform',
            'build', 'dist', 'vendor', '.vendor', '.virtualenvs', '.harness'}
STAGES = ('edit', 'phase', 'delivery')
CACHE = '.harness/check-cache.json'


def stages_of(check):
    when = check.get('when', ['delivery'])
    if not isinstance(when, list) or not when or any(stage not in STAGES for stage in when):
        raise ValueError('{}: when must be a nonempty array of {}'.format(check.get('id'), ', '.join(STAGES)))
    return when


def paths_of(check):
    paths = check.get('paths')
    if paths is None:
        return None
    if not isinstance(paths, list) or not paths or not all(isinstance(p, str) and p for p in paths):
        raise ValueError('{}: paths must be a nonempty array of glob strings'.format(check.get('id')))
    return paths


def matches(relative, patterns):
    """`**/` also matches no directory, so `**/*.py` covers a file at the root."""
    return any(fnmatch.fnmatchcase(relative, pattern) or
               (pattern.startswith('**/') and fnmatch.fnmatchcase(relative, pattern[3:]))
               for pattern in patterns)


def project_files(root):
    """Relative paths of the project's own files: what git would track, or a walk without it."""
    try:
        listed = subprocess.run(['git', 'ls-files', '-co', '--exclude-standard', '-z'], cwd=str(root),
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        if listed.returncode == 0:
            names = [name for name in listed.stdout.decode('utf-8', 'replace').split('\0') if name]
            return sorted(name for name in names if not name.startswith('.harness/'))
    except OSError:
        pass
    return sorted(path.relative_to(root).as_posix() for path in source_files(root))


def input_digest(root, check, files):
    """What a check with `paths` depends on; None for a check that did not say."""
    patterns = paths_of(check)
    if patterns is None or check.get('cache') is False:
        return None
    digest = hashlib.sha256(json.dumps(check['command']).encode())
    for relative in files:
        if matches(relative, patterns):
            path = root / relative
            try:
                content = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else 'absent'
            except OSError:
                content = 'unreadable'
            digest.update('\0{}\0{}'.format(relative, content).encode())
    return digest.hexdigest()


def load_cache(root):
    try:
        data = json.loads((root / CACHE).read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_cache(root, cache):
    folder = root / '.harness'
    try:
        folder.mkdir(exist_ok=True)
        ignore = folder / '.gitignore'
        if not ignore.exists():
            ignore.write_text('*\n')
        (root / CACHE).write_text(json.dumps(cache, indent=1, sort_keys=True) + '\n')
    except OSError:
        pass


def source_files(root):
    for directory, dirs, names in os.walk(str(root), followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in EXCLUDED)
        for name in sorted(names):
            path = Path(directory) / name
            if not path.is_symlink():
                yield path


def run_check(check, root, cache=None, digest=None, quiet_pass=False, shown=6000):
    identifier = check['id']
    required = check.get('required', True)
    label = 'required' if required else 'optional'
    command = check['command']
    if not isinstance(command, list) or not command or not all(isinstance(s, str) for s in command):
        raise ValueError('{}: command must be a nonempty string array'.format(identifier))
    if not isinstance(required, bool):
        raise ValueError('{}: required must be boolean'.format(identifier))
    if not shutil.which(command[0]):
        if required or not quiet_pass:
            print('[{}] {} ({}): missing executable {}'.format('FAIL' if required else 'SKIP', identifier, label, command[0]), flush=True)
        return not required
    if digest is not None and cache is not None and cache.get(identifier) == digest:
        if not quiet_pass:
            print('[PASS] {} ({}): inputs unchanged since it last passed'.format(identifier, label), flush=True)
        return True
    timeout = check.get('timeout_seconds')
    try:
        result = subprocess.run(command, cwd=str(root), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                universal_newlines=True, timeout=timeout)
        code, output = result.returncode, result.stdout
    except subprocess.TimeoutExpired as expired:
        code, output = 124, '{}\ntimed out after {} seconds\n'.format(expired.stdout or '', timeout)
    if code == 0 and digest is not None and cache is not None:
        cache[identifier] = digest
    if code or not quiet_pass:
        print('[{}] {} ({}): exit {}'.format('PASS' if code == 0 else 'FAIL', identifier, label, code), flush=True)
    if code:
        print(output[-shown:], end='' if output.endswith('\n') else '\n')
    return code == 0 or not required


def declared_checks(root):
    manifest_path = root / '.agents/agentic.json'
    if not manifest_path.exists():
        return []
    declared = json.loads(manifest_path.read_text()).get('quality_checks', [])
    if not isinstance(declared, list):
        raise ValueError('quality_checks must be an array')
    return declared


def syntax_check(paths):
    failed = False
    count = 0
    for path in paths:
        if path.suffix == '.py':
            count += 1
            try:
                compile(path.read_bytes(), str(path), 'exec')
            except (SyntaxError, ValueError, OSError) as error:
                failed = True
                print('[FAIL] python-syntax (required): {}: {}'.format(path, error))
    if not failed:
        print('[{}] python-syntax (required): {}'.format('PASS' if count else 'SKIP', '{} files'.format(count) if count else 'no Python sources'))
    return not failed


def discover_checks(root, paths, mode):
    rels = {p.relative_to(root).as_posix() for p in paths}
    checks = []
    if mode in ('all', 'py'):
        pytest_configured = any(name in rels for name in ('pytest.ini', '.pytest.ini'))
        for name in ('pyproject.toml', 'tox.ini', 'setup.cfg'):
            path = root / name
            if path.is_file() and any(marker in path.read_text() for marker in ('[tool.pytest.ini_options]', '[pytest]', '[tool:pytest]')):
                pytest_configured = True
        if pytest_configured:
            checks.append({'id': 'pytest', 'command': [sys.executable, '-m', 'pytest', '-q']})
        else:
            print('[SKIP] pytest (optional): no pytest configuration; framework suites run separately')
    if mode == 'all':
        if any(p.suffix == '.tf' for p in paths):
            checks.extend([
                {'id': 'terraform-format', 'command': ['terraform', 'fmt', '-check', '-recursive']},
                {'id': 'terraform-validate', 'command': ['terraform', 'validate']},
                {'id': 'tflint', 'command': ['tflint', '--recursive'], 'required': False},
            ])
        else:
            print('[SKIP] terraform (optional): no Terraform sources')
        if (root / 'charts').is_dir():
            checks.extend({'id': 'helm-' + p.name, 'command': ['helm', 'lint', str(p)]}
                          for p in sorted((root / 'charts').iterdir()) if p.is_dir())
        else:
            print('[SKIP] helm (optional): no charts directory')
    if mode in ('all', 'go'):
        if 'go.mod' in rels:
            checks.extend({'id': identifier, 'command': command} for identifier, command in (
                ('go-build', ['go', 'build', './...']), ('go-vet', ['go', 'vet', './...']),
                ('go-test', ['go', 'test', './...', '-race', '-count=1'])))
        else:
            print('[SKIP] go (optional): no go.mod')
    if mode in ('all', 'ts'):
        package = root / 'package.json'
        if package.is_file():
            scripts = json.loads(package.read_text()).get('scripts', {})
            for name in ('build', 'test'):
                if name in scripts:
                    command = ['npm', 'run', name]
                    if name == 'test' and any((root / p).exists() for p in ('vitest.config.js', 'vitest.config.ts')):
                        command += ['--', '--run']
                    checks.append({'id': 'npm-' + name, 'command': command})
                else:
                    print('[SKIP] npm-{} (optional): script not declared'.format(name))
        else:
            print('[SKIP] npm (optional): no package.json')
    return checks


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--mode', choices=('all', 'py', 'ts', 'go', 'spec'), default='all')
    parser.add_argument('--fresh', action='store_true', help='run every check, whatever passed before')
    args = parser.parse_args(argv)
    root = args.root.resolve()
    if args.mode == 'spec':
        print('[SKIP] project-checks (optional): --spec-only selected')
        return 0
    paths = list(source_files(root))
    passed = syntax_check(paths) if args.mode in ('all', 'py') else True
    checks = discover_checks(root, paths, args.mode)
    declared = declared_checks(root)
    checks.extend(check for check in declared if 'delivery' in stages_of(check))
    seen = set()
    for check in checks + [check for check in declared if 'delivery' not in stages_of(check)]:
        identifier = check['id']
        if not isinstance(identifier, str) or not identifier or identifier in seen:
            raise ValueError('check identifiers must be nonempty and unique: {}'.format(identifier))
        seen.add(identifier)
    try:
        os.nice(10)  # a full run must not starve the machine it shares
    except (AttributeError, OSError):
        pass
    cache = {} if args.fresh else load_cache(root)
    files = project_files(root) if any(check.get('paths') for check in checks) else []
    unscoped = []
    for check in checks:
        digest = input_digest(root, check, files)
        if digest is None and check in declared and check.get('cache') is not False:
            unscoped.append(check['id'])
        passed = run_check(check, root, cache, digest) and passed
    save_cache(root, cache)
    if unscoped:
        print('[NOTE] always run, because they declare no `paths`: {}'.format(', '.join(unscoped)))
    return 0 if passed else 1


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError, KeyError, TypeError, OSError) as error:
        print('[FAIL] project-checks (required): {}'.format(error), file=sys.stderr)
        sys.exit(1)
