"""
app_v2.py — Streamlit web interface for IPEDS Completions + Labor Market.

Run with:
    python3 -m streamlit run src/app_v2.py --server.port 8502
or double-click `Launch IPEDS Tool v2.command` at the project root.

Layout: filters in the sidebar (Generate button first), results in five tabs —
Summary, Institutions, Market, Labor, Notes. The filters are also written to
the page address, so a copied link reopens the same report.

Every source year shown on screen comes from the vintage list
(labor.vintages), which is filled from the data files that were loaded.
"""
from __future__ import annotations

import datetime
import inspect
import json
import os
import shutil
import sys
import tempfile
import threading
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import altair as alt
import pandas as pd
import streamlit as st

# Bump pandas Styler cell cap.
pd.set_option('styler.render.max_elements', 5_000_000)

# Above this row count the table's numbers are formatted by the table itself
# rather than cell by cell in Python (which takes seconds on a long table and
# is repeated on every click). The reader sees the same formats either way.
STYLER_ROW_THRESHOLD = int(os.environ.get('IPEDS_LONG_TABLE_ROWS') or 2000)

# A report with more table rows than this gets its Excel workbook only when
# asked for: the workbook takes far longer to write than the report to build.
# (Rows = institution-by-program rows plus Market rows. A report with no
# program chosen is always over the line, because its Market table covers
# every program in the country.)
WORKBOOK_ON_REQUEST_ROWS = int(os.environ.get('IPEDS_WORKBOOK_ON_REQUEST_ROWS') or 5000)

# A report with more programs than this gets no Excel workbook on the web: the
# memory needed to write one grows with the report, and past the host's limit
# the app is stopped for everyone using it. Measured 8 December 2026: writing
# the workbook takes about 0.9 GB above the app's resting memory at 26,000
# programs (all of California) and about 2.6 GB at 267,000 (all U.S., every
# program), which stopped the campus copy at its 4 GB limit. At 100,000 the
# estimate is about 1.5 GB. The largest state has about 26,000 programs, so
# every single state and most groups of states are under the line. The
# command line has no such limit.
WORKBOOK_MAX_PROGRAMS = int(os.environ.get('IPEDS_WORKBOOK_MAX_PROGRAMS') or 100_000)

# One workbook is written at a time, so two large ones cannot add their memory together.
_WORKBOOK_LOCK = threading.Lock()

# How to ask for a full-width chart. Streamlit renamed the option: newer
# releases take width='stretch' and warn that the old name will be removed;
# the oldest release this app supports only knows the old name.
CHART_FULL_WIDTH = (
    {'width': 'stretch'} if 'width' in inspect.signature(st.altair_chart).parameters
    else {'use_container_width': True}
)

# The number formats used in every table.
FMT_COUNT = '{:,.0f}'    # 1,647
FMT_MONEY = '${:,.0f}'   # $142,721
FMT_PCT = '{:+.1%}'      # +22.9%
FMT_RATIO = '{:,.2f}'    # 0.43

# Shown where a program code has no title in the NCES crosswalk.
NO_TITLE = 'Title not in the NCES crosswalk'

# Number columns that are labels, not quantities: shown exactly as stored.
PLAIN_NUMBER_COLUMNS = frozenset({'IPEDS ID'})

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / 'src'))

import auth_cas  # noqa: E402
from core import crosswalk as core_crosswalk  # noqa: E402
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
from reports import brief as reports_brief  # noqa: E402
from reports import combine as reports_combine  # noqa: E402
from reports import selection as reports_selection  # noqa: E402
from reports import summary as reports_summary  # noqa: E402
from reports import writer as reports_writer  # noqa: E402

# APU brand colors
APU_BRICK_RED = '#A8353A'
APU_GRAY = '#77787B'

# CAGR cell colors (match the Excel workbook)
CAGR_POS_FILL = '#C6EFCE'
CAGR_NEG_FILL = '#FFC7CE'
CAGR_NA_FILL = '#BCBDC0'

YEARS_YAML = PROJECT_ROOT / 'config' / 'years.yaml'
CIP_FILTER_YAML = PROJECT_ROOT / 'config' / 'cip_filter.yaml'
DATA_RAW = PROJECT_ROOT / 'data' / 'raw'
DATA_DICT = PROJECT_ROOT / 'data' / 'dictionary'
# Where the workbook is written before it is served. A host with a read-only
# file system sets IPEDS_REPORTS_DIR to a writable folder.
REPORTS_DIR = Path(os.environ.get('IPEDS_REPORTS_DIR') or PROJECT_ROOT / 'output' / 'reports')


def writable_reports_dir(preferred: Path = REPORTS_DIR) -> Path:
    """The preferred folder when it can be written to, otherwise a temporary one."""
    try:
        preferred.mkdir(parents=True, exist_ok=True)
        probe = preferred / '.write_test'
        probe.write_text('')
        probe.unlink()
        return preferred
    except OSError:
        return Path(tempfile.mkdtemp(prefix='ipeds_reports_'))

TAB_NAMES = ['Summary', 'Institutions', 'Market', 'Labor', 'Notes']

# A brief is one page per program; past this many it stops being a brief.
BRIEF_MAX_PROGRAMS = 12

# How institutions are chosen: internal key → label shown.
MODES: Dict[str, str] = {
    'state': 'By state',
    'peers': 'Peer set',
    'national': 'All U.S. institutions',
    'unitids': 'Pick institutions',
}
MODE_LABEL_TO_KEY = {v: k for k, v in MODES.items()}

# Award-level quick picks → award-level codes.
QUICK_PICKS: Dict[str, List[int]] = {
    "Bachelor's": [5],
    "Master's": [7],
    'Doctoral': [17, 18, 19],
}

# Sector filter: label → NCES control code.
SECTORS: Dict[str, int] = {label: code for code, label in CONTROL_LABELS.items()}

# How wages and growth are combined across a program's occupations.
WAGE_METHODS: Dict[str, Tuple[str, str]] = {
    labor_aggregator.MODE_WEIGHTED: (
        'Weighted by employment (recommended)',
        'Larger occupations count for more, so the figure reflects where most '
        'graduates work.',
    ),
    labor_aggregator.MODE_MEDIAN: (
        'Middle value (median)',
        'Takes the middle occupation and treats every linked occupation the same.',
    ),
}
WAGE_LABEL_TO_KEY = {v[0]: k for k, v in WAGE_METHODS.items()}


# ---------------------------------------------------------------------------
# Cached data — everything slow is read once, when the app starts
# ---------------------------------------------------------------------------

@st.cache_resource(show_spinner=False)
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


@st.cache_resource(show_spinner=False)
def cached_load_labor_sources() -> dict:
    """Wage, projection and population files — read once at startup."""
    return reports_combine.load_labor_sources(PROJECT_ROOT)


@st.cache_resource(show_spinner=False)
def cached_option_maps() -> dict:
    """Label ↔ code maps for the sidebar pickers."""
    data = cached_load_v1_data()
    cip_titles = data['cip_titles']
    metadata = data['metadata']
    cip_map = {}
    if not cip_titles.empty:
        for code, title in zip(cip_titles['CIPCODE'], cip_titles['CIPTitle']):
            if isinstance(code, str):
                cip_map[f'{code} — {title}' if title else code] = code
    inst = metadata.dropna(subset=['UNITID']).sort_values('INSTNM')
    inst_map = {
        f'{name} ({city}, {state}) — {int(unitid)}': int(unitid)
        for name, city, state, unitid in zip(inst['INSTNM'], inst['CITY'], inst['STABBR'], inst['UNITID'])
    }
    aw_map = {label: code for code, label in AWLEVEL_LABELS.items()}
    pairs = data['crosswalk']
    pairs = pairs[
        (pairs['CIPCODE'] != core_crosswalk.SENTINEL_CIP)
        & (pairs['SOCCode'] != core_crosswalk.SENTINEL_SOC)
    ]
    return {
        'cip': dict(sorted(cip_map.items(), key=lambda kv: kv[1])),
        'cip_by_code': {v: k for k, v in cip_map.items()},
        'inst': inst_map,
        'inst_by_id': {v: k for k, v in inst_map.items()},
        'aw': aw_map,
        'aw_by_code': {v: k for k, v in aw_map.items()},
        'states': sorted(metadata['STABBR'].dropna().unique().tolist()),
        'crosswalk_pairs': pairs,
        'presets': reports_selection.load_presets(PROJECT_ROOT),
    }


