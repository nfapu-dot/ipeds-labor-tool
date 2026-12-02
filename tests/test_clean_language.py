"""
tests/test_clean_language.py — no version or process language reaches the reader.

The app and the workbook describe the data, not how the tool was built. This
reads every string literal in the user-facing code and fails on words like
"v2", "Phase 3", "SPEC" or "legacy". (The workbook itself is checked in
tests/test_combine.py.)
"""
from __future__ import annotations

import ast
import re
import sys

from _helpers import SRC, run_all

USER_FACING = [
    SRC / 'app_v2.py',
    SRC / 'reports' / 'combine.py',
    SRC / 'reports' / 'writer.py',
    SRC / 'reports' / 'labels.py',
    SRC / 'reports' / 'brief.py',
    SRC / 'reports' / 'summary.py',
    SRC / 'reports' / 'extras.py',
    SRC / 'reports' / 'categories.py',
    SRC / 'reports' / 'selection.py',
    SRC / 'labor' / 'metro.py',
    SRC / 'labor' / 'vintages.py',
    SRC / 'labor' / 'occupations.py',
    SRC / 'reporter.py',
]

BANNED = [
    (r'\bv[12]\b', 'version name'),
    (r'\bPhase \d', 'build phase'),
    (r'\bSPEC\b', 'spec reference'),
    (r'\blegacy\b', '"legacy"'),
    (r'parallel to', '"parallel to"'),
    (r'\bTODO\b|\bFIXME\b', 'to-do marker'),
    (r'\brefactor', '"refactor"'),
    (r'feedback-', 'internal note reference'),
]


def _string_literals(path):
    """Every string constant in a file except docstrings."""
    tree = ast.parse(path.read_text())
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)):
            body = getattr(node, 'body', [])
            if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], 'value', None), ast.Constant):
                docstrings.add(id(body[0].value))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
            yield node.lineno, node.value


def test_no_version_or_process_language_in_user_facing_text() -> None:
    problems = []
    for path in USER_FACING:
        if not path.exists():
            continue
        for lineno, text in _string_literals(path):
            for pattern, what in BANNED:
                if re.search(pattern, text, flags=re.IGNORECASE):
                    problems.append(f'{path.name}:{lineno} {what}: {text[:70]!r}')
    assert not problems, 'version or process language shown to the reader:\n  ' + '\n  '.join(problems)


def test_page_title_and_header_are_clean() -> None:
    source = (SRC / 'app_v2.py').read_text()
    assert 'parallel to v1' not in source
    assert "page_title='APU · IPEDS Completions + Labor Market'" in source


if __name__ == '__main__':
    sys.exit(run_all(globals()))
