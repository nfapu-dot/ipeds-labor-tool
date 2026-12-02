"""
loader.py — Reads and validates raw IPEDS CSVs.

Responsibilities:
- Load HD (Institutional Characteristics) and Completions A (C_A) files for each
  configured year.
- Load the varlist dictionary and CIP-SOC crosswalk.
- Dual-extension routing: pd.read_excel() for .xlsx, pd.read_csv(encoding='latin-1')
  for .csv.
- Strip UTF-8 BOM ("\\ufeff" / "ï»¿") and trailing whitespace from column names.
- Enforce CIPCODE as string (preserve leading zeros, e.g., '01.0101').
- CRITICAL — MAJORNUM filter:
    Filter MAJORNUM == 1 on every C_A load BEFORE any other operation.
    Including MAJORNUM == 2 double-counts completions. Never aggregate
    without this filter applied first.
- Flag non-6-digit CIPCODE rows (bare '99', '01', etc.) via IS_CIP_6DIGIT column;
  the aggregator decides whether to exclude based on --include-residual.
- Suppressed count cells (IPEDS suppresses < 3) remain NaN. Never imputed.
- Log before/after row counts at every step (rich console).
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, Optional

import pandas as pd
import yaml
from rich.console import Console
from rich.table import Table

from core import crosswalk as core_crosswalk

console = Console()

# Columns required from each survey for v1 analysis.
HD_REQUIRED_COLS = [
    'UNITID', 'INSTNM', 'STABBR', 'CONTROL', 'ICLEVEL', 'CITY',
]
# C21BASIC is the 2021 Basic Carnegie Classification — chosen as the
# canonical "Carnegie" field for the Institutions tab (spec lists a generic
# CARNEGIE column; the real HD file splits Carnegie across 8 columns).
HD_OPTIONAL_COLS = ['C21BASIC', 'C00CARNEGIE']

CA_REQUIRED_COLS = [
    'UNITID', 'CIPCODE', 'MAJORNUM', 'AWLEVEL',
    'CTOTALT', 'CTOTALM', 'CTOTALW',
]

CIP_6DIGIT_PATTERN = re.compile(r'^\d{2}\.\d{4}$')


# ---------------------------------------------------------------------------
# File-level helpers
# ---------------------------------------------------------------------------

def _clean_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Strip BOM and surrounding whitespace from column names."""
    df.columns = [
        str(c).replace('﻿', '').replace('ï»¿', '').strip()
        for c in df.columns
    ]
    return df


def _read_table(
    path: Path,
    dtype: Optional[dict] = None,
    sheet_name: Optional[str] = None,
    usecols: Optional[list] = None,
) -> pd.DataFrame:
    """Route by extension. CSVs use latin-1 per IPEDS quirk rules.

    EXCEPTION: IPEDS files from the 2025 provisional release onward ship as
    UTF-8 with a byte-order mark (BOM). Read those as utf-8-sig — under
    latin-1 the BOM corrupts the first header ('UNITID' → 'ï»¿UNITID'),
    which breaks `usecols` and every downstream join. Detected by sniffing
    the first 3 bytes; BOM-less files keep the latin-1 path unchanged.

    `usecols` restricts the read to specific columns. The Completions A files
    carry ~60 race/sex breakdown columns the engine never uses; reading only
    the required columns keeps memory in bounds on a constrained host (the
    Streamlit Cloud free tier) without changing any output.
    """
    suffix = path.suffix.lower()
    if suffix in ('.xlsx', '.xls'):
        # Default to the first sheet unless caller specifies one.
        df = pd.read_excel(path, dtype=dtype, sheet_name=sheet_name or 0, usecols=usecols)
    elif suffix == '.csv':
        with open(path, 'rb') as f:
            has_bom = f.read(3) == b'\xef\xbb\xbf'
        encoding = 'utf-8-sig' if has_bom else 'latin-1'
        df = pd.read_csv(path, encoding=encoding, dtype=dtype, low_memory=False, usecols=usecols)
    else:
        raise ValueError(f'Unsupported file extension for {path.name}: {path.suffix}')
    return _clean_columns(df)


def _find_file(directory: Path, stem: str) -> Optional[Path]:
    """Find {stem}.csv or {stem}.xlsx (case-insensitive on stem) in `directory`."""
    if not directory.exists():
        return None
    stem_lower = stem.lower()
    for entry in directory.iterdir():
        if not entry.is_file():
            continue
        if entry.stem.lower() == stem_lower and entry.suffix.lower() in ('.csv', '.xlsx', '.xls'):
            return entry
    return None


