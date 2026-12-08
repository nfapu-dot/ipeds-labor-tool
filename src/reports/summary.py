"""
reports.summary — the numbers behind the app's Summary tab and its share links.

Pure functions over the dict that reports.combine.build_combined_dataset
returns. No Streamlit here, so everything can be tested directly.

    programs_found(dataset)        how many programs and institutions matched
    change_since(first, last)      total change, blank on a first-year base under ten
    headline(dataset)              completions, 5-year change, selected vs national
    trend_frame(dataset)           completions by year, selected vs national (+ index)
    by_program(dataset)            one row per program: completions + labor headline
    growth_openings_rows(dataset)  one national and one state row per program
    drop_empty_rows(df, cols)      hide rows with nothing in them
    encode_selections / decode_params   filters ⇄ URL query string
"""
from __future__ import annotations

import functools
from typing import Dict, Iterable, List, Optional, Tuple

import pandas as pd

US = 'US'

# A percentage change is worked out only when the first year had at least this
# many completions. Below it one or two graduates move the figure by tens of
# points (1 → 12 completions is +1100%), so the change is left blank and the
# counts speak for themselves. One rule for the tiles, the by-program table,
# the trend line, the size-and-growth table and the Word brief.
MIN_BASE_FOR_CHANGE = 10
SMALL_BASE_NOTE = (
    f'A percentage change is left blank when the first year had fewer than {MIN_BASE_FOR_CHANGE} '
    'completions: on a base that small, one or two graduates move it by tens of points.'
)

# U.S. Postal abbreviations → names, for plain-language geography labels.
STATE_NAMES = {
    'AL': 'Alabama', 'AK': 'Alaska', 'AZ': 'Arizona', 'AR': 'Arkansas', 'CA': 'California',
    'CO': 'Colorado', 'CT': 'Connecticut', 'DE': 'Delaware', 'DC': 'District of Columbia',
    'FL': 'Florida', 'GA': 'Georgia', 'HI': 'Hawaii', 'ID': 'Idaho', 'IL': 'Illinois',
    'IN': 'Indiana', 'IA': 'Iowa', 'KS': 'Kansas', 'KY': 'Kentucky', 'LA': 'Louisiana',
    'ME': 'Maine', 'MD': 'Maryland', 'MA': 'Massachusetts', 'MI': 'Michigan', 'MN': 'Minnesota',
    'MS': 'Mississippi', 'MO': 'Missouri', 'MT': 'Montana', 'NE': 'Nebraska', 'NV': 'Nevada',
    'NH': 'New Hampshire', 'NJ': 'New Jersey', 'NM': 'New Mexico', 'NY': 'New York',
    'NC': 'North Carolina', 'ND': 'North Dakota', 'OH': 'Ohio', 'OK': 'Oklahoma', 'OR': 'Oregon',
    'PA': 'Pennsylvania', 'RI': 'Rhode Island', 'SC': 'South Carolina', 'SD': 'South Dakota',
    'TN': 'Tennessee', 'TX': 'Texas', 'UT': 'Utah', 'VT': 'Vermont', 'VA': 'Virginia',
    'WA': 'Washington', 'WV': 'West Virginia', 'WI': 'Wisconsin', 'WY': 'Wyoming',
    'PR': 'Puerto Rico', 'GU': 'Guam', 'VI': 'U.S. Virgin Islands',
}


def state_name(abbr: str) -> str:
    if abbr in (None, '', US):
        return 'U.S.'
    return STATE_NAMES.get(abbr, abbr)


def _years(dataset: dict) -> Tuple[int, int, List[int]]:
    cfg = dataset['completions']['years_cfg']
    start, end = cfg['cagr_start_year'], cfg['cagr_end_year']
    return start, end, list(range(start, end + 1))


def base_too_small(first) -> bool:
    """True when there were completions in the first year, but fewer than the minimum."""
    return first is not None and not pd.isna(first) and 0 < first < MIN_BASE_FOR_CHANGE


def change_since(first: float, last: float) -> float:
    """
    Total change first year → latest year as a decimal. NaN when there is no
    first-year count, or one under MIN_BASE_FOR_CHANGE.
    """
    if first is None or last is None or pd.isna(first) or pd.isna(last) or first < MIN_BASE_FOR_CHANGE:
        return float('nan')
    return last / first - 1.0


