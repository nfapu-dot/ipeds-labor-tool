"""
tests/test_summary.py — the numbers behind the Summary tab and the share links.
"""
from __future__ import annotations

import sys

import pandas as pd

from _helpers import PROJECT_ROOT, run_all

from loader import load_years_config  # noqa: E402
from joiner import build_institution_metadata  # noqa: E402
from loader import load_hd  # noqa: E402
from reports import combine, summary  # noqa: E402

_CACHE: dict = {}


def _dataset(cips=('51.2308',), state='CA', soc_include=None) -> dict:
    key = (tuple(cips), state, tuple(soc_include) if soc_include else None)
    if key not in _CACHE:
        if 'sources' not in _CACHE:
            _CACHE['sources'] = combine.load_labor_sources(PROJECT_ROOT)
            years = load_years_config(PROJECT_ROOT / 'config' / 'years.yaml')['years']
            _CACHE['meta'] = build_institution_metadata(
                {y: load_hd(y, PROJECT_ROOT / 'data' / 'raw') for y in years})
        meta = _CACHE['meta']
        unitids = sorted(int(u) for u in meta[meta['STABBR'] == state]['UNITID'].dropna())
        _CACHE[key] = combine.build_combined_dataset(
            unitids=unitids, cip_codes=list(cips), states=[state], project_root=PROJECT_ROOT,
            labor_sources=_CACHE['sources'], soc_include=soc_include, label=state,
        )
    return _CACHE[key]


def test_programs_found_counts_only_programs_with_completions() -> None:
    ds = _dataset()
    programs, institutions = summary.programs_found(ds)
    cagr = ds['completions']['cagr_df']
    year_cols = [c for c in cagr.columns if c.startswith('CTOTALT_')]
    active = cagr[cagr[year_cols].fillna(0).sum(axis=1) > 0]
    assert programs == len(active) and institutions == active['UNITID'].nunique()
    assert 0 < programs < len(cagr), 'this selection has all-zero rows that must not be counted'


def test_headline_matches_the_market_view() -> None:
    ds = _dataset()
    head = summary.headline(ds)
    wide = ds['completions']['market_view_wide']
    end, start = head['end_year'], head['start_year']
    assert head['selected']['completions'] == wide[f'SUM_CTOTALT_{end}'].sum()
    assert head['national']['completions'] == wide[f'NAT_SUM_CTOTALT_{end}'].sum()
    expected = wide[f'NAT_SUM_CTOTALT_{end}'].sum() / wide[f'NAT_SUM_CTOTALT_{start}'].sum() - 1
    assert abs(head['national']['change'] - expected) < 1e-12
    assert head['periods'] == end - start
    assert 0 < head['share_of_national'] < 1


def test_trend_is_indexed_to_the_first_year() -> None:
    trend = summary.trend_frame(_dataset())
    assert trend['Selected Index'].iloc[0] == 100 and trend['National Index'].iloc[0] == 100
    last = trend.iloc[-1]
    assert abs(last['National Index'] - last['National'] / trend['National'].iloc[0] * 100) < 1e-9
    assert list(trend.columns) == ['Year', 'Selected', 'National', 'Selected Index', 'National Index']


def test_one_national_and_one_state_row_per_program() -> None:
    ds = _dataset(cips=('51.2308', '51.3801'))
    go = summary.growth_openings_rows(ds)
    counts = go.groupby('CIP Code')['Geography'].apply(list).to_dict()
    assert counts == {'51.2308': ['U.S.', 'California'], '51.3801': ['U.S.', 'California']}, counts
    # Openings agree with the per-occupation totals.
    occ = ds['occupation_detail']
    tot = occ[(occ['SOC Code'] == 'Total') & (occ['CIP Code'] == '51.2308')].iloc[0]
    pt = go[go['CIP Code'] == '51.2308'].set_index('Geography')
    assert pt.loc['U.S.', 'Annual Openings'] == tot['Annual Openings (BLS national)']
    assert pt.loc['California', 'Annual Openings'] == tot['Annual Openings (CA)']
    assert 'BLS Projections' in pt.loc['U.S.', 'Projection Source']
    assert 'CA EDD' in pt.loc['California', 'Projection Source']


def test_state_without_a_projection_shows_blank_not_national() -> None:
    go = summary.growth_openings_rows(_dataset(state='NV'))
    nv = go[go['Geography'] == 'Nevada'].iloc[0]
    assert pd.isna(nv['Annual Openings']) and pd.isna(nv['Projected 10-yr Growth %'])
    assert nv['Median Annual Wage'] > 0, 'the state wage is still shown'


def test_labor_tiles_only_for_a_single_program() -> None:
    assert summary.labor_headline(_dataset()) is not None
    assert summary.labor_headline(_dataset(cips=('51.2308', '51.3801'))) is None


def test_by_program_has_one_row_per_program() -> None:
    bp = summary.by_program(_dataset(cips=('51.2308', '51.3801')))
    assert list(bp['CIP Code']) == ['51.2308', '51.3801']
    assert any('California' in c for c in bp.columns)
    assert bp.filter(like='Completions').notna().all().all()


def test_counting_one_occupation_changes_the_headline() -> None:
    both = summary.labor_headline(_dataset())['national']['Annual Openings']
    one = summary.labor_headline(_dataset(soc_include=['29-1123']))['national']['Annual Openings']
    assert one < both


def test_drop_empty_rows() -> None:
    df = pd.DataFrame({'k': ['a', 'b', 'c'], '2020': [None, 0, 5], '2021': [None, 0, None]})
    assert list(summary.drop_empty_rows(df, ['2020', '2021'])['k']) == ['b', 'c']
    assert list(summary.drop_empty_rows(df, ['2020', '2021'], zero_is_empty=True)['k']) == ['c']
    assert len(summary.drop_empty_rows(df, [])) == 3


