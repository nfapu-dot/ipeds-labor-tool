"""
tests/test_combine.py — end-to-end checks on the combined workbook.

Runs the command line once per argument set (shared across tests) and reads
the workbook back.

Run standalone:
    python3 tests/test_combine.py
"""
from __future__ import annotations

import re
import sys

import pandas as pd
import yaml

from _helpers import PROJECT_ROOT, SRC, run_all, run_cli

# Three programs with different numbers of linked occupations.
MAIN_ARGS = ['--state', 'CA', '--cip', '51.3801', '52.0201', '11.0701']
# The acceptance case: Physical Therapy links to two occupations.
PT_ARGS = ['--state', 'CA', '--cip', '51.2308']
PT_ONLY_ARGS = PT_ARGS + ['--soc', '29-1123']
UNMATCHED_ARGS = ['--state', 'CA', '--cip', '01.0508']  # Taxidermy — no occupation link

YEARS = yaml.safe_load((PROJECT_ROOT / 'config' / 'years.yaml').read_text())
END_YEAR = str(YEARS['cagr_end_year'])


def _sheet(args, name, **kw) -> pd.DataFrame:
    return pd.read_excel(run_cli(args), sheet_name=name, **kw)


def _all_text(path) -> str:
    """Every string in every cell of the workbook, plus sheet names and headers."""
    xl = pd.ExcelFile(path)
    chunks = list(xl.sheet_names)
    for name in xl.sheet_names:
        df = xl.parse(name, header=None, dtype=str)
        chunks.extend(v for v in df.values.ravel() if isinstance(v, str))
    return '\n'.join(chunks)


# ---------------------------------------------------------------------------
# Structure
# ---------------------------------------------------------------------------

def test_combined_workbook_has_all_expected_sheets() -> None:
    xl = pd.ExcelFile(run_cli(MAIN_ARGS))
    expected = {f'Completions_{y}' for y in YEARS['years']} | {
        'Institutions', 'CAGR_by_Institution', 'Market_View', 'Definitions',
        'Labor_View_Long', 'Occupations_by_CIP', 'Labor_Detail_by_State',
        'Combined_Wide_Drilldown', 'Labor_Flat_SOC_Level',
        'Saturation_by_CIP', 'Unmatched_CIPs', 'Disclosure',
    }
    missing = expected - set(xl.sheet_names)
    assert not missing, f'missing sheets: {missing}'


def test_labor_view_long_has_plain_english_headers() -> None:
    lvl = _sheet(MAIN_ARGS, 'Labor_View_Long', dtype={'CIP Code': str})
    for col in ('CIP Code', 'CIP Title', 'Geography', 'Source', 'Metric', 'Value'):
        assert col in lvl.columns, f'missing column: {col}'
    assert len(lvl) > 0
    sources = set(lvl['Source'].dropna())
    assert {'BLS OEWS', 'BLS Projections', 'CA EDD'} <= sources, sources


def test_no_technical_column_names_reach_the_workbook() -> None:
    path = run_cli(MAIN_ARGS)
    for name in ('Labor_Detail_by_State', 'Combined_Wide_Drilldown', 'Labor_Flat_SOC_Level',
                 'Occupations_by_CIP', 'Saturation_by_CIP', 'Labor_View_Long'):
        cols = [str(c) for c in pd.read_excel(path, sheet_name=name, nrows=1).columns]
        raw = [c for c in cols if re.search(r'[a-z]_[a-z]|^[A-Z]+_[A-Z_0-9]+$', c)]
        assert not raw, f'{name}: technical column names shown to the reader: {raw}'


def test_no_version_or_process_language_in_the_workbook() -> None:
    text = _all_text(run_cli(PT_ARGS))
    banned = [r'\bv1\b', r'\bv2\b', r'\bPhase \d', r'\bSPEC\b', r'legacy', r'parallel to',
              r'\bTODO\b', r'employment_weighted', r'refactor']
    hits = [b for b in banned if re.search(b, text, flags=re.IGNORECASE)]
    assert not hits, f'version or process language in the workbook: {hits}'


# ---------------------------------------------------------------------------
# Labor data sanity
# ---------------------------------------------------------------------------

