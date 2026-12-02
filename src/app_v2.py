"""
app_v2.py — Streamlit web interface for IPEDS Completions + Labor Market.

Run with:
    python3 -m streamlit run src/app_v2.py --server.port 8502
or double-click `Launch IPEDS Tool v2.command` at the project root.

Every source year shown on screen comes from the vintage list
(labor.vintages), which is filled from the data files that were loaded.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pandas as pd
import streamlit as st

# Bump pandas Styler cell cap.
pd.set_option('styler.render.max_elements', 5_000_000)

# Above this row count, skip per-cell Styler coloring.
STYLER_ROW_THRESHOLD = 2000

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / 'src'))

from joiner import (  # noqa: E402  type: ignore[import-not-found]
    build_cip_title_lookup,
    build_institution_metadata,
)
from labor import aggregator as labor_aggregator  # noqa: E402
from labor import occupations as labor_occupations  # noqa: E402
from labor import vintages as labor_vintages  # noqa: E402
from loader import load_all, load_cip_filter_config, load_years_config  # noqa: E402  type: ignore[import-not-found]
from reporter import (  # noqa: E402  type: ignore[import-not-found]
    AWLEVEL_LABELS, CAGR_FLAG_DEFINITIONS, CARNEGIE_LABELS, CONTROL_LABELS, ICLEVEL_LABELS,
)
from reports import combine as reports_combine  # noqa: E402
from reports import writer as reports_writer  # noqa: E402
from reports.labels import rename_for_display  # noqa: E402

# APU brand colors
APU_BRICK_RED = '#A8353A'

# Labor aggregation mode — internal key → (display label, help text)
LABOR_MODE_OPTIONS: Dict[str, Tuple[str, str]] = {
    labor_aggregator.MODE_WEIGHTED: (
        'Employment-weighted (recommended)',
        'For each CIP, combines its linked SOC occupations using national '
        'employment counts as weights. High-employment occupations matter '
        'more in the average — best reflects where graduates actually land.',
    ),
    labor_aggregator.MODE_MEDIAN: (
        'Median of medians (unweighted)',
        'For each CIP, takes the median across linked SOC occupations for '
        'each metric. Treats every linked SOC as equally relevant. Useful '
        'when employment data is missing or you specifically want to avoid '
        'employment-based weighting.',
    ),
    labor_aggregator.MODE_FLAT: (
        'Flat — one row per CIP × SOC',
        'No aggregation. Returns every (CIP, SOC, state) combination as a '
        'separate row. Use for source-data auditing or when you need to see '
        'individual SOC details rather than CIP-level summaries.',
    ),
}
LABOR_MODE_LABEL_TO_KEY = {v[0]: k for k, v in LABOR_MODE_OPTIONS.items()}

# CAGR cell colors (match the Excel workbook)
CAGR_POS_FILL = '#C6EFCE'
CAGR_NEG_FILL = '#FFC7CE'
CAGR_NA_FILL = '#BCBDC0'

YEARS_YAML = PROJECT_ROOT / 'config' / 'years.yaml'
CIP_FILTER_YAML = PROJECT_ROOT / 'config' / 'cip_filter.yaml'
DATA_RAW = PROJECT_ROOT / 'data' / 'raw'
DATA_DICT = PROJECT_ROOT / 'data' / 'dictionary'
REPORTS_DIR = PROJECT_ROOT / 'output' / 'reports'


# ---------------------------------------------------------------------------
# Cached data loaders
# ---------------------------------------------------------------------------

@st.cache_data(show_spinner=False)
def cached_load_v1_data() -> dict:
    years_cfg = load_years_config(YEARS_YAML)
    cip_cfg = load_cip_filter_config(CIP_FILTER_YAML)
    loaded = load_all(years_cfg, raw_dir=DATA_RAW, dict_dir=DATA_DICT)
    metadata = build_institution_metadata(loaded['hd'])
    cip_titles = build_cip_title_lookup(loaded['crosswalk'])
    return {
        'hd': loaded['hd'], 'ca': loaded['ca'],
        'varlist': loaded['varlist'], 'crosswalk': loaded['crosswalk'],
        'metadata': metadata, 'cip_titles': cip_titles,
        'years_cfg': years_cfg, 'cip_cfg': cip_cfg,
    }


@st.cache_data(show_spinner='Loading labor data (cached after first use)…')
def cached_load_labor_layer(primary_state: str, aggregation_mode: str) -> dict:
    """
    Cache the expensive labor load + aggregation by (primary_state, mode).

    This is the performance fix: the four labor sources (OEWS state file is
    ~8 MB) are read and aggregated ONCE per (state, mode) combination per
    session, not on every "Generate" click. Cache key must match the labor
    states that build_combined_dataset derives internally:
      primary_state == 'US'  → states = ['US']
      otherwise              → states = ['US', primary_state]
    """
    states = ['US'] if primary_state == 'US' else ['US', primary_state]
    return reports_combine.build_labor_layer(
        project_root=PROJECT_ROOT,
        states=states,
        aggregation_mode=aggregation_mode,
    )


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------

def _cip_label(code: str, cip_titles: pd.DataFrame) -> str:
    if cip_titles.empty:
        return code
    hit = cip_titles[cip_titles['CIPCODE'] == code]
    if hit.empty:
        return code
    title = hit.iloc[0].get('CIPTitle')
    return f'{code} — {title}' if title else code


def _awlevel_label(code: int) -> str:
    label = AWLEVEL_LABELS.get(code)
    return f'{code} — {label}' if label else str(code)


def _awlevel_label_or_blank(v) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ''
    try:
        code = int(v)
    except (TypeError, ValueError):
        return str(v)
    label = AWLEVEL_LABELS.get(code)
    return f'{code} — {label}' if label else f'{code}'


def _fmt_pct(v) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return 'N/A'
    return f'{v * 100:+.1f}%'


def _fmt_int_blank(v) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ''
    try:
        return f'{int(v):,}'
    except (TypeError, ValueError):
        return str(v)


def _style_cagr_cell(v) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return f'background-color: {CAGR_NA_FILL};'
    if isinstance(v, (int, float)):
        if v > 0:
            return f'background-color: {CAGR_POS_FILL};'
        if v < 0:
            return f'background-color: {CAGR_NEG_FILL};'
    return ''


def styled_cagr_table(df: pd.DataFrame) -> 'pd.io.formats.style.Styler':
    sty = df.style
    if 'CAGR' in df.columns:
        sty = sty.applymap(_style_cagr_cell, subset=['CAGR'])
    year_cols = [
        c for c in df.columns
        if c.endswith(' Completions') or c.startswith('CTOTALT_')
    ]
    sty = sty.format({c: _fmt_int_blank for c in year_cols})
    return sty


# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------

def render_sidebar(v1_data: dict) -> Optional[dict]:
    metadata: pd.DataFrame = v1_data['metadata']
    cip_titles: pd.DataFrame = v1_data['cip_titles']
    cip_cfg: dict = v1_data['cip_cfg']
    years_cfg: dict = v1_data['years_cfg']

    st.sidebar.header('Selection')

    selection_mode = st.sidebar.radio(
        'Mode',
        options=[
            'All institutions nationally',
            'By state(s)',
            'By institution name',
            'Specific UNITIDs',
            'From institutions.csv config',
        ],
        index=1,
        help='How to choose institutions for the IPEDS slice. '
             'Multi-state selections collapse to "U.S." for the labor join.',
    )

    states_selected: List[str] = []
    name_query = ''
    chosen_unitids: List[int] = []

    if selection_mode == 'All institutions nationally':
        st.sidebar.info(
            'Institutions will be auto-selected based on the **CIP codes** you '
            'choose below — every institution with at least one completion in '
            'those programs across any year. Leave the CIP filter empty to '
            'include every institution with any completions.',
            icon='💡',
        )
    elif selection_mode == 'By state(s)':
        all_states = sorted(metadata['STABBR'].dropna().unique().tolist())
        states_selected = st.sidebar.multiselect(
            'State(s)', options=all_states,
            default=['CA'] if 'CA' in all_states else [],
        )
    elif selection_mode == 'By institution name':
        name_query = st.sidebar.text_input('Search institution name', value='')
    elif selection_mode == 'Specific UNITIDs':
        all_unitids = sorted(int(u) for u in metadata['UNITID'].dropna())
        label_map = {
            f'{u} — {metadata[metadata.UNITID==u].iloc[0]["INSTNM"]}': u
            for u in all_unitids[:200]
        }
        picks = st.sidebar.multiselect(
            'Institutions (first 200 shown)',
            options=list(label_map.keys()),
        )
        chosen_unitids = [label_map[p] for p in picks]

    st.sidebar.divider()
    st.sidebar.header('Program filters')

    cip_label_map = {
        _cip_label(c, cip_titles): c
        for c in sorted(cip_titles['CIPCODE'].dropna().unique())
    } if not cip_titles.empty else {}
    default_cips = []
    for c in cip_cfg.get('cip_codes', []):
        for lbl, code in cip_label_map.items():
            if code == c:
                default_cips.append(lbl)
                break
    cip_picks = st.sidebar.multiselect(
        'CIP codes (leave empty for all)',
        options=list(cip_label_map.keys()),
        default=default_cips,
    )
    cip_codes = [cip_label_map[p] for p in cip_picks]

    aw_label_map = {_awlevel_label(code): code for code in sorted(AWLEVEL_LABELS.keys())}
    default_aws = [_awlevel_label(c) for c in cip_cfg.get('award_levels', []) if c in AWLEVEL_LABELS]
    aw_picks = st.sidebar.multiselect(
        'Award levels (leave empty for all)',
        options=list(aw_label_map.keys()),
        default=default_aws,
    )
    award_levels = [aw_label_map[p] for p in aw_picks]

    include_residual = st.sidebar.checkbox('Include CIP 99 residual rollups', value=False)

    # Which linked occupations count toward openings. Offered once CIPs are
    # chosen; every linked occupation counts unless the user removes one.
    soc_include: Optional[List[str]] = None
    if cip_codes:
        linked = labor_occupations.linked_occupations(
            _crosswalk_pairs(v1_data['crosswalk']), cip_codes,
        )
        soc_label_map = {
            f'{code} — {title}': code
            for code, title in zip(linked['SOCCode'], linked['SOCTitle'])
        }
        if soc_label_map:
            soc_picks = st.sidebar.multiselect(
                'Occupations counted toward openings',
                options=list(soc_label_map.keys()),
                default=list(soc_label_map.keys()),
                help='The NCES crosswalk links each program to one or more occupations. '
                     'Annual openings are summed across the occupations listed here. '
                     'Remove an occupation if few of its hires come from this program '
                     '(for example, postsecondary teachers for a clinical degree).',
            )
            picked = sorted({soc_label_map[p] for p in soc_picks})
            if len(picked) < len(set(soc_label_map.values())):
                soc_include = picked

    st.sidebar.divider()
    st.sidebar.header('Labor settings')

    # Build the option list using display labels (professional, not lowercase
    # with underscores) and the per-option help text appended via newlines.
    mode_label_options = [v[0] for v in LABOR_MODE_OPTIONS.values()]
    default_label = LABOR_MODE_OPTIONS[labor_aggregator.MODE_WEIGHTED][0]
    mode_label = st.sidebar.selectbox(
        'CIP → SOC aggregation method',
        options=mode_label_options,
        index=mode_label_options.index(default_label),
        help=(
            'The NCES crosswalk maps each CIP to multiple SOC occupations. '
            'Pick how the labor signals (wages, growth, openings) should be '
            'combined across those SOCs when reporting one number per CIP.\n\n'
            '**Employment-weighted (recommended):** weights each SOC by its '
            'national employment count, so common occupations dominate the '
            'average. Closest to "what most graduates actually earn / face."\n\n'
            '**Median of medians (unweighted):** takes the central SOC value '
            'across linked SOCs, treating each equally. Useful if you '
            'distrust employment counts or want a non-weighted view.\n\n'
            '**Flat — one row per CIP × SOC:** no aggregation. Returns every '
            '(CIP, SOC, state) row separately for drilldown / auditing.'
        ),
    )
    aggregation_mode = LABOR_MODE_LABEL_TO_KEY[mode_label]
    # Show the help text for the currently-selected option below the picker.
    _, current_help = LABOR_MODE_OPTIONS[aggregation_mode]
    st.sidebar.caption(current_help)

    st.sidebar.caption(
        f'Years: {years_cfg["years"][0]}–{years_cfg["years"][-1]}  '
        f'(CAGR {years_cfg["cagr_start_year"]} → {years_cfg["cagr_end_year"]})'
    )
    _prov = years_cfg.get('provisional_years', [])
    if _prov:
        st.sidebar.caption(
            f'⚠️ {", ".join(str(y) for y in _prov)} completions are the NCES '
            'provisional release (subject to revision).'
        )

    generate = st.sidebar.button(
        'Generate Combined Report', type='primary', use_container_width=True,
    )
    if not generate:
        return None

    return {
        'selection_mode': selection_mode,
        'states': states_selected,
        'name_query': name_query,
        'chosen_unitids': chosen_unitids,
        'cip_codes': cip_codes,
        'award_levels': award_levels,
        'include_residual': include_residual,
        'aggregation_mode': aggregation_mode,
        'soc_include': soc_include,
    }


def _crosswalk_pairs(crosswalk_df: pd.DataFrame) -> pd.DataFrame:
    """Crosswalk rows that link a real program to a real occupation."""
    from core import crosswalk as core_crosswalk
    return crosswalk_df[
        (crosswalk_df['CIPCODE'] != core_crosswalk.SENTINEL_CIP)
        & (crosswalk_df['SOCCode'] != core_crosswalk.SENTINEL_SOC)
    ]


def _resolve_unitids_from_ui(
    selections: dict,
    metadata: pd.DataFrame,
    ca_dict: Optional[Dict[int, pd.DataFrame]] = None,
) -> Tuple[List[int], str]:
    mode = selections['selection_mode']
    if mode == 'All institutions nationally':
        # Auto-pick every institution with at least one completion in the
        # user's CIP filter (or every institution if no CIP filter set).
        if ca_dict is None:
            return [], 'national'
        cip_set = {str(c).strip() for c in (selections.get('cip_codes') or [])} or None
        aw_set = {int(a) for a in (selections.get('award_levels') or [])} or None
        uids: set = set()
        for df in ca_dict.values():
            sub = df
            if 'IS_CIP_6DIGIT' in sub.columns:
                sub = sub[sub['IS_CIP_6DIGIT'] == True]  # noqa: E712
            if cip_set:
                sub = sub[sub['CIPCODE'].isin(cip_set)]
            if aw_set:
                sub = sub[sub['AWLEVEL'].isin(aw_set)]
            uids.update(int(u) for u in sub['UNITID'].dropna())
        return sorted(uids), 'national'
    if mode == 'By state(s)':
        states = selections['states']
        if not states:
            return [], 'custom'
        df = metadata[metadata['STABBR'].isin(states)]
        label = '_'.join(sorted(states))
        return sorted(int(u) for u in df['UNITID'].dropna()), label
    if mode == 'By institution name':
        q = selections['name_query'].strip().lower()
        if not q:
            return [], 'search'
        mask = metadata['INSTNM'].astype(str).str.lower().str.contains(q, na=False, regex=False)
        return sorted(int(u) for u in metadata[mask]['UNITID'].dropna()), 'search'
    if mode == 'Specific UNITIDs':
        return sorted(set(int(u) for u in selections['chosen_unitids'])), 'custom'
    if mode == 'From institutions.csv config':
        csv_path = PROJECT_ROOT / 'config' / 'institutions.csv'
        if not csv_path.exists():
            return [], 'custom'
        cfg = pd.read_csv(csv_path)
        if 'UNITID' not in cfg.columns:
            return [], 'custom'
        ids = [int(u) for u in cfg['UNITID'].dropna()]
        in_meta = set(metadata['UNITID'].dropna().astype(int))
        return sorted(set(ids) & in_meta), 'custom'
    return [], 'custom'


# ---------------------------------------------------------------------------
# Tab renderers
# ---------------------------------------------------------------------------

def _render_institutions_tab(institutions_view: pd.DataFrame, n_selected: int) -> None:
    n_with_data = len(institutions_view)
    no_data = n_selected - n_with_data
    if no_data > 0:
        st.caption(
            f'You selected **{n_selected:,}** institutions; **{n_with_data:,}** of them '
            f'had at least one completion in your filtered CIP × Award Level. '
            f'{no_data:,} selected institutions had no matching completions and are not shown.'
        )
    else:
        st.caption(
            f'All **{n_with_data:,}** selected institutions had at least one matching completion.'
        )
    view = institutions_view.copy()
    if 'CONTROL' in view.columns:
        view['Control'] = view['CONTROL'].map(CONTROL_LABELS)
    if 'ICLEVEL' in view.columns:
        view['Level'] = view['ICLEVEL'].map(ICLEVEL_LABELS)
    if 'CARNEGIE' in view.columns:
        view['Carnegie Classification'] = view['CARNEGIE'].map(CARNEGIE_LABELS)
    show_cols = [c for c in (
        'UNITID', 'INSTNM', 'STABBR', 'CITY',
        'Control', 'Level', 'CARNEGIE', 'Carnegie Classification',
        'HD_SOURCE_YEAR',
    ) if c in view.columns]
    st.dataframe(
        view[show_cols].rename(columns={
            'INSTNM': 'Institution', 'STABBR': 'State', 'CITY': 'City',
            'CARNEGIE': 'Carnegie Code', 'HD_SOURCE_YEAR': 'HD Source Year',
        }).sort_values('UNITID').reset_index(drop=True),
        hide_index=True, use_container_width=True,
    )


def _render_cagr_tab(cagr_df: pd.DataFrame, start_year: int, end_year: int) -> None:
    if cagr_df.empty:
        st.info('No rows match your filters. Try widening the CIP or award-level selection.')
        return
    flag_counts = cagr_df['Flag'].value_counts().to_dict()
    st.caption('  •  '.join(f'{k}: {v}' for k, v in flag_counts.items()))
    display = cagr_df.copy()
    rename = {f'CTOTALT_{y}': f'{y} Completions' for y in range(start_year, end_year + 1)}
    rename.update({
        'INSTNM': 'Institution', 'STABBR': 'State',
        'CIPTitle': 'CIP Title', 'AWLEVEL': 'Award Level',
    })
    display = display.rename(columns=rename)
    if 'Award Level' in display.columns:
        display['Award Level'] = display['Award Level'].apply(_awlevel_label_or_blank)
    if 'CAGR' in display.columns:
        display['CAGR'] = pd.to_numeric(display['CAGR'], errors='coerce') * 100
    cagr_col_config = {
        'CAGR': st.column_config.NumberColumn(
            'CAGR', help=f'{start_year} → {end_year} CAGR of completions.',
            format='%+.1f%%',
        ),
    }
    if len(display) > STYLER_ROW_THRESHOLD:
        st.caption(f'⚡ {len(display):,} rows — coloring disabled for perf. Excel keeps colors.')
        st.dataframe(display, hide_index=True, use_container_width=True, column_config=cagr_col_config)
    else:
        st.dataframe(
            styled_cagr_table(display),
            hide_index=True, use_container_width=True, column_config=cagr_col_config,
        )


def _render_market_view_tab(mv_long: pd.DataFrame, start_year: int, end_year: int) -> None:
    st.caption(
        f'Six rows per program (CIP × Award Level), grouped Selected then National. '
        f'For each: **Completions**, **Programs (degree-conferring)** = institutions that '
        f'conferred ≥1 degree, and **Programs (all reported, incl. 0 graduates)** = '
        f'institutions that reported the program even if no one graduated yet (captures new '
        f'programs pre-first-cohort; counted per year, so closed programs drop out). '
        f'The CAGR column is the {start_year}→{end_year} CAGR for that row\'s metric.'
    )
    if mv_long.empty:
        st.info('No rows match your filters.')
        return
    display = mv_long.copy()
    if 'Award Level' in display.columns:
        display['Award Level'] = display['Award Level'].apply(_awlevel_label_or_blank)
    if 'CAGR' in display.columns:
        display['CAGR'] = pd.to_numeric(display['CAGR'], errors='coerce') * 100
    col_config = {
        'CAGR': st.column_config.NumberColumn(
            'CAGR', help=f'{start_year} → {end_year} CAGR.', format='%+.1f%%',
        ),
    }
    year_cols = [c for c in display.columns if str(c).isdigit()]
    if len(display) > STYLER_ROW_THRESHOLD:
        st.caption(f'⚡ {len(display):,} rows — gradient disabled for perf. Excel keeps it.')
        st.dataframe(display, hide_index=True, use_container_width=True, column_config=col_config)
    else:
        sty = display.style
        if 'CAGR' in display.columns:
            sty = sty.background_gradient(subset=['CAGR'], cmap='RdYlGn', vmin=-30, vmax=30)
        sty = sty.format({c: _fmt_int_blank for c in year_cols})
        st.dataframe(sty, hide_index=True, use_container_width=True, column_config=col_config)


def _render_labor_long_tab(labor_long: pd.DataFrame, primary_state: str, vintage: dict) -> None:
    st.caption(
        f'One row per program × geography × source × metric. Geography shows the U.S. '
        f'and the primary state ({primary_state}). Labor data is keyed to occupations, so it '
        f'does not vary by award level. Wages are {vintage.get("aggregation_label", "")} '
        f'across the linked occupations; annual openings are the sum across the '
        f'occupations counted.\n\n'
        + labor_vintages.source_line(vintage, 'oews', 'projections', 'edd')
    )
    if labor_long.empty:
        st.info(
            'No labor rows match your CIP filter. Either no CIPs were selected, '
            'or the selected CIPs have no occupation link (see Unmatched CIPs tab).'
        )
        return
    display = labor_long.copy()
    # Format Value column nicely by Metric type
    def _format_row(row):
        v = row['Value']
        m = row['Metric']
        if pd.isna(v):
            return ''
        if 'Growth' in m:
            return f'{v * 100:+.1f}%'
        if 'Wage' in m:
            return f'${v:,.0f}'
        if 'Openings' in m:
            return f'{v:,.0f}'
        if 'Employment' in m:
            return f'{v:,.0f}'
        return f'{v:,.2f}'

    display['Display Value'] = display.apply(_format_row, axis=1)
    show_cols = ['CIP Code', 'CIP Title', 'Geography', 'Source', 'Metric',
                 'Display Value', '# Linked SOCs']
    st.dataframe(
        display[show_cols].rename(columns={'Display Value': 'Value'}),
        hide_index=True, use_container_width=True,
    )


def _styled(df: pd.DataFrame, fmt_map: dict) -> 'pd.io.formats.style.Styler':
    """
    Display a DataFrame with thousands separators / currency / percent via a
    pandas Styler. Styler.format is display-only, so columns stay numerically
    sortable in st.dataframe. Use '{:,.0f}' / '${:,.0f}' for counts/wages and
    '{:+.1%}' for DECIMAL growth rates (0.052 → '+5.2%'). NaN renders blank.
    """
    fmt_map = {k: v for k, v in fmt_map.items() if k in df.columns}
    return df.style.format(fmt_map, na_rep='')


def _render_wage_detail_tab(labor_aggregated: pd.DataFrame, vintage: dict) -> None:
    if labor_aggregated.empty:
        st.info('No wage rows match your CIP filter.')
        return
    cols = [
        'CIPCODE', 'CIPTitle', 'PRIM_STATE', 'soc_count',
        'wage_a_median', 'wage_a_mean', 'wage_a_pct10', 'wage_a_pct90',
        'tot_emp', 'n_suppressed_wage',
    ]
    cols = [c for c in cols if c in labor_aggregated.columns]
    display = rename_for_display(labor_aggregated[cols], vintage)
    st.caption(
        f'Wages combined across each program\'s linked occupations using '
        f'{vintage.get("aggregation_label", "")}. '
        + labor_vintages.source_line(vintage, 'oews')
    )
    st.dataframe(
        _styled(display, {
            'Annual Median Wage': '${:,.0f}',
            'Annual Mean Wage': '${:,.0f}',
            'Wage — 10th Percentile': '${:,.0f}',
            'Wage — 90th Percentile': '${:,.0f}',
            'Total Employment': '{:,.0f}',
            '# of Linked SOC Occupations': '{:,.0f}',
            '# Suppressed Wage Cells': '{:,.0f}',
        }),
        hide_index=True, use_container_width=True,
    )


def _render_saturation_tab(saturation: pd.DataFrame, caveat: str) -> None:
    st.warning(caveat, icon='⚠️')
    if saturation.empty:
        st.info('No saturation rows — pick at least one CIP with a SOC mapping.')
        return
    st.dataframe(
        _styled(saturation.copy(), {
            'Annual Completions': '{:,.0f}',
            'Annual Openings': '{:,.0f}',
            'Completions per Opening': '{:,.2f}',
            'Median Annual Wage': '${:,.0f}',
        }),
        hide_index=True, use_container_width=True,
    )
    st.caption(
        '**Completions per Opening** = annual completions ÷ annual openings '
        '(>1 = more graduates than annual openings; <1 = fewer). The Reading '
        'column describes the arithmetic, not a recommendation — a program with '
        '"more completions than openings" may still be worth growing (graduates '
        'may leave the state, fill adjacent occupations, or pursue further study).'
    )


def _render_growth_openings_tab(
    labor_aggregated: pd.DataFrame, occupation_detail: pd.DataFrame, vintage: dict,
) -> None:
    if labor_aggregated.empty and occupation_detail.empty:
        st.info('No labor rows match your CIP filter.')
        return
    st.markdown('**By occupation**')
    st.caption(
        'Each linked occupation with its own figures. The total row sums annual '
        'openings across the occupations marked as counted. '
        + labor_vintages.source_line(vintage, 'projections', 'edd', 'oews', 'crosswalk')
    )
    st.dataframe(
        _styled(occupation_detail, {
            'U.S. Employment': '{:,.0f}',
            'U.S. Median Annual Wage': '${:,.0f}',
            'Projected 10-yr Growth % (BLS)': '{:+.1%}',
            'Annual Openings (BLS national)': '{:,.0f}',
            'State Employment': '{:,.0f}',
            'State Median Annual Wage': '${:,.0f}',
            'Projected 10-yr Growth % (CA)': '{:+.1%}',
            'Annual Openings (CA)': '{:,.0f}',
            'Median Annual Wage (CA EDD)': '${:,.0f}',
        }),
        hide_index=True, use_container_width=True,
    )
    st.markdown('**By program**')
    st.caption(
        f'BLS columns are national 10-year projections ({vintage.get("projections_span", "")}). '
        f'CA columns are CA EDD 10-year projections ({vintage.get("edd_span", "")}). Growth is the '
        'total % change over the window; openings are annual averages in whole jobs, summed '
        'across the occupations counted. The two windows differ.'
    )
    cols = [
        'CIPCODE', 'CIPTitle', 'PRIM_STATE',
        'bls_employment_change_pct', 'bls_openings_annual_avg',
        'ca_employment_change_pct', 'ca_openings_annual_avg',
        'ca_median_annual_wage',
    ]
    cols = [c for c in cols if c in labor_aggregated.columns]
    display = rename_for_display(labor_aggregated[cols].copy(), vintage)
    st.dataframe(
        _styled(display, {
            'Projected 10-yr Growth % (BLS)': '{:+.1%}',
            'Annual Openings (BLS national)': '{:,.0f}',
            'Projected 10-yr Growth % (CA)': '{:+.1%}',
            'Annual Openings (CA)': '{:,.0f}',
            'Median Annual Wage (CA)': '${:,.0f}',
        }),
        hide_index=True, use_container_width=True,
    )


def _render_unmatched_tab(unmatched: List[str], cip_titles: pd.DataFrame, cip_filter: List[str]) -> None:
    if cip_filter and not unmatched:
        st.success(
            'All of your selected CIPs are linked to occupations in the NCES crosswalk.'
        )
        return
    if not unmatched:
        st.info('No unmatched CIPs in this selection.')
        return
    title_lookup = dict(zip(cip_titles['CIPCODE'], cip_titles['CIPTitle']))
    rows = [{'CIP Code': c, 'CIP Title': title_lookup.get(c, ''),
             'Note': 'No occupation link in the NCES CIP-SOC crosswalk'}
            for c in unmatched]
    st.caption(
        f'{len(rows)} CIP code(s) in your selection have no occupation link and '
        f'therefore have no labor signal in this report.'
    )
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)


def _render_definitions_tab(varlist_df: pd.DataFrame, vintage: dict) -> None:
    st.caption(
        'IPEDS variable labels, award level / control / level / Carnegie codes, '
        'CAGR flag meanings, and labor field definitions.'
    )
    rows = []
    if not varlist_df.empty:
        for _, r in varlist_df.iterrows():
            rows.append({'Category': 'IPEDS Variable',
                         'Code': str(r.get('varName') or ''),
                         'Label': str(r.get('varTitle') or ''),
                         'Source': 'NCES IPEDS Completions dictionary'})
    for code, label in AWLEVEL_LABELS.items():
        rows.append({'Category': 'Award Level', 'Code': str(code), 'Label': label,
                     'Source': 'NCES IPEDS Completions dictionary (AWLEVEL)'})
    for code, label in CONTROL_LABELS.items():
        rows.append({'Category': 'Control', 'Code': str(code), 'Label': label,
                     'Source': 'NCES IPEDS Institutional Characteristics (HD)'})
    for code, label in ICLEVEL_LABELS.items():
        rows.append({'Category': 'Level (ICLEVEL)', 'Code': str(code), 'Label': label,
                     'Source': 'NCES IPEDS Institutional Characteristics (HD)'})
    for code in sorted(CARNEGIE_LABELS.keys()):
        rows.append({'Category': 'Carnegie Classification', 'Code': str(code),
                     'Label': CARNEGIE_LABELS[code],
                     'Source': '2021 Carnegie Basic Classification'})
    for code, desc in CAGR_FLAG_DEFINITIONS:
        rows.append({'Category': 'CAGR Flag', 'Code': code, 'Label': desc,
                     'Source': 'Tool calculation'})
    # Labor field definitions — every source name comes from the vintage list.
    oews = vintage.get('oews_label', '')
    proj = vintage.get('projections', '')
    edd = vintage.get('edd', '')
    census = vintage.get('census', '')
    for label, desc, source in [
        ('Median Annual Wage', '50th-percentile annual wage, national and by state. Combined across '
         f'a program\'s linked occupations using {vintage.get("aggregation_label", "")}.', oews),
        ('Total Employment', 'Employment in the linked occupations.', oews),
        ('Projected 10-yr Growth % (BLS)', 'National projected % change in employment over the projection window.', proj),
        ('Annual Openings (BLS national)', 'National average annual openings (growth + exits + transfers), '
         'in whole jobs, summed across the occupations counted.', proj),
        ('Typical Entry Education (BLS)', 'Education most workers need to enter the occupation.', proj),
        ('Projected 10-yr Growth % (CA)', 'California projected % change in employment over the projection window.', edd),
        ('Annual Openings (CA)', 'California total openings over the window ÷ years in the window, '
         'in whole jobs, summed across the occupations counted.', edd),
        ('Median Annual Wage (CA)', 'California median annual wage as published with the projections.', edd),
        ('State Population', 'Total state population.', census),
        ('State Population 18–24', 'State 18-to-24 age cohort.', census),
        ("State Adults 25+ w/ Bachelor's+", "Share of the 25+ population with a bachelor's degree or higher.", census),
    ]:
        rows.append({'Category': 'Labor Field', 'Code': label, 'Label': desc, 'Source': source})
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)


def _render_disclosure_tab(vintage: dict, saturation_caveat: str = '') -> None:
    st.markdown('**Source vintages**')
    st.dataframe(
        pd.DataFrame([
            ('IPEDS Completions', vintage.get('completions', '')),
            ('BLS OEWS (wages, employment)', vintage.get('oews', '')),
            ('BLS Projections (national growth, openings)', vintage.get('projections', '')),
            ('CA EDD (California growth, openings)', vintage.get('edd', '')),
            ('Census ACS (state population)', vintage.get('census', '')),
            ('CIP-SOC crosswalk', vintage.get('crosswalk', '')),
            ('Wages and growth combined across occupations by', vintage.get('aggregation_label', '')),
            ('Releases last compared with publishers', vintage.get('checked', '') or 'Not recorded'),
        ], columns=['Source', 'Vintage']),
        hide_index=True, use_container_width=True,
    )
    st.markdown('**Source note (paste into any report citing this data)**')
    st.info(vintage.get('disclosure', ''))
    if saturation_caveat:
        st.markdown('**Saturation ratio caveat**')
        st.warning(saturation_caveat, icon='⚠️')


# ---------------------------------------------------------------------------
# Main rendering
# ---------------------------------------------------------------------------

def render_results(selections: dict, v1_data: dict) -> None:
    metadata = v1_data['metadata']
    cip_titles = v1_data['cip_titles']
    ca_dict = v1_data['ca']
    unitids, label = _resolve_unitids_from_ui(selections, metadata, ca_dict=ca_dict)
    if not unitids:
        st.warning('No institutions match the current selection.')
        return

    states = selections['states']
    primary_state = states[0].upper() if len(states) == 1 else 'US'

    # Guard: a national query with no CIP filter pulls every institution with
    # any completion (~6,000) and every program — slow and rarely intended.
    if (selections['selection_mode'] == 'All institutions nationally'
            and not selections['cip_codes']):
        st.warning(
            'You picked **All institutions nationally** with **no CIP filter**. '
            'That pulls every institution with any completion (~6,000) across '
            'every program — the report will be large and slow to build. '
            'Add one or more CIP codes in the sidebar to scope it down.',
            icon='⚠️',
        )

    # Pre-loaded data (cached) → fast repeat queries. The IPEDS data and the
    # labor sources are read once per session, not per Generate click.
    labor_layer = cached_load_labor_layer(primary_state, selections['aggregation_mode'])

    with st.spinner('Building the report…'):
        dataset = reports_combine.build_combined_dataset(
            unitids=unitids,
            cip_codes=selections['cip_codes'] or None,
            award_levels=selections['award_levels'] or None,
            states=states if states else None,
            include_residual=selections['include_residual'],
            aggregation_mode=selections['aggregation_mode'],
            project_root=PROJECT_ROOT,
            label=label,
            quiet=True,
            v1_data=v1_data,
            labor_layer=labor_layer,
            soc_include=selections.get('soc_include'),
        )

    st.caption(
        f'Selection: **{len(unitids):,} institutions**  ·  '
        f'Primary geography: **{primary_state}**  ·  '
        f'Wages combined by: **{LABOR_MODE_OPTIONS[selections["aggregation_mode"]][0]}**'
    )

    with st.spinner('Writing Excel workbook…'):
        out_path = reports_writer.write_combined_workbook(dataset, REPORTS_DIR)
    st.download_button(
        label=f'⬇ Download Combined Excel  ({out_path.name})',
        data=out_path.read_bytes(),
        file_name=out_path.name,
        mime='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        use_container_width=True,
    )
    st.caption('Use the download button above to save the workbook to your computer.')

    completions = dataset['completions']
    labor_long = dataset.get('labor_long', pd.DataFrame())
    labor_filtered = dataset.get('labor_aggregated_filtered', labor_long)
    unmatched_filtered = dataset.get('unmatched_filtered', [])
    saturation = dataset.get('saturation', pd.DataFrame())
    saturation_caveat = dataset.get('saturation_caveat', '')
    vintage = dataset['vintage']
    occupation_detail = dataset.get('occupation_detail', pd.DataFrame())
    years_cfg = completions['years_cfg']
    start_year = years_cfg['cagr_start_year']
    end_year = years_cfg['cagr_end_year']
    n_selected = len(unitids)

    tabs = st.tabs([
        'Institutions',
        'CAGR by Institution',
        'Market View',
        'Labor View',
        'Wage Detail',
        'Growth & Openings',
        'Saturation',
        'Unmatched CIPs',
        'Definitions',
        'Disclosure',
    ])
    with tabs[0]:
        st.subheader('Institutions with completions in your filtered programs')
        _render_institutions_tab(completions['institutions_view'], n_selected)
    with tabs[1]:
        st.subheader('CAGR by institution × CIP × award level')
        _render_cagr_tab(completions['cagr_df'], start_year, end_year)
    with tabs[2]:
        st.subheader('Market view — selected institutions vs. national')
        market_view_long = dataset.get(
            'market_view_long_augmented', completions['market_view_long'],
        )
        _render_market_view_tab(market_view_long, start_year, end_year)
    with tabs[3]:
        st.subheader('Labor view — long format, filtered to your CIPs')
        _render_labor_long_tab(labor_long, primary_state, vintage)
    with tabs[4]:
        st.subheader('Wage detail — per CIP × state')
        _render_wage_detail_tab(labor_filtered, vintage)
    with tabs[5]:
        st.subheader('Growth & openings — BLS national vs CA EDD')
        _render_growth_openings_tab(labor_filtered, occupation_detail, vintage)
    with tabs[6]:
        st.subheader('Saturation — completions vs. labor openings')
        _render_saturation_tab(saturation, saturation_caveat)
    with tabs[7]:
        st.subheader('Unmatched CIPs')
        _render_unmatched_tab(unmatched_filtered, cip_titles, selections['cip_codes'])
    with tabs[8]:
        st.subheader('Definitions')
        _render_definitions_tab(completions['varlist_df'], vintage)
    with tabs[9]:
        st.subheader('Sources & method')
        _render_disclosure_tab(vintage, saturation_caveat)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    st.set_page_config(
        page_title='APU · IPEDS Completions + Labor Market',
        page_icon='📊',
        layout='wide',
        initial_sidebar_state='expanded',
    )
    st.markdown(
        f"<h1 style='color: {APU_BRICK_RED}; margin-bottom: 0;'>"
        "IPEDS Completions + Labor Market</h1>"
        "<p style='color: #77787B; margin-top: 0.25rem;'>"
        "Azusa Pacific University · Strategic Planning</p>",
        unsafe_allow_html=True,
    )

    with st.spinner('Loading IPEDS data (one-time per session, ~10 seconds)…'):
        v1_data = cached_load_v1_data()

    selections = render_sidebar(v1_data)
    if selections is None:
        st.info(
            'Pick institutions and program filters in the sidebar, then click '
            '**Generate Combined Report**.'
        )
        return
    render_results(selections, v1_data)


if __name__ == '__main__':
    main()
