"""
scripts/report_fingerprint.py — every figure in a fixed set of reports, as text.

Builds a handful of reports from the command line, writes each workbook's
cells to a plain text file and prints one checksum per report. Two machines,
or two versions of a package, give the same figures when their checksums
match. When they do not, `--compare` lists the cells that differ.

Numbers are written to ten significant digits, so a difference in the last
binary place of a growth rate (which varies from one processor to another)
does not count as a different figure. Dates and times of the run are masked.

Usage:
    python3 scripts/report_fingerprint.py OUT_DIR          # build and write
    python3 scripts/report_fingerprint.py --compare A B    # compare two folders
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, List, Tuple

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / 'src'

# One report per path through the tool: one program, several programs, a single
# occupation counted, a peer set with median combining, second majors, a program
# with no linked occupation, and a whole state with every program.
REPORTS: Dict[str, List[str]] = {
    'ca_physical_therapy': ['--state', 'CA', '--cip', '51.2308'],
    'ca_three_programs': ['--state', 'CA', '--cip', '51.3801', '52.0201', '11.0701'],
    'ca_one_occupation': ['--state', 'CA', '--cip', '51.2308', '--soc', '29-1123'],
    'peer_set_median': ['--preset', 'apu_peers', '--cip', '51.2308', '--labor-mode', 'median'],
    'ca_business_second_majors': ['--state', 'CA', '--cip', '52.0201', '--second-majors'],
    'ca_no_linked_occupation': ['--state', 'CA', '--cip', '01.0508'],
    'wy_all_programs': ['--state', 'WY'],
}

SIGNIFICANT_DIGITS = 10
_STAMP = re.compile(r'\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2})?)?|\d{8}_\d{6}')


def cell_text(value) -> str:
    """One cell as text: numbers to ten significant digits, run dates masked."""
    if value is None:
        return ''
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value != value:                      # not a number
            return ''
        if value in (float('inf'), float('-inf')):
            return str(value)
        if value == int(value) and abs(value) < 1e15:
            return str(int(value))
        return format(value, f'.{SIGNIFICANT_DIGITS}g')
    return _STAMP.sub('<date>', str(value))


def workbook_lines(path: Path) -> List[str]:
    """Every non-empty cell of every sheet as 'sheet!row,column<TAB>text'."""
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    lines: List[str] = []
    for ws in wb.worksheets:
        lines.append(f'[{ws.title}]')
        for r, row in enumerate(ws.iter_rows(values_only=True), start=1):
            for c, value in enumerate(row, start=1):
                text = cell_text(value)
                if text:
                    lines.append(f'{ws.title}!{r},{c}\t{text}')
    wb.close()
    return lines


def build(name: str, args: List[str], out_dir: Path) -> Tuple[str, str, int]:
    """Build one report; write its cells to OUT_DIR/name.txt; return its checksum."""
    with tempfile.TemporaryDirectory(prefix='fingerprint_') as tmp:
        cmd = [sys.executable, str(SRC / 'main_v2.py'), *args, '--yes', '--output', tmp]
        env = dict(os.environ, PYTHONPATH=str(SRC))
        done = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, env=env)
        if done.returncode != 0:
            raise RuntimeError(f'{name}: the report did not build\n{done.stderr[-2000:]}')
        produced = sorted(Path(tmp).glob('*.xlsx'))
        if len(produced) != 1:
            raise RuntimeError(f'{name}: expected one workbook, found {len(produced)}')
        lines = workbook_lines(produced[0])
    body = '\n'.join(lines) + '\n'
    (out_dir / f'{name}.txt').write_text(body, encoding='utf-8')
    return name, hashlib.sha256(body.encode('utf-8')).hexdigest(), len(lines)


def compare(a: Path, b: Path, show: int = 20) -> int:
    """List the cells that differ between two folders written by this script."""
    names = sorted({p.name for p in a.glob('*.txt')} | {p.name for p in b.glob('*.txt')})
    if not names:
        print('nothing to compare: no report files found', file=sys.stderr)
        return 2
    different = 0
    for name in names:
        fa, fb = a / name, b / name
        if not fa.exists() or not fb.exists():
            print(f'  DIFFERENT  {name}: present in only one folder')
            different += 1
            continue
        la = dict(line.split('\t', 1) for line in fa.read_text(encoding='utf-8').splitlines() if '\t' in line)
        lb = dict(line.split('\t', 1) for line in fb.read_text(encoding='utf-8').splitlines() if '\t' in line)
        cells = [k for k in sorted(set(la) | set(lb)) if la.get(k) != lb.get(k)]
        if not cells:
            print(f'  SAME       {name}: {len(la):,} cells')
            continue
        different += 1
        print(f'  DIFFERENT  {name}: {len(cells):,} of {len(set(la) | set(lb)):,} cells')
        for k in cells[:show]:
            print(f'      {k}: {la.get(k, "(none)")!r} / {lb.get(k, "(none)")!r}')
    print(f'\n{len(names) - different}/{len(names)} reports identical')
    return 1 if different else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='Write or compare report fingerprints.')
    parser.add_argument('folders', nargs='+', help='OUT_DIR, or two folders with --compare')
    parser.add_argument('--compare', action='store_true')
    parser.add_argument('--jobs', type=int, default=3)
    args = parser.parse_args(argv)

    if args.compare:
        if len(args.folders) != 2:
            parser.error('--compare takes two folders')
        return compare(Path(args.folders[0]), Path(args.folders[1]))

    out_dir = Path(args.folders[0])
    out_dir.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        results = list(pool.map(lambda item: build(item[0], item[1], out_dir), REPORTS.items()))
    for name, checksum, cells in results:
        print(f'{checksum[:16]}  {name}  ({cells:,} cells)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
