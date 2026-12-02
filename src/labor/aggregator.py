"""
labor.aggregator — CIP → SOC labor-market rollup, three view modes.

Joins the CIP-SOC crosswalk to the four labor loaders (OEWS, BLS Projections,
CA EDD, Census) and aggregates to one row per (CIPCODE, state) in two of the
three modes. The flat mode preserves one row per (CIPCODE, SOCCode, state)
for drilldown.

View modes (per docs/CIP_SOC_AGGREGATION.md):

  flat                  One row per (CIP, SOC, state). No aggregation.
                        For audits and source-traceability.

  median                One row per (CIP, state). For each metric, take the
                        unweighted median across linked SOCs. Treats every
                        linked SOC as equally relevant.

  employment_weighted   DEFAULT. One row per (CIP, state). For each metric,
                        compute the employment-weighted mean across linked
                        SOCs, with weights = OEWS NATIONAL tot_emp (consistent
                        weight source across metrics). Suppressed cells are
                        excluded from both numerator and denominator for that
                        cell only — they don't poison the aggregate.

The aggregator returns (DataFrame, vintage_dict). The vintage dict carries
the source-release labels for footer disclosure (see
docs/LABOR_SOURCES_INSPECTION.md and [[reference-vintage-misalignment]]).

Schema (median / employment_weighted modes):

    CIPCODE                          str    6-digit CIP
    CIPTitle                         str    NCES title
    PRIM_STATE                       str    2-letter postal abbr or 'US'
    AREA_TITLE                       str    'California', 'U.S.', etc.
    soc_count                        int    Number of contributing SOCs after suppression filter
    linked_socs                      str    Comma-joined SOCCode list (truncated at 20)
    crosswalk_status                 str    'matched' | 'unmatched'

    # OEWS-derived (per-state)
    tot_emp                          float  Sum of employment across contributing SOCs
    wage_a_mean                      float  Aggregated annual mean wage
    wage_a_median                    float  Aggregated annual median wage
    wage_a_pct10/25/75/90            float  Aggregated annual wage percentiles
    wage_h_median                    float  Aggregated hourly median wage
    n_suppressed_wage                int    Count of suppressed wage cells excluded
    n_suppressed_emp                 int    Count of suppressed emp cells excluded

    # BLS Projections (national; same value for every state row of a CIP)
    bls_employment_change_pct        float  Aggregated growth rate (decimal)
    bls_openings_annual_avg          float  Annual openings SUMMED across linked SOCs (count)
    bls_openings_soc_count           int    Linked SOCs that have a BLS openings figure
    bls_median_wage_base             float  Aggregated base-year median wage

    # CA EDD (only meaningful when PRIM_STATE == 'CA')
    ca_employment_change_pct         float
    ca_openings_annual_avg           float  Annual openings SUMMED across linked SOCs (count)
    ca_openings_soc_count            int    Linked SOCs that have a CA EDD openings figure
    ca_median_annual_wage            float

    # Census (per-state context; no aggregation needed)
    state_pop_total                  int
    state_pop_18_24                  int
    state_bachelors_or_higher_pct    float

    # Methodology metadata (constant within a frame)
    aggregation_mode                 str    'median' | 'employment_weighted' | 'flat'

Openings are never averaged. A program's graduates can fill openings in each
linked occupation, so the program-level figure is the SUM of the occupations'
openings, in whole jobs. (BLS publishes openings in thousands; they are
converted to counts once, in _build_long_frame, and are counts everywhere
downstream.) Wages and growth rates are rates, so they are combined by the
selected mode. In the employment-weighted mode each geography's own figures
are weighted by that geography's employment in each occupation: U.S. figures
by U.S. employment, a state's wages (and California's state projections) by
the state's employment. See _own_geography_weights for the one fallback.

The vintage dict is built by labor.vintages.build_vintages — see that module
for its keys.
"""
from __future__ import annotations

from typing import Iterable, List, Optional, Tuple

import numpy as np
import pandas as pd

from labor import vintages as labor_vintages

# Mode constants
MODE_FLAT = 'flat'
MODE_MEDIAN = 'median'
MODE_WEIGHTED = 'employment_weighted'
ALL_MODES = (MODE_FLAT, MODE_MEDIAN, MODE_WEIGHTED)

# Metrics aggregated from OEWS per-(CIP, state) — same list for median and weighted.
_OEWS_METRICS = (
    'a_mean', 'a_median',
    'a_pct10', 'a_pct25', 'a_pct75', 'a_pct90',
    'h_median',
)

