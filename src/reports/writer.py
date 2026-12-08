"""
reports.writer — Excel writer for the combined workbook.

Strategy: have the completions engine assemble its sheets in memory
(reporter.assemble_workbook, so its styling and column conventions are
reused), add the labor sheets to the same workbook, and save once.

Sheets appended:
  Labor_View_Long          One row per program × geography × source × metric
  Occupations_by_CIP       One row per program × linked occupation, each with
                           its own openings, plus a total of the ones counted
  Labor_Detail_by_State    One row per program × state (wages blended, openings summed)
  Combined_Wide_Drilldown  One row per program × award level: completions + labor
  Labor_Flat_SOC_Level     Per-occupation source rows
  Saturation_by_CIP        Completions ÷ openings
  Growth_Categories        Each program vs the average program at its award level
  Program_Detail           Distance-education flags and tuition by institution × program
  Metro_SoCal              Southern California metro areas, by program (California reports)
  Metro_by_Occupation      The same, by occupation
  Unmatched_CIPs           Programs with no occupation link in the crosswalk
  Disclosure               Source vintages + method notes

Every count on every sheet is a whole number of people or jobs — nothing is
in thousands.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

# The completions engine's reporter writes the completions sheets.
from reporter import AWLEVEL_LABELS, assemble_workbook, workbook_path  # type: ignore[import-not-found]

from labor import occupations as labor_occupations
from reports import summary as reports_summary
from reports.labels import rename_for_display


HEADER_FONT = Font(bold=True)
HEADER_FILL = PatternFill(fill_type='solid', fgColor='F2F2F2')
WRAP = Alignment(wrap_text=True, vertical='top')
MAX_COL_WIDTH = 50


INT_FORMAT = '#,##0'
MONEY_FORMAT = '$#,##0'
PCT_FORMAT = '0.0%'
RATIO_FORMAT = '0.00'


def _number_format_for(header: str) -> Optional[str]:
    """Pick a number format from a plain-English column header."""
    h = header.lower()
    if 'growth %' in h or "bachelor's+" in h or 'cagr' in h or 'change' in h:
        return PCT_FORMAT
    if h in ('ipeds id', 'distance ed year'):
        return '0'
    if 'completions per opening' in h:
        return RATIO_FORMAT
    if 'standard error' in h:
        return '0.0'
    if 'hourly' in h:
        return '$#,##0.00'
    if 'wage' in h or 'tuition' in h:
        return MONEY_FORMAT
    if any(k in h for k in ('openings', 'employment', 'completions', 'population',
                            'pop 18', '# ', 'occupations counted', 'programs', 'average program')):
        return INT_FORMAT
    return None


def _style_sheet(ws: Worksheet, freeze: str = 'C2') -> None:
    """Bold gray header, frozen header row + first two columns, number formats, autosize."""
    ws.freeze_panes = freeze
    for cell in ws[1]:
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
    for col_idx, col_cells in enumerate(ws.iter_cols(), start=1):
        fmt = _number_format_for(str(col_cells[0].value or ''))
        max_len = 0
        for cell in col_cells:
            if cell.value is not None:
                if fmt and cell.row > 1 and isinstance(cell.value, (int, float)):
                    cell.number_format = fmt
                    v = f'{cell.value:,.0f}' if fmt != PCT_FORMAT else '00.0%'
                else:
                    v = str(cell.value)
                if len(v) > max_len:
                    max_len = len(v)
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max_len + 2, MAX_COL_WIDTH)


# Columns that must be written as text to preserve formatting (leading zeros
# in CIPCODE, dashed SOC formatting). pandas otherwise reads them back as
# numeric and "01.0508" becomes 1.0508 — a different CIP code entirely.
# Includes BOTH the raw column names AND their post-rename display labels
# (since labels are applied before we write to the sheet).
_FORCE_TEXT_COLUMNS = frozenset({
    # Raw column names
    'CIPCODE', 'CIPTitle', 'SOCCode', 'SOCTitle',
    'PRIM_STATE', 'AREA_TITLE', 'state_abbr', 'state_name',
    'linked_socs', 'LABOR_LINKED_SOCS_SEL', 'LABOR_LINKED_SOCS_NAT',
    'crosswalk_status', 'aggregation_mode', 'vintage',
    'NOTE', 'area_kind', 'suppression_flag',
    # Display labels (after rename_for_display)
    'CIP Code', 'CIP Title', 'SOC Code', 'SOC Title',
    'State', 'Area', 'Geography', 'Source', 'Metric',
    'Linked SOC Codes', 'Crosswalk Status', 'Aggregation Mode',
    'Source Vintage', 'Area Type', 'Suppression Flag',
    'Linked SOCs — Selected', 'Linked SOCs — National',
    'Primary State', 'Award Level',
    'Occupation', 'Typical Entry Education (BLS)', 'Counted Toward Openings',
    'bls_education_entry', 'Reading',
    'Program', 'Metro Area', 'Wage Area', 'Institution', 'Category',
    'Volume vs Average', 'Growth vs Average', 'Distance Ed (latest year)',
    'Distance Ed (any year)', 'Tuition Basis', 'Charges Year',
})


# Internal bookkeeping columns that are not shown to the reader. The method
# they record is stated in words on the Disclosure sheet.
_HIDDEN_COLUMNS = ('aggregation_mode', 'Aggregation Mode', 'crosswalk_status', 'Crosswalk Status')


def _write_df_to_sheet(wb, sheet_name: str, df: pd.DataFrame) -> None:
    """Write a DataFrame to a new sheet in the workbook."""
    if df is not None and not df.empty:
        df = df.drop(columns=[c for c in _HIDDEN_COLUMNS if c in df.columns])
    if sheet_name in wb.sheetnames:
        # Replace existing sheet by removing and recreating.
        del wb[sheet_name]
    ws = wb.create_sheet(sheet_name)
    # Header
    if df.empty:
        ws.append(['(no rows)'])
        return
    columns = list(df.columns)
    ws.append(columns)
    # Identify columns that need text format to preserve leading zeros etc.
    text_col_idxs = {
        idx + 1 for idx, col in enumerate(columns)
        if col in _FORCE_TEXT_COLUMNS
    }
    # Data rows
    # df.values.tolist() gives each row exactly as df.iterrows() + tolist()
    # did, without building a Series per row.
    for row in df.values.tolist():
        ws.append([(None if pd.isna(v) else v) for v in row])
    # Apply text format to the force-text columns so Excel + pandas-on-read
    # treat them as strings. number_format='@' is openpyxl's text format.
    if text_col_idxs:
        max_row = ws.max_row
        for col_idx in text_col_idxs:
            for r in range(2, max_row + 1):
                cell = ws.cell(row=r, column=col_idx)
                # Force string representation. If the value is already a str
                # this is a no-op. If openpyxl inferred numeric, this re-stringifies.
                if cell.value is not None:
                    cell.value = str(cell.value)
                cell.number_format = '@'
    _style_sheet(ws)


def _counted_occupations_text(dataset: dict) -> str:
    """Plain sentence naming the occupations that count toward openings."""
    soc_include = dataset.get('soc_include')
    if soc_include is None:
        return 'All linked occupations'
    detail = dataset.get('occupation_detail', pd.DataFrame())
    if detail is None or detail.empty:
        return ', '.join(soc_include)
    used = detail[detail['Counted Toward Openings'] == labor_occupations.YES]
    names = used[['SOC Code', 'Occupation']].drop_duplicates('SOC Code')
    return '; '.join(f'{c} {t}' for c, t in names.itertuples(index=False)) or 'None'


def _write_disclosure(
    wb, vintage: dict, primary_state: str, label: str,
    saturation_caveat: Optional[str] = None,
    counted_text: str = 'All linked occupations',
) -> None:
    """Write the disclosure / method sheet — a small table plus two notes."""
    if 'Disclosure' in wb.sheetnames:
        del wb['Disclosure']
    ws = wb.create_sheet('Disclosure')

    # Title block
    ws.append(['IPEDS Completions + Labor Market — Sources & Method'])
    ws.cell(row=1, column=1).font = Font(bold=True, size=14)
    ws.append([])

    # Vintage table
    ws.append(['Field', 'Value'])
    for cell in ws[ws.max_row]:
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL

    rows = [
        ('Report label', label),
        ('Primary geography', primary_state),
        ('IPEDS Completions', vintage.get('completions', '')),
        ('BLS OEWS (wages, employment)', vintage.get('oews', '')),
        ('BLS Projections (national growth, openings)', vintage.get('projections', '')),
        ('CA EDD (California growth, openings)', vintage.get('edd', '')),
        ('Census ACS (state population)', vintage.get('census', '')),
        *[(name, vintage[key]) for name, key in (
            ('Metro projections', 'edd_regional'),
            ('Metro wages', 'oews_metro'),
            ('Distance education', 'distance_ed'),
            ('Tuition', 'tuition'),
        ) if vintage.get(key)],
        ('CIP-SOC crosswalk', vintage.get('crosswalk', '')),
        ('Wages and growth combined across occupations by', vintage.get('aggregation_label', '')),
        ('Openings', 'Summed across the occupations counted; whole jobs per year'),
        ('Occupations counted toward openings', counted_text),
        ('Change since the first year (Growth_Categories sheet)',
         reports_summary.SMALL_BASE_NOTE + ' CAGR columns on the other sheets are yearly rates '
         'and sit beside the yearly counts they come from.'),
        ('Releases last compared with publishers', vintage.get('checked', '') or 'Not recorded'),
    ]
    for k, v in rows:
        ws.append([k, str(v)])

    ws.append([])
    ws.append(['Source note (paste into reports as a footer):'])
    ws.cell(row=ws.max_row, column=1).font = Font(bold=True)
    ws.append([vintage.get('disclosure', '')])
    ws.cell(row=ws.max_row, column=1).alignment = WRAP
    disclosure_row = ws.max_row

    saturation_row = None
    if saturation_caveat:
        ws.append([])
        ws.append(['Saturation ratio caveat:'])
        ws.cell(row=ws.max_row, column=1).font = Font(bold=True)
        ws.append([saturation_caveat])
        ws.cell(row=ws.max_row, column=1).alignment = WRAP
        saturation_row = ws.max_row

    # Column widths
    ws.column_dimensions['A'].width = 48
    ws.column_dimensions['B'].width = 80
    # Wrap the long narrative rows to a few reasonable lines.
    ws.row_dimensions[disclosure_row].height = 110
    if saturation_row:
        ws.row_dimensions[saturation_row].height = 140
    ws.freeze_panes = 'A4'


def write_combined_workbook(
    dataset: dict,
    output_dir: Path,
) -> Path:
    """
    Write the combined Excel workbook.

    `dataset` is what `combine.build_combined_dataset` returns.
    Returns the path of the written file.
    """
    completions = dataset['completions']
    labor = dataset['labor']
    vintage = dataset.get('vintage', labor['vintage'])
    primary_state = dataset['primary_state']
    label = dataset['label']

    # Step 1 — completions sheets via the engine's own writer. The Market_View
    # sheet gets the augmented long frame (the engine's 4 rows per program + 2
    # reported-count rows); the writer renders whatever rows it is given.
    combined_label = f'COMBINED_{label}'
    market_view_for_excel = dataset.get(
        'market_view_long_augmented', completions['market_view_long'],
    )
    out_path = workbook_path(output_dir, combined_label)
    wb = assemble_workbook(
        institutions_df=completions['institutions_view'],
        completions_by_year=completions['filtered'],
        cagr_df=completions['cagr_df'],
        market_view_df=market_view_for_excel,
        varlist_df=completions['varlist_df'],
        only_latest_completions=False,
    )

    # Step 2 — add the labor sheets to the same workbook, still in memory. The
    # file is written once, at the end (saving, reopening and saving again
    # roughly doubled the time for a statewide report).

    # 2a. Long-format labor view — the primary labor sheet. Already has
    # plain-English column names because it's produced by build_labor_long_view.
    _write_df_to_sheet(wb, 'Labor_View_Long', dataset.get('labor_long', pd.DataFrame()))

    # 2b. One row per program × linked occupation, each with its own openings
    # and typical entry education, plus the total of the ones counted.
    _write_df_to_sheet(wb, 'Occupations_by_CIP', dataset.get('occupation_detail', pd.DataFrame()))

    # 2c. Per-(CIP × state) labor drilldown — filtered to user's CIPs,
    # renamed for readability.
    labor_drilldown = rename_for_display(
        dataset.get('labor_aggregated_filtered', labor['aggregated']), vintage,
    )
    _write_df_to_sheet(wb, 'Labor_Detail_by_State', labor_drilldown)

    # 2d. Combined per-(CIP × AWLEVEL) view — a wide drilldown with labels
    # applied AND Award Level numeric codes mapped.
    cmv = dataset.get('combined_market_view', pd.DataFrame()).copy()
    if not cmv.empty and 'AWLEVEL' in cmv.columns:
        cmv['Award Level'] = cmv['AWLEVEL'].map(
            lambda v: AWLEVEL_LABELS.get(int(v), str(v)) if pd.notna(v) else ''
        )
        cmv = cmv.drop(columns=['AWLEVEL'])
        # Move Award Level next to CIP Title for readability
        cols = list(cmv.columns)
        if 'Award Level' in cols and 'CIPTitle' in cols:
            cols.remove('Award Level')
            insert_at = cols.index('CIPTitle') + 1
            cols.insert(insert_at, 'Award Level')
            cmv = cmv[cols]
    cmv = rename_for_display(cmv, vintage)
    _write_df_to_sheet(wb, 'Combined_Wide_Drilldown', cmv)

    # 2e. Per-occupation source rows — for analysts who want each occupation's
    # wage percentiles and suppression flags. Limited to the user's CIPs.
    flat_renamed = rename_for_display(
        dataset.get('labor_flat_filtered', labor['flat']), vintage,
    )
    _write_df_to_sheet(wb, 'Labor_Flat_SOC_Level', flat_renamed)

    # 2f. Saturation — per-CIP completions vs openings (long format,
    # already plain-English columns).
    _write_df_to_sheet(wb, 'Saturation_by_CIP', dataset.get('saturation', pd.DataFrame()))

    # 2g. Optional layers — written only when they have rows.
    for sheet, key in (
        ('Growth_Categories', 'growth_categories'),
        ('Program_Detail', 'program_detail'),
        ('Metro_SoCal', 'metro_summary'),
        ('Metro_by_Occupation', 'metro_occupations'),
    ):
        frame = dataset.get(key)
        if frame is not None and not frame.empty:
            _write_df_to_sheet(wb, sheet, frame)

    # 2h. Unmatched CIPs — filtered to user's CIPs if a filter is set.
    unmatched_list = dataset.get('unmatched_filtered', labor['unmatched_cips'])
    unmatched_df = pd.DataFrame({
        'CIP Code': unmatched_list,
        'Note': ['No occupation link in the NCES CIP-SOC crosswalk'] * len(unmatched_list),
    })
    _write_df_to_sheet(wb, 'Unmatched_CIPs', unmatched_df)

    _write_disclosure(
        wb, vintage, primary_state, label,
        saturation_caveat=dataset.get('saturation_caveat'),
        counted_text=_counted_occupations_text(dataset),
    )

    wb.save(out_path)
    return out_path
