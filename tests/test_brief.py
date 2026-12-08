"""
tests/test_brief.py — the one-page Word program brief.
"""
from __future__ import annotations

import datetime
import io
import re
import sys

from docx import Document

from _helpers import PROJECT_ROOT, run_all

from joiner import build_institution_metadata  # noqa: E402
from loader import load_hd, load_years_config  # noqa: E402
from reports import brief, combine  # noqa: E402

_CACHE: dict = {}
PREPARED = datetime.date(2031, 3, 4)


def _dataset(cips=('51.2308',), **kw) -> dict:
    key = (tuple(cips), tuple(sorted(kw.items())))
    if key not in _CACHE:
        if 'sources' not in _CACHE:
            _CACHE['sources'] = combine.load_labor_sources(PROJECT_ROOT)
            years = load_years_config(PROJECT_ROOT / 'config' / 'years.yaml')['years']
            _CACHE['meta'] = build_institution_metadata(
                {y: load_hd(y, PROJECT_ROOT / 'data' / 'raw') for y in years})
        meta = _CACHE['meta']
        unitids = sorted(int(u) for u in meta[meta['STABBR'] == 'CA']['UNITID'].dropna())
        _CACHE[key] = combine.build_combined_dataset(
            unitids=unitids, cip_codes=list(cips), states=['CA'], project_root=PROJECT_ROOT,
            labor_sources=_CACHE['sources'], label='CA', **kw)
    return _CACHE[key]


def _doc(cips=('51.2308',), **kw) -> Document:
    return Document(io.BytesIO(brief.brief_bytes(_dataset(cips, **kw), scope='California', prepared=PREPARED)))