# Metrics aggregated from BLS Projections (national only; weighted by national tot_emp).
_PROJ_METRICS = (
    'employment_change_pct',
    'openings_annual_avg',
    'median_annual_wage_base',
)

# BLS Projections reports employment and openings in thousands.
BLS_THOUSANDS = 1000.0

# Metrics aggregated from CA EDD (only flows through to PRIM_STATE='CA' rows).
_EDD_METRICS = (
    'employment_change_pct',
    'openings_annual_avg',
    'median_annual_wage',
)


# ---------------------------------------------------------------------------
# Vintage disclosure
# ---------------------------------------------------------------------------

def _build_vintage_dict(
    oews_df: pd.DataFrame,
    projections_df: pd.DataFrame,
    edd_df: pd.DataFrame,
    census_df: pd.DataFrame,
    *,
    mode: str,
    crosswalk_label: str = labor_vintages.CROSSWALK_LABEL,
    project_root=None,
) -> dict:
    """Thin wrapper kept for callers; the list itself lives in labor.vintages."""
    return labor_vintages.build_vintages(
        oews_df, projections_df, edd_df, census_df,
        mode=mode, crosswalk_label=crosswalk_label, project_root=project_root,
    )


# ---------------------------------------------------------------------------
# Aggregation helpers — apply to a group of SOC-level rows within one CIP×state
# ---------------------------------------------------------------------------

def _weighted_mean(values: pd.Series, weights: pd.Series) -> float:
    """
    Weighted mean of `values` using `weights`. NaN values are excluded from
    both numerator and denominator for that cell only (so a single suppressed
    cell doesn't void the whole aggregate).
    """
    mask = values.notna() & weights.notna() & (weights > 0)
    if not mask.any():
        return float('nan')
    v = values[mask]
    w = weights[mask]
    return float((v * w).sum() / w.sum())


def _unweighted_median(values: pd.Series) -> float:
    clean = values.dropna()
    if clean.empty:
        return float('nan')
    return float(clean.median())


# ---------------------------------------------------------------------------
# Stage 1: assemble the long-format "flat" frame
# ---------------------------------------------------------------------------

def _build_long_frame(
    crosswalk_df: pd.DataFrame,
    oews_df: pd.DataFrame,
    projections_df: pd.DataFrame,
    edd_df: pd.DataFrame,
    census_df: pd.DataFrame,
    *,
    states: Optional[Iterable[str]] = None,
) -> pd.DataFrame:
    """
    Inner-join the crosswalk to OEWS (giving us one row per CIP×SOC×state),
    then left-join projections (national, SOC-keyed), EDD (CA, SOC-keyed),
    and Census (state-keyed).

    EDD columns are only meaningful where PRIM_STATE == 'CA'; this function
    keeps them populated everywhere but the aggregated builder masks them
    for non-CA rows.
    """
    # Defensive: required columns
    for col in ('CIPCODE', 'SOCCode'):
        if col not in crosswalk_df.columns:
            raise ValueError(f'crosswalk missing required column {col!r}')

    # 1. Crosswalk × OEWS (per-(CIP, SOC, area))
    cw = crosswalk_df[['CIPCODE', 'CIPTitle', 'SOCCode']].drop_duplicates()
    base = cw.merge(oews_df, on='SOCCode', how='inner', suffixes=('', '_oews'))

    # State filter (optional)
    if states is not None:
        wanted = {s.upper() for s in states}
        base = base[base['PRIM_STATE'].isin(wanted)]

    # 2. Add BLS Projections (national, SOC-keyed). Suffix to avoid collisions.
    proj_cols = ['SOCCode'] + [c for c in _PROJ_METRICS if c in projections_df.columns]
    if 'education_entry' in projections_df.columns:
        proj_cols.append('education_entry')
    proj = projections_df[proj_cols].rename(columns={
        **{c: f'bls_{c}' for c in _PROJ_METRICS},
        'education_entry': 'bls_education_entry',
    })
    # BLS publishes openings in thousands. Convert to whole jobs here, once,
    # so every openings figure downstream is a count (same unit as CA EDD).
    if 'bls_openings_annual_avg' in proj.columns:
        proj['bls_openings_annual_avg'] = proj['bls_openings_annual_avg'] * BLS_THOUSANDS
    base = base.merge(proj, on='SOCCode', how='left')

    # 3. Add CA EDD (CA, SOC-keyed). Same shape merge; the aggregated builder
    #    will mask these columns for non-CA states.
    edd_cols = ['SOCCode'] + [c for c in _EDD_METRICS if c in edd_df.columns]
    edd_only = edd_df[edd_cols].rename(columns={
        'employment_change_pct': 'ca_employment_change_pct',
        'openings_annual_avg': 'ca_openings_annual_avg',
        'median_annual_wage': 'ca_median_annual_wage',
    })
    base = base.merge(edd_only, on='SOCCode', how='left')

    # 4. Add Census (state-keyed; data is constant within a PRIM_STATE).
    cens_cols = ['state_abbr', 'pop_total', 'pop_18_24', 'bachelors_or_higher_pct']
    cens_cols = [c for c in cens_cols if c in census_df.columns]
    cens = census_df[cens_cols].rename(columns={
        'state_abbr': 'PRIM_STATE',
        'pop_total': 'state_pop_total',
        'pop_18_24': 'state_pop_18_24',
        'bachelors_or_higher_pct': 'state_bachelors_or_higher_pct',
    })
    base = base.merge(cens, on='PRIM_STATE', how='left')

    return base.reset_index(drop=True)


