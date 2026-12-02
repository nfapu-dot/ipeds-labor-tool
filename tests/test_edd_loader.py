"""
tests/test_edd_loader.py — unit tests for src/labor/loaders/edd.py.
"""
from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / 'src'))

from labor.loaders import edd  # noqa: E402

EDD_DIR = PROJECT_ROOT / 'data' / 'raw_labor' / 'edd'
PATH = edd.latest_edd_path(EDD_DIR)


def test_loads_detailed_rows() -> None:
    df = edd.load_edd(PATH)
    # Statewide files carry roughly 650-700 detailed occupations.
    assert 600 <= len(df) <= 800, f'unexpected detailed row count: {len(df)}'


def test_no_sentinel_row() -> None:
    df = edd.load_edd(PATH)
    # 'End of worksheet.' must not appear anywhere.
    assert not (df['SOCCode'] == 'End of worksheet.').any()
    # Every SOC code is well-formed.
    assert df['SOCCode'].str.match(r'^\d{2}-\d{4}$').all()


def test_year_range_read_from_headers() -> None:
    df = edd.load_edd(PATH)
    base, target = int(df['base_year'].iloc[0]), int(df['target_year'].iloc[0])
    assert df['base_year'].nunique() == 1 and df['target_year'].nunique() == 1
    assert target - base == 10, (base, target)
    # The window in the file name must be the window in the headers.
    assert f'{base}-{target}' in PATH.name, (PATH.name, base, target)


def test_percent_change_is_decimal() -> None:
    """EDD's native format is decimal — verify by sanity-checking against known values."""
    df = edd.load_edd(PATH)
    # Most growth rates fall within ±0.5 (i.e., ±50%) over a 10-year window.
    in_range = df['employment_change_pct'].between(-0.5, 0.6)
    assert in_range.mean() > 0.95, (
        'too many percent-change values outside ±50%; format may be wrong'
    )


def test_ca_rn_row_present() -> None:
    df = edd.load_edd(PATH)
    rn = df[df['SOCCode'] == '29-1141']
    assert len(rn) == 1
    assert rn.iloc[0]['employment_base'] > 250_000, (
        f'CA RN base employment off: {rn.iloc[0]["employment_base"]}'
    )
    assert rn.iloc[0]['median_annual_wage'] > 100_000


def test_openings_column_populated() -> None:
    df = edd.load_edd(PATH)
    pct = df['openings_annual_avg'].notna().mean()
    assert pct > 0.95, f'too many NaN openings: {pct:.1%} populated'


def test_openings_are_annual_averages_of_the_period_total() -> None:
    df = edd.load_edd(PATH)
    years = int(df['target_year'].iloc[0] - df['base_year'].iloc[0])
    ok = (df['openings_annual_avg'] - df['openings_total_period'] / years).abs().fillna(0) < 1e-9
    assert ok.all()


def test_vintage_string_built_from_the_file() -> None:
    df = edd.load_edd(PATH)
    base, target = int(df['base_year'].iloc[0]), int(df['target_year'].iloc[0])
    assert df['vintage'].unique().tolist() == [f'CA EDD Long-term {base}-{target}']
    assert df['area_name'].iloc[0] == 'California'


def test_zero_wages_are_treated_as_missing() -> None:
    df = edd.load_edd(PATH)
    assert not (df['median_annual_wage'] == 0).any()
    assert not (df['median_hourly_wage'] == 0).any()


# ---------------------------------------------------------------------------
# Header tests — a new release or a layout change must be caught, not guessed.
# ---------------------------------------------------------------------------

def test_headers_from_a_future_window_still_map() -> None:
    headers = [
        'SOC Level[1]', 'SOC Code[2]', 'Occupational Title[3]',
        'Base Year Employment Estimate 2031[4][5]', 'Projected Year Employment Estimate 2041',
        'Numeric Change 2031-2041[6]', 'Percent-age Change 2031-2041',
        'Exits [7]', 'Transfers [8]', 'Total Job Openings [9]',
        'Median Hourly Wages [10]', 'Median Annual Wages [10]',
        'Entry Level Education [11][12]', 'Work Experience [11][12]', 'On-the-Job Training [11][12]',
    ]
    mapped = set(edd._build_rename_map(headers).values())
    assert set(edd.REQUIRED_COLUMNS) <= mapped, set(edd.REQUIRED_COLUMNS) - mapped
    assert len(mapped) == 14


def test_footnote_renumbering_does_not_break_the_mapping() -> None:
    mapped = edd._build_rename_map(['SOC Code[9]', 'Median Annual\nWages [3]', 'Total Job\nOpenings[1]'])
    assert set(mapped.values()) == {'SOCCode', 'median_annual_wage', 'openings_total_period'}


def test_changed_layout_raises_a_clear_error() -> None:
    import tempfile
    import pandas as pd
    raw = pd.read_excel(PATH, sheet_name='Occupational', header=None, dtype=str)
    # Rename the openings header the way a redesigned workbook might.
    header_row = raw.iloc[3].tolist()
    idx = next(i for i, h in enumerate(header_row) if 'Total Job' in str(h))
    raw.iat[3, idx] = 'Openings (all causes)'
    with tempfile.TemporaryDirectory() as tmp:
        bad = Path(tmp) / 'edd_long_term_occ_projections_2099-2109.xlsx'
        raw.to_excel(bad, sheet_name='Occupational', header=False, index=False)
        try:
            edd.load_edd(bad)
        except ValueError as e:
            assert 'openings_total_period' in str(e)
        else:
            raise AssertionError('a missing openings column must raise ValueError')


def test_latest_path_picks_the_newest_window() -> None:
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        for name in ('edd_long_term_occ_projections_2023-2033.xlsx',
                     'edd_long_term_occ_projections_2024-2034.xlsx', 'notes.txt'):
            (Path(tmp) / name).write_bytes(b'')
        assert edd.latest_edd_path(Path(tmp)).name == 'edd_long_term_occ_projections_2024-2034.xlsx'


def _run_all() -> int:
    tests = [
        (n, f) for n, f in globals().items()
        if n.startswith('test_') and callable(f)
    ]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f'  PASS  {name}')
        except AssertionError as e:
            failed += 1
            print(f'  FAIL  {name}: {e}', file=sys.stderr)
        except Exception as e:
            failed += 1
            print(f'  ERROR {name}: {type(e).__name__}: {e}', file=sys.stderr)
    print()
    if failed:
        print(f'{failed}/{len(tests)} tests failed', file=sys.stderr)
        return 1
    print(f'all {len(tests)} tests passed')
    return 0


if __name__ == '__main__':
    sys.exit(_run_all())