def _soc_options(cip_codes: List[str]) -> Dict[str, str]:
    """Label → SOC code for the occupations linked to the chosen programs."""
    if not cip_codes:
        return {}
    linked = labor_occupations.linked_occupations(
        cached_option_maps()['crosswalk_pairs'], cip_codes,
        cached_load_labor_sources()['projections'],
    ).drop_duplicates('SOCCode')
    return {f'{code} — {title}': code for code, title in zip(linked['SOCCode'], linked['SOCTitle'])}


def _selection_key(selections: dict) -> str:
    return json.dumps(selections, sort_keys=True)


@st.cache_resource(show_spinner=False, max_entries=8)
def cached_dataset(selection_key: str) -> Optional[dict]:
    """Build the report for one set of filters. None when no institution matches."""
    selections = json.loads(selection_key)
    v1_data = cached_load_v1_data()
    unitids, label = resolve_unitids(selections, v1_data['metadata'], v1_data['ca'])
    if not unitids:
        return None
    # Labor geography: the state(s) chosen, or the one state every selected
    # institution shares (a peer set in California gets California figures).
    if selections['mode'] == 'state':
        states = selections.get('states') or []
    else:
        shared = reports_selection.common_state(v1_data['metadata'], unitids)
        states = [shared] if shared else []
    dataset = reports_combine.build_combined_dataset(
        unitids=unitids,
        cip_codes=selections.get('cip_codes') or None,
        award_levels=selections.get('award_levels') or None,
        states=states or None,
        include_residual=bool(selections.get('include_residual')),
        aggregation_mode=selections.get('aggregation_mode', labor_aggregator.MODE_WEIGHTED),
        project_root=PROJECT_ROOT,
        label=label,
        quiet=True,
        v1_data=v1_data,
        labor_sources=cached_load_labor_sources(),
        soc_include=selections.get('soc_include'),
        second_majors=bool(selections.get('second_majors')),
    )
    dataset['n_selected'] = len(unitids)
    return dataset


@st.cache_resource(show_spinner=False, max_entries=4)
def cached_brief(selection_key: str, scope: str) -> bytes:
    """The Word program brief for one set of filters."""
    return reports_brief.brief_bytes(cached_dataset(selection_key), scope=scope)


@st.cache_resource(show_spinner=False, max_entries=4)
def cached_workbook(selection_key: str) -> Tuple[str, bytes]:
    """The Excel workbook for one set of filters: (file name, bytes)."""
    dataset = cached_dataset(selection_key)
    # Each workbook gets a folder of its own. File names carry a time stamp to
    # the second, so two people building the same report at the same moment
    # would otherwise write, read and remove the same file.
    with _WORKBOOK_LOCK:
        work_dir = Path(tempfile.mkdtemp(prefix='workbook_', dir=writable_reports_dir()))
        try:
            out_path = reports_writer.write_combined_workbook(dataset, work_dir)
            data = out_path.read_bytes()
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)   # served from memory; nothing stays on disk
    return out_path.name, data


# ---------------------------------------------------------------------------
# Institution selection
# ---------------------------------------------------------------------------

def resolve_unitids(
    selections: dict,
    metadata: pd.DataFrame,
    ca_dict: Optional[Dict[int, pd.DataFrame]] = None,
) -> Tuple[List[int], str]:
    """Turn the institution filters into a UNITID list and a file-name label."""
    mode = selections.get('mode', 'state')
    # Sector filter narrows state and national selections. A peer set
    # or hand-picked list is taken as given.
    metadata = reports_selection.apply_sector(metadata, selections.get('controls'))
    sector_ids = set(metadata['UNITID'].dropna().astype(int)) if selections.get('controls') else None
    if mode == 'peers':
        return sorted(set(int(u) for u in selections.get('unitids') or [])), selections.get('preset') or 'peers'
    if mode == 'national':
        # Every institution with at least one completion in the chosen
        # programs (or every institution if no program is chosen).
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
        if sector_ids is not None:
            uids &= sector_ids
        return sorted(uids), 'national'
    if mode == 'state':
        states = selections.get('states') or []
        if not states:
            return [], 'custom'
        df = metadata[metadata['STABBR'].isin(states)]
        return sorted(int(u) for u in df['UNITID'].dropna()), '_'.join(sorted(states))
    if mode == 'unitids':
        return sorted(set(int(u) for u in selections.get('unitids') or [])), 'custom'
    return [], 'custom'


# ---------------------------------------------------------------------------
# Filters ⇄ page address
# ---------------------------------------------------------------------------

def init_state_from_link(maps: dict, cip_cfg: dict) -> None:
    """
    First run of a session: fill the sidebar from the page address (a shared
    link) or from the defaults. A link with filters also runs the report.
    """
    if st.session_state.get('_initialized'):
        return
    st.session_state['_initialized'] = True
    params = reports_summary.decode_params({k: st.query_params[k] for k in st.query_params})
    ss = st.session_state

    mode = params.get('mode', 'state')
    # A link saved with a way of choosing institutions that is no longer
    # offered opens on the default view with a note, and runs nothing.
    retired_mode = mode not in MODES
    if retired_mode:
        mode = 'state'
        ss['_link_note'] = (
            'This link chose institutions in a way the tool no longer offers. '
            'Choose institutions in the sidebar, then press **Generate report**. '
            'For a fixed group of schools, use **Peer set** or **Pick institutions**.'
        )
    ss['w_mode'] = MODES[mode]
    states = [s.upper() for s in params.get('states', [])]
    ss['w_states'] = [s for s in states if s in maps['states']] or (
        ['CA'] if ('CA' in maps['states'] and 'states' not in params) else [])
    ss['w_unitids'] = [maps['inst_by_id'][u] for u in params.get('unitids', []) if u in maps['inst_by_id']]

    cips = params.get('cip_codes', cip_cfg.get('cip_codes', []))
    ss['w_cips'] = [maps['cip_by_code'][c] for c in cips if c in maps['cip_by_code']]

    award_levels = params.get('award_levels', cip_cfg.get('award_levels', []))
    quick, other = [], list(award_levels)
    for name, codes in QUICK_PICKS.items():
        if all(c in other for c in codes):
            quick.append(name)
            other = [c for c in other if c not in codes]
    ss['w_quick'] = quick
    ss['w_aw'] = [maps['aw_by_code'][c] for c in other if c in maps['aw_by_code']]

    presets = maps['presets']
    preset_key = params.get('preset')
    preset = next((p for p in presets if p['key'] == preset_key), presets[0] if presets else None)
    if preset:
        ss['w_preset'] = preset['name']
        chosen = [u for u in params.get('unitids', []) if u in preset['unitids']] if mode == 'peers' else []
        ss['w_peers'] = [maps['inst_by_id'][u] for u in (chosen or preset['unitids']) if u in maps['inst_by_id']]
    by_code = {code: label for label, code in SECTORS.items()}
    ss['w_sector'] = [by_code[c] for c in params.get('controls', []) if c in by_code]
    ss['w_major2'] = bool(params.get('second_majors', False))
    ss['w_resid'] = bool(params.get('include_residual', False))
    wage = params.get('aggregation_mode', labor_aggregator.MODE_WEIGHTED)
    ss['w_wage'] = WAGE_METHODS.get(wage, WAGE_METHODS[labor_aggregator.MODE_WEIGHTED])[0]
    ss['_link_soc'] = params.get('soc_include')   # applied when the occupation picker first appears
    # A link that names any filter runs its report straight away.
    ss['_run_on_load'] = bool(params) and not retired_mode


def write_link(selections: dict) -> None:
    """Put the applied filters in the page address so the link can be shared."""
    wanted = reports_summary.encode_selections(selections)
    current = {k: st.query_params[k] for k in st.query_params}
    if current != wanted:
        st.query_params.clear()
        st.query_params.update(wanted)


# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------

def render_sidebar(v1_data: dict, maps: dict) -> Tuple[dict, bool]:
    """Draw the filters. Returns (current selections, Generate clicked)."""
    years_cfg: dict = v1_data['years_cfg']
    sb = st.sidebar

    # The button comes first so it is always in view; the filters below it
    # are read in the same pass.
    generate = sb.button('Generate report', type='primary', width='stretch', key='w_generate')
    sb.caption('Change filters below, then press the button.')

    sb.header('Institutions')
    mode_label = sb.radio(
        'Which institutions', options=list(MODES.values()), key='w_mode',
        help='Choosing one state also sets the state used for wages and job openings. '
             'With several states, labor figures are shown for the U.S. only.',
    )
    mode = MODE_LABEL_TO_KEY[mode_label]
    states: List[str] = []
    unitids: List[int] = []
    if mode == 'national':
        sb.caption('Every institution with a completion in the programs you choose below.')
    elif mode == 'state':
        states = sb.multiselect('State', options=maps['states'], key='w_states')
    elif mode == 'unitids':
        picks = sb.multiselect(
            'Institutions', options=list(maps['inst'].keys()), key='w_unitids',
            placeholder='Type a name',
        )
        unitids = [maps['inst'][p] for p in picks]
    preset_key = ''
    if mode == 'peers':
        presets = maps['presets']
        if not presets:
            sb.caption('No peer sets are defined in config/peer_presets.yaml.')
        else:
            names = [p['name'] for p in presets]
            preset = presets[names.index(sb.selectbox('Peer set', options=names, key='w_preset'))]
            preset_key = preset['key']
            members = [maps['inst_by_id'][u] for u in preset['unitids'] if u in maps['inst_by_id']]
            if any(m not in members for m in st.session_state.get('w_peers', [])):
                st.session_state['w_peers'] = members
            picks = sb.multiselect('Institutions in the set', options=members, key='w_peers')
            unitids = [maps['inst'][p] for p in picks]
    controls: List[int] = []
    if mode in ('state', 'national'):
        sector_picks = sb.pills(
            'Sector', options=list(SECTORS.keys()), selection_mode='multi', key='w_sector',
            help='Limits the selected institutions. Leave empty for all sectors. '
                 'National figures always cover every sector.',
        ) or []
        controls = sorted(SECTORS[p] for p in sector_picks)

    sb.header('Programs')
    cip_picks = sb.multiselect(
        'Programs (CIP codes)', options=list(maps['cip'].keys()), key='w_cips',
        placeholder='Type a code or a title; leave empty for all',
    )
    cip_codes = [maps['cip'][p] for p in cip_picks]

    quick = sb.pills(
        'Award level quick picks', options=list(QUICK_PICKS.keys()),
        selection_mode='multi', key='w_quick',
    ) or []
    aw_picks = sb.multiselect(
        'Other award levels', options=list(maps['aw'].keys()), key='w_aw',
        placeholder='Leave both empty for all levels',
    )
    award_levels = sorted({c for q in quick for c in QUICK_PICKS[q]} | {maps['aw'][p] for p in aw_picks})

    # Which linked occupations count toward openings. Offered once programs
    # are chosen; every linked occupation counts unless one is removed.
    soc_include: Optional[List[str]] = None
    soc_map = _soc_options(cip_codes)
    if soc_map:
        soc_key = 'w_socs_' + '_'.join(sorted(cip_codes))
        if soc_key not in st.session_state:
            from_link = st.session_state.pop('_link_soc', None)
            by_code = {v: k for k, v in soc_map.items()}
            st.session_state[soc_key] = (
                [by_code[c] for c in from_link if c in by_code] if from_link is not None
                else list(soc_map.keys())
            )
        soc_picks = sb.multiselect(
            'Occupations counted toward job openings', options=list(soc_map.keys()), key=soc_key,
            help='Each program is linked to one or more occupations. Annual openings are added '
                 'up across the occupations listed here. Remove one if few of its hires come '
                 'from this program (for example, college teachers for a clinical degree).',
        )
        picked = sorted({soc_map[p] for p in soc_picks})
        if len(picked) < len(set(soc_map.values())):
            soc_include = picked

    with sb.expander('More options'):
        second_majors = st.checkbox(
            'Count second majors too', key='w_major2',
            help='Adds second majors to first majors. Counts then mean majors awarded, not '
                 'graduates: a double major is counted under both programs.',
        )
        include_residual = st.checkbox(
            'Include "other / not classified" program rows', key='w_resid',
            help='Adds the catch-all rows NCES reports under two-digit codes such as 99.',
        )
        wage_label = st.selectbox(
            'How to combine wages across occupations',
            options=[v[0] for v in WAGE_METHODS.values()], key='w_wage',
        )
        aggregation_mode = WAGE_LABEL_TO_KEY[wage_label]
        st.caption(WAGE_METHODS[aggregation_mode][1] + ' Job openings are always added up.')

    years = years_cfg['years']
    note = f'Completions cover {years[0]}–{years[-1]}.'
    prov = years_cfg.get('provisional_years', [])
    if prov:
        note += f' {", ".join(str(y) for y in prov)} is the NCES provisional release and may be revised.'
    sb.caption(note)

    selections = {
        'mode': mode,
        'states': sorted(states),
        'unitids': sorted(unitids),
        'cip_codes': sorted(cip_codes),
        'award_levels': award_levels,
        'include_residual': bool(include_residual),
        'aggregation_mode': aggregation_mode,
        'soc_include': soc_include,
        'controls': controls,
        'preset': preset_key,
        'second_majors': bool(second_majors),
    }
    return selections, generate


# ---------------------------------------------------------------------------
# Table helpers
# ---------------------------------------------------------------------------

def _award_label(v) -> str:
    """Award-level code → the NCES label (blank for missing)."""
    if v is None or (isinstance(v, float) and pd.isna(v)) or v is pd.NA:
        return ''
    try:
        code = int(v)
    except (TypeError, ValueError):
        return str(v)
    return AWLEVEL_LABELS.get(code, str(code))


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


def pinned_columns(df: pd.DataFrame, pin: int) -> dict:
    """Column settings that keep the first `pin` columns in view while scrolling sideways."""
    return {col: st.column_config.Column(pinned=True) for col in list(df.columns)[:pin]}


def unformatted_number_columns(df: pd.DataFrame, formats: dict) -> List[str]:
    """Number columns with no format chosen for them (they would show raw, e.g. 0.0558)."""
    return [
        c for c in df.columns
        if pd.api.types.is_numeric_dtype(df[c]) and not pd.api.types.is_bool_dtype(df[c])
        and c not in formats and c not in PLAIN_NUMBER_COLUMNS
    ]


def label_untitled_programs(df: pd.DataFrame) -> pd.DataFrame:
    """
    A program code NCES added after the crosswalk was published has no title
    there (49.0109 is one). Say so in the Program column rather than leave the
    name blank.
    """
    if 'Program' in df.columns and df['Program'].isna().any():
        return df.assign(Program=df['Program'].where(df['Program'].notna(), NO_TITLE))
    return df


def long_table(df: pd.DataFrame, formats: dict, config: dict) -> Tuple[pd.DataFrame, dict]:
    """
    A long table made ready for the table's own number formatting: the frame to
    show and its column settings. Percent columns are scaled to percentage
    points so the table can print them with a sign and a % mark; everything
    else keeps its value. Missing values show as blank cells.
    """
    out = df.copy()
    config = dict(config)
    for col, spec in formats.items():
        values = pd.to_numeric(out[col], errors='coerce').astype(float)
        pinned = True if col in config else None
        if spec == FMT_PCT:
            out[col] = values * 100
            config[col] = st.column_config.NumberColumn(format='%+.1f%%', pinned=pinned)
        elif spec == FMT_MONEY:
            out[col] = values
            config[col] = st.column_config.NumberColumn(format='dollar', step=1, pinned=pinned)
        elif spec == FMT_RATIO:
            out[col] = values
            config[col] = st.column_config.NumberColumn(format='localized', step=0.01, pinned=pinned)
        else:   # FMT_COUNT and _fmt_int_blank: whole numbers with thousands separators
            out[col] = values
            config[col] = st.column_config.NumberColumn(format='localized', step=1, pinned=pinned)
    for col in out.columns:
        # Any text column, however pandas stores it (the storage type changed in pandas 3).
        if (col not in formats and not pd.api.types.is_numeric_dtype(out[col])
                and out[col].isna().any()):
            out[col] = out[col].where(out[col].notna(), '')
    return out, config