# ---------------------------------------------------------------------------
# Config loaders
# ---------------------------------------------------------------------------

def load_years_config(config_path: Path) -> dict:
    with open(config_path) as f:
        cfg = yaml.safe_load(f)
    years = cfg.get('years') or []
    if not years:
        raise ValueError(f'{config_path} has no `years` list')
    start = cfg.get('cagr_start_year', years[0])
    end = cfg.get('cagr_end_year', years[-1])
    if start not in years or end not in years:
        raise ValueError(
            f'cagr_start_year={start} and cagr_end_year={end} must both be in years={years}'
        )
    provisional = cfg.get('provisional_years') or []
    bad = [y for y in provisional if y not in years]
    if bad:
        raise ValueError(f'provisional_years {bad} not in years={years}')
    return {
        'years': list(years),
        'cagr_start_year': start,
        'cagr_end_year': end,
        'provisional_years': list(provisional),
    }


def load_cip_filter_config(config_path: Path) -> dict:
    with open(config_path) as f:
        cfg = yaml.safe_load(f) or {}
    cfg.setdefault('cip_codes', [])
    cfg.setdefault('award_levels', [])
    cfg['cip_codes'] = [str(c).strip() for c in (cfg['cip_codes'] or [])]
    cfg['award_levels'] = [int(a) for a in (cfg['award_levels'] or [])]
    return cfg


# ---------------------------------------------------------------------------
# Survey loaders
# ---------------------------------------------------------------------------

def load_hd(year: int, raw_dir: Path) -> pd.DataFrame:
    path = _find_file(raw_dir, f'hd{year}')
    if path is None:
        raise FileNotFoundError(f'Missing HD file for year {year} in {raw_dir}')
    console.log(f'[cyan]HD {year}[/] ← {path.name}')

    df = _read_table(path)
    raw_rows = len(df)

    missing = [c for c in HD_REQUIRED_COLS if c not in df.columns]
    if missing:
        console.log(f'  [yellow]⚠ missing required cols: {missing}[/]')

    optional_present = [c for c in HD_OPTIONAL_COLS if c in df.columns]
    optional_absent = [c for c in HD_OPTIONAL_COLS if c not in df.columns]
    if optional_absent:
        console.log(f'  [dim]optional cols absent: {optional_absent}[/]')

    if 'UNITID' in df.columns:
        df['UNITID'] = pd.to_numeric(df['UNITID'], errors='coerce').astype('Int64')
    if 'STABBR' in df.columns:
        df['STABBR'] = df['STABBR'].astype(str).str.strip().str.upper()
    if 'INSTNM' in df.columns:
        df['INSTNM'] = df['INSTNM'].astype(str).str.strip()
    for c in ('CONTROL', 'ICLEVEL'):
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors='coerce').astype('Int64')

    console.log(f'  rows loaded: {raw_rows:,}  cols: {df.shape[1]}'
                f'  carnegie src: {optional_present or "[none]"}')
    return df


def load_ca(year: int, raw_dir: Path) -> pd.DataFrame:
    """
    Load Completions A for `year`, with MAJORNUM == 1 already applied.

    Prefers a preprocessed parquet at ``../processed/c{year}_a.parquet`` when
    present: it holds exactly the cleaned, filtered frame ``_load_ca_from_csv``
    produces, but reads in a fraction of the memory (no CSV parse transient).
    That is what lets the app fit in Streamlit Cloud's 1 GB tier. Falls back to
    parsing the raw CSV when the parquet is absent (e.g. after a fresh data
    drop). Regenerate the parquet with ``scripts/build_processed_parquet.py``.
    """
    parquet_path = raw_dir.parent / 'processed' / f'c{year}_a.parquet'
    if parquet_path.exists():
        console.log(f'[cyan]C_A {year}[/] ← {parquet_path.name} (preprocessed)')
        return pd.read_parquet(parquet_path)
    return _load_ca_from_csv(year, raw_dir)


def find_ca_source(year: int, raw_dir: Path) -> tuple:
    """
    Locate the raw Completions A file for `year` and say which release it is.

    NCES publishes each year twice: a provisional file (c{year}_a) and, about a
    year later, a revised final file (c{year}_a_rv) carrying institutions'
    corrections. The revised file wins whenever it is present.

    Returns (path, release) where release is 'revised' or 'provisional';
    (None, None) when neither file exists.
    """
    revised = _find_file(raw_dir, f'c{year}_a_rv')
    if revised is not None:
        return revised, 'revised'
    provisional = _find_file(raw_dir, f'c{year}_a')
    if provisional is not None:
        return provisional, 'provisional'
    return None, None


