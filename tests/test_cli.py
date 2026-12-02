"""
tests/test_cli.py — command-line behaviors: unattended runs, the same
institution set as the web app, and the occupation flags.
"""
from __future__ import annotations

import sys

import pandas as pd

from _helpers import PROJECT_ROOT, run_all

import main_v2  # noqa: E402
from joiner import build_institution_metadata  # noqa: E402
from loader import load_hd, load_years_config  # noqa: E402

_CACHE: dict = {}


def _metadata() -> pd.DataFrame:
    if 'meta' not in _CACHE:
        years = load_years_config(PROJECT_ROOT / 'config' / 'years.yaml')['years']
        hd = {y: load_hd(y, PROJECT_ROOT / 'data' / 'raw') for y in years}
        _CACHE['hd'] = hd
        _CACHE['meta'] = build_institution_metadata(hd)
    return _CACHE['meta']


def test_yes_flag_exists_with_no_prompt_alias() -> None:
    parser = main_v2.build_arg_parser()
    assert parser.parse_args(['--state', 'CA', '--yes']).yes is True
    assert parser.parse_args(['--state', 'CA', '--no-prompt']).yes is True
    assert parser.parse_args(['--state', 'CA']).yes is False


def test_state_selection_matches_the_web_app() -> None:
    """The web app selects metadata[STABBR == state]; the command line must select the same set."""
    meta = _metadata()
    web = set(int(u) for u in meta[meta['STABBR'].isin(['CA'])]['UNITID'].dropna())
    cli = set(int(u) for u in main_v2.filter_state_all_years('ca', meta)['UNITID'].dropna())
    assert cli == web and len(cli) > 0
    # It includes institutions absent from the latest year's file (closed or merged).
    latest_year = max(_CACHE['hd'])
    latest = _CACHE['hd'][latest_year]
    latest_ca = set(int(u) for u in latest[latest['STABBR'] == 'CA']['UNITID'].dropna())
    assert latest_ca <= cli and len(cli) > len(latest_ca)


def test_state_sub_filters() -> None:
    meta = _metadata()
    private = main_v2.filter_state_all_years('CA', meta, control=2)
    assert len(private) > 0 and (private['CONTROL'] == 2).all()
    four_year = main_v2.filter_state_all_years('CA', meta, control=2, iclevel=1)
    assert 0 < len(four_year) <= len(private)


def test_soc_flags() -> None:
    cw = pd.DataFrame({
        'CIPCODE': ['51.2308', '51.2308', '51.3801'],
        'SOCCode': ['29-1123', '25-1071', '29-1141'],
    })
    assert main_v2.resolve_soc_include(cw, ['51.2308'], None, None) is None
    assert main_v2.resolve_soc_include(cw, ['51.2308'], ['29-1123'], None) == ['29-1123']
    assert main_v2.resolve_soc_include(cw, ['51.2308'], None, ['25-1071']) == ['29-1123']
    # A code not linked to the selected program is ignored.
    assert main_v2.resolve_soc_include(cw, ['51.2308'], ['29-1141'], None) == []
    assert main_v2.resolve_soc_include(cw, None, None, ['25-1071']) == ['29-1123', '29-1141']


if __name__ == '__main__':
    sys.exit(run_all(globals()))