def index_to_first_year(values: Iterable[float]) -> Optional[List[float]]:
    """
    A series with its first year set to 100, for the trend line. None when the
    first year is blank or under MIN_BASE_FOR_CHANGE (no line is drawn).
    """
    values = list(values)
    if not values or pd.isna(values[0]) or values[0] < MIN_BASE_FOR_CHANGE:
        return None
    return [(v / values[0] * 100.0) if not pd.isna(v) else float('nan') for v in values]


def _cagr(start: float, end: float, periods: int) -> float:
    if (start is None or end is None or pd.isna(start) or pd.isna(end)
            or start < MIN_BASE_FOR_CHANGE or end < 0 or periods <= 0):
        return float('nan')
    return (end / start) ** (1.0 / periods) - 1.0


# ---------------------------------------------------------------------------
# Programs found
# ---------------------------------------------------------------------------

def programs_found(dataset: dict) -> Tuple[int, int]:
    """
    (programs, institutions) with at least one completion in the window.
    A program = one institution × CIP × award level.
    """
    cagr = dataset['completions']['cagr_df']
    if cagr is None or cagr.empty:
        return 0, 0
    year_cols = [c for c in cagr.columns if str(c).startswith('CTOTALT_')]
    has_any = cagr[year_cols].apply(pd.to_numeric, errors='coerce').fillna(0).sum(axis=1) > 0
    active = cagr[has_any]
    return int(len(active)), int(active['UNITID'].nunique())


# ---------------------------------------------------------------------------
# Headline + trend
# ---------------------------------------------------------------------------

def trend_frame(dataset: dict) -> pd.DataFrame:
    """
    Completions by year summed over every program in the selection.
    Columns: Year, Selected, National, Selected Index, National Index
    (index: first year = 100, so the two lines can share one chart).
    """
    start, end, years = _years(dataset)
    wide = dataset['completions']['market_view_wide']
    rows = []
    for y in years:
        sel = wide[f'SUM_CTOTALT_{y}'].sum(min_count=1) if f'SUM_CTOTALT_{y}' in wide.columns else float('nan')
        nat = wide[f'NAT_SUM_CTOTALT_{y}'].sum(min_count=1) if f'NAT_SUM_CTOTALT_{y}' in wide.columns else float('nan')
        rows.append({'Year': y, 'Selected': sel, 'National': nat})
    out = pd.DataFrame(rows)
    for col in ('Selected', 'National'):
        index = index_to_first_year(out[col])
        out[f'{col} Index'] = index if index is not None else float('nan')
    return out


def headline(dataset: dict) -> dict:
    """Completions in the latest year and the change since the first year."""
    start, end, years = _years(dataset)
    trend = trend_frame(dataset)
    out = {'start_year': start, 'end_year': end, 'periods': end - start}
    for key, col in (('selected', 'Selected'), ('national', 'National')):
        first, last = trend[col].iloc[0], trend[col].iloc[-1]
        out[key] = {
            'completions': last,
            'start_completions': first,
            'small_base': base_too_small(first),
            'change': change_since(first, last),
            'cagr': _cagr(first, last, end - start),
        }
    sel, nat = out['selected']['completions'], out['national']['completions']
    out['share_of_national'] = (sel / nat) if nat and not pd.isna(nat) and not pd.isna(sel) and nat > 0 else float('nan')
    return out


# ---------------------------------------------------------------------------
# One row per program
# ---------------------------------------------------------------------------

def _labor_row(dataset: dict, cip: str, state: str) -> Optional[pd.Series]:
    agg = dataset.get('labor_aggregated_filtered')
    if agg is None or agg.empty or 'PRIM_STATE' not in agg.columns:
        return None
    hit = agg[(agg['CIPCODE'] == cip) & (agg['PRIM_STATE'] == state)]
    return hit.iloc[0] if len(hit) else None


def _get(row: Optional[pd.Series], col: str) -> float:
    if row is None or col not in row.index or pd.isna(row[col]):
        return float('nan')
    return float(row[col])