def show_table(
    df: pd.DataFrame,
    formats: Optional[dict] = None,
    *,
    pin: int = 2,
    source: str = '',
    cagr_fill: bool = False,
    key: Optional[str] = None,
) -> None:
    """
    One table, the same way everywhere: first columns frozen, numbers
    formatted, and the source and vintage on the line beneath it.
    """
    formats = {k: v for k, v in (formats or {}).items() if k in df.columns}
    df = label_untitled_programs(df)
    raw = unformatted_number_columns(df, formats)
    if raw and os.environ.get('IPEDS_STRICT_TABLES'):
        # The tests switch this on, so a new number column cannot ship unformatted.
        raise AssertionError(f'number columns with no format: {raw}')
    config = pinned_columns(df, pin)
    if len(df) > STYLER_ROW_THRESHOLD:
        shown, config = long_table(df, formats, config)
        st.dataframe(shown, hide_index=True, width='stretch', column_config=config, key=key)
        if cagr_fill:
            st.caption('Colour shading of growth rates is off for a table this long. '
                       'The Excel workbook keeps it.')
    else:
        sty = df.style.format(formats, na_rep='')
        if cagr_fill:
            for col in [c for c in df.columns if 'CAGR' in str(c)]:
                sty = sty.map(_style_cagr_cell, subset=[col])
        st.dataframe(sty, hide_index=True, width='stretch', column_config=config, key=key)
    if source:
        st.caption(source)


def how_to_read(lines: List[str], label: str = 'How to read this') -> None:
    """Caveats, collapsed until asked for."""
    with st.expander(label):
        st.markdown('\n'.join(f'- {line}' for line in lines))


# ---------------------------------------------------------------------------
# Summary tab
# ---------------------------------------------------------------------------

def _pct(v, signed: bool = True) -> str:
    if v is None or pd.isna(v):
        return 'n/a'
    return f'{v:+.1%}' if signed else f'{v:.1%}'


def _num(v, prefix: str = '') -> str:
    if v is None or pd.isna(v):
        return 'n/a'
    return f'{prefix}{v:,.0f}'


def trend_chart(trend: pd.DataFrame, start_year: int) -> alt.Chart:
    """Completions indexed to the first year, selected vs national."""
    long = pd.concat([
        pd.DataFrame({'Year': trend['Year'].astype(str), 'Group': 'Selected institutions',
                      'Index': trend['Selected Index'], 'Completions': trend['Selected']}),
        pd.DataFrame({'Year': trend['Year'].astype(str), 'Group': 'National',
                      'Index': trend['National Index'], 'Completions': trend['National']}),
    ]).dropna(subset=['Index'])
    return (
        alt.Chart(long)
        .mark_line(point=True, strokeWidth=3)
        .encode(
            x=alt.X('Year:O', title=None, axis=alt.Axis(labelAngle=0)),
            y=alt.Y('Index:Q', title=f'Completions ({start_year} = 100)', scale=alt.Scale(zero=False)),
            color=alt.Color('Group:N', title=None,
                            scale=alt.Scale(domain=['Selected institutions', 'National'],
                                            range=[APU_BRICK_RED, APU_GRAY]),
                            legend=alt.Legend(orient='top')),
            tooltip=['Group', 'Year', alt.Tooltip('Completions:Q', format=','),
                     alt.Tooltip('Index:Q', format='.1f')],
        )
        .properties(height=300)
    )


def render_summary_tab(dataset: dict) -> None:
    vintage = dataset['vintage']
    head = reports_summary.headline(dataset)
    start, end = head['start_year'], head['end_year']
    labor = reports_summary.labor_headline(dataset)

    # Two rows of three, so labels stay readable on a laptop screen.
    sel, nat = head['selected'], head['national']
    row1 = st.columns(3)
    row1[0].metric(
        f'{end} completions, selected', _num(sel['completions']),
        delta=f"{_pct(sel['change'])} since {start}" if not pd.isna(sel['change']) else None,
        border=True,
        help=f"Awards conferred by the selected institutions. Average yearly change {_pct(sel['cagr'])}.",
    )
    row1[1].metric(
        f'{end} completions, national', _num(nat['completions']),
        delta=f"{_pct(nat['change'])} since {start}" if not pd.isna(nat['change']) else None,
        border=True,
        help=f"All U.S. institutions, same programs and award levels. Average yearly change {_pct(nat['cagr'])}.",
    )
    row1[2].metric(
        'Selected share of national', _pct(head['share_of_national'], signed=False), border=True,
        help=f'Selected completions as a share of national completions in {end}.',
    )
    small = [f"{name} completions were {_num(group['start_completions'])} in {start}"
             for name, group in (('selected', sel), ('national', nat)) if group['small_base']]
    if small:
        st.caption(f"No change since {start} is shown where {' and '.join(small)}: fewer than "
                   f'{reports_summary.MIN_BASE_FOR_CHANGE} is too few for a percentage to mean much.')
    if labor:
        us = labor['national']
        st_row = labor['state'] or us
        where = labor['state_name'] if labor['state'] else 'U.S.'
        has_state_projection = labor['state'] is not None and not pd.isna(st_row['Annual Openings'])
        proj = st_row if has_state_projection else us
        proj_where = where if has_state_projection else 'U.S.'
        row2 = st.columns(3)
        row2[0].metric(
            f'Median wage, {where}', _num(st_row['Median Annual Wage'], '$'), border=True,
            help=f"U.S.: {_num(us['Median Annual Wage'], '$')}. {vintage.get('oews_label', '')}.",
        )
        row2[1].metric(
            f'Projected job growth, {proj_where}', _pct(proj['Projected 10-yr Growth %']), border=True,
            help=f"Ten-year change in employment. U.S.: {_pct(us['Projected 10-yr Growth %'])}. "
                 f"{proj['Projection Source']}.",
        )
        row2[2].metric(
            f'Job openings a year, {proj_where}', _num(proj['Annual Openings']), border=True,
            help=f"Added up across {_num(proj['Occupations Counted'])} linked occupation(s). "
                 f"U.S.: {_num(us['Annual Openings'])}. {proj['Projection Source']}.",
        )
        st.caption(
            f"Wage and job figures cover {_num(us['Occupations Counted'])} linked occupation(s); "
            'see the Labor tab for each one. '
            + labor_vintages.source_line(vintage, 'oews', 'projections',
                                         *(['edd'] if dataset['primary_state'] == 'CA' else []))
        )
    else:
        st.caption('Wage, job growth and openings are listed by program below — they cannot be '
                   'added together across programs.')

    left, right = st.columns([3, 2])
    trend = reports_summary.trend_frame(dataset)
    with left:
        st.markdown(f'**Completions trend, {start}–{end}**')
        if trend['Selected Index'].notna().any() or trend['National Index'].notna().any():
            st.altair_chart(trend_chart(trend, start), **CHART_FULL_WIDTH)
        else:
            st.info(f'Fewer than {reports_summary.MIN_BASE_FOR_CHANGE} completions in the first year, '
                    'so a trend line cannot be drawn.')
    with right:
        st.markdown('**Completions by year**')
        show_table(
            trend[['Year', 'Selected', 'National']].assign(Year=trend['Year'].astype(str)),
            {'Selected': '{:,.0f}', 'National': '{:,.0f}'}, pin=1,
            source=labor_vintages.source_line(vintage, 'completions'),
        )

    st.markdown('**By program**')
    bp = reports_summary.by_program(dataset)
    formats = {}
    for col in bp.columns:
        if 'Completions' in col or 'Openings' in col:
            formats[col] = '{:,.0f}'
        elif 'Change' in col or 'Growth' in col:
            formats[col] = '{:+.1%}'
        elif 'Wage' in col:
            formats[col] = '${:,.0f}'
    show_table(bp, formats, source=labor_vintages.source_line(
        vintage, 'completions', 'oews', 'projections', *(['edd'] if dataset['primary_state'] == 'CA' else [])))

    how_to_read([
        ('**Completions** here count first and second majors, so a graduate with a double major '
         'is counted under both programs. ' if dataset.get('second_majors') else
         '**Completions** are awards conferred, first majors only. ')
        + 'They cover the programs and award levels in your filters. "Selected" is the '
        'institutions you chose; "National" is every U.S. institution.',
        f'**Change since {start}** is the total change over the five reporting years, not a '
        'yearly rate. ' + reports_summary.SMALL_BASE_NOTE + ' The trend line is not drawn for '
        'that group either; the counts are in the table beside the chart.',
        '**Wages** come from a different year than completions, and **projections** look ten '
        'years ahead from their own base year. Compare levels, not year-to-year movement, '
        'across sources.',
        '**Job openings** are added up across the occupations linked to the program. A linked '
        'occupation usually hires from many programs, so openings overstate the jobs open to '
        'this program\'s graduates alone.',
        'Outside California the tool has no state projection; growth and openings shown are '
        'for the U.S.',
    ])


