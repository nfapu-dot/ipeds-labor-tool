"""
tests/test_vintages.py — one vintage list feeds every label and caption.

No source file may type a release year. The checks below read the code and
fail if a year range or an OEWS month-year appears in user-facing code, then
confirm the list itself is built from the loaded data.
"""
from __future__ import annotations

import re
import sys

import pandas as pd

from _helpers import PROJECT_ROOT, SRC, run_all

from labor import vintages  # noqa: E402
from reports import labels  # noqa: E402

# User-facing code: anything that writes text to the screen or the workbook.
USER_FACING = [
    SRC / 'app_v2.py',
    SRC / 'main_v2.py',
    SRC / 'reports' / 'combine.py',
    SRC / 'reports' / 'labels.py',
    SRC / 'reports' / 'writer.py',
    SRC / 'reports' / 'summary.py',
    SRC / 'reports' / 'brief.py',
    SRC / 'reports' / 'extras.py',
    SRC / 'reports' / 'categories.py',
    SRC / 'reports' / 'selection.py',
    SRC / 'labor' / 'aggregator.py',
    SRC / 'labor' / 'occupations.py',
    SRC / 'labor' / 'metro.py',
    SRC / 'labor' / 'vintages.py',
]

# 2024-2034, 2024–34, May 2025, "ACS 5-year 2023", "(2024)" style literals.
YEAR_PATTERNS = [
    re.compile(r'20\d\d\s*[–-]\s*(20)?\d\d'),
    re.compile(r'\bMay 20\d\d\b'),
    re.compile(r'5-year 20\d\d'),
]


def _strip_docstrings_and_comments(source: str) -> str:
    """Keep only code and ordinary string literals; drop docstrings and comments."""
    import ast
    import io
    import tokenize
    tree = ast.parse(source)
    doc_lines = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)):
            body = getattr(node, 'body', [])
            if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], 'value', None), ast.Constant) \
                    and isinstance(body[0].value.value, str):
                doc_lines.update(range(body[0].lineno, body[0].end_lineno + 1))
    kept = []
    for tok in tokenize.generate_tokens(io.StringIO(source).readline):
        if tok.type == tokenize.COMMENT:
            continue
        if tok.start[0] in doc_lines:
            continue
        kept.append(tok.string)
    return ' '.join(kept)


def test_no_release_year_is_typed_in_user_facing_code() -> None:
    problems = []
    for path in USER_FACING:
        code = _strip_docstrings_and_comments(path.read_text())
        for pattern in YEAR_PATTERNS:
            for m in pattern.finditer(code):
                problems.append(f'{path.name}: {m.group(0)!r}')
    assert not problems, 'release years typed in code (must come from the vintage list): ' + '; '.join(problems)


def _frames():
    oews = pd.DataFrame({'vintage': ['May 2031']})
    proj = pd.DataFrame({'vintage': ['BLS Projections 2031-2041'], 'base_year': [2031], 'target_year': [2041]})
    edd = pd.DataFrame({'vintage': ['CA EDD Long-term 2030-2040'], 'base_year': [2030], 'target_year': [2040]})
    cens = pd.DataFrame({'vintage': ['Census ACS 5-year 2026-2030']})
    return oews, proj, edd, cens


def test_list_is_built_from_the_loaded_frames() -> None:
    v = vintages.build_vintages(*_frames(), mode='employment_weighted')
    assert v['oews'] == 'May 2031' and v['oews_label'] == 'BLS OEWS May 2031'
    assert v['projections_span'] == '2031–2041' and v['projections_base_year'] == 2031
    assert v['edd_span'] == '2030–2040' and v['edd_label'] == 'CA EDD 2030–2040'
    assert v['census'] == 'Census ACS 5-year 2026-2030'
    for token in ('May 2031', '2031-2041', '2030-2040', '2026-2030', 'many-to-many'):
        assert token in v['disclosure'], token


def test_completions_vintage_names_provisional_years() -> None:
    v = vintages.build_vintages(*_frames(), mode='median')
    v = vintages.with_completions(v, 2026, 2031, [2031])
    assert v['completions'].startswith('IPEDS Completions 2026–2031')
    assert '2031 provisional' in v['completions']
    assert v['completions'] in v['disclosure']
    v2 = vintages.with_completions(v, 2026, 2031, [])
    assert 'provisional' not in v2['completions']


def test_footer_only_claims_latest_when_a_check_says_so() -> None:
    v = vintages.build_vintages(*_frames(), mode='median')
    assert 'latest release' not in v['disclosure'], 'no freshness check on file, so no claim'
    v.update({'checked': '2031-06-02', 'all_current': True})
    assert 'latest release available when last checked on 2 June 2031' in vintages.build_disclosure(v)
    v.update({'all_current': False})
    assert 'latest release available' not in vintages.build_disclosure(v)


def test_column_label_takes_its_year_from_the_list() -> None:
    v = vintages.build_vintages(*_frames(), mode='median')
    assert labels.display_label('bls_median_annual_wage_base', v) == 'Median Annual Wage (BLS Projections, 2031)'
    assert '20' not in labels.display_label('bls_median_annual_wage_base')


def test_optional_layers_join_the_list_and_the_footer() -> None:
    v = vintages.with_completions(vintages.build_vintages(*_frames(), mode='median'), 2026, 2031, [],
                                  majors_note='first and second majors')
    assert 'first and second majors' in v['completions']
    v = vintages.add_layers(v, {'edd_regional': 'CA EDD regional projections 2029-2039',
                                'oews_metro': 'BLS OEWS May 2031 metropolitan areas'}, None,
                            {'tuition': 'NCES IPEDS Institutional Characteristics, 2030-31 charges'})
    assert 'CA EDD regional projections 2029-2039' in v['disclosure']
    assert '2030-31 charges' in v['disclosure']
    assert vintages.source_line(v, 'edd_regional', 'oews_metro') == (
        'Source: CA EDD regional projections 2029-2039; BLS OEWS May 2031 metropolitan areas.')


def test_source_line() -> None:
    v = vintages.build_vintages(*_frames(), mode='median')
    assert vintages.source_line(v, 'oews', 'projections') == 'Source: BLS OEWS May 2031; BLS Projections 2031-2041.'
    assert vintages.source_line(v) == ''


def test_market_view_columns_get_plain_names() -> None:
    df = pd.DataFrame({'SUM_CTOTALT_2031': [1], 'NAT_INST_COUNT_2031': [2], 'NAT_MARKET_CAGR': [0.1]})
    out = labels.rename_for_display(df)
    assert list(out.columns) == ['2031 Completions — Selected', '2031 Programs — National', 'Completions CAGR — National']


if __name__ == '__main__':
    sys.exit(run_all(globals()))
