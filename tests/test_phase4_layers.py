"""
tests/test_phase4_layers.py — the metro layer, distance-education flags,
tuition, growth categories, peer presets, sector filter and second majors.
"""
from __future__ import annotations

import json
import sys

import pandas as pd

from _helpers import PROJECT_ROOT, run_all

from joiner import build_institution_metadata  # noqa: E402
from labor import metro  # noqa: E402
from labor.loaders import edd, oews  # noqa: E402
from loader import load_ca, load_hd, load_years_config  # noqa: E402
from reports import categories, combine, extras, selection  # noqa: E402

PT_CIP, PT, TEACHERS = '51.2308', '29-1123', '25-1071'
APU = 109785
_CACHE: dict = {}


def _years() -> dict:
    return load_years_config(PROJECT_ROOT / 'config' / 'years.yaml')


def _sources() -> dict:
    if 'sources' not in _CACHE:
        _CACHE['sources'] = combine.load_labor_sources(PROJECT_ROOT)
    return _CACHE['sources']


def _metadata() -> pd.DataFrame:
    if 'meta' not in _CACHE:
        _CACHE['meta'] = build_institution_metadata(
            {y: load_hd(y, PROJECT_ROOT / 'data' / 'raw') for y in _years()['years']})
    return _CACHE['meta']


def _ca() -> dict:
    if 'ca' not in _CACHE:
        _CACHE['ca'] = {y: load_ca(y, PROJECT_ROOT / 'data' / 'raw') for y in _years()['years']}
    return _CACHE['ca']


def _dataset(**kw) -> dict:
    key = json.dumps(kw, sort_keys=True, default=str)
    if key not in _CACHE:
        meta = _metadata()
        unitids = kw.pop('unitids', None) or sorted(int(u) for u in meta[meta['STABBR'] == 'CA']['UNITID'].dropna())
        _CACHE[key] = combine.build_combined_dataset(
            unitids=unitids, cip_codes=[PT_CIP], states=['CA'], project_root=PROJECT_ROOT,
            labor_sources=_sources(), label='CA', **kw)
    return _CACHE[key]


# ---------------------------------------------------------------------------
# Metro layer
# ---------------------------------------------------------------------------

def test_four_metro_areas_load_with_their_own_window() -> None:
    m = _sources()['metro']
    assert m is not None, 'metro files are not installed'
    assert [a['name'] for a in m['areas']] == [
        'Los Angeles County', 'Orange County',
        'Inland Empire (Riverside and San Bernardino counties)', 'San Diego County']
    for a in m['areas']:
        assert a['window'][1] - a['window'][0] == 10
        assert f"{a['window'][0]}-{a['window'][1]}" in m['vintage']['edd_regional']
    assert m['vintage']['oews_metro'].startswith('BLS OEWS May ')


def test_metro_openings_are_summed_from_the_regional_files() -> None:
    m = _sources()['metro']
    summary, occ = metro.build_metro_view(
        m, crosswalk_df=_sources()['crosswalk'], projections_df=_sources()['projections'], cip_codes=[PT_CIP])
    assert len(summary) == 4 and len(occ) == 8
    la = next(a for a in m['areas'] if a['key'] == 'la')
    by_soc = la['edd'].set_index('SOCCode')['openings_annual_avg']
    row = summary[summary['Metro Area'] == 'Los Angeles County'].iloc[0]
    assert row['Annual Openings'] == by_soc[PT] + by_soc[TEACHERS]
    assert row['Occupations Counted'] == 2
    base = la['edd'].set_index('SOCCode').loc[[PT, TEACHERS]]
    expected = base['employment_target'].sum() / base['employment_base'].sum() - 1
    assert abs(row['Projected 10-yr Growth %'] - expected) < 1e-12