# ---------------------------------------------------------------------------
# Stage 2a: flat mode (no aggregation)
# ---------------------------------------------------------------------------

def _build_flat(long_df: pd.DataFrame) -> pd.DataFrame:
    df = long_df.copy()
    df['aggregation_mode'] = MODE_FLAT
    # Mask CA-EDD columns on non-CA rows. Keeps the flat view honest.
    non_ca = df['PRIM_STATE'] != 'CA'
    for col in ('ca_employment_change_pct', 'ca_openings_annual_avg', 'ca_median_annual_wage'):
        if col in df.columns:
            df.loc[non_ca, col] = np.nan
    return df


# ---------------------------------------------------------------------------
# Stage 2b: aggregated modes (median / employment_weighted) per (CIP, state)
# ---------------------------------------------------------------------------

US = 'US'


def _own_geography_weights(prim_state, employment: np.ndarray, national: np.ndarray) -> np.ndarray:
    """
    The weight of each occupation when a geography's OWN figures (its wages,
    and for California its state projections) are combined.

    U.S. rows: each occupation's U.S. employment — `national`, unchanged.
    State rows: the state's employment in each occupation, so the blend follows
    the state's mix of jobs and not the nation's. Where the state publishes no
    employment for an occupation (suppressed or zero), that occupation's U.S.
    employment is scaled to the state's size — by the ratio of state to U.S.
    employment across the group's other occupations — so it sits on the same
    scale as the rest. If the state publishes employment for none of them, the
    U.S. weights are used as they are.

    `employment` is the group's own `tot_emp`; `national` is U.S. employment
    for the same occupations (0 where unknown). Both are float arrays.
    """
    if prim_state == US:
        return national
    have = ~np.isnan(employment) & (employment > 0)
    if not have.any():
        return national
    if have.all():
        return employment
    us_total = national[have].sum()
    scale = (employment[have].sum() / us_total) if us_total > 0 else 0.0
    return np.where(have, employment, national * scale)


