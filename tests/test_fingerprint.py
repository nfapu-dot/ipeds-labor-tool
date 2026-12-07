"""
tests/test_fingerprint.py — the script that writes a report's figures as text.

The script is how two machines, or two versions of a package, are shown to
give the same figures. These checks cover what counts as "the same".
"""
from __future__ import annotations

import importlib.util
import sys
import tempfile
from pathlib import Path

from _helpers import PROJECT_ROOT, run_all

_spec = importlib.util.spec_from_file_location('report_fingerprint',
                                               PROJECT_ROOT / 'scripts' / 'report_fingerprint.py')
fp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fp)


def test_last_place_rounding_is_not_a_different_figure() -> None:
    a, b = 0.1 + 0.2, 0.3                        # differ only in the last binary place
    assert a != b and fp.cell_text(a) == fp.cell_text(b) == '0.3'


def test_a_real_difference_shows() -> None:
    assert fp.cell_text(0.0558) != fp.cell_text(0.0559)
    assert fp.cell_text(142721.0) != fp.cell_text(140351.0)
    assert fp.cell_text(1647) == fp.cell_text(1647.0) == '1647'
    assert fp.cell_text(1647.5) == '1647.5'


def test_blanks_and_run_dates() -> None:
    assert fp.cell_text(None) == '' and fp.cell_text(float('nan')) == ''
    assert fp.cell_text('Report run 2026-12-07 14:03:59') == 'Report run <date>'
    assert fp.cell_text('IPEDS_CA_20261207_140359.xlsx') == 'IPEDS_CA_<date>.xlsx'
    # A data year is not a run date.
    assert fp.cell_text('BLS OEWS May 2025') == 'BLS OEWS May 2025'


def test_compare_lists_the_cells_that_differ() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        a, b = Path(tmp) / 'a', Path(tmp) / 'b'
        a.mkdir(), b.mkdir()
        (a / 'r.txt').write_text('[S]\nS!1,1\tWage\nS!2,1\t140351\n')
        (b / 'r.txt').write_text('[S]\nS!1,1\tWage\nS!2,1\t140351\n')
        assert fp.compare(a, b) == 0
        (b / 'r.txt').write_text('[S]\nS!1,1\tWage\nS!2,1\t142721\n')
        assert fp.compare(a, b) == 1
        (b / 'extra.txt').write_text('[S]\n')
        assert fp.compare(a, b) == 1
        assert fp.compare(Path(tmp) / 'none', Path(tmp) / 'none') == 2


def test_the_set_covers_each_path_through_the_tool() -> None:
    flat = [' '.join(args) for args in fp.REPORTS.values()]
    for wanted in ('--soc', '--preset', '--labor-mode median', '--second-majors', '01.0508'):
        assert any(wanted in f for f in flat), wanted
    assert any('--cip' not in f for f in flat), 'one report must cover every program'


if __name__ == '__main__':
    sys.exit(run_all(globals()))
