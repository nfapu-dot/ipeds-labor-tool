"""
tests/test_occupations.py — openings are shown per occupation and summed, never
averaged, and are whole jobs everywhere.

Check case: CIP 51.2308 (Physical Therapy) links to physical therapists
(29-1123) and postsecondary health specialties teachers (25-1071).
"""
from __future__ import annotations

import sys

import pandas as pd

from _helpers import PROJECT_ROOT, run_all

from core import crosswalk as core_cw  # noqa: E402
from labor import aggregator, occupations  # noqa: E402
from labor.loaders import census, edd, oews, projections  # noqa: E402

PT_CIP = '51.2308'
PT, TEACHERS = '29-1123', '25-1071'
_CACHE: dict = {}


def _data() -> dict:
    if not _CACHE:
        raw = PROJECT_ROOT / 'data' / 'raw_labor'
        _CACHE['cw'] = core_cw.load_crosswalk(PROJECT_ROOT / 'data' / 'dictionary')
        _CACHE['oews'] = oews.load_oews(oews.OEWSPaths.from_dir(raw))
        _CACHE['proj'] = projections.load_projections(
            projections.latest_projections_path(raw / 'projections'))
        _CACHE['edd'] = edd.load_edd(edd.latest_edd_path(raw / 'edd'))
        _CACHE['cens'] = census.load_census()
    return _CACHE


def _detail(soc_include=None, state='CA') -> pd.DataFrame:
    d = _data()
    return occupations.build_occupation_detail(
        crosswalk_df=d['cw'], oews_df=d['oews'], projections_df=d['proj'], edd_df=d['edd'],
        cip_codes=[PT_CIP], primary_state=state, soc_include=soc_include,
    )


def _bls_openings(soc: str) -> float:
    proj = _data()['proj']
    return float(proj.loc[proj['SOCCode'] == soc, 'openings_annual_avg'].iloc[0]) * 1000.0


def _ca_openings(soc: str) -> float:
    e = _data()['edd']
    return float(e.loc[e['SOCCode'] == soc, 'openings_annual_avg'].iloc[0])


def test_each_linked_occupation_has_its_own_row() -> None:
    det = _detail()
    occ = det[det['SOC Code'] != occupations.TOTAL_CODE]
    assert set(occ['SOC Code']) == {PT, TEACHERS}, set(occ['SOC Code'])
    for soc in (PT, TEACHERS):
        row = occ[occ['SOC Code'] == soc].iloc[0]
        assert row['Annual Openings (BLS national)'] == _bls_openings(soc)
        assert row['Annual Openings (CA)'] == _ca_openings(soc)
        assert isinstance(row['Typical Entry Education (BLS)'], str) and row['Typical Entry Education (BLS)']


def test_openings_are_whole_jobs_not_thousands() -> None:
    det = _detail()
    pt = det[det['SOC Code'] == PT].iloc[0]
    # BLS publishes physical therapists' openings as ~13 (thousand). A value
    # under 1,000 here would mean the thousands were never converted.
    assert pt['Annual Openings (BLS national)'] > 1_000, pt['Annual Openings (BLS national)']


def test_total_row_is_the_sum_of_counted_occupations() -> None:
    det = _detail()
    total = det[det['SOC Code'] == occupations.TOTAL_CODE].iloc[0]
    assert total['Annual Openings (BLS national)'] == _bls_openings(PT) + _bls_openings(TEACHERS)
    assert total['Annual Openings (CA)'] == _ca_openings(PT) + _ca_openings(TEACHERS)
    assert '2 counted' in total['Occupation']


def test_every_linked_occupation_counts_by_default() -> None:
    det = _detail()
    occ = det[det['SOC Code'] != occupations.TOTAL_CODE]
    assert (occ['Counted Toward Openings'] == occupations.YES).all()


def test_user_can_choose_which_occupations_count() -> None:
    det = _detail(soc_include=[PT])
    occ = det[det['SOC Code'] != occupations.TOTAL_CODE].set_index('SOC Code')
    assert occ.loc[PT, 'Counted Toward Openings'] == occupations.YES
    assert occ.loc[TEACHERS, 'Counted Toward Openings'] == occupations.NO
    total = det[det['SOC Code'] == occupations.TOTAL_CODE].iloc[0]
    assert total['Annual Openings (BLS national)'] == _bls_openings(PT)
    assert total['Annual Openings (CA)'] == _ca_openings(PT)
    # The uncounted occupation is still listed with its own figure.
    assert occ.loc[TEACHERS, 'Annual Openings (BLS national)'] == _bls_openings(TEACHERS)


def test_program_rollup_sums_openings() -> None:
    d = _data()
    agg, _ = aggregator.aggregate_cip_labor(
        d['cw'], d['oews'], d['proj'], d['edd'], d['cens'], states=('US', 'CA'))
    us = agg[(agg['CIPCODE'] == PT_CIP) & (agg['PRIM_STATE'] == 'US')].iloc[0]
    ca = agg[(agg['CIPCODE'] == PT_CIP) & (agg['PRIM_STATE'] == 'CA')].iloc[0]
    expected = _bls_openings(PT) + _bls_openings(TEACHERS)
    assert us['bls_openings_annual_avg'] == expected, us['bls_openings_annual_avg']
    assert ca['bls_openings_annual_avg'] == expected
    assert ca['ca_openings_annual_avg'] == _ca_openings(PT) + _ca_openings(TEACHERS)
    assert pd.isna(us['ca_openings_annual_avg']), 'CA openings must be blank on the U.S. row'
    assert us['bls_openings_soc_count'] == 2


def test_rollup_is_the_same_in_every_mode() -> None:
    """Openings are a sum; the wage-combining mode must not change them."""
    d = _data()
    out = {}
    for mode in (aggregator.MODE_WEIGHTED, aggregator.MODE_MEDIAN):
        agg, _ = aggregator.aggregate_cip_labor(
            d['cw'], d['oews'], d['proj'], d['edd'], d['cens'], mode=mode, states=('US',))
        out[mode] = agg.set_index('CIPCODE')['bls_openings_annual_avg']
    pd.testing.assert_series_equal(
        out[aggregator.MODE_WEIGHTED].sort_index(), out[aggregator.MODE_MEDIAN].sort_index())


def test_no_state_columns_for_a_national_report() -> None:
    det = _detail(state='US')
    assert 'State Employment' not in det.columns
    assert 'Annual Openings (CA)' not in det.columns


if __name__ == '__main__':
    sys.exit(run_all(globals()))