def _load_ca_from_csv(year: int, raw_dir: Path, majornum: int = 1) -> pd.DataFrame:
    """
    Load Completions A for `year` by parsing the raw IPEDS CSV. Reads the
    revised (_rv) file when one exists, otherwise the provisional file.

    CRITICAL: applies the MAJORNUM filter BEFORE returning (first majors by
    default). Never aggregate completions data that skipped this filter —
    adding MAJORNUM == 2 (second majors) to first majors counts every student
    with a double major twice. `majornum=2` returns the second-major rows on
    their own, for the optional second-major view.
    """
    path, _release = find_ca_source(year, raw_dir)
    if path is None:
        raise FileNotFoundError(f'Missing C_A file for year {year} in {raw_dir}')
    console.log(f'[cyan]C_A {year}[/] ← {path.name}')

    # Read only the columns the engine uses (see CA_REQUIRED_COLS). The C_A
    # files have ~60 unused race/sex columns; skipping them at read time cuts
    # peak memory enough to run on the Streamlit Cloud free tier. Output is
    # unchanged — every consumed column is in CA_REQUIRED_COLS.
    df = _read_table(path, dtype={'CIPCODE': str}, usecols=CA_REQUIRED_COLS)
    raw_rows = len(df)

    missing = [c for c in CA_REQUIRED_COLS if c not in df.columns]
    if missing:
        raise ValueError(f'C_A {year}: missing required columns: {missing}')

    df['CIPCODE'] = df['CIPCODE'].astype(str).str.strip()

    # ----- CRITICAL MAJORNUM FILTER -----
    # Filter MAJORNUM == 1 immediately and never aggregate without it.
    # See module docstring + SPEC §Known IPEDS Quirks.
    df['MAJORNUM'] = pd.to_numeric(df['MAJORNUM'], errors='coerce')
    before_majornum = len(df)
    df = df[df['MAJORNUM'] == majornum].copy()
    after_majornum = len(df)
    # ------------------------------------

    df['UNITID'] = pd.to_numeric(df['UNITID'], errors='coerce').astype('Int64')
    df['AWLEVEL'] = pd.to_numeric(df['AWLEVEL'], errors='coerce').astype('Int64')
    for col in ('CTOTALT', 'CTOTALM', 'CTOTALW'):
        # Nullable Int64 preserves suppressed cells as <NA> (never imputed).
        df[col] = pd.to_numeric(df[col], errors='coerce').astype('Int64')

    # Flag 6-digit CIPCODEs vs aggregate-rollup rows (bare '99', '01', etc.).
    # The aggregator decides whether to drop non-6-digit rows based on
    # --include-residual; loader just tags them.
    df['IS_CIP_6DIGIT'] = df['CIPCODE'].apply(
        lambda s: bool(CIP_6DIGIT_PATTERN.match(s)) if isinstance(s, str) else False
    )
    n_6digit = int(df['IS_CIP_6DIGIT'].sum())
    n_aggregate = int((~df['IS_CIP_6DIGIT']).sum())

    console.log(
        f'  rows raw: {raw_rows:,}  →  MAJORNUM=={majornum}: {after_majornum:,}'
        f'  ({before_majornum - after_majornum:,} other-major rows dropped)'
    )
    console.log(
        f'  CIPCODE breakdown after MAJORNUM filter: '
        f'6-digit programs: {n_6digit:,}  |  aggregate rollups (non-6-digit): {n_aggregate:,}'
    )
    return df


def load_varlist(dict_dir: Path) -> pd.DataFrame:
    """
    IPEDS data dictionary. The xlsx export ships with multiple sheets
    (Introduction, Varlist, Description, Frequencies, Statistics,
    Imputation values). The `Varlist` sheet holds the variable definitions;
    fall back to the first sheet for plain CSVs or unexpected layouts.
    """
    path = _find_file(dict_dir, 'varlist')
    if path is None:
        console.log('[yellow]⚠ varlist not found in data/dictionary/[/]')
        return pd.DataFrame()
    console.log(f'[cyan]varlist[/] ← {path.name}')

    sheet = None
    if path.suffix.lower() in ('.xlsx', '.xls'):
        try:
            sheets = pd.ExcelFile(path).sheet_names
        except Exception:
            sheets = []
        if 'Varlist' in sheets:
            sheet = 'Varlist'
        elif sheets:
            console.log(f'  [yellow]⚠ no "Varlist" sheet; using "{sheets[0]}"[/]')
    df = _read_table(path, sheet_name=sheet)
    console.log(f'  rows: {len(df):,}  cols: {df.shape[1]}'
                f'  sheet: {sheet or "default"}')
    return df


