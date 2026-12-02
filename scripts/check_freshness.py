"""
scripts/check_freshness.py — are the bundled data files still the latest releases?

Compares the release the tool has on disk with the publisher's release page
for each source, prints a table, and writes data/raw_labor/freshness.json. The
report footer reads that file: it says "latest release available when last
checked on <date>" only when this script found every source current.

Sources checked:

    NCES IPEDS Completions   new year posted? revised file posted for a year still provisional here?
    BLS OEWS                 newest "May <year>" on the tables page
    BLS Projections          projection window on Table 1.2
    CA EDD statewide         projection window of the statewide occupational file
    CA EDD regional          windows of the four Southern California regional files
    Census ACS 5-year        does the next year's API endpoint exist?

Nothing is downloaded into the project and nothing is changed except
freshness.json. To update a source, see "Annual data refresh" in README.md.

BLS note: bls.gov refuses requests from scripts that do not identify a
contact. Put BLS_CONTACT_EMAIL=you@example.edu in .env and the script will
identify itself the way BLS asks. Without it the two BLS rows show
"check by hand"; open the page, and if the bundled release is still the
newest, record that with --confirm:

    python3 scripts/check_freshness.py --confirm oews projections

Usage:
    python3 scripts/check_freshness.py
    python3 scripts/check_freshness.py --confirm oews projections
    python3 scripts/check_freshness.py --offline      # show bundled releases only; write nothing

Exit code: 0 all current · 1 a newer release exists · 2 something could not be checked
"""
from __future__ import annotations

import argparse
import datetime
import io
import json
import os
import re
import sys
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))

RAW_LABOR = ROOT / 'data' / 'raw_labor'
FRESHNESS_FILE = RAW_LABOR / 'freshness.json'

URLS = {
    'nces': 'https://nces.ed.gov/ipeds/datacenter/DataFiles.aspx',
    'nces_file': 'https://nces.ed.gov/ipeds/complete-data-files/C{year}_A.zip',
    'oews': 'https://www.bls.gov/oes/tables.htm',
    'projections': 'https://www.bls.gov/emp/tables/occupational-projections-and-characteristics.htm',
    'edd': 'https://labormarketinfo.edd.ca.gov/data/employment-projections.html',
    'census': 'https://api.census.gov/data/{year}/acs/acs5.json',
}

# EDD regional files used by the metro layer: file code → region name.
EDD_REGIONS = {
    'la': 'Los Angeles County',
    'oran': 'Orange County',
    'rive': 'Inland Empire (Riverside-San Bernardino)',
    'sand': 'San Diego County',
}

Fetcher = Callable[[str], bytes]


# ---------------------------------------------------------------------------
# Parsing — pure functions, tested without the network
# ---------------------------------------------------------------------------

def parse_oews_latest(html: str) -> Optional[int]:
    """Newest OEWS year linked on the BLS tables page (oesm25nat.zip → 2025)."""
    years = [2000 + int(y) for y in re.findall(r'oesm(\d{2})nat\.zip', html)]
    return max(years) if years else None


