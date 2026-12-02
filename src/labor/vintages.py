"""
labor.vintages — the one list of source vintages.

Every label, caption, footer and Excel cell that names a data release reads it
from the dict built here. The dict is filled from the data that was actually
loaded (each loader stamps its frame with the release it read), so no release
year is typed anywhere else in the code. Replace a source file and every
mention of it updates.

Keys:

    completions            'IPEDS Completions 2020–2025 (2025 provisional)'   (added by reports.combine)
    oews                   'May 2025'
    oews_label             'BLS OEWS May 2025'
    projections            'BLS Projections 2025-2035'
    projections_span       '2025–2035'
    projections_base_year  2025
    edd                    'CA EDD Long-term 2024-2034'
    edd_label              'CA EDD 2024–2034'
    edd_span               '2024–2034'
    census                 'Census ACS 5-year 2020-2024'
    crosswalk              'NCES CIP 2020 → SOC 2018'
    aggregation_mode       'employment_weighted'
    aggregation_label      plain-language description of the mode
    checked                'YYYY-MM-DD' the releases were last compared with the publishers' pages ('' if never)
    disclosure             the footer sentence

Present only when that layer is part of the report (added with add_layers):

    edd_regional           'CA EDD regional projections 2023-2033'
    oews_metro             'BLS OEWS May 2025 metropolitan areas'
    distance_ed            'NCES IPEDS Completions, distance education programs 2020–2025'
    tuition                'NCES IPEDS Institutional Characteristics, 2023-24 charges'
"""
from __future__ import annotations

import datetime
import json
from pathlib import Path
from typing import Optional

import pandas as pd

CROSSWALK_LABEL = 'NCES CIP 2020 → SOC 2018'

AGGREGATION_LABELS = {
    'employment_weighted': ('an employment-weighted average (U.S. employment for U.S. figures, '
                            "the state's employment for state figures)"),
    'median': 'the median',
    'flat': 'no combining (one row per occupation)',
}

# Said once, in the source note, where the method above needs a qualifier.
WEIGHT_FALLBACK_NOTE = {
    'employment_weighted': (
        'Where a state publishes no employment for an occupation, its weight is its U.S. '
        "employment scaled to the state's size. "
    ),
}

# Written by scripts/check_freshness.py.
FRESHNESS_FILE = Path('data') / 'raw_labor' / 'freshness.json'


def _first(df: pd.DataFrame, col: str):
    if df is None or col not in getattr(df, 'columns', []):
        return None
    vals = df[col].dropna()
    return None if vals.empty else vals.iloc[0]


def _span(base, target) -> str:
    if base is None or target is None:
        return ''
    return f'{int(base)}–{int(target)}'


def load_freshness(project_root: Optional[Path]) -> dict:
    """The last freshness check ({} when the tool has never been checked)."""
    if project_root is None:
        return {}
    path = Path(project_root) / FRESHNESS_FILE
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def _long_date(iso: str) -> str:
    try:
        d = datetime.date.fromisoformat(iso)
    except (TypeError, ValueError):
        return ''
    return f'{d.day} {d.strftime("%B %Y")}'


def build_disclosure(v: dict) -> str:
    """The footer sentence, built only from the vintage dict."""
    parts = [p for p in (
        v.get('completions'),
        v.get('oews_label'),
        v.get('projections'),
        v.get('edd'),
        v.get('edd_regional'),
        v.get('census'),
        v.get('distance_ed'),
        v.get('tuition'),
        f"CIP-SOC crosswalk {v.get('crosswalk', '')}".strip(),
    ) if p]
    text = 'Source vintages: ' + '; '.join(parts) + '. '
    checked = _long_date(v.get('checked', ''))
    if checked and v.get('all_current'):
        text += f'Each was the latest release available when last checked on {checked}. '
    elif checked:
        text += f'Releases were last compared with the publishers on {checked}; a newer release existed for at least one source. '
    text += (
        f"Wages and growth rates are combined across a program's linked occupations using "
        f"{v.get('aggregation_label', '')}; annual openings are summed across the linked "
        'occupations counted. ' + WEIGHT_FALLBACK_NOTE.get(v.get('aggregation_mode', ''), '')
        + 'The CIP-SOC crosswalk is many-to-many with no published weights, '
        'so other methods give different results. The sources cover different years; do not '
        'compare year-over-year change across them.'
    )
    return text