# ---------------------------------------------------------------------------
# Institutions tab
# ---------------------------------------------------------------------------

def render_institutions_tab(dataset: dict) -> None:
    completions = dataset['completions']
    vintage = dataset['vintage']
    years_cfg = completions['years_cfg']
    start_year, end_year = years_cfg['cagr_start_year'], years_cfg['cagr_end_year']
    institutions_view = completions['institutions_view']
    n_selected = dataset.get('n_selected', len(institutions_view))
    n_with_data = len(institutions_view)

    st.subheader('Institutions with completions')
    if n_selected > n_with_data:
        _, n_active = reports_summary.programs_found(dataset)
        st.caption(
            f'{n_with_data:,} of the {n_selected:,} selected institutions reported the chosen '
            f'programs ({n_active:,} with at least one completion). The other '
            f'{n_selected - n_with_data:,} are not listed.'
        )
    view = institutions_view.copy()
    if 'CONTROL' in view.columns:
        view['Control'] = view['CONTROL'].map(CONTROL_LABELS)
    if 'ICLEVEL' in view.columns:
        view['Level'] = view['ICLEVEL'].map(ICLEVEL_LABELS)
    if 'CARNEGIE' in view.columns:
        view['Carnegie Classification'] = view['CARNEGIE'].map(CARNEGIE_LABELS)
    tuition = dataset.get('institution_tuition', pd.DataFrame())
    tuition_cols: List[str] = []
    if not tuition.empty:
        view = view.merge(tuition, on='UNITID', how='left')
        tuition_cols = [c for c in ('Undergraduate Tuition', 'Graduate Tuition') if c in view.columns]
        for c in tuition_cols:
            view[c] = pd.to_numeric(view[c], errors='coerce').astype(float)
    show_cols = [c for c in (
        'INSTNM', 'UNITID', 'CITY', 'STABBR', 'Control', 'Level', *tuition_cols, 'Carnegie Classification',
    ) if c in view.columns]
    charges_year = tuition['Charges Year'].dropna().iloc[0] if (not tuition.empty and tuition['Charges Year'].notna().any()) else ''
    show_table(
        view[show_cols].rename(columns={
            'INSTNM': 'Institution', 'STABBR': 'State', 'CITY': 'City', 'UNITID': 'IPEDS ID',
        }).sort_values('Institution').reset_index(drop=True),
        {c: '${:,.0f}' for c in tuition_cols}, pin=1,
        source='Source: NCES IPEDS Institutional Characteristics'
               + (f'; tuition is the {charges_year} in-state average for full-time students.' if tuition_cols else '.'),
    )

    st.subheader('Completions by institution and program')
    cagr_df = completions['cagr_df']
    if cagr_df.empty:
        st.info('No rows match your filters. Try more programs or award levels.')
        return
    display = cagr_df.rename(columns={
        **{f'CTOTALT_{y}': str(y) for y in range(start_year, end_year + 1)},
        'INSTNM': 'Institution', 'STABBR': 'State', 'CIPCODE': 'CIP Code',
        'CIPTitle': 'Program', 'AWLEVEL': 'Award Level', 'UNITID': 'IPEDS ID',
    })
    if 'Award Level' in display.columns:
        display['Award Level'] = display['Award Level'].apply(_award_label)
    year_cols = [str(y) for y in range(start_year, end_year + 1)]
    show_all = st.toggle('Show rows with no completions in any year', value=False, key='w_show_empty_inst')
    shown = display if show_all else reports_summary.drop_empty_rows(display, year_cols, zero_is_empty=True)
    hidden = len(display) - len(shown)
    order = [c for c in ('Institution', 'Program', 'Award Level') if c in shown.columns]
    order += [c for c in shown.columns if c not in order]
    st.caption(
        f'{len(shown):,} rows' + (f' ({hidden:,} with no completions hidden)' if hidden else '')
        + f'. CAGR is the average yearly change {start_year}–{end_year}.'
    )
    show_table(
        shown[order], {**{c: _fmt_int_blank for c in year_cols}, 'CAGR': '{:+.1%}'},
        pin=3, cagr_fill=True, source=labor_vintages.source_line(vintage, 'completions'),
    )

    detail = dataset.get('program_detail', pd.DataFrame())
    if not detail.empty:
        st.subheader('Distance education and tuition')
        end_col = f'{end_year} Completions'
        d = detail if show_all else reports_summary.drop_empty_rows(detail, [end_col], zero_is_empty=True)
        d = d[[c for c in ('Institution', 'Program', 'Award Level', end_col, 'Distance Ed (latest year)',
                           'Distance Ed (any year)', 'Published Tuition', 'Tuition Basis', 'State')
               if c in d.columns]]
        show_table(
            d, {end_col: _fmt_int_blank, 'Published Tuition': '${:,.0f}'}, pin=3,
            source=labor_vintages.source_line(vintage, 'distance_ed', 'tuition'),
        )
        how_to_read([
            '**Distance ed** says whether the institution reports that at least one of its programs '
            'in this field and award level can be completed entirely by distance education. It '
            'describes how the program is offered, not how graduates studied.',
            '**Not reported** means the institution filed no program record for that field and level.',
            '**Published tuition** is the institution-wide in-state average for full-time students: the '
            'graduate rate for graduate awards, the undergraduate rate otherwise. A program may charge '
            'a different rate.',
        ])


# ---------------------------------------------------------------------------
# Market tab
# ---------------------------------------------------------------------------

