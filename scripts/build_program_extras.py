"""
scripts/build_program_extras.py — distance-education flags and tuition.

Builds two small files the tool reads at run time from NCES source files kept
with the IPEDS master dataset (a folder of C<YEAR>DEP.zip and IC<YEAR>_AY.zip
downloads):

    data/processed/distance_ed.parquet   one row per institution × CIP × award level
    data/processed/tuition.parquet       one row per institution (latest charges year)
    data/processed/extras_manifest.json  which source files and years were used

Definitions follow the master dataset's own "Variables" sheet, extended from
bachelor's programs to every award level:

  Distance education (C<YEAR>DEP)
    A program "can be completed entirely by distance education" in a year when
    the institution reports, for that CIP and award level, programs offered > 0
    and either all (…DE) or some (…DES) of them can be completed entirely via
    distance education. It describes how the program is offered, not how any
    graduate studied.
        distance_ed_latest    True / False for the latest year the program was offered
        distance_ed_year      that year
        distance_ed_any_year  True if flagged in any year on file

  Tuition (IC<YEAR>_AY), institution-level published charges, latest year on file
        tuition_undergrad           TUITION2  in-state average tuition, full-time undergraduates
        tuition_fees_undergrad      CHG2AY3   published in-state tuition and required fees
        tuition_grad                TUITION6  in-state average tuition, full-time graduates
        fees_grad                   FEE6      in-state required fees, full-time graduates

USAGE
    python3 scripts/build_program_extras.py "<folder with the C*DEP.zip and IC*_AY.zip files>"
    python3 scripts/build_program_extras.py "<folder>" --check-master "<master workbook .xlsx>"
"""
from __future__ import annotations

import argparse
import datetime
import io
import json
import re
import sys
import zipfile
from pathlib import Path
from typing import Dict, Optional

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / 'data' / 'processed'

# Award level code → column prefix in the C<YEAR>DEP file.
DEP_PREFIX = {
    3: 'PASSOC', 5: 'PBACHL', 7: 'PMASTR', 17: 'PDOCRS', 18: 'PDOCPP', 19: 'PDOCOT',
    20: 'PCERT1A', 21: 'PCERT1B', 2: 'PCERT2', 4: 'PCERT4', 6: 'PPBACC', 8: 'PPMAST',
}

TUITION_COLUMNS = {
    'TUITION2': 'tuition_undergrad',
    'CHG2AY3': 'tuition_fees_undergrad',
    'TUITION6': 'tuition_grad',
    'FEE6': 'fees_grad',
}


def _read_zip_csv(path: Path) -> pd.DataFrame:
    """Read the data CSV inside an NCES zip (the revised file when there is one)."""
    with zipfile.ZipFile(path) as z:
        names = [n for n in z.namelist() if n.lower().endswith('.csv')]
        revised = [n for n in names if n.lower().endswith('_rv.csv')]
        name = (revised or names)[0]
        raw = z.read(name)
    encoding = 'utf-8-sig' if raw[:3] == b'\xef\xbb\xbf' else 'latin-1'
    df = pd.read_csv(io.BytesIO(raw), dtype=str, encoding=encoding)
    df.columns = [str(c).strip().upper() for c in df.columns]
    return df


def _find(source: Path, pattern: str) -> Dict[int, Path]:
    """year → zip path for files matching a pattern such as r'C(\\d{4})DEP\\.zip'."""
    out = {}
    for entry in source.iterdir():
        m = re.fullmatch(pattern, entry.name, flags=re.IGNORECASE)
        if m:
            out[int(m.group(1))] = entry
    return dict(sorted(out.items()))


def distance_ed_one_year(df: pd.DataFrame, year: int) -> pd.DataFrame:
    """Long frame for one C<YEAR>DEP file: UNITID, CIPCODE, AWLEVEL, year, offered, distance_ed."""
    frames = []
    cip = df['CIPCODE'].astype(str).str.strip()
    unitid = pd.to_numeric(df['UNITID'], errors='coerce')
    for awlevel, prefix in DEP_PREFIX.items():
        if prefix not in df.columns:
            continue
        offered = pd.to_numeric(df[prefix], errors='coerce').fillna(0)
        de_all = pd.to_numeric(df.get(f'{prefix}DE'), errors='coerce').fillna(0)
        de_some = pd.to_numeric(df.get(f'{prefix}DES'), errors='coerce').fillna(0)
        keep = offered > 0
        frames.append(pd.DataFrame({
            'UNITID': unitid[keep].astype('Int64'),
            'CIPCODE': cip[keep],
            'AWLEVEL': awlevel,
            'year': year,
            'distance_ed': ((de_all > 0) | (de_some > 0))[keep],
        }))
    out = pd.concat(frames, ignore_index=True)
    # Six-digit programs only (the file also carries two-digit totals and '99').
    return out[out['CIPCODE'].str.match(r'^\d{2}\.\d{4}$')].reset_index(drop=True)


def build_distance_ed(files: Dict[int, Path]) -> pd.DataFrame:
    long = pd.concat(
        [distance_ed_one_year(_read_zip_csv(path), year) for year, path in files.items()],
        ignore_index=True,
    )
    keys = ['UNITID', 'CIPCODE', 'AWLEVEL']
    long = long.sort_values(keys + ['year'])
    latest = long.groupby(keys, as_index=False).tail(1).rename(
        columns={'distance_ed': 'distance_ed_latest', 'year': 'distance_ed_year'})
    any_year = long.groupby(keys, as_index=False)['distance_ed'].max().rename(
        columns={'distance_ed': 'distance_ed_any_year'})
    out = latest.merge(any_year, on=keys, how='left')
    out['AWLEVEL'] = out['AWLEVEL'].astype('Int64')
    for col in ('distance_ed_latest', 'distance_ed_any_year'):
        out[col] = out[col].astype(bool)
    return out.reset_index(drop=True)