def _aggregate_group(
    group: pd.DataFrame,
    *,
    mode: str,
    weight_lookup: pd.Series,
    cipcode: str,
    prim_state: str,
) -> dict:
    """
    Reduce a group of SOC rows (one CIP × one state) to a single row.

    weight_lookup is a Series indexed by SOCCode giving national tot_emp.
    In employment_weighted mode it weights U.S. figures; a state's own figures
    are weighted by the state's employment (see _own_geography_weights).
    Median mode ignores weights.

    cipcode and prim_state are passed explicitly (rather than read from the
    group dataframe) because the calling loop iterates the groupby keys
    directly. Reading them from `group` would also work, but explicit is
    faster and matches the loop's mental model.
    """
    result: dict = {'CIPCODE': cipcode, 'PRIM_STATE': prim_state}

    # Identity columns that are constant within group but not the group keys
    for col in ('CIPTitle', 'AREA_TITLE'):
        if col in group.columns:
            v = group[col].dropna()
            if not v.empty:
                result[col] = v.iloc[0]

    socs = group['SOCCode'].dropna().unique().tolist()
    result['soc_count'] = len(socs)
    if len(socs) <= 20:
        result['linked_socs'] = ','.join(socs)
    else:
        result['linked_socs'] = ','.join(socs[:20]) + f',...({len(socs)-20} more)'
    result['crosswalk_status'] = 'matched'

    # U.S. employment of each occupation (missing → 0): the weight for U.S.
    # figures, including the national projections carried on state rows.
    weights = group['SOCCode'].map(weight_lookup).fillna(0.0)
    # The weight for this geography's own figures (state wages, CA EDD).
    if 'tot_emp' in group.columns:
        own_weights = pd.Series(
            _own_geography_weights(
                prim_state,
                group['tot_emp'].to_numpy(dtype=float, na_value=np.nan),
                weights.to_numpy(dtype=float, na_value=np.nan),
            ),
            index=group.index,
        )
    else:
        own_weights = weights

    # Suppression counts
    if 'tot_emp' in group.columns:
        result['n_suppressed_emp'] = int(group['tot_emp'].isna().sum())
        result['tot_emp'] = float(group['tot_emp'].fillna(0).sum())
    else:
        result['n_suppressed_emp'] = 0
        result['tot_emp'] = float('nan')

    wage_suppression = 0
    for m in _OEWS_METRICS:
        col = m  # tot_emp metric naming; column already named a_mean etc.
        if col not in group.columns:
            result[f'wage_{m}'] = float('nan')
            continue
        wage_suppression += int(group[col].isna().sum())
        if mode == MODE_MEDIAN:
            result[f'wage_{m}'] = _unweighted_median(group[col])
        else:  # employment_weighted
            result[f'wage_{m}'] = _weighted_mean(group[col], own_weights)
    result['n_suppressed_wage'] = wage_suppression

    # BLS Projections (national values — same across states; aggregate within CIP)
    for m in _PROJ_METRICS:
        col = f'bls_{m}'
        if col not in group.columns:
            result[col] = float('nan')
            continue
        if mode == MODE_MEDIAN:
            result[col] = _unweighted_median(group[col])
        else:
            result[col] = _weighted_mean(group[col], weights)

    # CA EDD — only emit values when this group is CA. Otherwise NaN.
    is_ca = (prim_state == 'CA')
    for m in _EDD_METRICS:
        if m == 'median_annual_wage':
            col = 'ca_median_annual_wage'
        else:
            col = f'ca_{m}'
        if not is_ca or col not in group.columns:
            result[col] = float('nan')
            continue
        if mode == MODE_MEDIAN:
            result[col] = _unweighted_median(group[col])
        else:
            result[col] = _weighted_mean(group[col], own_weights)

    # Census (constant within state — pick first row's values)
    for col in ('state_pop_total', 'state_pop_18_24', 'state_bachelors_or_higher_pct'):
        if col in group.columns:
            v = group[col].dropna()
            result[col] = (v.iloc[0] if not v.empty else float('nan'))
        else:
            result[col] = float('nan')

    result['aggregation_mode'] = mode
    return result


def _first_valid(values):
    """(found, value): the first entry that is not missing."""
    for v in values:
        if not pd.isna(v):
            return True, v
    return False, None


