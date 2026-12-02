"""
labor.loaders.edd — CA EDD Long-term Occupational Projections.

Loads a long-term projection workbook published by CA EDD's Labor Market
Information Division: the statewide file, or one of the regional files (which
share the same layout). The projection window is read from the file's own
headers, so a new release loads without code changes. `latest_edd_path()`
picks the newest statewide file in a folder.

Schema returned (long format, one row per detailed SOC):

    Column                    Type    Description
    ------                    ----    -----------
    SOCCode                   str     6-digit SOC formatted XX-XXXX
    SOCTitle                  str     EDD occupation title
    employment_base           float   Employment at base year
    employment_target         float   Projected employment at target year
    employment_change_numeric float   Numeric change over the WHOLE projection window
    employment_change_pct     float   Percent change AS DECIMAL (native format)
    exits_total_period        float   Projected exits, TOTAL over the projection window
    transfers_total_period    float   Projected transfers, TOTAL over the projection window
    openings_total_period     float   Total openings over the projection window
                                       (= exits + transfers + numeric change)
    openings_annual_avg       float   DERIVED: openings_total_period / (target_year - base_year)
                                       Makes EDD comparable to BLS Projections, which
                                       reports annual-average openings natively.
    median_hourly_wage        float   Hourly median (NaN where suppressed)
    median_annual_wage        float   Annual median (NaN where suppressed)
    education_entry           str     Entry-level education category
    work_experience           str     Work-experience category
    on_the_job_training       str     OJT category
    area_name                 str     Area named in the file (e.g. 'California',
                                       'Los Angeles-Long Beach-Glendale Metropolitan Division')
    area_detail               str     Sub-title in the file (e.g. 'Statewide', '(Los Angeles County)')
    base_year                 int     e.g., 2024
    target_year               int     e.g., 2034
    vintage                   str     'CA EDD Long-term 2024-2034'

Source format quirks (see docs/LABOR_SOURCES_INSPECTION.md §3):
- Sheet 'Occupational' has 3 title rows above the header row; skiprows=3.
  Row 1 is the window, row 2 the area, row 3 the area detail.
- Last data row is the sentinel string 'End of worksheet.' in the SOC Level
  column. Loader drops it by filtering on missing SOC Code.
- Column names contain literal newlines and footnote markers
  (e.g., 'Median Annual Wages\n[10]'). Headers are matched by pattern after
  removing both, so footnote renumbering or a new window does not break the load.
- SOC Level is 1=total / 2=major / 3=minor / 4=detailed.
- Percent-change is already a decimal in the source (matches our cross-source
  convention).
- EDD's "Total Job Openings" is a TEN-YEAR TOTAL, not an annual average —
  confirmed by triangulating against BLS Projections' annual avg × 10
  (within rounding). The loader exposes both `openings_total_period` (raw)
  and `openings_annual_avg` (derived) so downstream code can pick.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

import pandas as pd

DEFAULT_SHEET = 'Occupational'

# Header patterns → canonical names. Applied to headers after footnote markers
# ('[4][5]') and newlines are removed and the text is lower-cased, so the
# projection window (2023-2033, 2024-2034, ...) never appears in a key.
_HEADER_PATTERNS = (
    (r'^soc code$', 'SOCCode'),
    (r'^occupational title$', 'SOCTitle'),
    (r'^base year employment estimate \d{4}$', 'employment_base'),
    (r'^projected year employment estimate \d{4}$', 'employment_target'),
    (r'^numeric change \d{4}-\d{4}$', 'employment_change_numeric'),
    (r'^percent-?\s?age change \d{4}-\d{4}$', 'employment_change_pct'),
    (r'^exits$', 'exits_total_period'),
    (r'^transfers$', 'transfers_total_period'),
    (r'^total job openings$', 'openings_total_period'),
    (r'^median hourly wages?$', 'median_hourly_wage'),
    (r'^median annual wages?$', 'median_annual_wage'),
    (r'^entry level education$', 'education_entry'),
    (r'^work experience$', 'work_experience'),
    (r'^on-the-job training$', 'on_the_job_training'),
)

# Columns every EDD file must yield; a missing one means the layout changed.
REQUIRED_COLUMNS = (
    'SOCCode', 'SOCTitle', 'employment_base', 'employment_target',
    'employment_change_pct', 'openings_total_period', 'median_annual_wage',
)

STATEWIDE_GLOB = 'edd_long_term_occ_projections_*.xlsx'

_FLOAT_COLS = (
    'employment_base', 'employment_target', 'employment_change_numeric',
    'employment_change_pct', 'exits_total_period', 'transfers_total_period',
    'openings_total_period', 'median_hourly_wage', 'median_annual_wage',
)


def _coerce_float(value: object) -> float:
    if isinstance(value, str):
        s = value.strip().replace(',', '').replace('$', '')
        if not s or s in ('—', '-', 'N/A', 'NA'):
            return float('nan')
        try:
            return float(s)
        except ValueError:
            return float('nan')
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return float('nan')


def _normalize_col(name: object) -> str:
    """Collapse newlines and surrounding whitespace in a column header."""
    s = str(name).replace('\n', ' ')
    return re.sub(r'\s+', ' ', s).strip()


def _header_key(name: object) -> str:
    """Normalized header with footnote markers removed, lower-cased."""
    s = re.sub(r'\[\d+\]', '', _normalize_col(name))
    return re.sub(r'\s+', ' ', s).strip().lower()


def _build_rename_map(columns) -> dict:
    """Map this file's headers to canonical column names by pattern."""
    out: dict = {}
    for col in columns:
        key = _header_key(col)
        for pattern, canonical in _HEADER_PATTERNS:
            if re.match(pattern, key):
                out[col] = canonical
                break
    return out


