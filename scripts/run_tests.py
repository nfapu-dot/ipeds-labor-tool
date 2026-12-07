"""
scripts/run_tests.py — run every test file and print one summary.

Each tests/test_*.py is a standalone script. This runs them all (three at a
time) and exits non-zero if any fails. The deploy script calls it before
anything is uploaded.

Usage:
    python3 scripts/run_tests.py            # everything (about 4 minutes)
    python3 scripts/run_tests.py --fast     # skip the end-to-end files
    python3 scripts/run_tests.py test_edd_loader test_vintages
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / 'tests'

# Files that run the whole tool end to end (slow).
SLOW = {'test_combine', 'test_v1_regression', 'test_app', 'test_brief', 'test_auth_cas'}


def discover(names: List[str], fast: bool) -> List[Path]:
    files = sorted(TESTS.glob('test_*.py'))
    if names:
        wanted = {n.replace('.py', '') for n in names}
        files = [f for f in files if f.stem in wanted]
    if fast:
        files = [f for f in files if f.stem not in SLOW]
    return files


def run_one(path: Path) -> Tuple[str, bool, float, str]:
    start = time.time()
    result = subprocess.run(
        [sys.executable, str(path)], capture_output=True, text=True, cwd=str(ROOT),
        stdin=subprocess.DEVNULL,
    )
    output = (result.stdout + result.stderr).strip()
    return path.stem, result.returncode == 0, time.time() - start, output


def count_tests(output: str) -> int:
    return sum(1 for line in output.splitlines() if line.strip().startswith('PASS'))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='Run the test files.')
    parser.add_argument('names', nargs='*', help='test files to run (default: all)')
    parser.add_argument('--fast', action='store_true', help='skip the end-to-end files')
    parser.add_argument('--jobs', type=int, default=3)
    parser.add_argument('--tail', type=int, default=25,
                        help='lines of output to show for a failed file (default 25)')
    args = parser.parse_args(argv)

    files = discover(args.names, args.fast)
    if not files:
        print('no test files matched', file=sys.stderr)
        return 2
    print(f'Running {len(files)} test file(s)…')
    started = time.time()
    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        results = list(pool.map(run_one, files))

    failed = []
    total_passed = 0
    for name, ok, seconds, output in results:
        passed = count_tests(output) or (1 if ok else 0)
        total_passed += passed if ok else count_tests(output)
        print(f'  {"PASS" if ok else "FAIL"}  {name:<28} {passed:>3} checks  {seconds:5.0f}s')
        if not ok:
            failed.append((name, output))
    for name, output in failed:
        print(f'\n----- {name} -----')
        tail = [ln for ln in output.splitlines() if 'Warning' not in ln][-args.tail:]
        print('\n'.join(tail))
    print(f'\n{len(files) - len(failed)}/{len(files)} files passed, '
          f'{total_passed} checks passed, {time.time() - started:.0f}s')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
