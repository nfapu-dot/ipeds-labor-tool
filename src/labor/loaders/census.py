"""
labor.loaders.census — U.S. Census Bureau Population API (ACS).

API-driven, not file-driven. Pulls state-level demographic context to enrich
the labor view: total population, 18-24 cohort, educational attainment.

Schema returned (long format, one row per state):

    Column                Type    Description
    ------                ----    -----------
    state_fips            str     2-digit FIPS code (e.g., '06' for CA)
    state_name            str     'California', 'New York', etc.
    state_abbr            str     2-letter postal abbreviation
    pop_total             int     Total population
    pop_18_24             int     Population aged 18-24 (M + W summed)
    pop_25plus            int     Population 25+ (denominator for attainment %)
    bachelors_or_higher   int     Population 25+ with bachelor's degree or higher
    bachelors_or_higher_pct  float   Share of 25+ with bachelor's+ (decimal)
    survey                str     'acs5'
    year                  int     Survey vintage year
    vintage               str     e.g., 'Census ACS 5-year 2020-2024'

Bundled data: each year's response is stored as
`data/raw_labor/census/acs5_<YEAR>_state.json` (<YEAR> = last year of the
5-year window, e.g. 2024 for ACS 2020-2024). `load_census()` with no year
reads the newest bundled file, so adding a newer file is all a refresh takes
and no API key is needed to run the tool. Asking for a year that is not
bundled fetches it from the API and stores it.

API key: read from .env at the project root (CENSUS_API_KEY=...). The .env
file is gitignored — never committed. Only needed to fetch a new year.
"""
from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Optional

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CACHE_DIR = PROJECT_ROOT / 'data' / 'raw_labor' / 'census'
DEFAULT_ENV_FILE = PROJECT_ROOT / '.env'
DEFAULT_SURVEY = 'acs5'

# FIPS → postal abbreviation. Includes 50 states + DC + PR.
_FIPS_TO_ABBR = {
    '01': 'AL', '02': 'AK', '04': 'AZ', '05': 'AR', '06': 'CA', '08': 'CO',
    '09': 'CT', '10': 'DE', '11': 'DC', '12': 'FL', '13': 'GA', '15': 'HI',
    '16': 'ID', '17': 'IL', '18': 'IN', '19': 'IA', '20': 'KS', '21': 'KY',
    '22': 'LA', '23': 'ME', '24': 'MD', '25': 'MA', '26': 'MI', '27': 'MN',
    '28': 'MS', '29': 'MO', '30': 'MT', '31': 'NE', '32': 'NV', '33': 'NH',
    '34': 'NJ', '35': 'NM', '36': 'NY', '37': 'NC', '38': 'ND', '39': 'OH',
    '40': 'OK', '41': 'OR', '42': 'PA', '44': 'RI', '45': 'SC', '46': 'SD',
    '47': 'TN', '48': 'TX', '49': 'UT', '50': 'VT', '51': 'VA', '53': 'WA',
    '54': 'WV', '55': 'WI', '56': 'WY', '72': 'PR',
}

# ACS variable IDs (verified against api.census.gov/data/<year>/acs/acs5/variables.html):
# - B01001_001E: total population (all ages, all sexes)
# - 18-24: M = B01001_007E..B01001_010E; W = B01001_031E..B01001_034E
#   Subgroups: 18-19, 20, 21, 22-24 (last is single bracket "22 to 24 years")
# - B15003_001E: total 25+ (universe for attainment)
# - Bachelor's or higher: B15003_022E (Bachelor's), B15003_023E (Master's),
#   B15003_024E (Professional degree), B15003_025E (Doctorate)
_VARS_TOTAL_POP = ['B01001_001E']
_VARS_18_24_M = ['B01001_007E', 'B01001_008E', 'B01001_009E', 'B01001_010E']
_VARS_18_24_W = ['B01001_031E', 'B01001_032E', 'B01001_033E', 'B01001_034E']
_VARS_25PLUS_TOTAL = ['B15003_001E']
_VARS_BACHELORS_PLUS = ['B15003_022E', 'B15003_023E', 'B15003_024E', 'B15003_025E']

_ALL_VARS = (
    _VARS_TOTAL_POP
    + _VARS_18_24_M
    + _VARS_18_24_W
    + _VARS_25PLUS_TOTAL
    + _VARS_BACHELORS_PLUS
)


def _read_api_key(env_file: Path = DEFAULT_ENV_FILE) -> str:
    """Read CENSUS_API_KEY from .env, raising a clear error if missing."""
    key = os.environ.get('CENSUS_API_KEY')
    if key:
        return key
    if not env_file.exists():
        raise RuntimeError(
            f'CENSUS_API_KEY not set and {env_file} not found. '
            f'Copy .env.example to .env and fill in your API key.'
        )
    for line in env_file.read_text().splitlines():
        if line.strip().startswith('CENSUS_API_KEY='):
            value = line.split('=', 1)[1].strip()
            if value:
                return value
    raise RuntimeError(
        f'CENSUS_API_KEY is blank in {env_file}. '
        f'Get a free key at https://api.census.gov/data/key_signup.html'
    )