def _aggregate_all_groups(
    long_df: pd.DataFrame, *, mode: str, weight_lookup: pd.Series,
) -> List[dict]:
    """
    Every (CIP, state) group reduced to one row each — the same figures, in
    the same order, as calling `_aggregate_group` on each group in turn.

    `_aggregate_group` stays as the readable definition; this routine exists
    for speed. It lines the rows up group by group once and then works on
    plain number arrays, which makes a report covering every program take a
    fraction of a second here instead of several. `tests/test_aggregator.py`
    checks the two agree exactly.
    """
    n = len(long_df)
    if n == 0:
        return []
    group_id = long_df.groupby(
        ['CIPCODE', 'PRIM_STATE'], dropna=False, sort=False,
    ).ngroup().to_numpy()
    # Stable sort: groups in order of first appearance, rows in original order.
    order = np.argsort(group_id, kind='stable')
    breaks = np.flatnonzero(np.diff(group_id[order])) + 1
    starts = np.concatenate(([0], breaks))
    ends = np.concatenate((breaks, [n]))

    def objects(col: str):
        return long_df[col].to_numpy(dtype=object)[order]

    def numbers(col: str):
        return long_df[col].to_numpy(dtype=float, na_value=np.nan)[order]

    cips, states, socs_all = objects('CIPCODE'), objects('PRIM_STATE'), objects('SOCCode')
    identity = {c: objects(c) for c in ('CIPTitle', 'AREA_TITLE') if c in long_df.columns}
    weights_all = (
        long_df['SOCCode'].map(weight_lookup).fillna(0.0)
        .to_numpy(dtype=float, na_value=np.nan)[order]
    )
    has_emp = 'tot_emp' in long_df.columns
    emp_all = numbers('tot_emp') if has_emp else None
    oews = {m: numbers(m) for m in _OEWS_METRICS if m in long_df.columns}
    proj = {m: numbers(f'bls_{m}') for m in _PROJ_METRICS if f'bls_{m}' in long_df.columns}
    edd_names = {m: ('ca_median_annual_wage' if m == 'median_annual_wage' else f'ca_{m}')
                 for m in _EDD_METRICS}
    edd = {m: numbers(col) for m, col in edd_names.items() if col in long_df.columns}
    census_cols = ('state_pop_total', 'state_pop_18_24', 'state_bachelors_or_higher_pct')
    census = {c: long_df[c].to_numpy()[order] for c in census_cols if c in long_df.columns}
    nan = float('nan')

    def combine(values, weights) -> float:
        if mode == MODE_MEDIAN:
            return _unweighted_median(pd.Series(values))
        keep = ~np.isnan(values) & (weights > 0)      # weights are never missing here
        if not keep.any():
            return nan
        v, w = values[keep], weights[keep]
        return float((v * w).sum() / w.sum())

    rows: List[dict] = []
    for a, b in zip(starts, ends):
        prim_state = states[a]
        result: dict = {'CIPCODE': cips[a], 'PRIM_STATE': prim_state}
        for col, arr in identity.items():
            found, value = _first_valid(arr[a:b])
            if found:
                result[col] = value
        socs = list(dict.fromkeys(s for s in socs_all[a:b] if not pd.isna(s)))
        result['soc_count'] = len(socs)
        if len(socs) <= 20:
            result['linked_socs'] = ','.join(socs)
        else:
            result['linked_socs'] = ','.join(socs[:20]) + f',...({len(socs)-20} more)'
        result['crosswalk_status'] = 'matched'
        weights = weights_all[a:b]
        own_weights = (
            _own_geography_weights(prim_state, emp_all[a:b], weights) if has_emp else weights
        )

        if has_emp:
            emp = emp_all[a:b]
            missing = np.isnan(emp)
            result['n_suppressed_emp'] = int(missing.sum())
            result['tot_emp'] = float(np.where(missing, 0.0, emp).sum())
        else:
            result['n_suppressed_emp'] = 0
            result['tot_emp'] = nan

        wage_suppression = 0
        for m in _OEWS_METRICS:
            if m not in oews:
                result[f'wage_{m}'] = nan
                continue
            values = oews[m][a:b]
            wage_suppression += int(np.isnan(values).sum())
            result[f'wage_{m}'] = combine(values, own_weights)
        result['n_suppressed_wage'] = wage_suppression

        for m in _PROJ_METRICS:
            result[f'bls_{m}'] = combine(proj[m][a:b], weights) if m in proj else nan

        is_ca = (prim_state == 'CA')
        for m in _EDD_METRICS:
            col = edd_names[m]
            result[col] = combine(edd[m][a:b], own_weights) if (is_ca and m in edd) else nan

        for col in census_cols:
            if col in census:
                found, value = _first_valid(census[col][a:b])
                result[col] = value if found else nan
            else:
                result[col] = nan

        result['aggregation_mode'] = mode
        rows.append(result)
    return rows


def openings_by_cip(
    crosswalk_df: pd.DataFrame,
    projections_df: pd.DataFrame,
    edd_df: pd.DataFrame,
) -> pd.DataFrame:
    """
    Annual openings per CIP = the SUM of annual openings across its linked
    SOCs, in whole jobs. One row per CIPCODE:

        bls_openings_annual_avg   national (BLS Projections), count
        bls_openings_soc_count    linked SOCs with a BLS figure
        ca_openings_annual_avg    California (CA EDD), count
        ca_openings_soc_count     linked SOCs with a CA EDD figure

    Built straight from the crosswalk and the two projection sources, so an
    occupation with no OEWS wage row still contributes its openings. A CIP
    whose linked SOCs have no figure at all gets NaN, not 0.
    """
    cw = crosswalk_df[['CIPCODE', 'SOCCode']].drop_duplicates()
    bls = (projections_df[['SOCCode', 'openings_annual_avg']]
           .rename(columns={'openings_annual_avg': '_bls'}))
    bls['_bls'] = bls['_bls'] * BLS_THOUSANDS
    ca = (edd_df[['SOCCode', 'openings_annual_avg']]
          .rename(columns={'openings_annual_avg': '_ca'}))
    merged = cw.merge(bls, on='SOCCode', how='left').merge(ca, on='SOCCode', how='left')
    grouped = merged.groupby('CIPCODE', sort=False)
    out = pd.DataFrame({
        'bls_openings_annual_avg': grouped['_bls'].sum(min_count=1),
        'bls_openings_soc_count': grouped['_bls'].count(),
        'ca_openings_annual_avg': grouped['_ca'].sum(min_count=1),
        'ca_openings_soc_count': grouped['_ca'].count(),
    })
    return out.reset_index()