def test_los_angeles_and_orange_share_one_wage_area() -> None:
    summary, _ = metro.build_metro_view(
        _sources()['metro'], crosswalk_df=_sources()['crosswalk'],
        projections_df=_sources()['projections'], cip_codes=[PT_CIP])
    by_area = summary.set_index('Metro Area')
    assert by_area.loc['Los Angeles County', 'Wage Area'] == by_area.loc['Orange County', 'Wage Area']
    assert by_area.loc['Los Angeles County', 'Median Annual Wage'] == by_area.loc['Orange County', 'Median Annual Wage']
    assert by_area.loc['San Diego County', 'Wage Area'] != by_area.loc['Los Angeles County', 'Wage Area']
    assert (by_area['Median Annual Wage'] > 50_000).all()


def test_metro_respects_the_occupations_counted() -> None:
    kw = dict(crosswalk_df=_sources()['crosswalk'], projections_df=_sources()['projections'], cip_codes=[PT_CIP])
    both, _ = metro.build_metro_view(_sources()['metro'], **kw)
    one, occ = metro.build_metro_view(_sources()['metro'], soc_include=[PT], **kw)
    assert (one['Annual Openings'].values < both['Annual Openings'].values).all()
    assert (one['Occupations Counted'] == 1).all()
    assert set(occ[occ['SOC Code'] == TEACHERS]['Counted Toward Openings']) == {'No'}


def test_metro_only_in_california_reports() -> None:
    assert len(_dataset()['metro_summary']) == 4
    assert 'edd_regional' in _dataset()['vintage']
    meta = _metadata()
    nv = combine.build_combined_dataset(
        unitids=sorted(int(u) for u in meta[meta['STABBR'] == 'NV']['UNITID'].dropna()),
        cip_codes=[PT_CIP], states=['NV'], project_root=PROJECT_ROOT, labor_sources=_sources(), label='NV')
    assert nv['metro_summary'].empty and 'edd_regional' not in nv['vintage']
    assert 'regional' not in nv['vintage']['disclosure']


def test_metro_layer_is_optional() -> None:
    summary, occ = metro.build_metro_view(None, crosswalk_df=_sources()['crosswalk'], cip_codes=[PT_CIP])
    assert summary.empty and occ.empty


def test_metro_wage_file_is_compact_and_loads() -> None:
    path = oews.newest_metro_file(PROJECT_ROOT / 'data' / 'raw_labor' / 'oews')
    assert path is not None and path.stat().st_size < 1_000_000
    df = oews.load_metro(path)
    assert set(df['AREA']) == {'31080', '40140', '41740'}
    assert (df['area_kind'] == 'metro').all()


# ---------------------------------------------------------------------------
# Distance education and tuition
# ---------------------------------------------------------------------------

def test_extras_files_and_manifest() -> None:
    ex = _sources()['extras']
    assert ex is not None, 'distance-ed and tuition files are not installed'
    de, tu = ex['distance_ed'], ex['tuition']
    assert not de.duplicated(['UNITID', 'CIPCODE', 'AWLEVEL']).any()
    assert not tu.duplicated('UNITID').any()
    assert de['CIPCODE'].str.match(r'^\d{2}\.\d{4}$').all()
    # "Any year" can only be true where it was true in some year.
    assert (de['distance_ed_any_year'] | ~de['distance_ed_latest']).all()
    assert (tu[['tuition_undergrad', 'tuition_grad']].min() > 0).all(), 'zero or negative codes must be blank'
    m = ex['manifest']
    assert m['tuition']['charges_year'] in ex['vintage']['tuition']
    assert str(m['distance_ed']['latest_year']) in ex['vintage']['distance_ed']


def test_known_tuition_value_from_the_master_dataset() -> None:
    """APU's 2023-24 figures as they appear in the master dataset's source file."""
    tu = _sources()['extras']['tuition']
    apu = tu[tu['UNITID'] == APU].iloc[0]
    if apu['charges_year'] == '2023-24':
        assert apu['tuition_undergrad'] == 42900 and apu['tuition_grad'] == 17180
        assert apu['tuition_fees_undergrad'] == 43600


