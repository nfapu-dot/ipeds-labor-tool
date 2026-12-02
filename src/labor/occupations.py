"""
labor.occupations — the occupations linked to a program, one row each.

The NCES CIP-SOC crosswalk links most programs to several occupations. This
module lists them with each occupation's OWN figures (nothing blended), marks
which ones count toward the program's openings total, and adds a total row.

Why this exists: openings for a program used to be shown as one
employment-weighted average across its linked occupations, which is not a
number of jobs. Example — CIP 51.2308 (Physical Therapy) links to physical
therapists and to postsecondary health specialties teachers; the average of
their openings describes neither. Showing each occupation and summing the ones
the analyst counts keeps every figure traceable to a published BLS / EDD row.

Output columns (plain-English, ready for display and Excel):

    CIP Code, CIP Title, SOC Code, Occupation,
    Typical Entry Education (BLS), Counted Toward Openings,
    U.S. Employment, U.S. Median Annual Wage,
    Projected 10-yr Growth % (BLS), Annual Openings (BLS national),
    State, State Employment, State Median Annual Wage,          (when one state is selected)
    Projected 10-yr Growth % (CA), Annual Openings (CA),        (California only)
    Median Annual Wage (CA EDD)

The total row per program has SOC Code = 'Total' and sums employment and
openings over the counted occupations. Wages and growth are left blank on the
total row: they are rates, and the program-level blend lives in the labor
aggregator.
"""
from __future__ import annotations

from typing import Iterable, List, Optional

import pandas as pd

from labor.aggregator import BLS_THOUSANDS

TOTAL_CODE = 'Total'
YES, NO = 'Yes', 'No'

BASE_COLUMNS = [
    'CIP Code', 'CIP Title', 'SOC Code', 'Occupation',
    'Typical Entry Education (BLS)', 'Counted Toward Openings',
    'U.S. Employment', 'U.S. Median Annual Wage',
    'Projected 10-yr Growth % (BLS)', 'Annual Openings (BLS national)',
]
STATE_COLUMNS = ['State', 'State Employment', 'State Median Annual Wage']
CA_COLUMNS = ['Projected 10-yr Growth % (CA)', 'Annual Openings (CA)', 'Median Annual Wage (CA EDD)']


def linked_occupations(
    crosswalk_df: pd.DataFrame,
    cip_codes: Optional[Iterable[str]] = None,
    projections_df: Optional[pd.DataFrame] = None,
) -> pd.DataFrame:
    """
    Distinct (CIPCODE, CIPTitle, SOCCode, SOCTitle) pairs for the given CIPs
    (all CIPs when cip_codes is None). Sentinel "no match" rows must already be
    dropped. When projections_df is supplied, BLS's occupation title is used
    where available (the crosswalk's titles are sometimes older wording).
    """
    cols = [c for c in ('CIPCODE', 'CIPTitle', 'SOCCode', 'SOCTitle') if c in crosswalk_df.columns]
    pairs = crosswalk_df[cols].drop_duplicates(subset=['CIPCODE', 'SOCCode']).copy()
    if cip_codes:
        wanted = {str(c).strip() for c in cip_codes}
        pairs = pairs[pairs['CIPCODE'].isin(wanted)]
    if projections_df is not None and 'SOCTitle' in projections_df.columns:
        bls_titles = dict(zip(projections_df['SOCCode'], projections_df['SOCTitle']))
        pairs['SOCTitle'] = [
            bls_titles.get(code) or title
            for code, title in zip(pairs['SOCCode'], pairs.get('SOCTitle', pairs['SOCCode']))
        ]
    return pairs.sort_values(['CIPCODE', 'SOCCode']).reset_index(drop=True)


