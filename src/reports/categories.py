"""
reports.categories — where a program sits against the average program.

For each program × award level in a report, two comparisons with all U.S.
programs at the same award level:

  Volume   national completions in the latest year  vs  the average program
           (mean completions across every 6-digit program with at least one
           completion at that award level)

  Growth   change in national completions, first year → latest year  vs  the
           change in total completions across all programs at that award level

and a four-way category from the two:

    Large, faster growth     Large, slower growth
    Small, faster growth     Small, slower growth

"Slower" means slower than the all-program change, which includes shrinking
while the average grows. A program with no completions in the first year has
no growth rate and is labeled "No first-year base". One with fewer than ten
(reports.summary.MIN_BASE_FOR_CHANGE) has no growth rate either, because a
percentage on a base that small misleads; it is labeled "First-year base
under 10".

The all-program change is the change in the total, so large programs weigh
more — it is the growth of awards at that level, not the average of each
program's own growth rate (which small programs would dominate).
"""
from __future__ import annotations

from typing import Dict, Iterable, Optional

import pandas as pd

from reports.summary import MIN_BASE_FOR_CHANGE, change_since

NO_BASE = 'No first-year base'
SMALL_BASE = f'First-year base under {MIN_BASE_FOR_CHANGE}'


def national_program_totals(ca_dict: Dict[int, pd.DataFrame], year: int) -> pd.DataFrame:
    """National completions per (CIPCODE, AWLEVEL) for one year, 6-digit programs only."""
    df = ca_dict[year]
    if 'IS_CIP_6DIGIT' in df.columns:
        df = df[df['IS_CIP_6DIGIT'] == True]  # noqa: E712
    out = (df.groupby(['CIPCODE', 'AWLEVEL'], as_index=False)['CTOTALT']
             .sum(min_count=1)
             .rename(columns={'CTOTALT': 'completions'}))
    out['completions'] = out['completions'].astype(float)
    return out


def benchmarks(ca_dict: Dict[int, pd.DataFrame], start_year: int, end_year: int) -> pd.DataFrame:
    """
    One row per award level:
        avg_program     mean latest-year completions per program (programs with > 0)
        all_change      change in total completions, start → end (decimal)
        programs        number of programs with > 0 completions in the latest year
    """
    end = national_program_totals(ca_dict, end_year)
    start = national_program_totals(ca_dict, start_year)
    active = end[end['completions'] > 0]
    by_level = active.groupby('AWLEVEL')['completions'].agg(avg_program='mean', programs='count')
    totals = pd.DataFrame({
        'end_total': end.groupby('AWLEVEL')['completions'].sum(),
        'start_total': start.groupby('AWLEVEL')['completions'].sum(),
    })
    out = by_level.join(totals, how='outer')
    out['all_change'] = out['end_total'] / out['start_total'] - 1.0
    return out.reset_index()


def growth_categories(
    ca_dict: Dict[int, pd.DataFrame],
    cip_titles: pd.DataFrame,
    *,
    cip_codes: Optional[Iterable[str]],
    award_levels: Optional[Iterable[int]],
    start_year: int,
    end_year: int,
    award_labels: Optional[dict] = None,
) -> pd.DataFrame:
    """
    One row per program × award level in the selection that has national
    completions in the latest year. Empty when no programs are selected
    (categorizing every program in the country is not a report).
    """
    cols = ['CIP Code', 'Program', 'Award Level',
            f'{end_year} National Completions', 'Average Program', 'Volume vs Average',
            f'Change Since {start_year}', 'All-Program Change', 'Growth vs Average', 'Category']
    if not cip_codes:
        return pd.DataFrame(columns=cols)
    wanted = {str(c).strip() for c in cip_codes}
    levels = {int(a) for a in award_levels} if award_levels else None

    end = national_program_totals(ca_dict, end_year)
    start = national_program_totals(ca_dict, start_year).rename(columns={'completions': 'start'})
    sel = end[end['CIPCODE'].isin(wanted)]
    if levels:
        sel = sel[sel['AWLEVEL'].isin(levels)]
    sel = sel[sel['completions'] > 0]
    if sel.empty:
        return pd.DataFrame(columns=cols)
    sel = sel.merge(start, on=['CIPCODE', 'AWLEVEL'], how='left')
    sel = sel.merge(benchmarks(ca_dict, start_year, end_year), on='AWLEVEL', how='left')
    titles = dict(zip(cip_titles['CIPCODE'], cip_titles['CIPTitle'])) if not cip_titles.empty else {}

    rows = []
    for r in sel.itertuples(index=False):
        has_base = pd.notna(r.start) and r.start > 0
        change = change_since(r.start, r.completions)
        large = r.completions >= r.avg_program
        volume = 'Above average' if large else 'Below average'
        if pd.notna(change) and pd.notna(r.all_change):
            faster = change >= r.all_change
            growth = 'Faster than average' if faster else 'Slower than average'
            category = f"{'Large' if large else 'Small'}, {'faster' if faster else 'slower'} growth"
        elif has_base and pd.isna(change):
            growth, category = SMALL_BASE, SMALL_BASE
        else:
            growth, category = NO_BASE, NO_BASE
        level = int(r.AWLEVEL)
        rows.append({
            'CIP Code': r.CIPCODE, 'Program': titles.get(r.CIPCODE, ''),
            'Award Level': (award_labels or {}).get(level, level),
            cols[3]: r.completions, 'Average Program': r.avg_program, 'Volume vs Average': volume,
            cols[6]: change, 'All-Program Change': r.all_change, 'Growth vs Average': growth,
            'Category': category,
            '_level': level,
        })
    out = pd.DataFrame(rows).sort_values(['CIP Code', '_level']).drop(columns=['_level'])
    return out[cols].reset_index(drop=True)