def test_labor_long_data_sanity() -> None:
    """CA nursing wage > national; CA openings are a sensible share of national."""
    lvl = _sheet(MAIN_ARGS, 'Labor_View_Long', dtype={'CIP Code': str})
    rn = lvl[lvl['CIP Code'] == '51.3801']

    def one(geo, source, metric):
        hit = rn[(rn['Geography'] == geo) & (rn['Source'] == source) & (rn['Metric'] == metric)]
        assert len(hit) == 1, (geo, source, metric, len(hit))
        return hit.iloc[0]['Value']

    assert one('CA', 'BLS OEWS', 'Median Annual Wage') > one('U.S.', 'BLS OEWS', 'Median Annual Wage')
    us = one('U.S.', 'BLS Projections', 'Annual Openings')
    ca = one('California', 'CA EDD', 'Annual Openings')
    assert us > 50_000, f'national RN openings look too small (thousands not converted?): {us}'
    assert 0.05 < ca / us < 0.30, f'CA share of U.S. openings should be 5-30%; got {ca / us:.1%}'


def test_projections_wage_is_not_shown_twice() -> None:
    lvl = _sheet(MAIN_ARGS, 'Labor_View_Long', dtype={'CIP Code': str})
    dup = lvl[(lvl['Source'] == 'BLS Projections') & (lvl['Metric'] == 'Median Annual Wage')]
    assert dup.empty, 'the projections base-year wage repeats the OEWS wage and must not be listed'


# ---------------------------------------------------------------------------
# Openings: per occupation, summed, whole jobs on every sheet
# ---------------------------------------------------------------------------

def _pt_occupations(args=PT_ARGS) -> pd.DataFrame:
    return _sheet(args, 'Occupations_by_CIP', dtype={'CIP Code': str})


def test_each_occupation_listed_with_its_own_openings_and_education() -> None:
    occ = _pt_occupations()
    rows = occ[occ['SOC Code'] != 'Total'].set_index('SOC Code')
    assert set(rows.index) == {'29-1123', '25-1071'}, set(rows.index)
    assert rows['Annual Openings (BLS national)'].nunique() == 2, 'each occupation needs its own figure'
    assert rows['Typical Entry Education (BLS)'].notna().all()
    total = occ[occ['SOC Code'] == 'Total'].iloc[0]
    assert total['Annual Openings (BLS national)'] == rows['Annual Openings (BLS national)'].sum()
    assert total['Annual Openings (CA)'] == rows['Annual Openings (CA)'].sum()


def test_openings_are_counts_on_every_sheet() -> None:
    """The same summed, whole-job figure must appear wherever openings are shown."""
    path = run_cli(PT_ARGS)
    occ = _pt_occupations()
    total = occ[occ['SOC Code'] == 'Total'].iloc[0]
    bls, ca = total['Annual Openings (BLS national)'], total['Annual Openings (CA)']
    assert bls > 1_000 and ca > 100

    detail = pd.read_excel(path, sheet_name='Labor_Detail_by_State')
    assert (detail['Annual Openings (BLS national)'] == bls).all(), detail['Annual Openings (BLS national)'].tolist()
    assert detail.loc[detail['State'] == 'CA', 'Annual Openings (CA)'].iloc[0] == ca

    wide = pd.read_excel(path, sheet_name='Combined_Wide_Drilldown')
    opening_cols = [c for c in wide.columns if 'openings' in c.lower() and not c.startswith('#')]
    assert opening_cols == ['Annual Openings (CA)', 'Annual Openings (BLS national)'] or \
        set(opening_cols) == {'Annual Openings (CA)', 'Annual Openings (BLS national)'}, opening_cols
    assert (wide['Annual Openings (BLS national)'] == bls).all()
    assert (wide['Annual Openings (CA)'] == ca).all()

    flat = pd.read_excel(path, sheet_name='Labor_Flat_SOC_Level')
    assert flat['Annual Openings (BLS national)'].min() > 1_000, 'per-occupation sheet still in thousands'

    lvl = pd.read_excel(path, sheet_name='Labor_View_Long')
    assert lvl[(lvl['Source'] == 'BLS Projections') & (lvl['Metric'] == 'Annual Openings')]['Value'].iloc[0] == bls

    sat = pd.read_excel(path, sheet_name='Saturation_by_CIP')
    assert sat.loc[sat['Geography'] == 'U.S. (national)', 'Annual Openings'].iloc[0] == bls
    assert sat.loc[sat['Geography'] == 'California', 'Annual Openings'].iloc[0] == ca