def _query_url(year: int, survey: str, variables: list[str], geo: str, key: Optional[str] = None) -> str:
    params = {
        'get': 'NAME,' + ','.join(variables),
        'for': geo,
    }
    if key:
        params['key'] = key
    return f'https://api.census.gov/data/{year}/acs/{survey}?{urllib.parse.urlencode(params)}'


def bundled_path(year: int, survey: str, cache_dir: Path) -> Path:
    """Where a year's state-level response is stored."""
    return Path(cache_dir) / f'{survey}_{year}_state.json'


def latest_bundled_year(cache_dir: Path = DEFAULT_CACHE_DIR, survey: str = DEFAULT_SURVEY) -> int:
    """Newest year with a bundled <survey>_<YEAR>_state.json file."""
    years = []
    for entry in Path(cache_dir).glob(f'{survey}_*_state.json'):
        m = re.fullmatch(rf'{survey}_(\d{{4}})_state\.json', entry.name)
        if m:
            years.append(int(m.group(1)))
    if not years:
        raise FileNotFoundError(f'no {survey}_<YEAR>_state.json in {cache_dir}')
    return max(years)


def vintage_label(year: int, survey: str = DEFAULT_SURVEY) -> str:
    """'Census ACS 5-year 2020-2024' for acs5/2024; 'Census ACS 1-year 2024' for acs1."""
    if survey == 'acs5':
        return f'Census ACS 5-year {year - 4}-{year}'
    return f'Census ACS 1-year {year}'


def _fetch_and_store(year: int, survey: str, cache_dir: Path, env_file: Path) -> list:
    """Fetch one year from the API and store it as the bundled file."""
    key = _read_api_key(env_file)
    url = _query_url(year=year, survey=survey, variables=_ALL_VARS, geo='state:*', key=key)
    with urllib.request.urlopen(url, timeout=30) as resp:
        data = json.loads(resp.read())
    Path(cache_dir).mkdir(parents=True, exist_ok=True)
    bundled_path(year, survey, cache_dir).write_text(json.dumps(data))
    return data


def load_census(
    *,
    year: Optional[int] = None,
    survey: str = DEFAULT_SURVEY,
    states: Optional[list[str]] = None,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    env_file: Path = DEFAULT_ENV_FILE,
) -> pd.DataFrame:
    """
    Load Census ACS demographic data for all states (or a filtered subset).

    Args:
        year: last year of the ACS window. None (default) = newest bundled year.
        survey: 'acs5' (default; 5-year ACS) or 'acs1' (1-year, larger geos only).
        states: Optional list of 2-letter state codes to filter (e.g., ['CA', 'NY']).
                If None, returns all 50 states + DC + PR.
        cache_dir: Where the bundled responses live.
        env_file: Where to find CENSUS_API_KEY (only used to fetch a new year).

    Returns the schema documented in the module docstring.
    """
    if year is None:
        year = latest_bundled_year(cache_dir, survey)
    stored = bundled_path(year, survey, cache_dir)
    if stored.exists():
        data = json.loads(stored.read_text())
    else:
        data = _fetch_and_store(year, survey, cache_dir, env_file)

    headers, *rows = data
    missing = [v for v in ['NAME', 'state'] + list(_ALL_VARS) if v not in headers]
    if missing:
        raise ValueError(
            f'Census: {stored.name} is missing expected variables {missing}. '
            f'Headers found: {headers}'
        )
    df = pd.DataFrame(rows, columns=headers)

    # Map FIPS → abbr / name. The API returns 'NAME' = state name and 'state' = FIPS.
    df['state_fips'] = df['state']
    df['state_name'] = df['NAME']
    df['state_abbr'] = df['state_fips'].map(_FIPS_TO_ABBR).fillna('')

    # Cast counts to int (missing/negative codes in ACS appear as small negatives).
    for col in _ALL_VARS:
        df[col] = pd.to_numeric(df[col], errors='coerce').fillna(0).astype(int)
        # Census uses negative codes for "not available"; treat as 0 for sums.
        df.loc[df[col] < 0, col] = 0

    df['pop_total'] = df[_VARS_TOTAL_POP].sum(axis=1)
    df['pop_18_24'] = df[_VARS_18_24_M + _VARS_18_24_W].sum(axis=1)
    df['pop_25plus'] = df[_VARS_25PLUS_TOTAL].sum(axis=1)
    df['bachelors_or_higher'] = df[_VARS_BACHELORS_PLUS].sum(axis=1)
    df['bachelors_or_higher_pct'] = df.apply(
        lambda r: (r['bachelors_or_higher'] / r['pop_25plus']) if r['pop_25plus'] else float('nan'),
        axis=1,
    )

    df['survey'] = survey
    df['year'] = year
    df['vintage'] = vintage_label(year, survey)

    keep = [
        'state_fips', 'state_name', 'state_abbr',
        'pop_total', 'pop_18_24', 'pop_25plus',
        'bachelors_or_higher', 'bachelors_or_higher_pct',
        'survey', 'year', 'vintage',
    ]
    out = df[keep].copy()

    if states:
        wanted = {s.upper() for s in states}
        out = out[out['state_abbr'].isin(wanted)]

    # Drop territories with no postal abbr if user didn't ask for them
    out = out[out['state_abbr'] != '']
    return out.reset_index(drop=True).sort_values('state_abbr').reset_index(drop=True)