def _build_aggregated(
    long_df: pd.DataFrame, *, mode: str, oews_df: pd.DataFrame,
    openings: Optional[pd.DataFrame] = None,
) -> pd.DataFrame:
    """Per-(CIP, state) aggregation."""
    if long_df.empty:
        return pd.DataFrame()

    # National tot_emp lookup (used as weight source for weighted mode).
    nat = oews_df[oews_df['area_kind'] == 'national']
    weight_lookup = nat.groupby('SOCCode')['tot_emp'].first()

    # One row per (CIP, state). `_aggregate_group` defines each row;
    # `_aggregate_all_groups` produces the same rows much faster.
    out = pd.DataFrame(_aggregate_all_groups(long_df, mode=mode, weight_lookup=weight_lookup))

    # Openings are summed across linked occupations, never averaged — replace
    # the mode-based figures computed above with the per-CIP sums.
    if openings is not None and not out.empty:
        out = out.drop(columns=['bls_openings_annual_avg', 'ca_openings_annual_avg'], errors='ignore')
        out = out.merge(openings, on='CIPCODE', how='left')
        non_ca = out['PRIM_STATE'] != 'CA'
        out.loc[non_ca, 'ca_openings_annual_avg'] = np.nan
        out.loc[non_ca, 'ca_openings_soc_count'] = np.nan
    return out


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def aggregate_cip_labor(
    crosswalk_df: pd.DataFrame,
    oews_df: pd.DataFrame,
    projections_df: pd.DataFrame,
    edd_df: pd.DataFrame,
    census_df: pd.DataFrame,
    *,
    mode: str = MODE_WEIGHTED,
    states: Optional[Iterable[str]] = None,
    project_root=None,
) -> Tuple[pd.DataFrame, dict]:
    """
    Build a per-(CIP, state) labor-market view in the requested mode.

    Args:
        crosswalk_df: From core.crosswalk.load_crosswalk(drop_sentinels=True).
        oews_df: From labor.loaders.oews.load_oews(...). Must include both
            national and state rows.
        projections_df: From labor.loaders.projections.load_projections(...).
        edd_df: From labor.loaders.edd.load_edd(...).
        census_df: From labor.loaders.census.load_census(...).
        mode: 'flat', 'median', or 'employment_weighted' (default).
        states: Optional list of 2-letter state codes (and/or 'US') to keep.
            None = include every area present in the OEWS frame.

    Returns:
        (DataFrame, vintage_dict). DataFrame schema documented in module docstring.

    Raises:
        ValueError if mode is unknown.
    """
    if mode not in ALL_MODES:
        raise ValueError(f'unknown mode {mode!r}; expected one of {ALL_MODES}')

    vintage = _build_vintage_dict(
        oews_df, projections_df, edd_df, census_df, mode=mode,
        project_root=project_root,
    )

    long = _build_long_frame(
        crosswalk_df, oews_df, projections_df, edd_df, census_df,
        states=states,
    )

    if mode == MODE_FLAT:
        return _build_flat(long), vintage

    aggregated = _build_aggregated(
        long, mode=mode, oews_df=oews_df,
        openings=openings_by_cip(crosswalk_df, projections_df, edd_df),
    )
    return aggregated, vintage


# ---------------------------------------------------------------------------
# Convenience reporting helpers
# ---------------------------------------------------------------------------

def unmatched_cips_in_crosswalk(crosswalk_with_sentinels: pd.DataFrame) -> list[str]:
    """
    CIPs whose only SOC mapping is the NCES sentinel.

    Pass a frame loaded with drop_sentinels=False. For per-(CIP, state)
    output, downstream code emits one "unmatched" row per such CIP using
    this list, since the matched-frame won't contain those CIPs.
    """
    # Re-exported here so the orchestrator only needs one import.
    from core.crosswalk import unmatched_cips
    return unmatched_cips(crosswalk_with_sentinels)