def test_choosing_occupations_changes_openings_and_saturation() -> None:
    both = _pt_occupations()
    only = _pt_occupations(PT_ONLY_ARGS)
    counted = only[only['SOC Code'] != 'Total'].set_index('SOC Code')['Counted Toward Openings']
    assert counted['29-1123'] == 'Yes' and counted['25-1071'] == 'No'
    pt_bls = both[both['SOC Code'] == '29-1123']['Annual Openings (BLS national)'].iloc[0]
    assert only[only['SOC Code'] == 'Total']['Annual Openings (BLS national)'].iloc[0] == pt_bls

    sat_both = _sheet(PT_ARGS, 'Saturation_by_CIP')
    sat_only = _sheet(PT_ONLY_ARGS, 'Saturation_by_CIP')
    nat = lambda df: df[df['Geography'] == 'U.S. (national)'].iloc[0]  # noqa: E731
    assert nat(sat_only)['Annual Openings'] == pt_bls
    assert nat(sat_only)['Occupations Counted'] == 1 and nat(sat_both)['Occupations Counted'] == 2
    assert nat(sat_only)['Completions per Opening'] > nat(sat_both)['Completions per Opening']

    disc = _sheet(PT_ONLY_ARGS, 'Disclosure', header=None).astype(str)
    row = disc[disc[0] == 'Occupations counted toward openings'].iloc[0]
    assert '29-1123' in row[1] and '25-1071' not in row[1], row[1]


# ---------------------------------------------------------------------------
# Acceptance: CA + CIP 51.2308
# ---------------------------------------------------------------------------

def test_dpt_degrees_sit_under_professional_practice() -> None:
    mv = _sheet(PT_ARGS, 'Market_View', dtype={'CIPCODE': str})
    hit = mv[(mv['Geography'] == 'National') & (mv['Metric'] == 'Completions')
             & mv['Award Level'].astype(str).str.contains("Doctor's degree - professional practice")]
    assert len(hit) == 1, mv['Award Level'].unique().tolist()
    national = hit.iloc[0][END_YEAR]
    # Almost every Physical Therapy doctorate is the professional-practice DPT.
    others = mv[(mv['Geography'] == 'National') & (mv['Metric'] == 'Completions')][END_YEAR].sum() - national
    assert national > 10_000 and national > 5 * others, (national, others)
    if END_YEAR == '2025':
        assert national == 12_223, national


def test_all_zero_rows_are_not_flagged_new_program() -> None:
    cagr = _sheet(PT_ARGS, 'CAGR_by_Institution')
    start, end = f"{YEARS['cagr_start_year']} Completions", f"{YEARS['cagr_end_year']} Completions"
    both_zero = cagr[(cagr[start] == 0) & (cagr[end] == 0)]
    assert len(both_zero) > 0, 'expected some all-zero rows in this selection'
    assert (both_zero['Flag'] == 'No Completions').all(), both_zero['Flag'].value_counts().to_dict()
    new = cagr[cagr['Flag'] == 'New Program']
    assert ((new[start] == 0) & (new[end] > 0)).all()


# ---------------------------------------------------------------------------
# Market view, saturation, disclosure
# ---------------------------------------------------------------------------

def test_market_view_has_reported_program_rows() -> None:
    mv = _sheet(MAIN_ARGS, 'Market_View', dtype={'CIPCODE': str})
    metrics = set(mv['Metric'].dropna())
    assert 'Programs (degree-conferring)' in metrics, metrics
    assert 'Programs (all reported, incl. 0 graduates)' in metrics, metrics
    nursing = mv[(mv['CIPCODE'] == '51.3801') & (mv['Geography'] == 'National')]
    deg = pd.to_numeric(nursing[nursing['Metric'] == 'Programs (degree-conferring)'][END_YEAR], errors='coerce').sum()
    rep = pd.to_numeric(
        nursing[nursing['Metric'] == 'Programs (all reported, incl. 0 graduates)'][END_YEAR], errors='coerce').sum()
    assert rep >= deg > 0, (rep, deg)


