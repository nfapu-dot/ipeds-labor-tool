"""
tests/test_v1_regression.py — locks the completions engine's output.

Runs `python src/main.py --state CA` to a temp directory and compares every
sheet in the resulting workbook against tests/fixtures/v1_baseline.xlsx.

Run standalone:
    python3 tests/test_v1_regression.py

Exit code 0 = pass; non-zero = at least one drift detected.

This test is the safety net for any change touching the completions data
path (loader, joiner, aggregator, reporter, or anything shared via core/). If
it fails after a change, investigate — replace the baseline only when the
change in output is intended and approved by the tool's owner.

Numbers are compared to within 1e-12 (see FLOAT_TOLERANCE): the baseline was
written on one machine and the test also runs on others, and two processors
can round a growth rate differently in its last binary place. Text, blanks,
counts, sheet names, shapes and column order must match exactly.

Baseline history:
- 1 Dec 2026: regenerated on purpose. Completions rebuilt from NCES revised
  files (2020-2024), award-level labels replaced with the NCES dictionary's,
  and all-zero rows flagged "No Completions" instead of "New Program".
"""
from __future__ import annotations

import hashlib
import subprocess
import sys
import tempfile
from pathlib import Path

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BASELINE = PROJECT_ROOT / 'tests' / 'fixtures' / 'v1_baseline.xlsx'
SRC = PROJECT_ROOT / 'src'

# The exact command that produced the baseline. Changing this invalidates the
# baseline — regenerate before changing.
BASELINE_CMD_ARGS = ['--state', 'CA']


def _run_v1(output_dir: Path) -> Path:
    """Invoke the v1 CLI to output_dir; return the path of the produced .xlsx."""
    cmd = [
        sys.executable, str(SRC / 'main.py'),
        *BASELINE_CMD_ARGS,
        '--output', str(output_dir),
    ]
    env_pythonpath = str(SRC)
    result = subprocess.run(
        cmd,
        input='y\n',
        capture_output=True,
        text=True,
        env={'PYTHONPATH': env_pythonpath, 'PATH': _shell_path()},
        timeout=600,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f'v1 CLI exited with {result.returncode}\n'
            f'stdout:\n{result.stdout}\n'
            f'stderr:\n{result.stderr}'
        )
    produced = sorted(output_dir.glob('*.xlsx'))
    if len(produced) != 1:
        raise RuntimeError(
            f'expected 1 xlsx in {output_dir}; got {len(produced)}: {produced}'
        )
    return produced[0]


def _shell_path() -> str:
    import os
    return os.environ.get('PATH', '/usr/local/bin:/usr/bin:/bin')


def _sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _compare_workbooks(new: Path, baseline: Path) -> list[str]:
    """Return a list of human-readable drift messages. Empty list = identical."""
    drifts: list[str] = []

    new_xl = pd.ExcelFile(new)
    base_xl = pd.ExcelFile(baseline)

    if new_xl.sheet_names != base_xl.sheet_names:
        drifts.append(
            f'sheet list differs:\n'
            f'  new:      {new_xl.sheet_names}\n'
            f'  baseline: {base_xl.sheet_names}'
        )
        return drifts

    for sheet in base_xl.sheet_names:
        n = pd.read_excel(new, sheet_name=sheet)
        b = pd.read_excel(baseline, sheet_name=sheet)
        if n.shape != b.shape:
            drifts.append(
                f'sheet {sheet!r}: shape differs (new {n.shape} vs baseline {b.shape})'
            )
            continue
        if list(n.columns) != list(b.columns):
            drifts.append(
                f'sheet {sheet!r}: column order/names differ\n'
                f'  new:      {list(n.columns)}\n'
                f'  baseline: {list(b.columns)}'
            )
            continue
        if not n.equals(b):
            for c in n.columns:
                problem = _column_drift(n[c], b[c])
                if problem:
                    drifts.append(f'sheet {sheet!r}, column {c!r}: {problem}')

    return drifts


# Two machines can disagree in the last binary place of a calculated number
# (a growth rate is a root, and processors round roots differently). That is
# about 1 part in 10,000,000,000,000,000; the workbook shows growth to a tenth
# of a percent. Anything larger than this tolerance is a real difference.
FLOAT_TOLERANCE = 1e-12


def _column_drift(new: pd.Series, base: pd.Series) -> str:
    """'' when the column matches the baseline, otherwise what differs."""
    if new.equals(base):
        return ''
    if not new.isna().equals(base.isna()):
        return f'{int((new.isna() != base.isna()).sum())} cells are blank on one side only'
    new_num = pd.to_numeric(new, errors='coerce')
    base_num = pd.to_numeric(base, errors='coerce')
    numbers = new_num.notna() & base_num.notna()
    other = ~numbers & new.notna()
    if not new[other].astype(str).equals(base[other].astype(str)):
        return f'{int((new[other].astype(str) != base[other].astype(str)).sum())} text cells differ'
    gap = (new_num[numbers] - base_num[numbers]).abs()
    if len(gap) and gap.max() > FLOAT_TOLERANCE:
        return (f'{int((gap > FLOAT_TOLERANCE).sum())} numbers differ by more than '
                f'{FLOAT_TOLERANCE:g} (largest difference {gap.max():.3g})')
    return ''


def test_v1_regression() -> None:
    """
    Re-run the v1 CLI and assert the resulting workbook is identical to the
    frozen baseline.
    """
    assert BASELINE.exists(), f'baseline missing: {BASELINE}'

    with tempfile.TemporaryDirectory(prefix='ipeds_v1_regression_') as tmp:
        out_dir = Path(tmp)
        produced = _run_v1(out_dir)

        # Fast-path: byte-identical xlsx → guaranteed pass.
        if _sha256(produced) == _sha256(BASELINE):
            return

        # Otherwise compare cell content sheet-by-sheet. xlsx can drift on
        # internal metadata (timestamps, theme refs) without any data change,
        # so byte-identical is a fast-path, not a requirement.
        drifts = _compare_workbooks(produced, BASELINE)
        assert not drifts, (
            'v1 output drifted from baseline:\n  ' + '\n  '.join(drifts)
        )


def test_comparison_rule() -> None:
    """The comparison lets last-place rounding through and nothing else."""
    import numpy as np
    base = pd.Series([0.1, 0.2, np.nan, 5.0])
    assert _column_drift(base, base + [1e-15, 0, 0, 0]) == ''
    assert 'largest difference 1e-06' in _column_drift(base, base + [1e-6, 0, 0, 0])
    assert 'blank on one side' in _column_drift(base, pd.Series([0.1, np.nan, np.nan, 5.0]))
    assert 'text cells differ' in _column_drift(pd.Series(['OK', 'x', 3]), pd.Series(['OK', 'y', 3]))
    assert 'numbers differ' in _column_drift(pd.Series([10, 20]), pd.Series([10, 21]))


if __name__ == '__main__':
    try:
        test_comparison_rule()
        test_v1_regression()
    except AssertionError as e:
        print(f'FAIL: {e}', file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f'ERROR: {type(e).__name__}: {e}', file=sys.stderr)
        sys.exit(2)
    print('PASS: v1 output matches tests/fixtures/v1_baseline.xlsx')