def test_share_link_round_trip() -> None:
    sel = {
        'mode': 'state', 'states': ['CA', 'NV'], 'unitids': [],
        'cip_codes': ['51.2308', '01.0508'], 'award_levels': [17, 18, 19],
        'include_residual': True, 'aggregation_mode': 'median', 'soc_include': ['29-1123'],
    }
    params = summary.encode_selections(sel)
    assert params == {'mode': 'state', 'st': 'CA,NV', 'cip': '51.2308,01.0508', 'aw': '17,18,19',
                      'soc': '29-1123', 'res': '1', 'wage': 'median'}
    back = summary.decode_params(params)
    for key in ('mode', 'states', 'cip_codes', 'award_levels', 'include_residual', 'aggregation_mode', 'soc_include'):
        assert back[key] == sel[key], key
    # Leading zeros in CIP codes survive.
    assert back['cip_codes'][1] == '01.0508'


def test_share_link_leaves_out_defaults_and_keeps_none_distinct_from_empty() -> None:
    base = {'mode': 'state', 'states': ['CA'], 'cip_codes': [], 'award_levels': [],
            'include_residual': False, 'aggregation_mode': 'employment_weighted', 'soc_include': None}
    assert summary.encode_selections(base) == {'mode': 'state', 'st': 'CA'}
    assert 'soc_include' not in summary.decode_params({'mode': 'state'})
    none_counted = summary.encode_selections({**base, 'soc_include': []})
    assert none_counted['soc'] == '-' and summary.decode_params(none_counted)['soc_include'] == []


def test_summary_tables_are_worked_out_once_per_report() -> None:
    """The page asks for these on every click; the report keeps the first answer."""
    ds = _dataset(cips=('51.2308', '51.3801'))
    first = summary.growth_openings_rows(ds)
    bp = summary.by_program(ds)
    assert set(ds['_summary_tables']) == {'growth_openings_rows', 'by_program'}
    again = summary.growth_openings_rows(ds)
    pd.testing.assert_frame_equal(first, again)
    # Each caller gets its own copy, so changing one does not change the next.
    again.loc[:, 'Annual Openings'] = -1
    pd.testing.assert_frame_equal(first, summary.growth_openings_rows(ds))
    pd.testing.assert_frame_equal(bp, summary.by_program(ds))
    # A different report has its own tables.
    other = summary.growth_openings_rows(_dataset(cips=('51.2308',)))
    assert len(other) < len(first)


def _tiny_dataset(rows: list) -> dict:
    """Just enough of a report for the completions figures: (code, selected first, last, national first, last)."""
    wide = pd.DataFrame([{'CIPCODE': c, 'CIPTitle': c, 'SUM_CTOTALT_2020': s0, 'SUM_CTOTALT_2021': s1,
                          'NAT_SUM_CTOTALT_2020': n0, 'NAT_SUM_CTOTALT_2021': n1}
                         for c, s0, s1, n0, n1 in rows])
    return {'completions': {'years_cfg': {'cagr_start_year': 2020, 'cagr_end_year': 2021},
                            'market_view_wide': wide},
            'primary_state': 'CA', 'vintage': {}}


def test_no_percentage_on_a_first_year_base_under_ten() -> None:
    assert summary.MIN_BASE_FOR_CHANGE == 10
    assert pd.isna(summary.change_since(1, 12)), '1 to 12 is not shown as +1100%'
    assert pd.isna(summary.change_since(9, 30))
    assert abs(summary.change_since(10, 12) - 0.2) < 1e-12, 'ten is enough'
    assert pd.isna(summary.change_since(0, 5)) and pd.isna(summary.change_since(float('nan'), 5))
    assert summary.base_too_small(1) and summary.base_too_small(9)
    assert not summary.base_too_small(10) and not summary.base_too_small(0)
    assert not summary.base_too_small(float('nan'))
    assert str(summary.MIN_BASE_FOR_CHANGE) in summary.SMALL_BASE_NOTE


def test_tiles_trend_and_table_leave_a_tiny_base_blank() -> None:
    ds = _tiny_dataset([('01.0508', 40, 50, 1, 12)])
    head = summary.headline(ds)
    assert head['national']['small_base'] and pd.isna(head['national']['change'])
    assert pd.isna(head['national']['cagr']), 'the yearly rate in the tile help is blank too'
    assert head['national']['start_completions'] == 1 and head['national']['completions'] == 12
    assert not head['selected']['small_base'] and abs(head['selected']['change'] - 0.25) < 1e-12
    trend = summary.trend_frame(ds)
    assert trend['National Index'].isna().all(), 'no line from a base of one'
    assert list(trend['Selected Index']) == [100.0, 125.0]
    assert list(trend['National']) == [1, 12], 'the counts themselves stay'

    both = summary.by_program(_tiny_dataset([('01.0508', 40, 50, 1, 12), ('51.2308', 4, 9, 1000, 1100)]))
    both = both.set_index('CIP Code')
    assert pd.isna(both.loc['01.0508', 'Change Since 2020 — National'])
    assert abs(both.loc['01.0508', 'Change Since 2020 — Selected'] - 0.25) < 1e-12
    assert pd.isna(both.loc['51.2308', 'Change Since 2020 — Selected'])
    assert abs(both.loc['51.2308', 'Change Since 2020 — National'] - 0.1) < 1e-12
    assert both.loc['51.2308', '2021 Completions — Selected'] == 9


if __name__ == '__main__':
    sys.exit(run_all(globals()))