def test_reported_program_rows_are_built_in_one_pass_with_the_same_growth() -> None:
    """
    The "institutions reporting the program" rows are built for every program
    at once. Each row's growth rate and flag must be what the growth formula
    gives for that row alone, and a program with no count gets blank cells.
    """
    import numpy as np
    from aggregator import vec_cagr
    from reports import combine
    base = pd.DataFrame({
        'CIPCODE': ['51.2308', '51.2308', '52.0201', '52.0201', '11.0701', '11.0701'],
        'CIP Title': ['PT', 'PT', 'Business', 'Business', 'CS', 'CS'],
        'Award Level': [18, 18, 5, 5, 7, 7],
        'Geography': ['Selected', 'National'] * 3,
        'Metric': ['Completions'] * 6,
        '2020': [10, 100, 5, 50, 1, 9], '2021': [11, 110, 6, 60, 2, 8],
        'CAGR': [0.1] * 6, 'Flag': ['OK'] * 6,
    })
    reported = pd.DataFrame({
        'CIPCODE': ['51.2308', '52.0201'], 'AWLEVEL': [18, 5],
        'REPORTED_SEL_2020': [3, 0], 'REPORTED_SEL_2021': [4, 2],
        'REPORTED_NAT_2020': [40, 7], 'REPORTED_NAT_2021': [30, np.nan],
    })
    out = combine.augment_market_view_long(
        market_view_long=base, reported_wide=reported, start_year=2020, end_year=2021)
    assert list(out.columns) == list(base.columns) and len(out) == 12
    new = out[out['Metric'] == combine.METRIC_ALL_REPORTED]
    assert len(new) == 6 and set(new['Geography']) == {'Selected', 'National'}
    for _, r in new.iterrows():
        cagr, flag = vec_cagr(pd.Series([r['2020']], dtype='float64'), pd.Series([r['2021']], dtype='float64'), 1)
        assert flag.iloc[0] == r['Flag'], r.to_dict()
        assert (pd.isna(cagr.iloc[0]) and pd.isna(r['CAGR'])) or cagr.iloc[0] == r['CAGR'], r.to_dict()
    pt = new[(new['CIPCODE'] == '51.2308')].set_index('Geography')
    assert pt.loc['Selected', '2021'] == 4 and abs(pt.loc['Selected', 'CAGR'] - (4 / 3 - 1)) < 1e-12
    assert pt.loc['National', 'CAGR'] == -0.25 and pt.loc['National', 'CIP Title'] == 'PT'
    # No reported count for 11.0701: blank years, blank growth, flagged as missing data.
    cs = new[new['CIPCODE'] == '11.0701']
    assert cs[['2020', '2021', 'CAGR']].isna().all().all() and set(cs['Flag']) == {'Missing Data'}
    # Each program's rows stay together: selected first, then national.
    order = out[out['CIPCODE'] == '51.2308'][['Geography', 'Metric']].values.tolist()
    assert order == [['Selected', 'Completions'], ['Selected', combine.METRIC_ALL_REPORTED],
                     ['National', 'Completions'], ['National', combine.METRIC_ALL_REPORTED]], order


def test_workbook_is_saved_once() -> None:
    """The combined workbook is assembled in memory and written a single time."""
    source = (SRC / 'reports' / 'writer.py').read_text()
    assert 'load_workbook' not in source and source.count('wb.save(') == 1
    import inspect
    import reporter
    # The completions engine still offers the one-call form, built from the same two steps.
    body = inspect.getsource(reporter.build_workbook)
    assert 'assemble_workbook(' in body and 'workbook_path(' in body and 'wb.save(out_path)' in body


def test_saturation_sheet_present_and_sane() -> None:
    sat = _sheet(MAIN_ARGS, 'Saturation_by_CIP', dtype={'CIP Code': str})
    for col in ('CIP Code', 'CIP Title', 'Geography', 'Annual Completions', 'Annual Openings',
                'Occupations Counted', 'Completions per Opening', 'Reading'):
        assert col in sat.columns, f'missing saturation column: {col}'
    geos = set(sat['Geography'].dropna())
    assert any('California' in g for g in geos) and any('national' in g.lower() for g in geos), geos
    rn = sat[(sat['CIP Code'] == '51.3801') & (sat['Geography'] == 'U.S. (national)')]
    assert len(rn) == 1
    assert 0.1 < rn.iloc[0]['Completions per Opening'] < 10, rn.iloc[0]['Completions per Opening']


def test_saturation_caveat_in_disclosure() -> None:
    disc = _sheet(MAIN_ARGS, 'Disclosure', header=None)
    text = ' '.join(str(v) for v in disc.values.ravel() if isinstance(v, str)).lower()
    for token in ('saturation ratio', 'directional signal', 'many-to-many', 'graduates move',
                  'sum across the linked occupations counted'):
        assert token in text, f'disclosure missing saturation caveat token: {token!r}'


def test_disclosure_states_the_small_base_rule() -> None:
    from reports import summary
    disc = _sheet(MAIN_ARGS, 'Disclosure', header=None)
    text = ' '.join(str(v) for v in disc.values.ravel() if isinstance(v, str))
    assert summary.SMALL_BASE_NOTE in text
    assert 'Change since the first year (Growth_Categories sheet)' in text