def build_tuition(files: Dict[int, Path]) -> pd.DataFrame:
    year = max(files)
    df = _read_zip_csv(files[year])
    out = pd.DataFrame({'UNITID': pd.to_numeric(df['UNITID'], errors='coerce').astype('Int64')})
    for source, name in TUITION_COLUMNS.items():
        values = pd.to_numeric(df[source], errors='coerce') if source in df.columns else float('nan')
        out[name] = values
        # NCES uses negative codes for "not applicable"; charges are never zero or negative.
        out.loc[out[name] <= 0, name] = float('nan')
    out['charges_year'] = f'{year}-{str(year + 1)[-2:]}'
    return out.dropna(subset=['UNITID']).reset_index(drop=True)


def check_against_master(distance: pd.DataFrame, tuition: pd.DataFrame, workbook: Path) -> None:
    """Compare with the master workbook's bachelor's rows and print the agreement."""
    master = pd.read_excel(workbook, sheet_name='Expanded Data', dtype={'CIP_Code': str})
    master['UNITID'] = pd.to_numeric(master['Institution_ID'], errors='coerce').astype('Int64')
    bach = distance[distance['AWLEVEL'] == 5]
    de_cols = sorted(c for c in master.columns if re.fullmatch(r'Distance_Ed_\d{4}_\d{2}', c))
    merged = master.merge(bach, left_on=['UNITID', 'CIP_Code'], right_on=['UNITID', 'CIPCODE'], how='left')
    both = merged['Distance_Ed_Any_Year'].notna() & merged['distance_ed_any_year'].notna()
    agree = (merged.loc[both, 'Distance_Ed_Any_Year'].astype(int)
             == merged.loc[both, 'distance_ed_any_year'].astype(int)).mean()
    print(f'  distance ed (any year), bachelor\'s: {both.sum():,} programs compared, {agree:.2%} agree')
    last = de_cols[-1]
    both = merged[last].notna() & merged['distance_ed_latest'].notna()
    agree = (merged.loc[both, last].astype(int) == merged.loc[both, 'distance_ed_latest'].astype(int)).mean()
    print(f'  distance ed ({last}): {both.sum():,} compared, {agree:.2%} agree')
    t_cols = sorted(c for c in master.columns if re.fullmatch(r'Tuition_\d{4}_\d{2}', c))
    inst = master.drop_duplicates('UNITID').merge(tuition, on='UNITID', how='left')
    both = inst[t_cols[-1]].notna() & inst['tuition_undergrad'].notna()
    agree = (inst.loc[both, t_cols[-1]].astype(float) == inst.loc[both, 'tuition_undergrad']).mean()
    print(f'  undergraduate tuition ({t_cols[-1]}): {both.sum():,} institutions compared, {agree:.2%} agree')


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='Build distance-education and tuition files.')
    parser.add_argument('source', help='folder holding C<YEAR>DEP.zip and IC<YEAR>_AY.zip')
    parser.add_argument('--check-master', metavar='XLSX', help='master workbook to compare against')
    args = parser.parse_args(argv)

    source = Path(args.source)
    dep_files = _find(source, r'C(\d{4})DEP\.zip')
    ay_files = _find(source, r'IC(\d{4})_AY\.zip')
    if not dep_files or not ay_files:
        print(f'Need C<YEAR>DEP.zip and IC<YEAR>_AY.zip files in {source}', file=sys.stderr)
        return 1

    distance = build_distance_ed(dep_files)
    tuition = build_tuition(ay_files)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    distance.to_parquet(OUT_DIR / 'distance_ed.parquet', index=False)
    tuition.to_parquet(OUT_DIR / 'tuition.parquet', index=False)
    manifest = {
        'built': datetime.date.today().isoformat(),
        'note': 'Written by scripts/build_program_extras.py; do not edit by hand.',
        'distance_ed': {
            'source_files': [p.name for p in dep_files.values()],
            'years': list(dep_files),
            'latest_year': max(dep_files),
            'rows': int(len(distance)),
            'label': f'NCES IPEDS Completions, distance education programs {min(dep_files)}–{max(dep_files)}',
        },
        'tuition': {
            'source_file': ay_files[max(ay_files)].name,
            'charges_year': tuition['charges_year'].iloc[0],
            'rows': int(len(tuition)),
            'label': f"NCES IPEDS Institutional Characteristics, {tuition['charges_year'].iloc[0]} charges",
        },
    }
    (OUT_DIR / 'extras_manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    print(f"distance_ed.parquet: {len(distance):,} rows from {manifest['distance_ed']['source_files']}")
    print(f"  programs flagged in the latest year: {int(distance['distance_ed_latest'].sum()):,}")
    print(f"tuition.parquet: {len(tuition):,} institutions, charges year {manifest['tuition']['charges_year']}")
    if args.check_master:
        print('Agreement with the master workbook:')
        check_against_master(distance, tuition, Path(args.check_master))
    return 0


if __name__ == '__main__':
    sys.exit(main())
