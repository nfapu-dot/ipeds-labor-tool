"""
scripts/fetch_census.py — add a new Census ACS 5-year release to the tool.

Fetches state population figures for one ACS year from the Census API and
stores them as data/raw_labor/census/acs5_<YEAR>_state.json. The tool then
uses the newest year on disk; nothing else needs editing.

<YEAR> is the last year of the 5-year window: 2025 means ACS 2021-2025.

Needs CENSUS_API_KEY in .env (free: https://api.census.gov/data/key_signup.html).
The key is read, never printed.

Usage:
    python3 scripts/fetch_census.py 2025
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))

from labor.loaders import census  # noqa: E402

CACHE_DIR = ROOT / 'data' / 'raw_labor' / 'census'


def main(argv=None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1 or not args[0].isdigit():
        print(__doc__)
        return 2
    year = int(args[0])
    target = census.bundled_path(year, 'acs5', CACHE_DIR)
    if target.exists():
        print(f'{target.name} is already here. Delete it first to fetch again.')
        return 0
    try:
        df = census.load_census(year=year, cache_dir=CACHE_DIR)
    except Exception as e:  # noqa: BLE001 — never echo the request URL (it carries the key)
        print(f'Could not fetch ACS {year}: {type(e).__name__}. '
              f'Check that the release exists and CENSUS_API_KEY is set in .env.', file=sys.stderr)
        return 1
    ca = df[df['state_abbr'] == 'CA'].iloc[0]
    print(f'Saved {target.name}: {len(df)} states. {df["vintage"].iloc[0]}. '
          f'California population {int(ca["pop_total"]):,}.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