def render_market_tab(dataset: dict) -> None:
    completions = dataset['completions']
    vintage = dataset['vintage']
    years_cfg = completions['years_cfg']
    start_year, end_year = years_cfg['cagr_start_year'], years_cfg['cagr_end_year']
    mv_long = dataset.get('market_view_long_augmented', completions['market_view_long'])

    st.subheader('Selected institutions vs. national')
    if mv_long.empty:
        st.info('No rows match your filters.')
        return
    display = mv_long.rename(columns={'CIPCODE': 'CIP Code', 'CIP Title': 'Program'}).copy()
    if 'Award Level' in display.columns:
        display['Award Level'] = display['Award Level'].apply(_award_label)
    display['Geography'] = display['Geography'].replace({'Selected': 'Selected institutions'})
    display['Metric'] = display['Metric'].replace({
        'Programs (degree-conferring)': 'Institutions conferring awards',
        'Programs (all reported, incl. 0 graduates)': 'Institutions reporting the program',
    })
    year_cols = [c for c in display.columns if str(c).isdigit()]
    show_all = st.toggle('Show empty rows', value=False, key='w_show_empty_market')
    shown = display if show_all else reports_summary.drop_empty_rows(display, year_cols)
    hidden = len(display) - len(shown)
    order = [c for c in ('Program', 'Award Level', 'Geography', 'Metric') if c in shown.columns]
    order += [c for c in shown.columns if c not in order]
    st.caption(f'{len(shown):,} rows' + (f' ({hidden:,} empty rows hidden)' if hidden else '') + '.')
    show_table(
        shown[order], {**{c: _fmt_int_blank for c in year_cols}, 'CAGR': '{:+.1%}'},
        pin=4, cagr_fill=True, source=labor_vintages.source_line(vintage, 'completions'),
    )
    cats = dataset.get('growth_categories', pd.DataFrame())
    if not cats.empty:
        st.subheader('Size and growth against the average program')
        st.caption(
            'National completions for each program and award level, compared with all U.S. '
            'programs at the same award level.'
        )
        fmt = {c: '{:,.0f}' for c in cats.columns if 'Completions' in c or c == 'Average Program'}
        fmt.update({c: '{:+.1%}' for c in cats.columns if 'Change' in c})
        show_table(cats, fmt, pin=3, source=labor_vintages.source_line(vintage, 'completions'))
    how_to_read([
        '**Size** compares a program\'s national completions with the average program at the same '
        'award level. **Growth** compares its change with the change in all completions at that '
        'level. "Slower" includes shrinking while the average grows. '
        + reports_summary.SMALL_BASE_NOTE,
        'Each program and award level has up to three rows for the selected institutions and '
        'three for the nation.',
        '**Completions** — awards conferred.',
        '**Institutions conferring awards** — institutions with at least one completion that year.',
        '**Institutions reporting the program** — institutions that listed the program even with '
        'no graduates yet. This catches new programs before their first class finishes; a program '
        'that closes drops out the year it stops reporting.',
        f'**CAGR** is the average yearly change in that row from {start_year} to {end_year}. '
        'The Flag column says why a CAGR is blank.',
    ])


# ---------------------------------------------------------------------------
# Labor tab
# ---------------------------------------------------------------------------

def render_labor_tab(dataset: dict, selections: dict) -> None:
    vintage = dataset['vintage']
    state = dataset['primary_state']
    is_ca = state == 'CA'
    edd_key = ['edd'] if is_ca else []
    go = reports_summary.growth_openings_rows(dataset)
    occupation_detail = dataset.get('occupation_detail', pd.DataFrame())
    unmatched = dataset.get('unmatched_filtered', [])

    if selections.get('cip_codes') and unmatched:
        cip_titles = dataset['completions']['cip_titles']
        titles = dict(zip(cip_titles['CIPCODE'], cip_titles['CIPTitle']))
        st.warning(
            'No labor figures for: '
            + '; '.join(f'{c} {titles.get(c, "")}'.strip() for c in unmatched)
            + '. The NCES crosswalk links these programs to no occupation.'
        )
    if go.empty:
        st.info('No labor figures for this selection. Choose a program that is linked to an occupation.')
        return

    st.subheader('Growth and openings')
    # With one occupation counted there is nothing to combine or add up.
    if go['Occupations Counted'].max() == 1:
        method = "One occupation is counted, so wages, growth and openings are that occupation's own."
    else:
        method = ('Wages and growth are combined across the counted occupations using '
                  f'{vintage.get("aggregation_label", "")}; openings are added up.')
    st.caption('One row for the U.S. and one for the selected state. ' + method)
    show_table(
        go, {
            'Projected 10-yr Growth %': '{:+.1%}', 'Annual Openings': '{:,.0f}',
            'Occupations Counted': '{:,.0f}', 'Median Annual Wage': '${:,.0f}', 'Employment': '{:,.0f}',
        }, pin=3,
        source=labor_vintages.source_line(vintage, 'projections', *edd_key, 'oews'),
    )

    st.subheader('By occupation')
    st.caption(
        'Each linked occupation with its own figures. The total row adds up the occupations '
        'marked as counted. Change which ones count in the sidebar.'
    )
    show_table(
        occupation_detail.drop(columns=['CIP Title'], errors='ignore'), {
            'U.S. Employment': '{:,.0f}', 'U.S. Median Annual Wage': '${:,.0f}',
            'Projected 10-yr Growth % (BLS)': '{:+.1%}', 'Annual Openings (BLS national)': '{:,.0f}',
            'State Employment': '{:,.0f}', 'State Median Annual Wage': '${:,.0f}',
            'Projected 10-yr Growth % (CA)': '{:+.1%}', 'Annual Openings (CA)': '{:,.0f}',
            'Median Annual Wage (CA EDD)': '${:,.0f}',
        }, pin=3,
        source=labor_vintages.source_line(vintage, 'projections', *edd_key, 'oews', 'crosswalk'),
    )

    metro = dataset.get('metro_summary', pd.DataFrame())
    if not metro.empty:
        st.subheader('Southern California metro areas')
        st.caption(
            'Regional projections from CA EDD with wages for the matching federal wage area. '
            'Los Angeles and Orange counties share one wage area, so their wage is the same.'
        )
        show_table(
            metro, {'Projected 10-yr Growth %': '{:+.1%}', 'Annual Openings': '{:,.0f}',
                    'Occupations Counted': '{:,.0f}', 'Employment': '{:,.0f}',
                    'Median Annual Wage': '${:,.0f}'},
            pin=3, source=labor_vintages.source_line(vintage, 'edd_regional', 'oews_metro'),
        )
        with st.expander('Metro areas by occupation'):
            show_table(
                dataset.get('metro_occupations', pd.DataFrame()),
                {'Employment': '{:,.0f}', 'Projected 10-yr Growth %': '{:+.1%}', 'Annual Openings': '{:,.0f}',
                 'Median Annual Wage (CA EDD)': '${:,.0f}', 'Median Annual Wage (BLS OEWS)': '${:,.0f}'},
                pin=4, source=labor_vintages.source_line(vintage, 'edd_regional', 'oews_metro'),
            )

    st.subheader('Wage range')
    agg = dataset.get('labor_aggregated_filtered', pd.DataFrame())
    if not agg.empty:
        wages = agg[[c for c in (
            'CIPCODE', 'CIPTitle', 'AREA_TITLE', 'wage_a_pct10', 'wage_a_pct25', 'wage_a_median',
            'wage_a_pct75', 'wage_a_pct90', 'wage_a_mean', 'soc_count',
        ) if c in agg.columns]].rename(columns={
            'CIPCODE': 'CIP Code', 'CIPTitle': 'Program', 'AREA_TITLE': 'Geography',
            'wage_a_pct10': '10th Percentile', 'wage_a_pct25': '25th Percentile',
            'wage_a_median': 'Median', 'wage_a_pct75': '75th Percentile',
            'wage_a_pct90': '90th Percentile', 'wage_a_mean': 'Mean',
            'soc_count': 'Occupations Counted',
        })
        money = {c: '${:,.0f}' for c in ('10th Percentile', '25th Percentile', 'Median',
                                         '75th Percentile', '90th Percentile', 'Mean')}
        show_table(wages, {**money, 'Occupations Counted': '{:,.0f}'}, pin=3,
                   source=labor_vintages.source_line(vintage, 'oews'))

    st.subheader('Completions compared with openings')
    saturation = dataset.get('saturation', pd.DataFrame())
    show_table(
        saturation.drop(columns=['CIP Title'], errors='ignore').rename(columns={'Reading': 'What the ratio says'}),
        {'Annual Completions': '{:,.0f}', 'Annual Openings': '{:,.0f}', 'Occupations Counted': '{:,.0f}',
         'Completions per Opening': '{:,.2f}', 'Median Annual Wage': '${:,.0f}'},
        pin=2, source=labor_vintages.source_line(vintage, 'completions', 'projections', *edd_key),
    )
    how_to_read([
        '**Completions per opening** above 1 means more graduates than yearly openings; below 1 '
        'means fewer. It describes the arithmetic and is not a recommendation.',
        'Openings are added up across the occupations counted. Some of those occupations draw '
        'only a small share of their hires from this program.',
        'Completions follow your award-level filter; openings cover every education level of '
        'the occupations.',
        'Graduates move across state lines, so a state\'s completions and openings are not a '
        'closed system.',
        'The same occupation is linked to several programs. Do not add the ratio up across programs.',
        'The full caveat, with the source years, is on the Notes tab.',
    ])

    with st.expander('Every labor figure in one long table'):
        labor_long = dataset.get('labor_long', pd.DataFrame())
        if not labor_long.empty:
            long = labor_long.copy()

            def _fmt(row) -> str:
                v, m = row['Value'], row['Metric']
                if pd.isna(v):
                    return ''
                if 'Growth' in m:
                    return f'{v * 100:+.1f}%'
                if 'Wage' in m:
                    return f'${v:,.0f}'
                return f'{v:,.0f}'
            long['Value'] = long.apply(_fmt, axis=1)
            long = long.rename(columns={'CIP Title': 'Program', '# Linked SOCs': 'Occupations Counted'})
            show_table(long, {'Occupations Counted': FMT_COUNT}, pin=2,
                       source=labor_vintages.source_line(vintage, 'oews', 'projections', *edd_key))


