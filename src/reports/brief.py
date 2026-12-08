"""
reports.brief — a one-page Word brief per program, in APU brand style.

    write_brief(dataset, out_path, scope='California')   → writes the .docx
    brief_bytes(dataset, scope='California')             → the same file as bytes
    program_facts(dataset, cip)                          → the figures on one page

`dataset` is what reports.combine.build_combined_dataset returns. One page is
written for each program (CIP) in the report, in the order they appear.

Brand rules applied (APU brand guidelines): Brick Red and Pure Black lead;
grays and Bone White for supporting text and fills; headings in title case
that name the topic; formal, neutral wording. The APU logo is placed in the
header when config/brand/APU_Logo_H_Brick_Black.png is present; otherwise the
university's name is set in type.

Every figure and source year on the page comes from the dataset and its
vintage list — nothing is typed here.
"""
from __future__ import annotations

import datetime
import io
from pathlib import Path
from typing import List, Optional

import pandas as pd
from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

from labor import occupations as labor_occupations
from reports import categories as reports_categories
from reports import summary as reports_summary

# APU brand palette
BRICK_RED = 'A8353A'
BLACK = '000000'
DARK_GRAY = '77787B'
LIGHT_GRAY = 'BCBDC0'
BONE_WHITE = 'EDEBE8'
WHITE = 'FFFFFF'

FONT = 'Calibri'
PROJECT_ROOT = Path(__file__).resolve().parents[2]
LOGO_PATH = PROJECT_ROOT / 'config' / 'brand' / 'APU_Logo_H_Brick_Black.png'

MAX_OCCUPATIONS = 5   # rows in the occupations table; the rest are counted in a note


# ---------------------------------------------------------------------------
# Facts for one program — pure, no Word objects
# ---------------------------------------------------------------------------

def _fmt_int(v) -> str:
    return 'n/a' if v is None or pd.isna(v) else f'{v:,.0f}'


def _fmt_money(v) -> str:
    return 'n/a' if v is None or pd.isna(v) else f'${v:,.0f}'


def _fmt_pct(v, signed: bool = True) -> str:
    if v is None or pd.isna(v):
        return 'n/a'
    return f'{v:+.1%}' if signed else f'{v:.1%}'


def change_line(change: float, first: float, start_year: int) -> str:
    """
    The line under a completions tile: the change since the first year, or the
    first-year count itself when it is too small to carry a percentage.
    """
    if reports_summary.base_too_small(first):
        return f'from {_fmt_int(first)} in {start_year}'
    return f'{_fmt_pct(change)} since {start_year}'


