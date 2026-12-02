"""
tests/test_award_levels.py — award-level labels must match the NCES dictionary.

The labels live in src/reporter.py (AWLEVEL_LABELS). The authority is the
Frequencies sheet of the bundled Completions dictionary
(data/dictionary/varlist.xlsx).
"""
from __future__ import annotations

import re
import sys

import pandas as pd

from _helpers import PROJECT_ROOT, run_all

from reporter import AWLEVEL_LABELS  # noqa: E402

DICTIONARY = PROJECT_ROOT / 'data' / 'dictionary' / 'varlist.xlsx'
PROCESSED = PROJECT_ROOT / 'data' / 'processed'


def _norm(text: str) -> str:
    return re.sub(r'\s+', ' ', str(text)).strip()


def _dictionary_labels() -> dict:
    freq = pd.read_excel(DICTIONARY, sheet_name='Frequencies')
    freq.columns = [str(c).strip().lower() for c in freq.columns]
    rows = freq[freq['varname'].astype(str).str.upper() == 'AWLEVEL']
    return {int(float(r['codevalue'])): _norm(r['valuelabel']) for _, r in rows.iterrows()}


def test_labels_match_nces_dictionary() -> None:
    nces = _dictionary_labels()
    assert nces, 'no AWLEVEL rows found in the dictionary Frequencies sheet'
    ours = {code: _norm(label) for code, label in AWLEVEL_LABELS.items()}
    assert ours == nces, (
        'AWLEVEL_LABELS differs from the NCES dictionary:\n'
        f'  only in tool: {sorted(set(ours.items()) - set(nces.items()))}\n'
        f'  only in NCES: {sorted(set(nces.items()) - set(ours.items()))}'
    )


def test_doctoral_codes_are_labeled_correctly() -> None:
    assert AWLEVEL_LABELS[17] == "Doctor's degree - research/scholarship"
    assert AWLEVEL_LABELS[18] == "Doctor's degree - professional practice"
    assert AWLEVEL_LABELS[19] == "Doctor's degree - other"
    assert AWLEVEL_LABELS[20] == 'Certificates of less than 12 weeks'
    assert AWLEVEL_LABELS[21] == 'Certificates of at least 12 weeks but less than 1 year'


def test_unused_codes_are_not_offered() -> None:
    for code in (1, 9, 10, 11):
        assert code not in AWLEVEL_LABELS, f'code {code} has no rows in the data and must not be offered'


def test_every_code_in_the_data_has_a_label() -> None:
    seen = set()
    for path in sorted(PROCESSED.glob('c????_a.parquet')):
        seen |= set(pd.read_parquet(path, columns=['AWLEVEL'])['AWLEVEL'].dropna().astype(int).unique())
    assert seen, 'no processed completions files found'
    unlabeled = seen - set(AWLEVEL_LABELS)
    unused = set(AWLEVEL_LABELS) - seen
    assert not unlabeled, f'award levels in the data with no label: {sorted(unlabeled)}'
    assert not unused, f'labels for award levels that never occur in the data: {sorted(unused)}'


def test_dictionary_is_the_latest_completions_year() -> None:
    import yaml
    years = yaml.safe_load((PROJECT_ROOT / 'config' / 'years.yaml').read_text())['years']
    intro = pd.read_excel(DICTIONARY, sheet_name='Introduction', header=None)
    text = ' '.join(str(v) for v in intro.iloc[:8].values.ravel() if str(v) != 'nan')
    assert f'C{max(years)}_A' in text, (
        f'bundled dictionary is not for C{max(years)}_A; intro says: {text[:200]}'
    )


if __name__ == '__main__':
    sys.exit(run_all(globals()))