def parse_projections_latest(html: str) -> Optional[Tuple[int, int]]:
    """Projection window named on BLS Table 1.2 ('projections, 2025–35' → (2025, 2035))."""
    spans = re.findall(r'[Oo]ccupational projections,\s*(\d{4})\s*(?:–|-|&ndash;|&#8211;)\s*(\d{2,4})', html)
    out = []
    for base, target in spans:
        b = int(base)
        t = int(target) if len(target) == 4 else (b // 100) * 100 + int(target)
        out.append((b, t))
    return max(out) if out else None


def parse_edd_statewide(html: str) -> Optional[Tuple[int, int]]:
    """Window of the statewide occupational file linked on the EDD page."""
    spans = [(int(a), int(b)) for a, b in re.findall(r'cal\$occproj(\d{4})-(\d{4})\.xlsx', html)]
    return max(spans) if spans else None


def parse_edd_regional(html: str) -> Dict[str, Optional[Tuple[int, int]]]:
    """Window shown beside each regional occupational file link."""
    out: Dict[str, Optional[Tuple[int, int]]] = {}
    for code in EDD_REGIONS:
        m = re.search(
            re.escape(f'{code}$OccProj') + r'[^"\']*\.xlsx["\'][^>]*>\s*(?:<[^>]+>\s*)*(\d{4})-(\d{4})',
            html, flags=re.IGNORECASE,
        )
        out[code] = (int(m.group(1)), int(m.group(2))) if m else None
    return out


def span_from_name(name: str) -> Optional[Tuple[int, int]]:
    m = re.search(r'(\d{4})-(\d{4})', name)
    return (int(m.group(1)), int(m.group(2))) if m else None


def zip_has_revised(zip_bytes: bytes) -> bool:
    """True when an NCES completions zip contains a revised (_rv) file."""
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
        return any(n.lower().endswith('_rv.csv') for n in z.namelist())


def verdict(bundled, latest) -> Optional[bool]:
    """True = current, False = newer exists, None = could not tell."""
    if bundled is None or latest is None:
        return None
    return bundled >= latest


# ---------------------------------------------------------------------------
# Bundled releases — read from the files, same as the loaders do
# ---------------------------------------------------------------------------

def bundled_releases() -> dict:
    from labor.loaders import census, edd, oews, projections
    manifest = json.loads((ROOT / 'data' / 'processed' / 'manifest.json').read_text())
    oews_paths = oews.OEWSPaths.from_dir(RAW_LABOR)
    regional_dir = RAW_LABOR / 'edd' / 'regional'
    regional = {}
    for code in EDD_REGIONS:
        hits = sorted(regional_dir.glob(f'{code}_occ_projections_*.xlsx')) if regional_dir.exists() else []
        regional[code] = span_from_name(hits[-1].name) if hits else None
    return {
        'nces_years': {int(y): m['release'] for y, m in manifest['years'].items()},
        'oews': int(oews.vintage_from_path(oews_paths.national).split()[-1]),
        'projections': span_from_name(projections.latest_projections_path(RAW_LABOR / 'projections').name),
        'edd': span_from_name(edd.latest_edd_path(RAW_LABOR / 'edd').name),
        'edd_regional': regional,
        'census': census.latest_bundled_year(RAW_LABOR / 'census'),
    }


# ---------------------------------------------------------------------------
# Network
# ---------------------------------------------------------------------------

def _contact_email() -> str:
    value = os.environ.get('BLS_CONTACT_EMAIL', '')
    env = ROOT / '.env'
    if not value and env.exists():
        for line in env.read_text().splitlines():
            if line.strip().startswith('BLS_CONTACT_EMAIL='):
                value = line.split('=', 1)[1].strip()
    return value


def make_fetcher() -> Fetcher:
    contact = _contact_email()
    agent = 'IPEDS-Labor-Tool-freshness-check/1.0' + (f' ({contact})' if contact else '')

    def fetch(url: str) -> bytes:
        req = urllib.request.Request(url, headers={'User-Agent': agent})
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.read()
    return fetch


def _try(fetch: Fetcher, url: str) -> Tuple[Optional[bytes], str]:
    try:
        return fetch(url), ''
    except urllib.error.HTTPError as e:
        return None, f'HTTP {e.code}'
    except Exception as e:  # noqa: BLE001
        return None, type(e).__name__


def _fmt(value) -> str:
    if value is None:
        return 'unknown'
    if isinstance(value, tuple):
        return f'{value[0]}-{value[1]}'
    return str(value)


# ---------------------------------------------------------------------------
# The checks
# ---------------------------------------------------------------------------

def run_checks(bundled: dict, fetch: Fetcher, confirmed: List[str]) -> List[dict]:
    rows: List[dict] = []

    def add(key, name, have, latest, url, note=''):
        current = verdict(have, latest)
        method = 'automatic'
        if current is None and key in confirmed:
            current, method, latest = True, 'checked by hand', have
        rows.append({
            'key': key, 'source': name, 'bundled': _fmt(have), 'latest': _fmt(latest),
            'current': current, 'method': method, 'url': url, 'note': note,
        })

    # NCES — a new collection year, or a revised file for a year still provisional here.
    years = bundled['nces_years']
    newest = max(years)
    body, err = _try(fetch, URLS['nces_file'].format(year=newest + 1))
    if body is not None:
        add('nces_new_year', 'NCES Completions (newest year)', newest, newest + 1, URLS['nces'],
            f'C{newest + 1}_A is posted')
    elif err == 'HTTP 404':
        add('nces_new_year', 'NCES Completions (newest year)', newest, newest, URLS['nces'])
    else:
        add('nces_new_year', 'NCES Completions (newest year)', newest, None, URLS['nces'], err)
    for year in sorted(y for y, release in years.items() if release == 'provisional'):
        body, err = _try(fetch, URLS['nces_file'].format(year=year))
        if body is None:
            add(f'nces_revised_{year}', f'NCES Completions {year} (revised file)', 'provisional', None,
                URLS['nces'], err)
        else:
            revised = zip_has_revised(body)
            rows.append({
                'key': f'nces_revised_{year}', 'source': f'NCES Completions {year} (revised file)',
                'bundled': 'provisional', 'latest': 'revised' if revised else 'provisional',
                'current': not revised, 'method': 'automatic', 'url': URLS['nces'],
                'note': 'revised file is posted — rebuild' if revised else '',
            })

    # BLS OEWS
    body, err = _try(fetch, URLS['oews'])
    add('oews', 'BLS OEWS (May release)', bundled['oews'],
        parse_oews_latest(body.decode('utf-8', 'ignore')) if body else None, URLS['oews'], err)

    # BLS Projections
    body, err = _try(fetch, URLS['projections'])
    add('projections', 'BLS Employment Projections', bundled['projections'],
        parse_projections_latest(body.decode('utf-8', 'ignore')) if body else None, URLS['projections'], err)

    # CA EDD
    body, err = _try(fetch, URLS['edd'])
    html = body.decode('utf-8', 'ignore') if body else ''
    add('edd', 'CA EDD statewide projections', bundled['edd'],
        parse_edd_statewide(html) if body else None, URLS['edd'], err)
    regional_latest = parse_edd_regional(html) if body else {}
    for code, name in EDD_REGIONS.items():
        have = bundled['edd_regional'].get(code)
        if have is None:
            continue  # regional layer not installed
        add(f'edd_{code}', f'CA EDD {name}', have, regional_latest.get(code), URLS['edd'], err)

    # Census ACS 5-year — does next year's endpoint exist?
    year = bundled['census']
    body, err = _try(fetch, URLS['census'].format(year=year + 1))
    if body is not None:
        add('census', 'Census ACS 5-year', year, year + 1, URLS['census'].format(year=year + 1))
    elif err == 'HTTP 404':
        add('census', 'Census ACS 5-year', year, year, URLS['census'].format(year=year))
    else:
        add('census', 'Census ACS 5-year', year, None, URLS['census'].format(year=year), err)
    return rows


def summarize(rows: List[dict]) -> dict:
    return {
        'checked': datetime.date.today().isoformat(),
        'all_current': all(r['current'] is True for r in rows),
        'newer_available': [r['source'] for r in rows if r['current'] is False],
        'not_checked': [r['source'] for r in rows if r['current'] is None],
        'sources': rows,
    }


def print_table(rows: List[dict]) -> None:
    status = {True: 'current', False: 'NEWER RELEASE', None: 'check by hand'}
    print(f"{'Source':<44}{'Bundled':<14}{'Latest':<14}Status")
    for r in rows:
        line = f"{r['source']:<44}{r['bundled']:<14}{r['latest']:<14}{status[r['current']]}"
        if r['method'] != 'automatic':
            line += f" ({r['method']})"
        if r['note']:
            line += f"  [{r['note']}]"
        print(line)
        if r['current'] is not True:
            print(f"    {r['url']}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='Compare bundled data releases with the publishers.')
    parser.add_argument('--confirm', nargs='+', default=[], metavar='KEY',
                        help='sources you checked by hand and found current (e.g. oews projections)')
    parser.add_argument('--offline', action='store_true', help='show bundled releases only; write nothing')
    args = parser.parse_args(argv)

    bundled = bundled_releases()
    if args.offline:
        for key, value in bundled.items():
            print(f'{key:<14} {value}')
        return 0

    rows = run_checks(bundled, make_fetcher(), args.confirm)
    print_table(rows)
    result = summarize(rows)
    FRESHNESS_FILE.write_text(json.dumps(result, indent=2) + '\n')
    print(f'\nWrote {FRESHNESS_FILE.relative_to(ROOT)}')
    if result['newer_available']:
        print('Newer releases exist for: ' + '; '.join(result['newer_available']))
        return 1
    if result['not_checked']:
        print('Could not check: ' + '; '.join(result['not_checked']))
        return 2
    print('Every source is the latest release.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