def load_crosswalk(dict_dir: Path) -> pd.DataFrame:
    """
    CIP-SOC crosswalk.

    Thin shim over core.crosswalk.load_crosswalk. Passes drop_sentinels=False
    so v1's frame is byte-identical to its pre-refactor shape (sentinel rows
    flow through; v1 never joined on SOC, so they were harmless).

    v2 labor modules should import core.crosswalk directly and default to
    drop_sentinels=True.
    """
    path = core_crosswalk.find_crosswalk_path(dict_dir)
    if path is None:
        console.log('[yellow]⚠ cip_soc_crosswalk not found in data/dictionary/[/]')
        return pd.DataFrame()
    console.log(f'[cyan]CIP-SOC crosswalk[/] ← {path.name}')

    sheet = None
    if path.suffix.lower() in ('.xlsx', '.xls'):
        try:
            sheets = pd.ExcelFile(path).sheet_names
        except Exception:
            sheets = []
        if 'CIP-SOC' in sheets:
            sheet = 'CIP-SOC'
        elif sheets:
            console.log(f'  [yellow]⚠ no "CIP-SOC" sheet; using "{sheets[0]}"[/]')

    df = core_crosswalk.load_crosswalk(dict_dir, drop_sentinels=False)
    renamed_cols = [
        c for c in ('CIPCODE', 'CIPTitle', 'SOCCode', 'SOCTitle')
        if c in df.columns
    ]
    console.log(f'  rows: {len(df):,}  cols: {df.shape[1]}'
                f'  sheet: {sheet or "default"}  renamed: {renamed_cols or "[none]"}')
    return df


# ---------------------------------------------------------------------------
# Orchestration + summary
# ---------------------------------------------------------------------------

def load_all(years_cfg: dict, raw_dir: Path, dict_dir: Path) -> Dict[str, object]:
    """Load every HD/C_A for configured years plus dictionary files."""
    years = years_cfg['years']
    return {
        'hd': {y: load_hd(y, raw_dir) for y in years},
        'ca': {y: load_ca(y, raw_dir) for y in years},  # MAJORNUM == 1 already applied
        'varlist': load_varlist(dict_dir),
        'crosswalk': load_crosswalk(dict_dir),
    }


def print_shape_summary(loaded: Dict[str, object]) -> None:
    table = Table(title='IPEDS Data Load Summary', show_lines=False)
    table.add_column('File / Source', style='cyan')
    table.add_column('Rows', justify='right')
    table.add_column('Cols', justify='right')
    table.add_column('Notes', style='dim')

    hd_dict = loaded['hd']  # type: ignore[assignment]
    ca_dict = loaded['ca']  # type: ignore[assignment]

    for y, df in sorted(hd_dict.items()):
        table.add_row(f'hd{y}', f'{len(df):,}', f'{df.shape[1]}', 'institutions')
    for y, df in sorted(ca_dict.items()):
        n_6 = int(df['IS_CIP_6DIGIT'].sum()) if 'IS_CIP_6DIGIT' in df.columns else 0
        table.add_row(
            f'c{y}_a',
            f'{len(df):,}',
            f'{df.shape[1]}',
            f'MAJORNUM==1 only · 6-digit rows: {n_6:,}',
        )
    if not loaded['varlist'].empty:  # type: ignore[union-attr]
        df = loaded['varlist']  # type: ignore[assignment]
        table.add_row('varlist', f'{len(df):,}', f'{df.shape[1]}', 'data dictionary')
    if not loaded['crosswalk'].empty:  # type: ignore[union-attr]
        df = loaded['crosswalk']  # type: ignore[assignment]
        table.add_row('cip_soc_crosswalk', f'{len(df):,}', f'{df.shape[1]}',
                      'SOC cols retained for v2')

    console.print(table)


# ---------------------------------------------------------------------------
# Smoke test entry point
# ---------------------------------------------------------------------------

if __name__ == '__main__':
    project_root = Path(__file__).resolve().parent.parent
    years_cfg = load_years_config(project_root / 'config' / 'years.yaml')
    console.rule('[bold]IPEDS Loader — Smoke Test[/]')
    console.print(f'Years configured: {years_cfg["years"]}  '
                  f'(CAGR {years_cfg["cagr_start_year"]} → {years_cfg["cagr_end_year"]})')
    loaded = load_all(
        years_cfg,
        raw_dir=project_root / 'data' / 'raw',
        dict_dir=project_root / 'data' / 'dictionary',
    )
    print_shape_summary(loaded)
