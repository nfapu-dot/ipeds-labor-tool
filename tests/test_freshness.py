"""
tests/test_freshness.py — the freshness check's parsing and comparison rules.

No network: the page snippets below are the shapes the publishers' pages had
on 1 Dec 2026, and a fake fetcher stands in for the internet.
"""
from __future__ import annotations

import io
import json
import sys
import urllib.error
import zipfile

from _helpers import PROJECT_ROOT, run_all

sys.path.insert(0, str(PROJECT_ROOT / 'scripts'))
import check_freshness as cf  # noqa: E402

OEWS_HTML = '''<a href="/oes/special-requests/oesm24nat.zip">XLSX</a>
<a href="/oes/special-requests/oesm25nat.zip">XLSX</a> <a href="/oes/special-requests/oesm25st.zip">XLSX</a>'''
PROJ_HTML = '<h4>Table 1.2 Occupational projections, 2025–35, and worker characteristics, 2025</h4>'
EDD_HTML = '''<a href="/file/occproj/cal$occproj2024-2034.xlsx">2024-2034</a>
<td>Los Angeles County</td><a href="/file/occproj/la$OccProj.xlsx">2023-2033</a>
<a href="/file/occproj/oran$OccProj.xlsx"><span>2023-2033</span></a>
<a href="/file/occproj/rive$OccProj.xlsx">2023-2033</a><a href="/file/occproj/sand$OccProj.xlsx">2023-2033</a>'''


def _zip(names) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        for n in names:
            z.writestr(n, 'x')
    return buf.getvalue()


def _bundled(**over) -> dict:
    base = {
        'nces_years': {2024: 'revised', 2025: 'provisional'},
        'oews': 2025, 'projections': (2025, 2035), 'edd': (2024, 2034),
        'edd_regional': {'la': (2023, 2033), 'oran': (2023, 2033), 'rive': (2023, 2033), 'sand': (2023, 2033)},
        'census': 2024,
    }
    base.update(over)
    return base


def _fetcher(pages: dict):
    def fetch(url: str) -> bytes:
        for key, value in pages.items():
            if key in url:
                if isinstance(value, int):
                    raise urllib.error.HTTPError(url, value, 'x', None, None)
                return value if isinstance(value, bytes) else value.encode()
        raise urllib.error.HTTPError(url, 404, 'Not Found', None, None)
    return fetch


def _pages(**over) -> dict:
    pages = {
        'C2026_A.zip': 404,
        'C2025_A.zip': _zip(['c2025_a.csv']),
        'oes/tables.htm': OEWS_HTML,
        'occupational-projections': PROJ_HTML,
        'employment-projections.html': EDD_HTML,
        '/data/2025/acs/acs5.json': 404,
    }
    pages.update(over)
    return pages


def test_page_parsers() -> None:
    assert cf.parse_oews_latest(OEWS_HTML) == 2025
    assert cf.parse_projections_latest(PROJ_HTML) == (2025, 2035)
    assert cf.parse_projections_latest('Occupational projections, 2031-2041') == (2031, 2041)
    assert cf.parse_edd_statewide(EDD_HTML) == (2024, 2034)
    assert cf.parse_edd_regional(EDD_HTML) == {
        'la': (2023, 2033), 'oran': (2023, 2033), 'rive': (2023, 2033), 'sand': (2023, 2033)}
    assert cf.parse_oews_latest('<html>redesigned page</html>') is None


def test_revised_file_detection() -> None:
    assert cf.zip_has_revised(_zip(['c2024_a.csv', 'c2024_a_rv.csv'])) is True
    assert cf.zip_has_revised(_zip(['C2023_a.csv', 'C2023_a_RV.csv'])) is True
    assert cf.zip_has_revised(_zip(['c2025_a.csv'])) is False


def test_everything_current() -> None:
    rows = cf.run_checks(_bundled(), _fetcher(_pages()), confirmed=[])
    result = cf.summarize(rows)
    assert result['all_current'] is True, [(r['source'], r['current'], r['note']) for r in rows]
    assert not result['newer_available'] and not result['not_checked']


def test_each_newer_release_is_flagged() -> None:
    cases = {
        'BLS OEWS (May release)': _pages(**{'oes/tables.htm': OEWS_HTML.replace('oesm25', 'oesm26')}),
        'BLS Employment Projections': _pages(**{'occupational-projections': PROJ_HTML.replace('2025–35', '2026–36')}),
        'CA EDD statewide projections': _pages(**{'employment-projections.html': EDD_HTML.replace('2024-2034', '2025-2035')}),
        'CA EDD Los Angeles County': _pages(**{'employment-projections.html': EDD_HTML.replace(
            'la$OccProj.xlsx">2023-2033', 'la$OccProj.xlsx">2024-2034')}),
        'Census ACS 5-year': _pages(**{'/data/2025/acs/acs5.json': '[]'}),
        'NCES Completions (newest year)': _pages(**{'C2026_A.zip': _zip(['c2026_a.csv'])}),
        'NCES Completions 2025 (revised file)': _pages(**{'C2025_A.zip': _zip(['c2025_a.csv', 'c2025_a_rv.csv'])}),
    }
    for source, pages in cases.items():
        result = cf.summarize(cf.run_checks(_bundled(), _fetcher(pages), confirmed=[]))
        assert result['newer_available'] == [source], (source, result['newer_available'])
        assert result['all_current'] is False


def test_blocked_page_is_not_reported_as_current() -> None:
    pages = _pages(**{'oes/tables.htm': 403, 'occupational-projections': 403})
    result = cf.summarize(cf.run_checks(_bundled(), _fetcher(pages), confirmed=[]))
    assert result['all_current'] is False
    assert result['not_checked'] == ['BLS OEWS (May release)', 'BLS Employment Projections']
    # A hand check, recorded with --confirm, completes the picture.
    rows = cf.run_checks(_bundled(), _fetcher(pages), confirmed=['oews', 'projections'])
    result = cf.summarize(rows)
    assert result['all_current'] is True
    assert {r['method'] for r in rows if r['key'] in ('oews', 'projections')} == {'checked by hand'}


def test_confirm_cannot_hide_a_newer_release() -> None:
    pages = _pages(**{'oes/tables.htm': OEWS_HTML.replace('oesm25', 'oesm26')})
    result = cf.summarize(cf.run_checks(_bundled(), _fetcher(pages), confirmed=['oews']))
    assert result['newer_available'] == ['BLS OEWS (May release)']


def test_bundled_releases_read_from_the_files() -> None:
    b = cf.bundled_releases()
    assert b['oews'] >= 2025 and b['census'] >= 2024
    assert b['projections'][1] - b['projections'][0] == 10
    assert b['edd'][1] - b['edd'][0] == 10
    assert set(b['nces_years'].values()) <= {'revised', 'provisional'}


def test_footer_reads_the_check_result() -> None:
    """The footer's claim must come from freshness.json, in both directions."""
    import tempfile
    from pathlib import Path
    from labor import vintages
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / vintages.FRESHNESS_FILE
        target.parent.mkdir(parents=True)
        target.write_text(json.dumps({'checked': '2031-03-04', 'all_current': True}))
        assert vintages.load_freshness(Path(tmp)) == {'checked': '2031-03-04', 'all_current': True}
        assert vintages.load_freshness(Path(tmp) / 'missing') == {}


if __name__ == '__main__':
    sys.exit(run_all(globals()))
