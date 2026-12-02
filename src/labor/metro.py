"""
labor.metro — the Southern California metro layer.

For each metro area in config/metros.yaml this pairs:

    CA EDD regional occupational projections   growth, openings, employment
    BLS OEWS metropolitan-area wages           median wage

and rolls them up to the programs selected, the same way the state and
national figures are built: openings are SUMMED across the linked occupations
counted; growth is the change in their combined employment; the wage is an
employment-weighted average of the occupations' medians.

Two things a reader must know, both carried in the output:
- BLS publishes one wage area for Los Angeles and Orange counties together.
  Both areas show that combined area's wage; the "Wage Area" column says so.
- The regional projections have their own window, which can differ from the
  statewide file's. It is read from the files.

load_metro_sources() returns None when the metro files are not installed, and
everything downstream treats None as "no metro layer".
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable, List, Optional, Tuple

import pandas as pd
import yaml

from labor.loaders import edd as edd_loader
from labor.loaders import oews as oews_loader

SUMMARY_COLUMNS = [
    'CIP Code', 'Program', 'Metro Area', 'Projected 10-yr Growth %', 'Annual Openings',
    'Occupations Counted', 'Employment', 'Median Annual Wage', 'Wage Area',
]
OCCUPATION_COLUMNS = [
    'CIP Code', 'Metro Area', 'SOC Code', 'Occupation', 'Counted Toward Openings',
    'Employment', 'Projected 10-yr Growth %', 'Annual Openings',
    'Median Annual Wage (CA EDD)', 'Median Annual Wage (BLS OEWS)', 'Wage Area',
]


def _newest_regional(regional_dir: Path, key: str) -> Optional[Path]:
    hits = sorted(regional_dir.glob(f'{key}_occ_projections_*.xlsx'))
    hits = [h for h in hits if re.fullmatch(rf'{key}_occ_projections_\d{{4}}-\d{{4}}\.xlsx', h.name)]
    return hits[-1] if hits else None


def load_metro_sources(project_root: Path) -> Optional[dict]:
    """
    Read the metro config, the regional EDD files and the metro wage file.
    Returns None when the layer is not installed (no config, no regional
    files, or no wage file).
    """
    config_path = Path(project_root) / 'config' / 'metros.yaml'
    if not config_path.exists():
        return None
    metros = (yaml.safe_load(config_path.read_text()) or {}).get('metros') or []
    raw_labor = Path(project_root) / 'data' / 'raw_labor'
    wage_path = oews_loader.newest_metro_file(raw_labor / 'oews')
    if not metros or wage_path is None:
        return None

    wages = oews_loader.load_metro(wage_path)
    areas = []
    for m in metros:
        path = _newest_regional(raw_labor / 'edd' / 'regional', str(m['key']))
        if path is None:
            continue
        proj = edd_loader.load_edd(path)
        areas.append({
            'key': str(m['key']),
            'name': str(m['name']),
            'oews_area': str(m['oews_area']),
            'edd': proj,
            'edd_area_name': proj['area_name'].iloc[0] if len(proj) else '',
            'window': (int(proj['base_year'].iloc[0]), int(proj['target_year'].iloc[0])) if len(proj) else None,
        })
    if not areas:
        return None

    windows = sorted({a['window'] for a in areas if a['window']})
    if len(windows) == 1:
        edd_label = f'CA EDD regional projections {windows[0][0]}-{windows[0][1]}'
    else:
        edd_label = 'CA EDD regional projections ' + ', '.join(f'{b}-{t}' for b, t in windows)
    return {
        'areas': areas,
        'wages': wages,
        'vintage': {
            'edd_regional': edd_label,
            'oews_metro': f"BLS OEWS {wages['vintage'].iloc[0]} metropolitan areas",
        },
    }


def _weighted(values: pd.Series, weights: pd.Series) -> float:
    mask = values.notna() & weights.notna() & (weights > 0)
    if not mask.any():
        return float('nan')
    return float((values[mask] * weights[mask]).sum() / weights[mask].sum())


def build_metro_view(
    sources: Optional[dict],
    *,
    crosswalk_df: pd.DataFrame,
    projections_df: Optional[pd.DataFrame] = None,
    cip_codes: Optional[Iterable[str]] = None,
    soc_include: Optional[Iterable[str]] = None,
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """
    (summary, occupations) for the selected programs.

    summary      one row per program × metro area
    occupations  one row per program × metro area × linked occupation
    """
    empty = (pd.DataFrame(columns=SUMMARY_COLUMNS), pd.DataFrame(columns=OCCUPATION_COLUMNS))
    if not sources or not cip_codes:
        return empty

    from labor.occupations import NO, YES, linked_occupations
    pairs = linked_occupations(crosswalk_df, cip_codes, projections_df)
    if pairs.empty:
        return empty
    counted = None if soc_include is None else {str(s).strip() for s in soc_include}
    wages_all = sources['wages']

    summary_rows: List[dict] = []
    occupation_rows: List[dict] = []
    for area in sources['areas']:
        proj = area['edd'].drop_duplicates('SOCCode')
        wages = wages_all[wages_all['AREA'] == area['oews_area']].drop_duplicates('SOCCode')
        wage_area = wages['AREA_TITLE'].iloc[0] if len(wages) else ''
        merged = (pairs
                  .merge(proj[['SOCCode', 'employment_base', 'employment_target', 'employment_change_pct',
                               'openings_annual_avg', 'median_annual_wage']], on='SOCCode', how='left')
                  .merge(wages[['SOCCode', 'tot_emp', 'a_median']], on='SOCCode', how='left'))
        merged['_counted'] = [counted is None or code in counted for code in merged['SOCCode']]

        for _, r in merged.iterrows():
            occupation_rows.append({
                'CIP Code': r['CIPCODE'], 'Metro Area': area['name'],
                'SOC Code': r['SOCCode'], 'Occupation': r.get('SOCTitle', ''),
                'Counted Toward Openings': YES if r['_counted'] else NO,
                'Employment': r['employment_base'],
                'Projected 10-yr Growth %': r['employment_change_pct'],
                'Annual Openings': r['openings_annual_avg'],
                'Median Annual Wage (CA EDD)': r['median_annual_wage'],
                'Median Annual Wage (BLS OEWS)': r['a_median'],
                'Wage Area': wage_area,
            })

        for cip, group in merged.groupby('CIPCODE', sort=False):
            used = group[group['_counted']]
            both = used.dropna(subset=['employment_base', 'employment_target'])
            base, target = both['employment_base'].sum(), both['employment_target'].sum()
            summary_rows.append({
                'CIP Code': cip,
                'Program': group['CIPTitle'].iloc[0] if 'CIPTitle' in group.columns else '',
                'Metro Area': area['name'],
                'Projected 10-yr Growth %': (target / base - 1.0) if base > 0 else float('nan'),
                'Annual Openings': used['openings_annual_avg'].sum(min_count=1),
                'Occupations Counted': int(used['openings_annual_avg'].notna().sum()),
                'Employment': used['employment_base'].sum(min_count=1),
                'Median Annual Wage': _weighted(used['a_median'], used['tot_emp']),
                'Wage Area': wage_area,
            })
    return (pd.DataFrame(summary_rows, columns=SUMMARY_COLUMNS),
            pd.DataFrame(occupation_rows, columns=OCCUPATION_COLUMNS))