def program_facts(dataset: dict, cip: str) -> dict:
    """Every figure shown on one program's page."""
    cfg = dataset['completions']['years_cfg']
    start, end = cfg['cagr_start_year'], cfg['cagr_end_year']
    years = list(range(start, end + 1))
    state = dataset.get('primary_state', 'US')
    geo = reports_summary.state_name(state)

    wide = dataset['completions']['market_view_wide']
    rows = wide[wide['CIPCODE'] == cip]
    title = str(rows['CIPTitle'].iloc[0]).rstrip('.') if len(rows) and 'CIPTitle' in rows.columns else cip

    def total(prefix: str, year: int) -> float:
        col = f'{prefix}SUM_CTOTALT_{year}'
        return rows[col].sum(min_count=1) if col in rows.columns else float('nan')

    selected = [total('', y) for y in years]
    national = [total('NAT_', y) for y in years]

    def change(series: List[float]) -> float:
        return reports_summary.change_since(series[0], series[-1])

    go = reports_summary.growth_openings_rows(dataset)
    go = go[go['CIP Code'] == cip]
    us = go[go['Geography'] == 'U.S.']
    st = go[go['Geography'] == geo] if state != 'US' else go.iloc[0:0]
    us_row = us.iloc[0].to_dict() if len(us) else None
    st_row = st.iloc[0].to_dict() if len(st) else None
    # Headline labor figures: the state's where it has them, else the U.S.
    wage_row = st_row or us_row
    wage_geo = geo if st_row else 'U.S.'
    has_state_projection = st_row is not None and not pd.isna(st_row['Annual Openings'])
    proj_row = st_row if has_state_projection else us_row
    proj_geo = geo if has_state_projection else 'U.S.'

    occ = dataset.get('occupation_detail', pd.DataFrame())
    occ = occ[occ['CIP Code'] == cip] if not occ.empty else occ
    occ_rows = occ[occ['SOC Code'] != labor_occupations.TOTAL_CODE] if not occ.empty else occ
    if not occ_rows.empty:
        occ_rows = occ_rows.sort_values('Annual Openings (BLS national)', ascending=False, na_position='last')

    cats = dataset.get('growth_categories', pd.DataFrame())
    cats = cats[cats['CIP Code'] == cip] if not cats.empty else cats
    sat = dataset.get('saturation', pd.DataFrame())
    sat = sat[sat['CIP Code'] == cip] if not sat.empty else sat
    metro = dataset.get('metro_summary', pd.DataFrame())
    metro = metro[metro['CIP Code'] == cip] if not metro.empty else metro

    sel_last, nat_last = selected[-1], national[-1]
    return {
        'cip': cip, 'title': title, 'state': state, 'geo': geo,
        'start_year': start, 'end_year': end, 'years': years,
        'selected': selected, 'national': national,
        'selected_change': change(selected), 'national_change': change(national),
        'share': (sel_last / nat_last) if (not pd.isna(sel_last) and not pd.isna(nat_last) and nat_last > 0) else float('nan'),
        'us': us_row, 'state_row': st_row,
        'wage': wage_row['Median Annual Wage'] if wage_row else float('nan'), 'wage_geo': wage_geo,
        'growth': proj_row['Projected 10-yr Growth %'] if proj_row else float('nan'),
        'openings': proj_row['Annual Openings'] if proj_row else float('nan'),
        'projection_geo': proj_geo,
        'projection_source': proj_row['Projection Source'] if proj_row else '',
        'occupations': occ_rows, 'categories': cats, 'saturation': sat, 'metro': metro,
    }


def award_level_text(award_levels) -> str:
    """'All Award Levels', the one or two levels named, or a count."""
    from reporter import AWLEVEL_LABELS  # type: ignore[import-not-found]
    levels = [int(a) for a in (award_levels or [])]
    if not levels:
        return 'All Award Levels'
    if len(levels) <= 2:
        return '; '.join(AWLEVEL_LABELS.get(a, str(a)) for a in levels)
    return f'{len(levels)} Award Levels'


def source_note(dataset: dict, facts: dict) -> str:
    """The small-print note at the foot of the page."""
    v = dataset.get('vintage', {})
    parts = [v.get('completions'), v.get('oews_label'), v.get('projections')]
    if facts['state'] == 'CA':
        parts.append(v.get('edd'))
    if not facts['metro'].empty:
        parts.append(v.get('edd_regional'))
    text = 'Sources: ' + '; '.join(p for p in parts if p) + '. '
    text += (
        'Completions are awards conferred; "selected" refers to the institutions named above and '
        '"national" to all U.S. institutions. '
    )
    # Say how the labor figures were built — which depends on how many
    # occupations are counted. With one, nothing is summed or combined.
    occ = facts['occupations']
    counted = occ[occ['Counted Toward Openings'] == labor_occupations.YES] if not occ.empty else occ
    if len(counted) == 1:
        name = str(counted['Occupation'].iloc[0]).lower()
        text += (
            f'Wages, growth and annual openings are those of the one occupation counted, {name}. '
            'Openings include all hires into that occupation, not only graduates of this program. '
        )
    else:
        text += (
            'Annual openings are summed across the linked occupations counted and include all '
            'hires into those occupations, not only graduates of this program. Wages and growth '
            'rates are combined across those occupations using '
            f"{v.get('aggregation_label', 'an employment-weighted average')}. "
        )
    text += 'The sources cover different years and should be read as levels, not compared year to year.'
    cats = facts['categories']
    if (reports_summary.base_too_small(facts['selected'][0])
            or reports_summary.base_too_small(facts['national'][0])
            or (not cats.empty and (cats['Category'] == reports_categories.SMALL_BASE).any())):
        text += ' ' + reports_summary.SMALL_BASE_NOTE
    return text


# ---------------------------------------------------------------------------
# Word helpers
# ---------------------------------------------------------------------------

def _rgb(hex_color: str) -> RGBColor:
    return RGBColor.from_string(hex_color)


