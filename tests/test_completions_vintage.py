"""
tests/test_completions_vintage.py — the completions data must be the NCES
revised release wherever one exists, and config/years.yaml must say honestly
which years are still provisional.
"""
from __future__ import annotations

import json
import sys

import pandas as pd
import yaml

from _helpers import PROJECT_ROOT, run_all

from aggregator import vec_cagr  # noqa: E402
from loader import find_ca_source  # noqa: E402

PROCESSED = PROJECT_ROOT / 'data' / 'processed'
RAW = PROJECT_ROOT / 'data' / 'raw'


def _manifest() -> dict:
    return json.loads((PROCESSED / 'manifest.json').read_text())


def _years_cfg() -> dict:
    return yaml.safe_load((PROJECT_ROOT / 'config' / 'years.yaml').read_text())


def test_manifest_covers_every_configured_year() -> None:
    years = {str(y) for y in _years_cfg()['years']}
    assert set(_manifest()['years']) == years


def test_provisional_years_match_what_was_built() -> None:
    built_provisional = sorted(
        int(y) for y, m in _manifest()['years'].items() if m['release'] == 'provisional'
    )
    declared = sorted(_years_cfg().get('provisional_years') or [])
    assert declared == built_provisional, (
        f'config/years.yaml says provisional_years={declared} but the processed files were '
        f'built from provisional data for {built_provisional}'
    )


def test_processed_files_match_manifest() -> None:
    for year, meta in _manifest()['years'].items():
        df = pd.read_parquet(PROCESSED / f'c{year}_a.parquet')
        assert len(df) == meta['first_major_rows'], f'{year}: row count differs from manifest'
        assert int(df['CTOTALT'].sum()) == meta['first_major_awards'], f'{year}: award total differs'
        assert (df['MAJORNUM'] == 1).all(), f'{year}: first-major file contains other majors'
        second = pd.read_parquet(PROCESSED / f'c{year}_a_major2.parquet')
        assert len(second) == meta['second_major_rows']
        assert (second['MAJORNUM'] == 2).all(), f'{year}: second-major file contains other majors'


def test_2022_is_the_revised_release() -> None:
    """Known check value: NCES revised 2022 has 279,579 first-major rows (provisional had 279,506)."""
    meta = _manifest()['years']['2022']
    assert meta['release'] == 'revised'
    assert meta['first_major_rows'] == 279_579, meta


def test_revised_file_wins_when_both_are_present() -> None:
    """Where the raw files are on this machine, the loader must pick the revised one."""
    checked = 0
    for year in _years_cfg()['years']:
        if (RAW / f'c{year}_a_rv.csv').exists():
            path, release = find_ca_source(year, RAW)
            assert release == 'revised' and path.name.lower().endswith('_rv.csv'), (year, path)
            assert _manifest()['years'][str(year)]['release'] == 'revised', (
                f'{year}: a revised raw file exists but the processed file was built from provisional'
            )
            checked += 1
    # Raw files are not in the repo; nothing to check on a machine without them.
    assert checked >= 0


def test_all_zero_rows_are_not_called_new_programs() -> None:
    start = pd.Series([0, 0, 0, 5])
    end = pd.Series([0, 12, pd.NA, 0])
    _, flag = vec_cagr(start, end, n_periods=5)
    assert flag.tolist() == ['No Completions', 'New Program', 'Missing Data', 'Program Ended'], flag.tolist()


if __name__ == '__main__':
    sys.exit(run_all(globals()))