def _detect_year_range(df: pd.DataFrame) -> tuple[int, int]:
    """Pull base / target years from a normalized column list."""
    cols = ' '.join(df.columns)
    base_match = re.search(r'Base Year[^,]*?(\d{4})', cols)
    target_match = re.search(r'Projected Year[^,]*?(\d{4})', cols)
    if not base_match:
        raise ValueError(f'EDD: no base year in headers: {list(df.columns)}')
    base = int(base_match.group(1))
    target = int(target_match.group(1)) if target_match else base + 10
    return base, target


def latest_edd_path(edd_dir: Path) -> Path:
    """Newest statewide file (edd_long_term_occ_projections_<BASE>-<TARGET>.xlsx)."""
    files = sorted(Path(edd_dir).glob(STATEWIDE_GLOB))
    if not files:
        raise FileNotFoundError(f'no {STATEWIDE_GLOB} in {edd_dir}')
    return files[-1]


def _read_area(path: Path, sheet: str) -> tuple[str, str]:
    """Area name and detail from the two title rows above the header."""
    top = pd.read_excel(path, sheet_name=sheet, header=None, dtype=str, nrows=3, usecols=[0])
    vals = [('' if pd.isna(v) else str(v).strip()) for v in top.iloc[:, 0].tolist()]
    vals += [''] * (3 - len(vals))
    return vals[1], vals[2]


def load_edd(
    path: Optional[Path] = None,
    *,
    sheet: str = DEFAULT_SHEET,
    vintage: Optional[str] = None,
) -> pd.DataFrame:
    """
    Load CA EDD long-term projections from the supplied workbook (statewide or
    regional). Returns long-format detail-only rows.

    Raises ValueError when a required column cannot be found — the signal that
    EDD changed the workbook layout.
    """
    if path is None:
        raise ValueError('path is required')

    df = pd.read_excel(path, sheet_name=sheet, dtype=str, skiprows=3)
    df.columns = [_normalize_col(c) for c in df.columns]

    base_year, target_year = _detect_year_range(df)
    area_name, area_detail = _read_area(path, sheet)

    soc_level_col = next(
        (c for c in df.columns if c.lower().startswith('soc level')),
        None,
    )
    if soc_level_col is None:
        raise ValueError(
            f'EDD: could not find SOC Level column. cols: {list(df.columns)}'
        )

    detailed = df[df[soc_level_col] == '4'].copy()

    detailed = detailed.rename(columns=_build_rename_map(detailed.columns))
    missing = [c for c in REQUIRED_COLUMNS if c not in detailed.columns]
    if missing:
        raise ValueError(
            f'EDD: {Path(path).name} is missing expected columns {missing}. '
            f'Headers found: {list(df.columns)}'
        )

    # Drop trailing 'End of worksheet.' sentinel — it has no SOC code.
    detailed = detailed[detailed['SOCCode'].notna()]
    detailed = detailed[detailed['SOCCode'].str.match(r'^\d{2}-\d{4}$', na=False)]

    for col in _FLOAT_COLS:
        if col in detailed.columns:
            detailed[col] = detailed[col].map(_coerce_float)

    # EDD writes 0 where a wage is not published (e.g. hourly wage for
    # occupations paid annually). Zero is not a wage; treat as missing.
    for col in ('median_hourly_wage', 'median_annual_wage'):
        if col in detailed.columns:
            detailed.loc[detailed[col] == 0, col] = float('nan')

    detailed['area_name'] = area_name
    detailed['area_detail'] = area_detail
    detailed['base_year'] = base_year
    detailed['target_year'] = target_year
    detailed['vintage'] = vintage or f'CA EDD Long-term {base_year}-{target_year}'

    # Derived: annual-average openings for cross-source comparison with BLS Projections.
    period_years = target_year - base_year
    if period_years > 0:
        detailed['openings_annual_avg'] = detailed['openings_total_period'] / period_years

    canonical_cols = [
        'SOCCode', 'SOCTitle',
        'employment_base', 'employment_target',
        'employment_change_numeric', 'employment_change_pct',
        'exits_total_period', 'transfers_total_period',
        'openings_total_period', 'openings_annual_avg',
        'median_hourly_wage', 'median_annual_wage',
        'education_entry', 'work_experience', 'on_the_job_training',
        'area_name', 'area_detail',
        'base_year', 'target_year', 'vintage',
    ]
    keep = [c for c in canonical_cols if c in detailed.columns]
    return detailed[keep].reset_index(drop=True)