def build_occupation_detail(
    *,
    crosswalk_df: pd.DataFrame,
    oews_df: pd.DataFrame,
    projections_df: pd.DataFrame,
    edd_df: pd.DataFrame,
    cip_codes: Optional[Iterable[str]] = None,
    primary_state: str = 'US',
    soc_include: Optional[Iterable[str]] = None,
) -> pd.DataFrame:
    """
    One row per (program × linked occupation) plus one total row per program.

    soc_include — SOC codes that count toward the openings total. None = every
    linked occupation counts (the default).
    """
    show_state = primary_state not in (None, '', 'US')
    show_ca = primary_state == 'CA'
    columns = BASE_COLUMNS + (STATE_COLUMNS if show_state else []) + (CA_COLUMNS if show_ca else [])

    pairs = linked_occupations(crosswalk_df, cip_codes, projections_df)
    if pairs.empty:
        return pd.DataFrame(columns=columns)

    counted = None if soc_include is None else {str(s).strip() for s in soc_include}

    proj = projections_df[['SOCCode', 'education_entry', 'employment_change_pct', 'openings_annual_avg']].copy()
    proj['openings_annual_avg'] = proj['openings_annual_avg'] * BLS_THOUSANDS
    proj = proj.rename(columns={
        'education_entry': 'Typical Entry Education (BLS)',
        'employment_change_pct': 'Projected 10-yr Growth % (BLS)',
        'openings_annual_avg': 'Annual Openings (BLS national)',
    })

    nat = (oews_df[oews_df['area_kind'] == 'national'][['SOCCode', 'tot_emp', 'a_median']]
           .drop_duplicates('SOCCode')
           .rename(columns={'tot_emp': 'U.S. Employment', 'a_median': 'U.S. Median Annual Wage'}))

    out = pairs.merge(proj, on='SOCCode', how='left').merge(nat, on='SOCCode', how='left')

    if show_state:
        st = (oews_df[(oews_df['area_kind'] == 'state') & (oews_df['PRIM_STATE'] == primary_state)]
              [['SOCCode', 'tot_emp', 'a_median']]
              .drop_duplicates('SOCCode')
              .rename(columns={'tot_emp': 'State Employment', 'a_median': 'State Median Annual Wage'}))
        out = out.merge(st, on='SOCCode', how='left')
        out['State'] = primary_state
    if show_ca:
        ca = (edd_df[['SOCCode', 'employment_change_pct', 'openings_annual_avg', 'median_annual_wage']]
              .drop_duplicates('SOCCode')
              .rename(columns={
                  'employment_change_pct': 'Projected 10-yr Growth % (CA)',
                  'openings_annual_avg': 'Annual Openings (CA)',
                  'median_annual_wage': 'Median Annual Wage (CA EDD)',
              }))
        out = out.merge(ca, on='SOCCode', how='left')

    out = out.rename(columns={
        'CIPCODE': 'CIP Code', 'CIPTitle': 'CIP Title',
        'SOCCode': 'SOC Code', 'SOCTitle': 'Occupation',
    })
    out['Counted Toward Openings'] = [
        YES if (counted is None or code in counted) else NO for code in out['SOC Code']
    ]

    sum_cols = ['U.S. Employment', 'Annual Openings (BLS national)']
    if show_state:
        sum_cols.append('State Employment')
    if show_ca:
        sum_cols.append('Annual Openings (CA)')

    # Assemble as plain records so the total rows keep numeric columns numeric.
    records: List[dict] = []
    for cip, group in out.groupby('CIP Code', sort=False):
        records.extend(group.to_dict('records'))
        used = group[group['Counted Toward Openings'] == YES]
        total = {
            'CIP Code': cip,
            'CIP Title': group['CIP Title'].iloc[0] if 'CIP Title' in group.columns else '',
            'SOC Code': TOTAL_CODE,
            'Occupation': f'Total of {len(used)} counted occupation' + ('' if len(used) == 1 else 's'),
            'Typical Entry Education (BLS)': '',
            'Counted Toward Openings': '',
        }
        if show_state:
            total['State'] = primary_state
        for c in sum_cols:
            total[c] = used[c].sum(min_count=1) if not used.empty else float('nan')
        records.append(total)
    result = pd.DataFrame.from_records(records)
    for c in columns:
        if c not in result.columns:
            result[c] = float('nan')
    return result[columns]


def openings_totals(detail: pd.DataFrame) -> pd.DataFrame:
    """The total rows only, one per program."""
    if detail.empty:
        return detail
    return detail[detail['SOC Code'] == TOTAL_CODE].reset_index(drop=True)