def test_program_detail_uses_the_rate_for_the_award_level() -> None:
    ds = _dataset()
    detail = ds['program_detail']
    assert len(detail) == len(ds['completions']['cagr_df'])
    assert set(detail['Distance Ed (latest year)']) <= {'Yes', 'No', 'Not reported'}
    apu = detail[detail['IPEDS ID'] == APU]
    tu = _sources()['extras']['tuition'].set_index('UNITID').loc[APU]
    dpt = apu[apu['Award Level'] == "Doctor's degree - professional practice"].iloc[0]
    assert dpt['Published Tuition'] == tu['tuition_grad'] and 'graduate' in dpt['Tuition Basis']
    bach = detail[detail['Award Level'] == "Bachelor's degree"]
    if len(bach):
        r = bach.iloc[0]
        expected = _sources()['extras']['tuition'].set_index('UNITID')['tuition_undergrad'].get(r['IPEDS ID'])
        assert (pd.isna(r['Published Tuition']) and pd.isna(expected)) or r['Published Tuition'] == expected
        assert 'undergraduate' in r['Tuition Basis']


def test_extras_are_optional() -> None:
    assert extras.program_detail(_dataset()['completions']['cagr_df'], None, 2025).empty
    assert extras.institution_tuition(_dataset()['completions']['institutions_view'], None).empty


def test_distance_ed_rule_matches_the_master_dataset_definition() -> None:
    """Flag = programs offered > 0 and (all or some can be completed by distance education)."""
    sys.path.insert(0, str(PROJECT_ROOT / 'scripts'))
    import build_program_extras as bpe
    raw = pd.DataFrame({
        'UNITID': ['1', '1', '1', '1', '1'],
        'CIPCODE': ['11.1111', '22.2222', '33.3333', '44.4444', '99'],
        'PBACHL': ['2', '1', '3', '0', '5'], 'PBACHLDE': ['2', '0', '0', '0', '5'], 'PBACHLDES': ['0', '0', '1', '4', '0'],
        'PMASTR': ['0', '1', '0', '0', '0'], 'PMASTRDE': ['0', '1', '0', '0', '0'], 'PMASTRDES': ['0', '0', '0', '0', '0'],
    })
    out = bpe.distance_ed_one_year(raw, 2031).set_index(['CIPCODE', 'AWLEVEL'])['distance_ed'].to_dict()
    assert out == {
        ('11.1111', 5): True,    # all programs by distance ed
        ('22.2222', 5): False,   # offered, none by distance ed
        ('33.3333', 5): True,    # some programs by distance ed
        ('22.2222', 7): True,    # the master's level is judged on its own columns
    }, out                       # 44.4444 not offered; '99' is not a six-digit program


def test_tuition_blanks_out_nces_not_applicable_codes() -> None:
    sys.path.insert(0, str(PROJECT_ROOT / 'scripts'))
    import build_program_extras as bpe
    import io
    import tempfile
    import zipfile
    from pathlib import Path
    csv = 'UNITID,TUITION2,CHG2AY3,TUITION6,FEE6\n1,42900,43600,17180,150\n2,-2,.,0,\n'
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / 'IC2030_AY.zip'
        with zipfile.ZipFile(path, 'w') as z:
            z.writestr('ic2030_ay.csv', csv)
        out = bpe.build_tuition({2030: path}).set_index('UNITID')
    assert out.loc[1, 'tuition_undergrad'] == 42900 and out.loc[1, 'tuition_grad'] == 17180
    assert out.loc[2, ['tuition_undergrad', 'tuition_fees_undergrad', 'tuition_grad', 'fees_grad']].isna().all()
    assert out['charges_year'].iloc[0] == '2030-31'


# ---------------------------------------------------------------------------
# Growth categories
# ---------------------------------------------------------------------------