def _text(doc: Document) -> str:
    """All text in the document body, in order, including table cells."""
    chunks = [p.text for p in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                chunks.extend(p.text for p in cell.paragraphs)
    return '\n'.join(chunks)


def _page_breaks(doc: Document) -> int:
    return doc.element.xml.count('w:br w:type="page"')


def test_brief_carries_the_reports_own_figures() -> None:
    ds = _dataset()
    facts = brief.program_facts(ds, '51.2308')
    text = _text(_doc())
    assert 'Physical Therapy/Therapist' in text and 'CIP 51.2308' in text
    assert f"{facts['selected'][-1]:,.0f}" in text and f"{facts['national'][-1]:,.0f}" in text
    assert f"${facts['wage']:,.0f}" in text
    assert f"{facts['openings']:,.0f}" in text
    assert 'Physical therapists' in text and 'Doctoral or professional degree' in text
    assert 'Program Brief' in text and '4 March 2031' in text


def test_facts_agree_with_the_summary_numbers() -> None:
    from reports import summary
    ds = _dataset()
    facts = brief.program_facts(ds, '51.2308')
    head = summary.headline(ds)
    assert facts['selected'][-1] == head['selected']['completions']
    assert abs(facts['national_change'] - head['national']['change']) < 1e-12
    labor = summary.labor_headline(ds)
    assert facts['openings'] == labor['state']['Annual Openings']
    assert facts['projection_geo'] == 'California' and facts['wage_geo'] == 'California'


def test_one_page_per_program() -> None:
    assert _page_breaks(_doc()) == 0
    doc = _doc(cips=('51.2308', '51.3801', '52.0201'))
    assert _page_breaks(doc) == 2
    text = _text(doc)
    for title in ('Physical Therapy/Therapist', 'Registered Nursing/Registered Nurse', 'Business Administration'):
        assert title in text, title


def test_page_is_sized_to_fit_one_sheet() -> None:
    """Structural limits that keep a program to one letter page."""
    doc = _doc(cips=('52.0201',))   # a program with many linked occupations
    section = doc.sections[0]
    assert round(section.page_width.inches, 1) == 8.5 and round(section.page_height.inches, 1) == 11.0
    occupation_tables = [t for t in doc.tables if t.rows[0].cells[0].text == 'Occupation']
    assert len(occupation_tables) == 1
    assert len(occupation_tables[0].rows) <= brief.MAX_OCCUPATIONS + 1
    assert 'further linked occupations are listed in the workbook' in _text(doc)
    assert len(doc.inline_shapes) <= 2   # logo (when present) and one chart


def test_headings_are_title_case_topic_names() -> None:
    doc = _doc()
    headings = set()
    for p in list(doc.paragraphs) + [p for t in doc.tables for r in t.rows for c in r.cells for p in c.paragraphs]:
        if p.runs and p.runs[0].font.bold and p.runs[0].font.size and p.runs[0].font.size.pt == 11 \
                and str(p.runs[0].font.color.rgb) == brief.BRICK_RED:
            headings.add(p.text)
    assert {'Linked Occupations', 'Position Against the Average Program',
            'Completions Compared with Openings', 'Southern California Metro Areas'} <= headings, headings
    small = {'the', 'of', 'with', 'and', 'in', 'to', 'a'}
    for h in headings:
        assert not h.endswith(('.', ':')), h
        for word in re.findall(r"[A-Za-z']+", h):
            assert word[0].isupper() or word.lower() in small, f'not title case: {h!r}'


def test_brand_colors_only() -> None:
    xml = _doc().element.xml
    used = set(re.findall(r'w:(?:color w:val|fill)="([0-9A-Fa-f]{6})"', xml))
    allowed = {brief.BRICK_RED, brief.BLACK, brief.DARK_GRAY, brief.LIGHT_GRAY, brief.BONE_WHITE, brief.WHITE}
    assert used <= allowed, f'off-palette colors: {used - allowed}'
    assert brief.BRICK_RED in used


def test_no_version_or_process_language() -> None:
    text = _text(_doc())
    for pattern in (r'\bv[12]\b', r'\bPhase \d', r'\bSPEC\b', r'legacy', r'employment_weighted', r'\bTODO\b'):
        assert not re.search(pattern, text, flags=re.IGNORECASE), pattern


def test_source_note_names_the_loaded_releases() -> None:
    ds = _dataset()
    note = brief.source_note(ds, brief.program_facts(ds, '51.2308'))
    v = ds['vintage']
    for key in ('completions', 'oews_label', 'projections', 'edd', 'edd_regional'):
        assert v[key] in note, key
    assert note in _text(_doc())


def test_source_note_describes_one_counted_occupation_plainly() -> None:
    """With one occupation counted nothing is averaged or summed, and the note must say so."""
    ds = _dataset(soc_include=('29-1123',))
    note = brief.source_note(ds, brief.program_facts(ds, '51.2308'))
    assert 'those of the one occupation counted, physical therapists' in note
    assert 'average' not in note and 'summed' not in note and 'combined' not in note
    assert note in _text(_doc(soc_include=('29-1123',)))
    # Two occupations counted: the summed-and-combined wording still applies.
    both = brief.source_note(_dataset(), brief.program_facts(_dataset(), '51.2308'))
    assert 'summed across the linked occupations counted' in both and 'employment-weighted average' in both


def test_metro_table_and_shared_wage_note_for_california() -> None:
    doc = _doc()
    metro = [t for t in doc.tables if t.rows[0].cells[0].text == 'Metro Area']
    assert len(metro) == 1 and len(metro[0].rows) == 5
    assert 'share one federal wage area' in _text(doc)


def test_award_level_line_and_second_majors() -> None:
    assert 'All Award Levels' in _text(_doc())
    assert "Doctor's degree - professional practice" in _text(_doc(award_levels=(18,)))
    assert brief.award_level_text([5, 7, 17]) == '3 Award Levels'
    assert 'First and Second Majors' in _text(_doc(cips=('45.0601',), second_majors=True))


def test_logo_is_optional() -> None:
    ds = _dataset()
    with_text = brief.build_document(ds, 'California', PREPARED, logo_path=None)
    assert 'AZUSA PACIFIC UNIVERSITY' in _text(with_text)
    assert len(with_text.inline_shapes) == 1   # the chart only


def test_tile_line_gives_the_count_instead_of_a_percentage_on_a_tiny_base() -> None:
    assert brief.change_line(0.119, 1472, 2020) == '+11.9% since 2020'
    assert brief.change_line(float('nan'), 1, 2020) == 'from 1 in 2020'
    assert brief.change_line(float('nan'), 0, 2020) == 'n/a since 2020'
    assert brief.change_line(float('nan'), float('nan'), 2020) == 'n/a since 2020'


def test_brief_on_a_tiny_base_says_why_no_percentage_is_shown() -> None:
    """Every base is 'tiny' when the minimum is raised, so the page can be checked on real data."""
    from reports import summary
    ds = _dataset()
    ordinary = _text(_doc())
    assert summary.SMALL_BASE_NOTE not in ordinary and 'since 2020' in ordinary
    kept = summary.MIN_BASE_FOR_CHANGE
    summary.MIN_BASE_FOR_CHANGE = 10 ** 9
    try:
        facts = brief.program_facts(ds, '51.2308')
        doc = Document(io.BytesIO(brief.brief_bytes(ds, scope='California', prepared=PREPARED)))
    finally:
        summary.MIN_BASE_FOR_CHANGE = kept
    text = _text(doc)
    start = facts['start_year']
    assert f"from {facts['selected'][0]:,.0f} in {start}" in text
    assert f"from {facts['national'][0]:,.0f} in {start}" in text
    assert f'since {start}' not in text
    assert summary.SMALL_BASE_NOTE in text
    assert 'a trend cannot be drawn' in text and len(doc.inline_shapes) <= 1, 'no chart from a tiny base'
    assert _page_breaks(doc) == 0


if __name__ == '__main__':
    sys.exit(run_all(globals()))
