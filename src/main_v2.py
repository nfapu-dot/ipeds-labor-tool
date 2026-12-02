"""
main_v2.py — command-line entry point for the IPEDS Completions + Labor Market report.

Pipeline:
  completions: loader → joiner → aggregator → reporter
  labor:       core.crosswalk + labor.loaders → labor.aggregator → reports.combine → reports.writer

Institution selection (combine as needed):
  --search "<name>"          Interactive name search
  --state <ABBR>             All institutions in the state that appear in any
                             loaded year (the same set the web app selects);
                             also the primary geography for the labor view
  --control 1|2|3 [...]      Sector filter for --state: 1 public, 2 private
                             nonprofit, 3 private for-profit
  --iclevel 1|2|3 [...]      Level filter for --state: 1 four-year, 2 two-year,
                             3 less than two-year
  --unitids <id> [<id> ...]  Fixed list (overrides config/institutions.csv)
  --preset <key>             A peer set from config/peer_presets.yaml
                             (e.g. apu_peers)

When every selected institution is in one state, that state is the labor
geography; otherwise labor figures are for the U.S.

Program filters:
  --cip <code> [<code> ...]  Override cip_filter.yaml cip_codes
  --awlevel <n> [<n> ...]    Override cip_filter.yaml award_levels
  --include-residual         Include CIP 99 aggregate-rollup rows
  --second-majors            Add second majors to first majors (counts majors
                             awarded, not graduates)

Labor controls:
  --labor-mode flat|median|employment_weighted
                             How wages and growth are combined across a
                             program's linked occupations (default: employment_weighted)
  --soc <code> [<code> ...]  Count only these linked occupations toward openings
  --exclude-soc <code> ...   Count every linked occupation except these
                             (default: every linked occupation counts)

Output:
  --output <dir>             Override output/reports/
  --brief                    Also write a one-page Word brief per program
  --yes                      Never stop to ask a question (for scripts and tests)
  --verbose                  Verbose logging

Filename: IPEDS_Completions_COMBINED_{label}_{YYYYMMDD_HHMMSS}.xlsx
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import List, Optional, Tuple

from rich.console import Console

# Ensure src/ is on sys.path so the flat-layout engine modules resolve when
# this file is run as `python3 src/main_v2.py`.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from labor import aggregator as labor_aggregator  # noqa: E402
from reports import combine as reports_combine  # noqa: E402
from reports import selection as reports_selection  # noqa: E402
from reports import writer as reports_writer  # noqa: E402
from joiner import build_institution_metadata  # type: ignore[import-not-found]  # noqa: E402
from resolver import (  # type: ignore[import-not-found]  # noqa: E402
    confirm_large_result,
    cross_reference_closures,
    interactive_pick,
    print_closure_table,
    print_institution_table,
    resolve_fixed_list,
    search_by_name,
)

console = Console()


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog='ipeds-tool',
        description=(
            'IPEDS Completions + Labor Market report. Joins completions with '
            'BLS OEWS wages, BLS Projections, CA EDD projections, and Census '
            'ACS context.'
        ),
    )
    # Institution selection
    p.add_argument('--search', metavar='NAME')
    p.add_argument('--state', metavar='ABBR')
    p.add_argument('--control', type=int, nargs='+', choices=[1, 2, 3],
                   help='Sector: 1 public, 2 private nonprofit, 3 private for-profit.')
    p.add_argument('--iclevel', type=int, nargs='+', choices=[1, 2, 3],
                   help='Level: 1 four-year, 2 two-year, 3 less than two-year.')
    p.add_argument('--unitids', nargs='+', type=int, metavar='UNITID')
    p.add_argument('--preset', metavar='KEY',
                   help='Peer set from config/peer_presets.yaml (e.g. apu_peers).')

    # Filters
    p.add_argument('--cip', nargs='+', metavar='CODE')
    p.add_argument('--awlevel', nargs='+', type=int, metavar='N')
    p.add_argument('--include-residual', action='store_true')
    p.add_argument('--second-majors', action='store_true',
                   help='Add second majors to first majors (counts majors, not graduates).')

    # Labor
    p.add_argument(
        '--labor-mode',
        choices=list(labor_aggregator.ALL_MODES),
        default=labor_aggregator.MODE_WEIGHTED,
        help='How wages and growth are combined across linked occupations '
             '(default: employment_weighted). Openings are always summed.',
    )
    p.add_argument(
        '--soc', nargs='+', metavar='SOC',
        help='Count only these linked occupations toward openings (e.g. 29-1123).',
    )
    p.add_argument(
        '--exclude-soc', nargs='+', metavar='SOC',
        help='Count every linked occupation except these.',
    )

    # Output
    p.add_argument('--output', metavar='DIR')
    p.add_argument('--brief', action='store_true',
                   help='Also write a one-page Word brief for each program in --cip.')
    p.add_argument(
        '--yes', '--no-prompt', dest='yes', action='store_true',
        help='Never stop to ask a question; answer yes to "continue?" checks.',
    )
    p.add_argument('--verbose', action='store_true')
    return p


def filter_state_all_years(state: str, metadata, control=None, iclevel=None):
    """
    Institutions in `state` that appear in ANY loaded year (latest record per
    institution) — the same set the web app selects. Institutions that closed
    partway through the window stay in, so their earlier completions count and
    the selected trend is comparable with the national one.
    """
    def _as_list(value):
        if value is None:
            return None
        return [value] if isinstance(value, int) else list(value)

    df = metadata[metadata['STABBR'] == state.upper().strip()]
    return reports_selection.apply_sector(df, _as_list(control), _as_list(iclevel))


def resolve_soc_include(
    crosswalk_df, cip_codes: Optional[List[str]],
    soc: Optional[List[str]], exclude_soc: Optional[List[str]],
) -> Optional[List[str]]:
    """
    Turn --soc / --exclude-soc into the list of occupations that count.
    Returns None when neither flag is given (every linked occupation counts).
    """
    if not soc and not exclude_soc:
        return None
    linked = crosswalk_df
    if cip_codes:
        linked = linked[linked['CIPCODE'].isin({str(c).strip() for c in cip_codes})]
    codes = set(linked['SOCCode'].dropna().astype(str))
    if soc:
        codes &= {str(c).strip() for c in soc}
    if exclude_soc:
        codes -= {str(c).strip() for c in exclude_soc}
    return sorted(codes)


def _resolve_unitids(
    args: argparse.Namespace, hd_dict: dict, project_root: Path,
) -> Tuple[List[int], str, Optional[str]]:
    """
    Resolve the institution selection. Also returns the primary state code if
    --state was used (for the labor view).
    """
    unitids: set = set()
    primary_state: Optional[str] = None
    metadata = build_institution_metadata(hd_dict)

    if args.preset:
        ids = reports_selection.preset_unitids(reports_selection.load_presets(project_root), args.preset)
        unitids.update(ids)
        console.print(f'[green]added {len(ids)} from peer set {args.preset!r}[/]')

    if args.search:
        matches = search_by_name(args.search, hd_dict, top_n=25)
        print_institution_table(
            matches, title=f'Matches for "{args.search}"', show_score=True,
        )
        picks = interactive_pick(matches)
        if picks:
            unitids.update(picks)
            console.print(f'[green]added {len(picks)} from search[/]')

    if args.state:
        primary_state = args.state.upper()
        state_df = filter_state_all_years(
            args.state, metadata, control=args.control, iclevel=args.iclevel,
        )
        n = len(state_df)
        scope = primary_state
        if args.control:
            scope += f' · control {args.control}'
        if args.iclevel:
            scope += f' · level {args.iclevel}'
        console.print(f'[cyan]state filter[/] {scope} → {n} institutions')
        if n == 0:
            console.print(f'[yellow]no institutions match {scope}[/]')
        elif args.yes or confirm_large_result(n):
            unitids.update(int(u) for u in state_df['UNITID'].dropna())
            console.print(f'[green]added {n} from state filter[/]')

    if args.unitids:
        resolved, unmatched = resolve_fixed_list(args.unitids, None, hd_dict)
        if not resolved.empty:
            unitids.update(int(u) for u in resolved['UNITID'].dropna())
        if unmatched:
            console.print(f'[yellow]--unitids unmatched in latest HD: {unmatched}[/]')
            closure_df = cross_reference_closures(unmatched, hd_dict)
            if not closure_df.empty:
                print_closure_table(closure_df)
                unitids.update(int(u) for u in closure_df['UNITID'])

    if not unitids and not (args.search or args.state or args.unitids or args.preset):
        institutions_csv = project_root / 'config' / 'institutions.csv'
        resolved, unmatched = resolve_fixed_list(None, institutions_csv, hd_dict)
        if not resolved.empty:
            unitids.update(int(u) for u in resolved['UNITID'].dropna())
        if unmatched:
            console.print(f'[yellow]institutions.csv UNITIDs not in latest HD: {unmatched}[/]')

    # Without --state, use the one state every selected institution shares.
    if primary_state is None:
        primary_state = reports_selection.common_state(metadata, unitids)

    if args.preset and not (args.search or args.state or args.unitids):
        label = args.preset
    elif args.state and not args.search and not args.unitids:
        label = args.state.upper()
        if args.control:
            label += '_ctrl' + ''.join(str(c) for c in args.control)
        if args.iclevel:
            label += '_lvl' + ''.join(str(c) for c in args.iclevel)
    elif args.search and not args.state and not args.unitids:
        label = 'search_' + ''.join(c if c.isalnum() else '_' for c in args.search)[:30]
    else:
        label = 'custom'

    return sorted(unitids), label, primary_state


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    verbose = bool(args.verbose)
    quiet = not verbose
    project_root = Path(__file__).resolve().parent.parent

    # Resolve institutions.
    from loader import load_all, load_years_config  # type: ignore[import-not-found]  # noqa: E402

    console.rule('[bold]load[/]')
    years_cfg = load_years_config(project_root / 'config' / 'years.yaml')
    loaded = load_all(
        years_cfg,
        raw_dir=project_root / 'data' / 'raw',
        dict_dir=project_root / 'data' / 'dictionary',
    )

    console.rule('[bold]resolve institutions[/]')
    unitids, label, primary_state = _resolve_unitids(args, loaded['hd'], project_root)
    if not unitids:
        console.print(
            '[red]No institutions selected. '
            'Provide --search, --state, --unitids, or populate config/institutions.csv.[/]'
        )
        return 1
    console.print(f'[bold]final selection: {len(unitids)} UNITIDs[/]  label={label!r}')

    # Build the combined dataset.
    console.rule('[bold]combine completions + labor[/]')
    cip_codes = [str(c).strip() for c in (args.cip or [])] or None
    award_levels = list(args.awlevel) if args.awlevel else None
    states = [primary_state] if primary_state else None

    labor_sources = reports_combine.load_labor_sources(project_root)
    soc_include = resolve_soc_include(
        labor_sources['crosswalk'], cip_codes, args.soc, args.exclude_soc,
    )
    if soc_include is not None:
        console.print(f'[cyan]occupations counted toward openings[/] {soc_include or "none"}')

    dataset = reports_combine.build_combined_dataset(
        unitids=unitids,
        cip_codes=cip_codes,
        award_levels=award_levels,
        states=states,
        include_residual=args.include_residual,
        aggregation_mode=args.labor_mode,
        project_root=project_root,
        label=label,
        quiet=quiet,
        labor_sources=labor_sources,
        soc_include=soc_include,
        second_majors=args.second_majors,
    )

    console.print(
        f'CAGR rows: {len(dataset["completions"]["cagr_df"]):,}   '
        f'Combined view rows: {len(dataset["combined_market_view"]):,}   '
        f'Labor (per CIP×state): {len(dataset["labor"]["aggregated"]):,}'
    )

    # Write workbook.
    console.rule('[bold]write workbook[/]')
    output_dir = Path(args.output) if args.output else project_root / 'output' / 'reports'
    out_path = reports_writer.write_combined_workbook(dataset, output_dir)
    if args.brief:
        if not cip_codes:
            console.print('[yellow]--brief needs --cip: a brief is written per program.[/]')
        else:
            from reports import brief as reports_brief
            brief_path = reports_brief.write_brief(
                dataset, out_path.with_name(out_path.stem.replace('IPEDS_Completions_COMBINED', 'Program_Brief') + '.docx'),
            )
            console.print(f'brief:  [cyan]{brief_path}[/]')
    console.rule('[bold green]done[/]')
    console.print(f'output: [cyan]{out_path}[/]')
    return 0


if __name__ == '__main__':
    sys.exit(main())