def _once_per_report(fn):
    """
    Work a table out once per report and keep it with the report. The page
    asks for these tables every time anything on it is clicked, and on a
    statewide report each takes a second or more to rebuild.
    """
    @functools.wraps(fn)
    def wrapper(dataset: dict) -> pd.DataFrame:
        kept = dataset.setdefault('_summary_tables', {})
        if fn.__name__ not in kept:
            kept[fn.__name__] = fn(dataset)
        return kept[fn.__name__].copy()
    return wrapper


@_once_per_report
def growth_openings_rows(dataset: dict) -> pd.DataFrame:
    """
    One national row and (when one state is selected) one state row per
    program. National growth and openings come from BLS Projections. State
    growth and openings exist for California only (CA EDD); other states show
    the state wage and employment with growth and openings blank.
    """
    cols = ['CIP Code', 'Program', 'Geography', 'Projection Source',
            'Projected 10-yr Growth %', 'Annual Openings', 'Occupations Counted',
            'Median Annual Wage', 'Employment']
    state = dataset.get('primary_state', US)
    vintage = dataset.get('vintage', {})
    wide = dataset['completions']['market_view_wide']
    cips = list(dict.fromkeys(wide['CIPCODE'])) if not wide.empty else []
    titles = dict(zip(wide['CIPCODE'], wide['CIPTitle'])) if 'CIPTitle' in wide.columns else {}
    rows: List[dict] = []
    for cip in cips:
        us = _labor_row(dataset, cip, US)
        if us is None:
            continue
        rows.append({
            'CIP Code': cip, 'Program': titles.get(cip, ''), 'Geography': 'U.S.',
            'Projection Source': vintage.get('projections', 'BLS Projections'),
            'Projected 10-yr Growth %': _get(us, 'bls_employment_change_pct'),
            'Annual Openings': _get(us, 'bls_openings_annual_avg'),
            'Occupations Counted': _get(us, 'bls_openings_soc_count'),
            'Median Annual Wage': _get(us, 'wage_a_median'),
            'Employment': _get(us, 'tot_emp'),
        })
        if state != US:
            st = _labor_row(dataset, cip, state)
            is_ca = state == 'CA'
            rows.append({
                'CIP Code': cip, 'Program': titles.get(cip, ''), 'Geography': state_name(state),
                'Projection Source': vintage.get('edd', 'CA EDD') if is_ca else 'No state projection in this tool',
                'Projected 10-yr Growth %': _get(st, 'ca_employment_change_pct') if is_ca else float('nan'),
                'Annual Openings': _get(st, 'ca_openings_annual_avg') if is_ca else float('nan'),
                'Occupations Counted': _get(st, 'ca_openings_soc_count') if is_ca else float('nan'),
                'Median Annual Wage': _get(st, 'wage_a_median'),
                'Employment': _get(st, 'tot_emp'),
            })
    return pd.DataFrame(rows, columns=cols)


@_once_per_report
def by_program(dataset: dict) -> pd.DataFrame:
    """
    One row per program (award levels in the filter summed): latest-year
    completions and change since the first year, selected vs national, plus
    the labor headline for the selected geography.
    """
    start, end, years = _years(dataset)
    state = dataset.get('primary_state', US)
    geo = state_name(state)
    wide = dataset['completions']['market_view_wide']
    cols = ['CIP Code', 'Program',
            f'{end} Completions — Selected', f'Change Since {start} — Selected',
            f'{end} Completions — National', f'Change Since {start} — National',
            f'Median Annual Wage — {geo}', f'Projected 10-yr Growth % — {geo}',
            f'Annual Openings — {geo}']
    if wide.empty:
        return pd.DataFrame(columns=cols)
    go = growth_openings_rows(dataset)
    rows = []
    for cip, g in wide.groupby('CIPCODE', sort=False):
        def tot(prefix, y):
            c = f'{prefix}SUM_CTOTALT_{y}'
            return g[c].sum(min_count=1) if c in g.columns else float('nan')
        labor = go[(go['CIP Code'] == cip) & (go['Geography'] == geo)]
        # Outside California there is no state projection; fall back to the national one.
        proj = labor if (len(labor) and not pd.isna(labor.iloc[0]['Annual Openings'])) else \
            go[(go['CIP Code'] == cip) & (go['Geography'] == 'U.S.')]
        rows.append({
            'CIP Code': cip,
            'Program': g['CIPTitle'].iloc[0] if 'CIPTitle' in g.columns else '',
            cols[2]: tot('', end), cols[3]: change_since(tot('', start), tot('', end)),
            cols[4]: tot('NAT_', end), cols[5]: change_since(tot('NAT_', start), tot('NAT_', end)),
            cols[6]: labor.iloc[0]['Median Annual Wage'] if len(labor) else float('nan'),
            cols[7]: proj.iloc[0]['Projected 10-yr Growth %'] if len(proj) else float('nan'),
            cols[8]: proj.iloc[0]['Annual Openings'] if len(proj) else float('nan'),
        })
    return pd.DataFrame(rows, columns=cols)