# ---------------------------------------------------------------------------
# Notes tab
# ---------------------------------------------------------------------------

def definitions_frame(varlist_df: pd.DataFrame, vintage: dict) -> pd.DataFrame:
    rows = []
    for code, label in AWLEVEL_LABELS.items():
        rows.append({'Category': 'Award level', 'Term': label, 'Meaning': f'NCES award level code {code}.',
                     'Source': 'NCES IPEDS Completions dictionary'})
    for code, desc in CAGR_FLAG_DEFINITIONS:
        rows.append({'Category': 'CAGR flag', 'Term': code, 'Meaning': desc, 'Source': 'Tool calculation'})
    oews = vintage.get('oews_label', '')
    proj = vintage.get('projections', '')
    edd = vintage.get('edd', '')
    census = vintage.get('census', '')
    for term, meaning, source in [
        ('Median annual wage', 'The wage half of workers earn more than, national and by state. Combined '
         f'across a program\'s linked occupations using {vintage.get("aggregation_label", "")}.', oews),
        ('Employment', 'People employed in the linked occupations.', oews),
        ('Projected 10-yr growth (U.S.)', 'Projected change in U.S. employment over the projection window.', proj),
        ('Annual openings (U.S.)', 'Average yearly openings from growth plus people leaving the occupation, '
         'in whole jobs, added up across the occupations counted.', proj),
        ('Typical entry education', 'Education most workers need to enter the occupation.', proj),
        ('Projected 10-yr growth (California)', 'Projected change in California employment over the window.', edd),
        ('Annual openings (California)', 'California openings over the window divided by the years in it, '
         'in whole jobs, added up across the occupations counted.', edd),
        ('Median annual wage (CA EDD)', 'California median annual wage as published with the projections.', edd),
        ('State population', 'Total and age 18–24 population; share of adults 25+ with a bachelor\'s degree '
         'or higher. In the Excel workbook.', census),
    ]:
        rows.append({'Category': 'Labor', 'Term': term, 'Meaning': meaning, 'Source': source})
    for code, label in CONTROL_LABELS.items():
        rows.append({'Category': 'Institution control', 'Term': label, 'Meaning': f'NCES control code {code}.',
                     'Source': 'NCES IPEDS Institutional Characteristics'})
    for code, label in ICLEVEL_LABELS.items():
        rows.append({'Category': 'Institution level', 'Term': label, 'Meaning': f'NCES level code {code}.',
                     'Source': 'NCES IPEDS Institutional Characteristics'})
    if varlist_df is not None and not varlist_df.empty:
        for _, r in varlist_df.iterrows():
            rows.append({'Category': 'IPEDS variable', 'Term': str(r.get('varName') or ''),
                         'Meaning': str(r.get('varTitle') or ''),
                         'Source': 'NCES IPEDS Completions dictionary'})
    return pd.DataFrame(rows)


def render_notes_tab(dataset: dict) -> None:
    vintage = dataset['vintage']
    how_to_read([
        'Completions, wages and projections come from different years. Read each as a level; '
        'do not compare year-to-year movement across them.',
        'A program is linked to occupations through the NCES crosswalk, which is many-to-many: '
        'one program feeds several occupations and one occupation draws from several programs. '
        'The crosswalk publishes no weights.',
        'Job openings are added up across the linked occupations you count. They are openings '
        'in those occupations for everyone, not only this program\'s graduates.',
        'Completions count awards by the institutions selected; openings count jobs located in '
        'the geography. Graduates move, so the two are not a closed system.',
        'Counts below 3 are suppressed by NCES and stay blank.',
        reports_summary.SMALL_BASE_NOTE + ' This applies to "Change since" figures and the trend '
        'line. CAGR columns are yearly rates and sit beside the yearly counts they come from.',
    ])
    with st.expander('Completions compared with openings: full caveat'):
        st.write(dataset.get('saturation_caveat', ''))

    st.subheader('Sources')
    show_table(
        pd.DataFrame([
            ('IPEDS Completions', vintage.get('completions', '')),
            ('BLS OEWS (wages, employment)', vintage.get('oews', '')),
            ('BLS Projections (U.S. growth, openings)', vintage.get('projections', '')),
            ('CA EDD (California growth, openings)', vintage.get('edd', '')),
            ('Census ACS (state population)', vintage.get('census', '')),
            *[(name, vintage[k]) for name, k in (
                ('Metro projections', 'edd_regional'), ('Metro wages', 'oews_metro'),
                ('Distance education', 'distance_ed'), ('Tuition', 'tuition'),
            ) if vintage.get(k)],
            ('CIP-SOC crosswalk', vintage.get('crosswalk', '')),
            ('Wages and growth combined across occupations by', vintage.get('aggregation_label', '')),
            ('Releases last compared with publishers', vintage.get('checked', '') or 'Not recorded'),
        ], columns=['Source', 'Release']),
        pin=1,
    )
    st.markdown('**Source note** (paste into any report that cites these figures)')
    st.info(vintage.get('disclosure', ''))

    st.subheader('Definitions')
    show_table(definitions_frame(dataset['completions']['varlist_df'], vintage), pin=2)


# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------

def scope_text(selections: dict, maps: dict) -> str:
    """One plain line saying what the report covers."""
    mode = selections['mode']
    if mode == 'state':
        where = ', '.join(reports_summary.state_name(s) for s in selections['states'])
    elif mode == 'peers':
        preset = next((p for p in maps['presets'] if p['key'] == selections.get('preset')), None)
        full = preset and sorted(preset['unitids']) == sorted(selections.get('unitids') or [])
        where = preset['name'] if full else f"{len(selections.get('unitids') or [])} institutions from a peer set"
    elif mode == 'national':
        where = 'All U.S. institutions'
    else:
        where = 'Picked institutions'
    cips = selections.get('cip_codes') or []
    if not cips:
        programs = 'all programs'
    elif len(cips) <= 3:
        programs = '; '.join(maps['cip_by_code'].get(c, c) for c in cips)
    else:
        programs = f'{len(cips)} programs'
    levels = selections.get('award_levels') or []
    if not levels:
        level_text = 'all award levels'
    elif len(levels) <= 3:
        level_text = '; '.join(AWLEVEL_LABELS.get(c, str(c)) for c in levels)
    else:
        level_text = f'{len(levels)} award levels'
    sectors = [CONTROL_LABELS[c] for c in selections.get('controls') or [] if c in CONTROL_LABELS]
    if sectors and mode in ('state', 'national'):
        where += f" ({', '.join(sectors).lower()} only)"
    text = f'{where} · {programs} · {level_text}'
    if selections.get('second_majors'):
        text += ' · first and second majors'
    return text


def brief_file_name(label: str) -> str:
    """File name for the Word brief: the report's label and the time, like the workbook's."""
    safe = ''.join(c if c.isalnum() else '_' for c in (label or '')).strip('_') or 'custom'
    return f"Program_Brief_{safe}_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.docx"


