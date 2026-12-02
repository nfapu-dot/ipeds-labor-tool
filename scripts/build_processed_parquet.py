"""
Preprocess the raw Completions A CSVs into compact parquet files.

WHY: the raw IPEDS c{year}_a.csv files are large (about 300 MB together) and
parsing them at runtime needs far more memory than reading parquet. Each
parquet here holds exactly the cleaned, first-major, 8-column frame that
loader._load_ca_from_csv() produces, so loader.load_ca() reads it directly.

REVISED VS PROVISIONAL: NCES publishes each year twice. For every year this
script reads the revised file (data/raw/c{year}_a_rv.csv) when it exists and
the provisional file (data/raw/c{year}_a.csv) otherwise, and records which one
it used in data/processed/manifest.json. tests/test_completions_vintage.py
checks that manifest against `provisional_years` in config/years.yaml.

It also writes c{year}_a_major2.parquet: the second-major rows on their own,
used only by the optional second-major view. First and second majors are never
stored in the same file.

WHEN TO RE-RUN: after dropping new or revised raw files into data/raw/ or
changing the year list in config/years.yaml. Commit the regenerated
data/processed/ files.

USAGE:  python3 scripts/build_processed_parquet.py
"""
from __future__ import annotations

import datetime
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))

from loader import _load_ca_from_csv, find_ca_source, load_years_config  # noqa: E402

RAW_DIR = ROOT / 'data' / 'raw'
OUT_DIR = ROOT / 'data' / 'processed'
MANIFEST = OUT_DIR / 'manifest.json'


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    years = load_years_config(ROOT / 'config' / 'years.yaml')['years']
    print(f'Preprocessing Completions A for years: {years}')
    manifest = {
        'built': datetime.date.today().isoformat(),
        'note': 'Which NCES release each year was built from. Written by '
                'scripts/build_processed_parquet.py; do not edit by hand.',
        'years': {},
    }
    for year in years:
        path, release = find_ca_source(year, RAW_DIR)
        df = _load_ca_from_csv(year, RAW_DIR)
        out_path = OUT_DIR / f'c{year}_a.parquet'
        df.to_parquet(out_path, index=False)
        second = _load_ca_from_csv(year, RAW_DIR, majornum=2)
        second.to_parquet(OUT_DIR / f'c{year}_a_major2.parquet', index=False)
        manifest['years'][str(year)] = {
            'source_file': path.name,
            'release': release,
            'first_major_rows': int(len(df)),
            'first_major_awards': int(df['CTOTALT'].sum()),
            'second_major_rows': int(len(second)),
        }
        size_mb = out_path.stat().st_size / 1e6
        print(f'  {year}: {path.name} ({release})  {len(df):,} rows  {size_mb:.1f} MB'
              f'  + {len(second):,} second-major rows')
    MANIFEST.write_text(json.dumps(manifest, indent=2) + '\n')
    provisional = [int(y) for y, m in manifest['years'].items() if m['release'] == 'provisional']
    print(f'Provisional years: {provisional}  (config/years.yaml provisional_years must match)')
    print('Done. Commit data/processed/.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