def _run(paragraph, text: str, *, size: float = 10, bold: bool = False, color: str = BLACK, italic: bool = False):
    run = paragraph.add_run(text)
    run.font.name = FONT
    run._element.rPr.rFonts.set(qn('w:eastAsia'), FONT)
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.italic = italic
    run.font.color.rgb = _rgb(color)
    return run


def _tight(paragraph, before: float = 0, after: float = 0, line: float = 1.0) -> None:
    fmt = paragraph.paragraph_format
    fmt.space_before = Pt(before)
    fmt.space_after = Pt(after)
    fmt.line_spacing = line


def _shade(cell, hex_color: str) -> None:
    tc_pr = cell._element.get_or_add_tcPr()
    shd = OxmlElement('w:shd')
    shd.set(qn('w:val'), 'clear')
    shd.set(qn('w:color'), 'auto')
    shd.set(qn('w:fill'), hex_color)
    tc_pr.append(shd)


def _cell_margins(cell, top: int = 60, bottom: int = 60, left: int = 100, right: int = 100) -> None:
    tc_pr = cell._element.get_or_add_tcPr()
    mar = OxmlElement('w:tcMar')
    for side, value in (('top', top), ('bottom', bottom), ('start', left), ('end', right)):
        node = OxmlElement(f'w:{side}')
        node.set(qn('w:w'), str(value))
        node.set(qn('w:type'), 'dxa')
        mar.append(node)
    tc_pr.append(mar)


def _table_borders(table, color: Optional[str], inside: bool = True) -> None:
    """Set (or clear, with color=None) a table's borders."""
    tbl_pr = table._element.tblPr
    borders = OxmlElement('w:tblBorders')
    for side in ('top', 'left', 'bottom', 'right', 'insideH', 'insideV'):
        node = OxmlElement(f'w:{side}')
        if color is None or (not inside and side in ('insideH', 'insideV')):
            node.set(qn('w:val'), 'nil')
        else:
            node.set(qn('w:val'), 'single')
            node.set(qn('w:sz'), '4')
            node.set(qn('w:color'), color)
        borders.append(node)
    tbl_pr.append(borders)


def _rule(paragraph, color: str = BRICK_RED, size: int = 12) -> None:
    """A colored line under a paragraph."""
    p_pr = paragraph._element.get_or_add_pPr()
    border = OxmlElement('w:pBdr')
    bottom = OxmlElement('w:bottom')
    bottom.set(qn('w:val'), 'single')
    bottom.set(qn('w:sz'), str(size))
    bottom.set(qn('w:space'), '1')
    bottom.set(qn('w:color'), color)
    border.append(bottom)
    p_pr.append(border)


def _heading(container, text: str) -> None:
    p = container.add_paragraph()
    _tight(p, before=7, after=2)
    _run(p, text, size=11, bold=True, color=BRICK_RED)


def _set_widths(table, widths: List[float]) -> None:
    """Fix a table's column widths (inches) so Word and other readers agree."""
    table.autofit = False
    tbl_pr = table._element.tblPr
    layout = OxmlElement('w:tblLayout')
    layout.set(qn('w:type'), 'fixed')
    tbl_pr.append(layout)
    tbl_w = tbl_pr.find(qn('w:tblW'))
    if tbl_w is None:
        tbl_w = OxmlElement('w:tblW')
        tbl_pr.append(tbl_w)
    tbl_w.set(qn('w:w'), str(int(sum(widths) * 1440)))
    tbl_w.set(qn('w:type'), 'dxa')
    for column, width in zip(table.columns, widths):
        column.width = Inches(width)
    for row in table.rows:
        for cell, width in zip(row.cells, widths):
            cell.width = Inches(width)


def _data_table(doc, headers: List[str], rows: List[List[str]], widths: List[float],
                align_right_from: int = 1) -> None:
    table = doc.add_table(rows=1, cols=len(headers))
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    _table_borders(table, LIGHT_GRAY)
    for i, (cell, text) in enumerate(zip(table.rows[0].cells, headers)):
        _shade(cell, BRICK_RED)
        _cell_margins(cell, 40, 40)
        p = cell.paragraphs[0]
        _tight(p)
        p.alignment = WD_ALIGN_PARAGRAPH.RIGHT if i >= align_right_from else WD_ALIGN_PARAGRAPH.LEFT
        _run(p, text, size=8.5, bold=True, color=WHITE)
    for values in rows:
        cells = table.add_row().cells
        for i, (cell, text) in enumerate(zip(cells, values)):
            _cell_margins(cell, 30, 30)
            p = cell.paragraphs[0]
            _tight(p)
            p.alignment = WD_ALIGN_PARAGRAPH.RIGHT if i >= align_right_from else WD_ALIGN_PARAGRAPH.LEFT
            _run(p, text, size=8.5)
    _set_widths(table, widths)