@st.fragment
def render_downloads(key: str, selections: dict, scope: str, report_rows: int, n_programs: int = 0) -> None:
    """
    The download row. It is a section of its own, so preparing a workbook
    redraws this row only and leaves the report on screen.

    An ordinary report gets its workbook straight away. A very large one is
    shown first and its workbook is prepared when asked for, because writing it
    takes much longer than building the report. Past WORKBOOK_MAX_PROGRAMS no
    workbook is offered at all.
    """
    left, middle, right = st.columns([1, 1, 2])
    slot = left.empty()
    on_request = report_rows > WORKBOOK_ON_REQUEST_ROWS
    too_large = n_programs > WORKBOOK_MAX_PROGRAMS
    wanted = not too_large and ((not on_request) or st.session_state.get('_workbook_for') == key)
    if too_large:
        slot.caption(
            f'This report is too large to download as one Excel workbook ({n_programs:,} programs; '
            f'the limit is {WORKBOOK_MAX_PROGRAMS:,}). Choose fewer states or programs to get one.'
        )
    elif not wanted:
        if slot.button('Prepare Excel workbook', width='stretch', key='w_prepare_xlsx',
                       help='A report this large takes a minute or two to write as a workbook.'):
            st.session_state['_workbook_for'] = key
            wanted = True
    if wanted:
        with slot.container():
            with st.spinner('Preparing the Excel workbook…'):
                file_name, data = cached_workbook(key)
        slot.download_button(
            'Download Excel workbook', data=data, file_name=file_name,
            mime='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            width='stretch', key='w_download_xlsx',
        )
    n_cips = len(selections.get('cip_codes') or [])
    if 1 <= n_cips <= BRIEF_MAX_PROGRAMS:
        middle.download_button(
            'Download program brief (Word)', data=cached_brief(key, scope.split(' · ')[0]),
            file_name=brief_file_name(cached_dataset(key)['label']),
            mime='application/vnd.openxmlformats-officedocument.wordprocessingml.document',
            width='stretch', key='w_download_brief',
            help='One page per program, in APU brand style.',
        )
    else:
        middle.caption(f'Choose 1 to {BRIEF_MAX_PROGRAMS} programs to get a one-page Word brief for each.')
    right.caption('To share this report, copy the page address. It carries your filters.')


def render_results(selections: dict, maps: dict) -> None:
    key = _selection_key(selections)
    if selections['mode'] == 'national' and not selections['cip_codes']:
        st.warning(
            'All U.S. institutions with no program chosen is a very large report. It can take a '
            'minute to appear and is too large to download as a workbook. Choose one or more '
            'programs in the sidebar to narrow it.'
        )
    with st.spinner('Building the report…'):
        dataset = cached_dataset(key)
    if dataset is None:
        st.warning('No institutions match these filters.')
        return

    n_programs, n_institutions = reports_summary.programs_found(dataset)
    st.markdown(
        f"<h2 style='margin-bottom: 0;'>{n_programs:,} program{'' if n_programs == 1 else 's'} found "
        f"<span style='color: {APU_GRAY}; font-weight: 400;'>at {n_institutions:,} "
        f"institution{'' if n_institutions == 1 else 's'}</span></h2>",
        unsafe_allow_html=True,
    )
    st.caption(scope_text(selections, maps))

    if n_programs:
        report_rows = len(dataset['completions']['cagr_df']) + len(
            dataset.get('market_view_long_augmented', dataset['completions']['market_view_long']))
        render_downloads(key, selections, scope_text(selections, maps), report_rows, n_programs)
    else:
        years = dataset['completions']['years_cfg']
        st.info(
            'None of the selected institutions reported completions in '
            f"{'this program' if len(selections.get('cip_codes') or []) == 1 else 'these programs'} "
            f"from {years['cagr_start_year']} to {years['cagr_end_year']}, so there is no workbook "
            'or brief to download. National and labor figures are below for reference.'
        )

    tabs = st.tabs(TAB_NAMES)
    with tabs[0]:
        render_summary_tab(dataset)
    with tabs[1]:
        render_institutions_tab(dataset)
    with tabs[2]:
        render_market_tab(dataset)
    with tabs[3]:
        render_labor_tab(dataset, selections)
    with tabs[4]:
        render_notes_tab(dataset)


# ---------------------------------------------------------------------------
# Sign-in (only where the host turns it on — see auth_cas)
# ---------------------------------------------------------------------------

def require_sign_in() -> Optional[str]:
    """
    Returns the signed-in account name, or None when sign-in is off for this
    host. Where sign-in is on and the visitor is not signed in, shows the
    sign-in link and stops — nothing else on the page is built.
    """
    cfg = auth_cas.config()
    if cfg is None:
        return None
    user = st.session_state.get('cas_user')
    params = {k: st.query_params[k] for k in st.query_params}
    service = auth_cas.service_url(cfg['base_url'], params)

    if not user and auth_cas.TICKET_PARAM in params:
        user = auth_cas.validate_ticket(cfg['server'], service, params[auth_cas.TICKET_PARAM])
        if user:
            st.session_state['cas_user'] = user
        else:
            # Say why, on the page and in the host's log (never the ticket itself).
            reason = auth_cas.last_failure or 'the ticket was not confirmed'
            print(f'sign-in not confirmed: {reason}', flush=True)
            st.session_state['_sign_in_problem'] = reason
    if auth_cas.TICKET_PARAM in st.query_params:
        del st.query_params[auth_cas.TICKET_PARAM]   # a ticket works once; keep it out of shared links

    if not user:
        st.info('This tool is for Azusa Pacific University staff. Sign in with your APU account to continue.')
        problem = st.session_state.pop('_sign_in_problem', '')
        if problem:
            st.warning(f'Your sign-in could not be confirmed: {problem}. Please try again.')
        st.markdown(
            f"<a href='{auth_cas.login_url(cfg['server'], service)}' target='_self' "
            f"style='display:inline-block;background:{APU_BRICK_RED};color:#FFFFFF;"
            "padding:0.6rem 1.2rem;border-radius:0.5rem;text-decoration:none;font-weight:600;'>"
            'Sign in with APU</a>',
            unsafe_allow_html=True,
        )
        st.stop()
    if not auth_cas.is_allowed(user, cfg['allowed']):
        st.warning(f'The account {user} does not have access to this tool. Ask Strategic Planning to add it.')
        st.stop()
    return user


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    st.set_page_config(
        page_title='APU · IPEDS Completions + Labor Market',
        page_icon='📊',
        layout='wide',
        # Open on a computer, closed on a phone: there the filter panel covers
        # most of the screen, and a shared link should open on the report.
        initial_sidebar_state='auto',
    )
    st.markdown(
        f"<h1 style='color: {APU_BRICK_RED}; margin-bottom: 0;'>"
        "IPEDS Completions + Labor Market</h1>"
        f"<p style='color: {APU_GRAY}; margin-top: 0.25rem;'>"
        "Azusa Pacific University · Strategic Planning</p>",
        unsafe_allow_html=True,
    )

    user = require_sign_in()

    # Both data sets are read here, once, so the first report is as fast as the rest.
    with st.spinner('Loading completions, wage and projection data (about 20 seconds, first visit only)…'):
        v1_data = cached_load_v1_data()
        cached_load_labor_sources()
        maps = cached_option_maps()

    init_state_from_link(maps, v1_data['cip_cfg'])
    selections, generate = render_sidebar(v1_data, maps)
    if user:
        st.sidebar.caption(f'Signed in as {user}.')

    if generate or st.session_state.pop('_run_on_load', False):
        st.session_state['applied'] = selections
    applied = st.session_state.get('applied')
    if applied is None:
        st.info(st.session_state.get('_link_note') or (
            'Choose institutions and programs in the sidebar, then press **Generate report**. '
            'Tip: pick one state and one program to start. '
            'On a phone, tap » at the top left to open the filters.'
        ))
        return
    write_link(applied)
    if applied != selections:
        st.info('The filters have changed since this report was built. Press **Generate report** to update it.')
    render_results(applied, maps)


if __name__ == '__main__':
    main()
