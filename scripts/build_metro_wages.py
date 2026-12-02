"""
scripts/build_metro_wages.py — BLS OEWS wages for the metro areas in config/metros.yaml.

The BLS metropolitan workbook (MSA_M<YYYY>_dl.xlsx, inside oesm<YY>ma.zip from
https://www.bls.gov/oes/tables.htm) is about 30 MB and covers every metro area
in the country. This keeps only the areas the tool uses and writes
data/raw_labor/oews/metro_M<YYYY>.parquet (well under 1 MB). The release year
comes from the workbook's file name.

USAGE
    python3 scripts/build_metro_wages.py "<path to MSA_M2025_dl.xlsx>"
"""
from __future__ import annotations

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))

from labor.loaders import oews  # noqa: E402

OUT_DIR = ROOT / 'data' / 'raw_labor' / 'oews'


def main(argv=None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print(__doc__)
        return 2
    workbook = Path(args[0])
    metros = yaml.safe_load((ROOT / 'config' / 'metros.yaml').read_text())['metros']
    codes = sorted({str(m['oews_area']) for m in metros})
    df = oews.normalize_metro_workbook(workbook, codes)
    found = sorted(df['AREA'].unique())
    missing = [c for c in codes if c not in found]
    if missing:
        print(f'Area codes not found in {workbook.name}: {missing}', file=sys.stderr)
        return 1
    year = oews.vintage_from_path(workbook).split()[-1]
    out = OUT_DIR / f'metro_M{year}.parquet'
    df.to_parquet(out, index=False)
    print(f'Wrote {out.relative_to(ROOT)}: {len(df):,} rows, {oews.vintage_from_path(workbook)}')
    for code, title in df[['AREA', 'AREA_TITLE']].drop_duplicates().itertuples(index=False):
        print(f'  {code}  {title}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