def trend_png(facts: dict) -> Optional[bytes]:
    """Completions indexed to the first year, selected vs national, as a PNG."""
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    index = reports_summary.index_to_first_year
    sel, nat = index(facts['selected']), index(facts['national'])
    if sel is None and nat is None:
        return None
    fig, ax = plt.subplots(figsize=(3.7, 1.95), dpi=200)
    years = [str(y) for y in facts['years']]
    if nat is not None:
        ax.plot(years, nat, color='#' + DARK_GRAY, linewidth=1.8, marker='o', markersize=3.5, label='National')
    if sel is not None:
        ax.plot(years, sel, color='#' + BRICK_RED, linewidth=2.2, marker='o', markersize=3.5,
                label='Selected Institutions')
    ax.set_ylabel(f"Completions ({facts['start_year']} = 100)", fontsize=7, color='#' + DARK_GRAY)
    ax.tick_params(labelsize=7, colors='#' + DARK_GRAY, length=0)
    for side in ('top', 'right'):
        ax.spines[side].set_visible(False)
    for side in ('left', 'bottom'):
        ax.spines[side].set_color('#' + LIGHT_GRAY)
    ax.grid(axis='y', color='#' + BONE_WHITE, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.legend(fontsize=7, frameon=False, loc='best')
    fig.tight_layout(pad=0.4)
    buf = io.BytesIO()
    fig.savefig(buf, format='png')
    plt.close(fig)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# One page
# ---------------------------------------------------------------------------

def _header(doc, prepared: datetime.date, logo_path: Optional[Path]) -> None:
    table = doc.add_table(rows=1, cols=2)
    _table_borders(table, None)
    left, right = table.rows[0].cells
    p = left.paragraphs[0]
    _tight(p)
    if logo_path is not None and Path(logo_path).exists():
        p.add_run().add_picture(str(logo_path), width=Inches(1.9))
    else:
        _run(p, 'AZUSA PACIFIC UNIVERSITY', size=12, bold=True)
    p = right.paragraphs[0]
    _tight(p)
    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    _run(p, 'Program Brief', size=12, bold=True, color=BRICK_RED)
    p = right.add_paragraph()
    _tight(p)
    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    _run(p, f'Strategic Planning · {prepared.day} {prepared.strftime("%B %Y")}', size=8.5, color=DARK_GRAY)
    _set_widths(table, [3.6, 3.5])
    rule = doc.add_paragraph()
    _tight(rule, after=4)
    _rule(rule)


def _tile(cell, label: str, value: str, note: str) -> None:
    _shade(cell, BONE_WHITE)
    _cell_margins(cell, 70, 70, 120, 120)
    p = cell.paragraphs[0]
    _tight(p)
    _run(p, label, size=7.5, bold=True, color=DARK_GRAY)
    p = cell.add_paragraph()
    _tight(p)
    _run(p, value, size=16, bold=True)
    p = cell.add_paragraph()
    _tight(p)
    _run(p, note, size=7.5, color=DARK_GRAY)


def _add_page(doc, dataset: dict, cip: str, scope: str, prepared: datetime.date,
              logo_path: Optional[Path]) -> None:
    f = program_facts(dataset, cip)
    start, end = f['start_year'], f['end_year']
    _header(doc, prepared, logo_path)

    p = doc.add_paragraph()
    _tight(p, after=0)
    _run(p, f['title'], size=20, bold=True, color=BRICK_RED)
    p = doc.add_paragraph()
    _tight(p, after=5)
    bits = [f'CIP {cip}', scope or f['geo'], award_level_text(dataset.get('award_levels'))]
    if dataset.get('second_majors'):
        bits.append('First and Second Majors')
    _run(p, ' · '.join(bits), size=9.5, color=DARK_GRAY)

    # Key figures: two rows of three.
    tiles = doc.add_table(rows=2, cols=3)
    _table_borders(tiles, WHITE)
    cells = tiles.rows[0].cells
    _tile(cells[0], f'{end} COMPLETIONS, SELECTED INSTITUTIONS', _fmt_int(f['selected'][-1]),
          change_line(f['selected_change'], f['selected'][0], start))
    _tile(cells[1], f'{end} COMPLETIONS, NATIONAL', _fmt_int(f['national'][-1]),
          change_line(f['national_change'], f['national'][0], start))
    _tile(cells[2], 'SELECTED SHARE OF NATIONAL', _fmt_pct(f['share'], signed=False), f'{end} completions')
    cells = tiles.rows[1].cells
    us = f['us'] or {}
    _tile(cells[0], f"MEDIAN ANNUAL WAGE, {f['wage_geo'].upper()}", _fmt_money(f['wage']),
          f"U.S. {_fmt_money(us.get('Median Annual Wage'))}")
    _tile(cells[1], f"PROJECTED 10-YEAR JOB GROWTH, {f['projection_geo'].upper()}", _fmt_pct(f['growth']),
          f"U.S. {_fmt_pct(us.get('Projected 10-yr Growth %'))}")
    _tile(cells[2], f"ANNUAL JOB OPENINGS, {f['projection_geo'].upper()}", _fmt_int(f['openings']),
          f"U.S. {_fmt_int(us.get('Annual Openings'))}")
    _set_widths(tiles, [2.37, 2.37, 2.37])

    # Trend chart beside the position and ratio text.
    body = doc.add_table(rows=1, cols=2)
    _table_borders(body, None)
    left, right = body.rows[0].cells
    _cell_margins(left, 0, 0, 0, 100)
    _cell_margins(right, 0, 0, 100, 0)
    p = left.paragraphs[0]
    _tight(p, before=7, after=2)
    _run(p, f'Completions Trend, {start}–{end}', size=11, bold=True, color=BRICK_RED)
    png = trend_png(f)
    p = left.add_paragraph()
    _tight(p)
    if png:
        p.add_run().add_picture(io.BytesIO(png), width=Inches(3.6))
    else:
        _run(p, f'Fewer than {reports_summary.MIN_BASE_FOR_CHANGE} completions in the first year; '
                'a trend cannot be drawn.', size=9, color=DARK_GRAY)

    p = right.paragraphs[0]
    _tight(p, before=7, after=2)
    _run(p, 'Position Against the Average Program', size=11, bold=True, color=BRICK_RED)
    cats = f['categories']
    if cats.empty:
        p = right.add_paragraph()
        _tight(p)
        _run(p, 'No national completions in the latest year.', size=9, color=DARK_GRAY)
    else:
        nat_col = f'{end} National Completions'
        for r in cats.sort_values(nat_col, ascending=False).head(3).itertuples(index=False):
            row = dict(zip(cats.columns, r))
            p = right.add_paragraph()
            _tight(p, after=2)
            _run(p, f"{row['Award Level']}: ", size=9, bold=True)
            _run(p, f"{row['Category']}. ", size=9)
            own_change = row[f'Change Since {start}']
            growth = (f"change {_fmt_pct(own_change)} against " if not pd.isna(own_change)
                      else 'no change shown; ')
            _run(p, f"{_fmt_int(row[nat_col])} national completions against an average of "
                    f"{_fmt_int(row['Average Program'])} per program; {growth}"
                    f"{_fmt_pct(row['All-Program Change'])} for all programs at this level.",
                 size=8.5, color=DARK_GRAY)
    p = right.add_paragraph()
    _tight(p, before=6, after=2)
    _run(p, 'Completions Compared with Openings', size=11, bold=True, color=BRICK_RED)
    sat = f['saturation']
    for r in sat.itertuples(index=False):
        row = dict(zip(sat.columns, r))
        if pd.isna(row['Completions per Opening']):
            continue
        p = right.add_paragraph()
        _tight(p, after=1)
        _run(p, f"{row['Geography'].replace(' (national)', '')}: ", size=9, bold=True)
        _run(p, f"{row['Completions per Opening']:.2f} completions per annual opening "
                f"({_fmt_int(row['Annual Completions'])} against {_fmt_int(row['Annual Openings'])}).", size=9)
    _set_widths(body, [3.75, 3.35])

    # Linked occupations.
    _heading(doc, 'Linked Occupations')
    occ = f['occupations']
    is_ca = f['state'] == 'CA'
    headers = ['Occupation', 'Typical Entry Education', 'U.S. Median Wage', 'U.S. Annual Openings']
    widths = [2.5, 1.75, 1.0, 1.05]
    if is_ca:
        headers.append('California Annual Openings')
        widths = [2.2, 1.6, 0.95, 1.0, 1.0]
    headers.append('Counted')
    widths.append(0.6 if not is_ca else 0.55)
    rows = []
    for r in occ.head(MAX_OCCUPATIONS).itertuples(index=False):
        row = dict(zip(occ.columns, r))
        values = [str(row['Occupation']), str(row.get('Typical Entry Education (BLS)') or ''),
                  _fmt_money(row.get('U.S. Median Annual Wage')), _fmt_int(row.get('Annual Openings (BLS national)'))]
        if is_ca:
            values.append(_fmt_int(row.get('Annual Openings (CA)')))
        values.append(str(row.get('Counted Toward Openings') or ''))
        rows.append(values)
    if rows:
        _data_table(doc, headers, rows, widths, align_right_from=2)
    if len(occ) > MAX_OCCUPATIONS:
        p = doc.add_paragraph()
        _tight(p, before=1)
        _run(p, f'{len(occ) - MAX_OCCUPATIONS} further linked occupations are listed in the workbook.',
             size=8, color=DARK_GRAY, italic=True)

    # Southern California metro areas (California reports).
    metro = f['metro']
    if not metro.empty:
        _heading(doc, 'Southern California Metro Areas')
        rows = [[str(r['Metro Area']), _fmt_money(r['Median Annual Wage']),
                 _fmt_pct(r['Projected 10-yr Growth %']), _fmt_int(r['Annual Openings'])]
                for _, r in metro.iterrows()]
        _data_table(doc, ['Metro Area', 'Median Wage', 'Projected 10-Year Growth', 'Annual Openings'],
                    rows, [3.3, 1.2, 1.5, 1.1], align_right_from=1)
        p = doc.add_paragraph()
        _tight(p, before=1)
        _run(p, 'Los Angeles and Orange counties share one federal wage area; their wage figure is the same.',
             size=8, color=DARK_GRAY, italic=True)

    # Notes.
    rule = doc.add_paragraph()
    _tight(rule, before=5, after=2)
    _rule(rule, LIGHT_GRAY, 6)
    p = doc.add_paragraph()
    _tight(p)
    _run(p, source_note(dataset, f), size=7.5, color=DARK_GRAY)


# ---------------------------------------------------------------------------
# Public entry points
# ---------------------------------------------------------------------------

def build_document(dataset: dict, scope: str = '', prepared: Optional[datetime.date] = None,
                   logo_path: Optional[Path] = LOGO_PATH) -> Document:
    """A Word document with one page per program in the report."""
    prepared = prepared or datetime.date.today()
    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Inches(8.5), Inches(11)
    section.top_margin = section.bottom_margin = Inches(0.55)
    section.left_margin = section.right_margin = Inches(0.7)
    style = doc.styles['Normal']
    style.font.name = FONT
    style.font.size = Pt(10)

    wide = dataset['completions']['market_view_wide']
    cips = list(dict.fromkeys(wide['CIPCODE'])) if not wide.empty else []
    if not cips:
        p = doc.add_paragraph()
        _run(p, 'No programs match the selection.', size=11)
        return doc
    # python-docx starts a document with one empty paragraph; reuse it as page 1's top.
    doc._body.clear_content()
    for i, cip in enumerate(cips):
        if i:
            doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
        _add_page(doc, dataset, cip, scope, prepared, logo_path)
    return doc


def brief_bytes(dataset: dict, scope: str = '', prepared: Optional[datetime.date] = None) -> bytes:
    buf = io.BytesIO()
    build_document(dataset, scope, prepared).save(buf)
    return buf.getvalue()


def write_brief(dataset: dict, out_path: Path, scope: str = '',
                prepared: Optional[datetime.date] = None) -> Path:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(brief_bytes(dataset, scope, prepared))
    return out_path
