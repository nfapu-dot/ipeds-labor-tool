"""
tests/_helpers.py — shared plumbing for the standalone test scripts.

Every test file can be run on its own (`python3 tests/test_x.py`) and all of
them together with `python3 scripts/run_tests.py`.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SRC = PROJECT_ROOT / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

# One command-line run per distinct argument list, shared by every test in the
# process. Each run takes ~40 seconds, so this is what keeps the suite short.
_RUNS: Dict[Tuple[str, ...], Path] = {}
_TMP_DIRS: List[tempfile.TemporaryDirectory] = []


def run_cli(args: List[str]) -> Path:
    """Run src/main_v2.py with `args` (plus --yes) and return the workbook path."""
    key = tuple(args)
    if key in _RUNS:
        return _RUNS[key]
    tmp = tempfile.TemporaryDirectory(prefix='ipeds_test_')
    _TMP_DIRS.append(tmp)
    cmd = [sys.executable, str(SRC / 'main_v2.py'), *args, '--yes', '--output', tmp.name]
    env = {
        'PYTHONPATH': str(SRC),
        'PATH': os.environ.get('PATH', '/usr/local/bin:/usr/bin:/bin'),
        'HOME': os.environ.get('HOME', ''),
    }
    # stdin is closed on purpose: --yes must be enough for an unattended run.
    result = subprocess.run(
        cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
        env=env, timeout=900, check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f'main_v2 exited {result.returncode}\nstdout:\n{result.stdout[-3000:]}\n'
            f'stderr:\n{result.stderr[-3000:]}'
        )
    produced = sorted(Path(tmp.name).glob('*.xlsx'))
    assert len(produced) == 1, f'expected 1 xlsx; got {produced}'
    _RUNS[key] = produced[0]
    return produced[0]


def _where(error: BaseException) -> str:
    """' [file:line: the source line]' for the innermost frame inside tests/ or src/."""
    import traceback
    frames = [f for f in traceback.extract_tb(error.__traceback__)
              if '/tests/' in f.filename or '/src/' in f.filename]
    if not frames:
        return ''
    f = frames[-1]
    return f'  [{Path(f.filename).name}:{f.lineno}: {(f.line or "").strip()[:160]}]'


def run_all(namespace: dict) -> int:
    """Run every test_* function in a module's globals; print PASS/FAIL lines."""
    tests = [(n, f) for n, f in namespace.items() if n.startswith('test_') and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f'  PASS  {name}')
        except AssertionError as e:
            failed += 1
            print(f'  FAIL  {name}: {e}{_where(e)}', file=sys.stderr)
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f'  ERROR {name}: {type(e).__name__}: {e}{_where(e)}', file=sys.stderr)
    print()
    if failed:
        print(f'{failed}/{len(tests)} tests failed', file=sys.stderr)
        return 1
    print(f'all {len(tests)} tests passed')
    return 0