def labor_headline(dataset: dict) -> Optional[dict]:
    """
    Wage, projected growth and openings for the Summary tiles. Only when the
    selection is a single program — wages and growth rates of different
    programs cannot be added together. Returns None otherwise.
    """
    go = growth_openings_rows(dataset)
    if go.empty or go['CIP Code'].nunique() != 1:
        return None
    state = dataset.get('primary_state', US)
    us = go[go['Geography'] == 'U.S.'].iloc[0]
    out = {'national': us.to_dict(), 'state': None, 'state_name': state_name(state)}
    st = go[go['Geography'] == state_name(state)]
    if state != US and len(st):
        out['state'] = st.iloc[0].to_dict()
    return out


# ---------------------------------------------------------------------------
# Display helpers
# ---------------------------------------------------------------------------

def drop_empty_rows(df: pd.DataFrame, value_cols: Iterable[str], zero_is_empty: bool = False) -> pd.DataFrame:
    """Drop rows where every value column is blank (or, optionally, blank or zero)."""
    cols = [c for c in value_cols if c in df.columns]
    if df.empty or not cols:
        return df
    vals = df[cols].apply(pd.to_numeric, errors='coerce')
    empty = vals.isna().all(axis=1)
    if zero_is_empty:
        empty |= (vals.fillna(0) == 0).all(axis=1)
    return df[~empty].reset_index(drop=True)


# ---------------------------------------------------------------------------
# Share links: filters ⇄ query string
# ---------------------------------------------------------------------------

# selection key → (query key, kind)
_PARAMS = (
    ('mode', 'mode', 'str'),
    ('states', 'st', 'strs'),
    ('unitids', 'ids', 'ints'),
    ('cip_codes', 'cip', 'strs'),
    ('award_levels', 'aw', 'ints'),
    ('soc_include', 'soc', 'strs_or_none'),
    ('include_residual', 'res', 'bool'),
    ('aggregation_mode', 'wage', 'str'),
    ('controls', 'sector', 'ints'),
    ('preset', 'preset', 'str'),
    ('second_majors', 'major2', 'bool'),
)


# Values left out of a link because they are what the app starts with.
_DEFAULTS = {'aggregation_mode': 'employment_weighted'}


def encode_selections(sel: dict) -> Dict[str, str]:
    """Selections → a flat dict of short query parameters. Defaults are left out."""
    out: Dict[str, str] = {}
    for key, param, kind in _PARAMS:
        value = sel.get(key)
        if kind == 'bool':
            if value:
                out[param] = '1'
        elif kind == 'strs_or_none':
            if value is not None:
                out[param] = ','.join(str(v) for v in value) or '-'
        elif kind in ('strs', 'ints'):
            if value:
                out[param] = ','.join(str(v) for v in value)
        elif value not in (None, '') and _DEFAULTS.get(key) != value:
            out[param] = str(value)
    return out


def decode_params(params: Dict[str, str]) -> dict:
    """Query parameters → a selections dict (only the keys present)."""
    out: dict = {}
    for key, param, kind in _PARAMS:
        if param not in params:
            continue
        raw = str(params[param])
        if kind == 'bool':
            out[key] = raw == '1'
        elif kind == 'strs':
            out[key] = [v.strip() for v in raw.split(',') if v.strip()]
        elif kind == 'strs_or_none':
            out[key] = [] if raw == '-' else [v.strip() for v in raw.split(',') if v.strip()]
        elif kind == 'ints':
            out[key] = [int(v) for v in raw.split(',') if v.strip().lstrip('-').isdigit()]
        else:
            out[key] = raw
    return out