def test_categories_compare_with_the_all_program_average() -> None:
    y = _years()
    start, end = y['cagr_start_year'], y['cagr_end_year']
    cats = _dataset()['growth_categories']
    bench = categories.benchmarks(_ca(), start, end).set_index('AWLEVEL')
    row = cats[cats['Award Level'] == "Doctor's degree - professional practice"].iloc[0]
    nat = row[f'{end} National Completions']
    assert abs(row['Average Program'] - bench.loc[18, 'avg_program']) < 1e-9
    assert abs(row['All-Program Change'] - bench.loc[18, 'all_change']) < 1e-12
    assert row['Volume vs Average'] == ('Above average' if nat >= bench.loc[18, 'avg_program'] else 'Below average')
    faster = row[f'Change Since {start}'] >= row['All-Program Change']
    assert row['Growth vs Average'] == ('Faster than average' if faster else 'Slower than average')
    assert row['Category'] == f"{'Large' if nat >= bench.loc[18, 'avg_program'] else 'Small'}, " \
                              f"{'faster' if faster else 'slower'} growth"


def test_all_program_change_is_the_change_in_the_total() -> None:
    y = _years()
    start, end = y['cagr_start_year'], y['cagr_end_year']
    bench = categories.benchmarks(_ca(), start, end).set_index('AWLEVEL')

    def total(year):
        df = _ca()[year]
        return df[(df['AWLEVEL'] == 5) & df['IS_CIP_6DIGIT']]['CTOTALT'].sum()
    assert abs(bench.loc[5, 'all_change'] - (total(end) / total(start) - 1)) < 1e-12


def test_categories_need_a_program_selection() -> None:
    y = _years()
    out = categories.growth_categories(_ca(), _dataset()['completions']['cip_titles'], cip_codes=None,
                                       award_levels=None, start_year=y['cagr_start_year'], end_year=y['cagr_end_year'])
    assert out.empty


def test_program_with_no_first_year_has_no_growth_category() -> None:
    ca = {2020: pd.DataFrame({'UNITID': [1, 1], 'CIPCODE': ['11.1111', '22.2222'], 'AWLEVEL': [5, 5],
                              'CTOTALT': [0, 100], 'IS_CIP_6DIGIT': [True, True]}),
          2025: pd.DataFrame({'UNITID': [1, 1], 'CIPCODE': ['11.1111', '22.2222'], 'AWLEVEL': [5, 5],
                              'CTOTALT': [40, 110], 'IS_CIP_6DIGIT': [True, True]})}
    titles = pd.DataFrame({'CIPCODE': ['11.1111', '22.2222'], 'CIPTitle': ['New', 'Old']})
    out = categories.growth_categories(ca, titles, cip_codes=['11.1111', '22.2222'], award_levels=None,
                                       start_year=2020, end_year=2025).set_index('CIP Code')
    assert out.loc['11.1111', 'Category'] == categories.NO_BASE
    assert out.loc['22.2222', 'Category'] == 'Large, slower growth'   # +10% vs +50% for all programs


def test_program_with_a_tiny_first_year_has_no_growth_category() -> None:
    """3 → 40 completions is not called +1233% or 'faster growth'."""
    ca = {2020: pd.DataFrame({'UNITID': [1, 1, 1], 'CIPCODE': ['11.1111', '22.2222', '33.3333'],
                              'AWLEVEL': [5, 5, 5], 'CTOTALT': [3, 100, 10], 'IS_CIP_6DIGIT': [True] * 3}),
          2025: pd.DataFrame({'UNITID': [1, 1, 1], 'CIPCODE': ['11.1111', '22.2222', '33.3333'],
                              'AWLEVEL': [5, 5, 5], 'CTOTALT': [40, 110, 40], 'IS_CIP_6DIGIT': [True] * 3})}
    titles = pd.DataFrame({'CIPCODE': ['11.1111', '22.2222', '33.3333'], 'CIPTitle': ['Tiny', 'Old', 'Ten']})
    out = categories.growth_categories(ca, titles, cip_codes=['11.1111', '22.2222', '33.3333'],
                                       award_levels=None, start_year=2020, end_year=2025).set_index('CIP Code')
    assert categories.SMALL_BASE == 'First-year base under 10'
    assert out.loc['11.1111', 'Category'] == out.loc['11.1111', 'Growth vs Average'] == categories.SMALL_BASE
    assert pd.isna(out.loc['11.1111', 'Change Since 2020'])
    assert out.loc['11.1111', '2025 National Completions'] == 40, 'the count itself stays'
    assert out.loc['11.1111', 'Volume vs Average'] in ('Above average', 'Below average')
    assert abs(out.loc['33.3333', 'Change Since 2020'] - 3.0) < 1e-12, 'a base of ten is enough'
    assert out.loc['33.3333', 'Category'].endswith('faster growth')
    assert out.loc['22.2222', 'Category'].endswith('slower growth')