def build_vintages(
    oews_df: pd.DataFrame,
    projections_df: pd.DataFrame,
    edd_df: pd.DataFrame,
    census_df: pd.DataFrame,
    *,
    mode: str,
    crosswalk_label: str = CROSSWALK_LABEL,
    project_root: Optional[Path] = None,
) -> dict:
    """Build the vintage dict from the loaded labor frames."""
    oews = str(_first(oews_df, 'vintage') or '')
    projections = str(_first(projections_df, 'vintage') or '')
    edd = str(_first(edd_df, 'vintage') or '')
    census = str(_first(census_df, 'vintage') or '')
    proj_base = _first(projections_df, 'base_year')
    edd_span = _span(_first(edd_df, 'base_year'), _first(edd_df, 'target_year'))
    fresh = load_freshness(project_root)

    v = {
        'oews': oews,
        'oews_label': f'BLS OEWS {oews}'.strip(),
        'projections': projections,
        'projections_span': _span(proj_base, _first(projections_df, 'target_year')),
        'projections_base_year': int(proj_base) if proj_base is not None else None,
        'edd': edd,
        'edd_label': f'CA EDD {edd_span}'.strip(),
        'edd_span': edd_span,
        'census': census,
        'crosswalk': crosswalk_label,
        'aggregation_mode': mode,
        'aggregation_label': AGGREGATION_LABELS.get(mode, mode),
        'checked': str(fresh.get('checked', '')),
        'all_current': bool(fresh.get('all_current', False)),
    }
    v['disclosure'] = build_disclosure(v)
    return v


def with_completions(
    v: dict, start_year: int, end_year: int, provisional_years, majors_note: str = '',
) -> dict:
    """
    Return a copy with the completions vintage added and the footer rebuilt.
    majors_note is appended when the counts are not first majors only.
    """
    out = dict(v)
    label = f'IPEDS Completions {start_year}–{end_year}'
    prov = [y for y in (provisional_years or []) if start_year <= y <= end_year]
    notes = []
    if prov:
        notes.append(f"{', '.join(str(y) for y in prov)} provisional, subject to NCES revision")
    if majors_note:
        notes.append(majors_note)
    if notes:
        label += f" ({'; '.join(notes)})"
    out['completions'] = label
    out['completions_end_year'] = end_year
    out['completions_provisional'] = prov
    out['disclosure'] = build_disclosure(out)
    return out


def add_layers(v: dict, *layers: Optional[dict]) -> dict:
    """Return a copy with optional layers' vintages merged in and the footer rebuilt."""
    out = dict(v)
    for layer in layers:
        if layer:
            out.update(layer)
    out['disclosure'] = build_disclosure(out)
    return out


def source_line(v: dict, *keys: str) -> str:
    """'Source: BLS OEWS May 2025; BLS Projections 2025-2035.' for a table caption."""
    names = {
        'completions': v.get('completions', ''),
        'oews': v.get('oews_label', ''),
        'projections': v.get('projections', ''),
        'edd': v.get('edd', ''),
        'census': v.get('census', ''),
        'crosswalk': f"CIP-SOC crosswalk {v.get('crosswalk', '')}",
        'edd_regional': v.get('edd_regional', ''),
        'oews_metro': v.get('oews_metro', ''),
        'distance_ed': v.get('distance_ed', ''),
        'tuition': v.get('tuition', ''),
    }
    parts = [names[k] for k in keys if names.get(k)]
    return ('Source: ' + '; '.join(parts) + '.') if parts else ''