def test_disclosure_vintages_match_the_loaded_data() -> None:
    """Every vintage on the Disclosure sheet must be what the loaders actually read."""
    from labor.loaders import census, edd, oews, projections
    raw = PROJECT_ROOT / 'data' / 'raw_labor'
    expected = {
        'BLS OEWS (wages, employment)': oews.vintage_from_path(oews.OEWSPaths.from_dir(raw).national),
        'BLS Projections (national growth, openings)':
            projections.load_projections(projections.latest_projections_path(raw / 'projections'))['vintage'].iloc[0],
        'CA EDD (California growth, openings)': edd.load_edd(edd.latest_edd_path(raw / 'edd'))['vintage'].iloc[0],
        'Census ACS (state population)': census.vintage_label(census.latest_bundled_year(raw / 'census')),
    }
    disc = _sheet(MAIN_ARGS, 'Disclosure', header=None).astype(str)
    table = dict(zip(disc[0], disc[1]))
    for field, value in expected.items():
        assert table.get(field) == value, f'{field}: sheet says {table.get(field)!r}, data is {value!r}'
    footer = disc[disc[0].str.startswith('Source vintages:')][0].iloc[0]
    for value in expected.values():
        assert value in footer, f'footer does not name {value!r}'
    prov = YEARS.get('provisional_years') or []
    comp = table['IPEDS Completions']
    assert all(str(y) in comp for y in prov) and (('provisional' in comp) == bool(prov)), comp
    # The caveat's openings windows come from the same list.
    caveat = disc[disc[0].str.startswith('Saturation ratio =')][0].iloc[0]
    for span in re.findall(r'\d{4}-\d{4}', expected['BLS Projections (national growth, openings)']
                           + ' ' + expected['CA EDD (California growth, openings)']):
        assert span.replace('-', '–') in caveat, f'caveat does not name {span}'


def test_footer_claims_latest_only_when_the_freshness_check_says_so() -> None:
    import json
    fresh_path = PROJECT_ROOT / 'data' / 'raw_labor' / 'freshness.json'
    fresh = json.loads(fresh_path.read_text()) if fresh_path.exists() else {}
    disc = _sheet(MAIN_ARGS, 'Disclosure', header=None).astype(str)
    footer = disc[disc[0].str.startswith('Source vintages:')][0].iloc[0]
    claims = 'latest release available when last checked' in footer
    assert claims == bool(fresh.get('all_current')), (claims, fresh.get('all_current'))
    table = dict(zip(disc[0], disc[1]))
    assert table['Releases last compared with publishers'] == (fresh.get('checked') or 'Not recorded')


# ---------------------------------------------------------------------------
# Peer set, metro, distance ed, tuition, growth categories, brief
# ---------------------------------------------------------------------------

PEER_ARGS = ['--preset', 'apu_peers', '--cip', '51.2308', '--brief']


def test_peer_set_run_writes_the_added_sheets_and_a_brief() -> None:
    path = run_cli(PEER_ARGS)
    xl = pd.ExcelFile(path)
    for sheet in ('Growth_Categories', 'Program_Detail', 'Metro_SoCal', 'Metro_by_Occupation'):
        assert sheet in xl.sheet_names, sheet
    inst = xl.parse('Institutions')
    assert set(inst['UNITID']) <= {109785, 110361, 110097, 121309} and len(inst) >= 1
    disc = xl.parse('Disclosure', header=None).astype(str)
    table = dict(zip(disc[0], disc[1]))
    assert table['Primary geography'] == 'CA', 'a peer set in one state uses that state for labor'
    for field in ('Metro projections', 'Metro wages', 'Distance education', 'Tuition'):
        assert field in table and table[field] not in ('', 'nan'), field
    metro = xl.parse('Metro_SoCal')
    assert len(metro) == 4 and (metro['Annual Openings'] > 0).all()
    detail = xl.parse('Program_Detail')
    assert set(detail['Distance Ed (latest year)']) <= {'Yes', 'No', 'Not reported'}
    briefs = sorted(path.parent.glob('Program_Brief_*.docx'))
    assert len(briefs) == 1 and briefs[0].stat().st_size > 20_000


def test_added_sheets_only_when_they_apply() -> None:
    xl = pd.ExcelFile(run_cli(UNMATCHED_ARGS))
    # A program with no occupation link has no metro rows.
    assert 'Metro_SoCal' not in xl.sheet_names


# ---------------------------------------------------------------------------
# Unmatched programs
# ---------------------------------------------------------------------------

def test_unmatched_cips_sheet_filtered_to_user_selection() -> None:
    um = _sheet(MAIN_ARGS, 'Unmatched_CIPs', dtype={'CIP Code': str})
    assert len(um) == 0, f'expected 0 unmatched rows (all test CIPs are linked); got {len(um)}'


def test_unmatched_cips_sheet_populated_when_user_picks_unmatched_cip() -> None:
    um = _sheet(UNMATCHED_ARGS, 'Unmatched_CIPs', dtype={'CIP Code': str})
    assert '01.0508' in set(um['CIP Code']), set(um['CIP Code'])


if __name__ == '__main__':
    sys.exit(run_all(globals()))