# ---------------------------------------------------------------------------
# Peer presets, sector filter, shared state
# ---------------------------------------------------------------------------

def test_apu_peer_preset_names_the_four_institutions() -> None:
    presets = selection.load_presets(PROJECT_ROOT)
    ids = selection.preset_unitids(presets, 'apu_peers')
    assert ids == [109785, 110361, 110097, 121309]
    names = _metadata().set_index('UNITID').loc[ids, 'INSTNM'].tolist()
    assert names == ['Azusa Pacific University', 'California Baptist University',
                     'Biola University', 'Point Loma Nazarene University'], names
    try:
        selection.preset_unitids(presets, 'no_such_set')
    except KeyError as e:
        assert 'apu_peers' in str(e)
    else:
        raise AssertionError('an unknown preset must raise')


def test_peer_set_gets_its_shared_state_for_labor() -> None:
    meta = _metadata()
    ids = selection.preset_unitids(selection.load_presets(PROJECT_ROOT), 'apu_peers')
    assert selection.common_state(meta, ids) == 'CA'
    other = int(meta[meta['STABBR'] == 'NV']['UNITID'].iloc[0])
    assert selection.common_state(meta, ids + [other]) is None
    assert selection.common_state(meta, []) is None


def test_sector_filter() -> None:
    meta = _metadata()
    ca = meta[meta['STABBR'] == 'CA']
    nonprofit = selection.apply_sector(ca, controls=[2])
    assert 0 < len(nonprofit) < len(ca) and set(nonprofit['CONTROL']) == {2}
    four_year = selection.apply_sector(ca, controls=[1, 2], iclevels=[1])
    assert set(four_year['CONTROL']) <= {1, 2} and set(four_year['ICLEVEL']) == {1}
    assert len(selection.apply_sector(ca, None, None)) == len(ca)
    assert APU in set(nonprofit['UNITID'])


# ---------------------------------------------------------------------------
# Second majors
# ---------------------------------------------------------------------------

def test_second_majors_add_to_first_majors() -> None:
    year = _years()['cagr_end_year']
    first = {year: _ca()[year]}
    both = selection.add_second_majors(first, PROJECT_ROOT / 'data' / 'processed')[year]
    second = pd.read_parquet(PROJECT_ROOT / 'data' / 'processed' / f'c{year}_a_major2.parquet')
    assert int(both['CTOTALT'].sum()) == int(first[year]['CTOTALT'].sum()) + int(second['CTOTALT'].sum())
    assert not both.duplicated(['UNITID', 'CIPCODE', 'AWLEVEL']).any(), 'one row per program, as the engine expects'
    assert list(both.columns) == list(first[year].columns)
    assert len(both) >= len(first[year])


def test_second_major_toggle_raises_counts_and_says_so() -> None:
    meta = _metadata()
    unitids = sorted(int(u) for u in meta[meta['STABBR'] == 'CA']['UNITID'].dropna())
    kw = dict(unitids=unitids, cip_codes=['45.0601'], award_levels=[5], states=['CA'],   # Economics: many double majors
              project_root=PROJECT_ROOT, labor_sources=_sources(), label='CA')
    first = combine.build_combined_dataset(**kw)
    both = combine.build_combined_dataset(second_majors=True, **kw)
    end = _years()['cagr_end_year']
    col = f'NAT_SUM_CTOTALT_{end}'
    assert both['completions']['market_view_wide'][col].sum() > first['completions']['market_view_wide'][col].sum()
    assert 'first and second majors' in both['vintage']['completions']
    assert 'second majors' not in first['vintage']['completions']
    assert 'double major' in both['vintage']['disclosure']


if __name__ == '__main__':
    sys.exit(run_all(globals()))
