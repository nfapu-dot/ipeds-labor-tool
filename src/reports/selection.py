"""
reports.selection — choosing institutions and majors, shared by the web app
and the command line.

    load_presets(project_root)            peer presets from config/peer_presets.yaml
    apply_sector(metadata, controls, …)   keep only the chosen sectors
    common_state(metadata, unitids)       the one state every institution shares, or None
    add_second_majors(ca_dict, …)         first + second majors per program
"""
from __future__ import annotations

from pathlib import Path
from typing import Dict, Iterable, List, Optional

import pandas as pd
import yaml

SECOND_MAJOR_NOTE = (
    'first and second majors; a graduate with a double major is counted under both programs'
)


def load_presets(project_root: Path) -> List[dict]:
    """Peer presets: [{'key', 'name', 'unitids': [...]}]. Empty when the file is absent."""
    path = Path(project_root) / 'config' / 'peer_presets.yaml'
    if not path.exists():
        return []
    raw = (yaml.safe_load(path.read_text()) or {}).get('presets') or []
    out = []
    for p in raw:
        ids = [int(i['unitid']) for i in (p.get('institutions') or []) if i.get('unitid') is not None]
        if ids:
            out.append({'key': str(p['key']), 'name': str(p.get('name', p['key'])), 'unitids': ids})
    return out


def preset_unitids(presets: List[dict], key: str) -> List[int]:
    for p in presets:
        if p['key'] == key:
            return list(p['unitids'])
    raise KeyError(f'no peer preset named {key!r}; available: {[p["key"] for p in presets]}')


def apply_sector(
    metadata: pd.DataFrame,
    controls: Optional[Iterable[int]] = None,
    iclevels: Optional[Iterable[int]] = None,
) -> pd.DataFrame:
    """
    Keep institutions whose control (1 public, 2 private nonprofit, 3 private
    for-profit) and level (1 four-year, 2 two-year, 3 less than two-year) are
    in the given lists. An empty or missing list means no filter on that
    dimension.
    """
    out = metadata
    controls = [int(c) for c in (controls or [])]
    iclevels = [int(c) for c in (iclevels or [])]
    if controls:
        out = out[out['CONTROL'].isin(controls)]
    if iclevels:
        out = out[out['ICLEVEL'].isin(iclevels)]
    return out


def common_state(metadata: pd.DataFrame, unitids: Iterable[int]) -> Optional[str]:
    """The single state all the given institutions are in, or None if they span states."""
    ids = {int(u) for u in unitids}
    if not ids:
        return None
    states = metadata[metadata['UNITID'].isin(ids)]['STABBR'].dropna().unique().tolist()
    return states[0] if len(states) == 1 else None


def add_second_majors(
    ca_dict: Dict[int, pd.DataFrame],
    processed_dir: Path,
) -> Dict[int, pd.DataFrame]:
    """
    Return completions with second majors added to first majors, one row per
    institution × CIP × award level as before.

    Counts become majors awarded, not graduates: a double major is counted
    under both programs. Never use the result where a count of graduates is
    meant. Suppressed cells stay blank only when both parts are blank.
    """
    keys = ['UNITID', 'CIPCODE', 'AWLEVEL', 'IS_CIP_6DIGIT']
    values = ['CTOTALT', 'CTOTALM', 'CTOTALW']
    out: Dict[int, pd.DataFrame] = {}
    for year, first in ca_dict.items():
        path = Path(processed_dir) / f'c{year}_a_major2.parquet'
        if not path.exists():
            raise FileNotFoundError(
                f'{path.name} not found. Run scripts/build_processed_parquet.py to create it.'
            )
        both = pd.concat([first, pd.read_parquet(path)], ignore_index=True)
        summed = both.groupby(keys, as_index=False, dropna=False)[values].sum(min_count=1)
        summed['MAJORNUM'] = 1   # one combined row per program, in the engine's expected shape
        for col in values:
            summed[col] = summed[col].astype('Int64')
        out[year] = summed[list(first.columns)]
    return out
