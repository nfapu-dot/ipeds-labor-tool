"""
tests/test_joiner.py — joining a year of completions to the institution directory.
"""
from __future__ import annotations

import sys

import pandas as pd

from _helpers import run_all

import joiner  # noqa: E402


def _frames(n: int):
    """n institutions with one completion row each; the last one is missing from the directory."""
    ca = pd.DataFrame({'UNITID': list(range(1, n + 1)), 'CIPCODE': ['51.2308'] * n,
                       'AWLEVEL': [18] * n, 'CTOTALT': [5] * n})
    metadata = pd.DataFrame({'UNITID': list(range(1, n)), 'INSTNM': [f'School {i}' for i in range(1, n)]})
    titles = pd.DataFrame({'CIPCODE': ['51.2308'], 'CIPTitle': ['Physical Therapy/Therapist']})
    return ca, metadata, titles


def test_the_directory_is_listed_once_however_many_institutions_are_checked() -> None:
    """
    The list of known institutions used to be rebuilt for every institution
    checked, which was most of the time a statewide report took.
    """
    built = []

    def counting_set(*args):
        built.append(1)
        return set(*args)

    joiner.set = counting_set                    # the module looks its own names up first
    try:
        counts = []
        for n in (5, 500):
            built.clear()
            joiner.join_completions(*_frames(n), year=2025, quiet=True)
            counts.append(len(built))
    finally:
        del joiner.set
    assert counts[0] == counts[1] == 1, counts


def test_institutions_missing_from_the_directory_are_kept_and_reported() -> None:
    ca, metadata, titles = _frames(4)
    with joiner.console.capture() as captured:
        merged = joiner.join_completions(ca, metadata, titles, year=2025, quiet=False)
    assert len(merged) == len(ca), 'no row is dropped'
    assert merged.loc[merged['UNITID'] == 4, 'INSTNM'].isna().all()
    assert merged.loc[merged['UNITID'] == 1, 'INSTNM'].iloc[0] == 'School 1'
    assert 'unmatched UNITIDs: 1' in captured.get()


if __name__ == '__main__':
    sys.exit(run_all(globals()))
