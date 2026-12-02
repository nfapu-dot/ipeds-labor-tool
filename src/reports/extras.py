"""
reports.extras — distance-education flags and tuition for the programs in a report.

Reads the two small files written by scripts/build_program_extras.py from the
IPEDS master dataset's NCES source files:

    data/processed/distance_ed.parquet   institution × CIP × award level
    data/processed/tuition.parquet       institution (latest charges year)

load_extras() returns None when they are not installed; callers treat None as
"no extras" and show nothing.

What the flags mean (same definition as the master dataset):
  "Distance ed" = the institution reports that at least one of its programs in
  that CIP and award level can be completed entirely by distance education.
  It describes how the program is offered, not how any graduate studied.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import pandas as pd

YES, NO, NOT_REPORTED = 'Yes', 'No', 'Not reported'

# Award levels charged at the graduate rate.
GRADUATE_LEVELS = {6, 7, 8, 17, 18, 19}


def load_extras(project_root: Path) -> Optional[dict]:
    processed = Path(project_root) / 'data' / 'processed'
    paths = {k: processed / f'{k}.parquet' for k in ('distance_ed', 'tuition')}
    manifest_path = processed / 'extras_manifest.json'
    if not all(p.exists() for p in paths.values()) or not manifest_path.exists():
        return None
    manifest = json.loads(manifest_path.read_text())
    return {
        'distance_ed': pd.read_parquet(paths['distance_ed']),
        'tuition': pd.read_parquet(paths['tuition']),
        'manifest': manifest,
        'vintage': {
            'distance_ed': manifest['distance_ed']['label'],
            'tuition': manifest['tuition']['label'],
        },
    }


def program_detail(cagr_df: pd.DataFrame, extras: Optional[dict], end_year: int) -> pd.DataFrame:
    """
    One row per institution × program × award level in the report, with the
    distance-education flags and the tuition that applies to that award level
    (graduate tuition for graduate awards, undergraduate otherwise).
    """
    columns = ['IPEDS ID', 'Institution', 'State', 'CIP Code', 'Program', 'Award Level',
               f'{end_year} Completions', 'Distance Ed (latest year)', 'Distance Ed Year',
               'Distance Ed (any year)', 'Published Tuition', 'Tuition Basis', 'Charges Year']
    if extras is None or cagr_df is None or cagr_df.empty:
        return pd.DataFrame(columns=columns)

    base = cagr_df[[c for c in ('UNITID', 'INSTNM', 'STABBR', 'CIPCODE', 'CIPTitle', 'AWLEVEL',
                                f'CTOTALT_{end_year}') if c in cagr_df.columns]].copy()
    base['AWLEVEL'] = pd.to_numeric(base['AWLEVEL'], errors='coerce').astype('Int64')
    base['UNITID'] = pd.to_numeric(base['UNITID'], errors='coerce').astype('Int64')
    merged = base.merge(extras['distance_ed'], on=['UNITID', 'CIPCODE', 'AWLEVEL'], how='left')
    merged = merged.merge(extras['tuition'], on='UNITID', how='left')

    def flag(v) -> str:
        if pd.isna(v):
            return NOT_REPORTED
        return YES if bool(v) else NO

    graduate = merged['AWLEVEL'].isin(GRADUATE_LEVELS)
    out = pd.DataFrame({
        'IPEDS ID': merged['UNITID'],
        'Institution': merged.get('INSTNM'),
        'State': merged.get('STABBR'),
        'CIP Code': merged['CIPCODE'],
        'Program': merged.get('CIPTitle'),
        'Award Level': merged['AWLEVEL'],
        f'{end_year} Completions': merged.get(f'CTOTALT_{end_year}'),
        'Distance Ed (latest year)': merged['distance_ed_latest'].map(flag),
        'Distance Ed Year': merged['distance_ed_year'],
        'Distance Ed (any year)': merged['distance_ed_any_year'].map(flag),
        'Published Tuition': merged['tuition_grad'].where(graduate, merged['tuition_undergrad']),
        'Tuition Basis': graduate.map({True: 'Full-time graduate, in-state average',
                                      False: 'Full-time undergraduate, in-state average'}),
        'Charges Year': merged['charges_year'],
    })
    return out[columns].reset_index(drop=True)


def institution_tuition(institutions_df: pd.DataFrame, extras: Optional[dict]) -> pd.DataFrame:
    """Tuition columns for an institutions table, keyed by UNITID."""
    cols = ['UNITID', 'Undergraduate Tuition', 'Undergraduate Tuition and Fees',
            'Graduate Tuition', 'Charges Year']
    if extras is None or institutions_df is None or institutions_df.empty:
        return pd.DataFrame(columns=cols)
    t = extras['tuition'].rename(columns={
        'tuition_undergrad': 'Undergraduate Tuition',
        'tuition_fees_undergrad': 'Undergraduate Tuition and Fees',
        'tuition_grad': 'Graduate Tuition',
        'charges_year': 'Charges Year',
    })
    ids = pd.to_numeric(institutions_df['UNITID'], errors='coerce').astype('Int64')
    return pd.DataFrame({'UNITID': ids}).merge(t[cols], on='UNITID', how='left')
