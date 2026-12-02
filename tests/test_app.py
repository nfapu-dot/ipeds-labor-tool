"""
tests/test_app.py — the web app, driven headlessly with Streamlit's test client.

One app session is started from a share link (California, Physical Therapy)
and reused by most checks.
"""
from __future__ import annotations

import sys

from streamlit.testing.v1 import AppTest

from _helpers import PROJECT_ROOT, SRC, run_all

APP = str(SRC / 'app_v2.py')
_CACHE: dict = {}


def _fresh(**params) -> AppTest:
    at = AppTest.from_file(APP, default_timeout=900)
    for k, v in params.items():
        at.query_params[k] = v
    at.run()
    assert not at.exception, [str(e.value)[:400] for e in at.exception]
    return at


def _pt() -> AppTest:
    """A session opened from a link: California, CIP 51.2308."""
    if 'pt' not in _CACHE:
        _CACHE['pt'] = _fresh(mode='state', st='CA', cip='51.2308')
    return _CACHE['pt']


def _captions(at) -> list:
    return [c.value for c in at.caption]


def test_opens_with_instructions_and_no_report() -> None:
    at = _fresh()
    assert not at.tabs, 'no report before Generate is pressed'
    assert any('Generate report' in i.value for i in at.info)


def test_generate_button_is_first_in_the_sidebar() -> None:
    at = _pt()
    first = at.sidebar[0]
    assert type(first).__name__ == 'Button' and first.label == 'Generate report'


def test_five_tabs_in_order() -> None:
    assert [t.label for t in _pt().tabs] == ['Summary', 'Institutions', 'Market', 'Labor', 'Notes']


def test_header_leads_with_programs_found() -> None:
    at = _pt()
    heads = [m.value for m in at.markdown if '<h2' in m.value]
    assert len(heads) == 1 and 'programs found' in heads[0] and 'institutions' in heads[0], heads
    # It comes before the tabs' content: second markdown block on the page.
    assert at.markdown[1].value == heads[0]


def test_summary_tiles() -> None:
    at = _pt()
    tiles = {m.label: (m.value, m.delta) for m in at.metric}
    labels = list(tiles)
    assert labels[0].endswith('completions, selected') and labels[1].endswith('completions, national')
    assert labels[2:] == ['Selected share of national', 'Median wage, California',
                          'Projected job growth, California', 'Job openings a year, California'], labels
    assert 'since' in tiles[labels[0]][1] and 'since' in tiles[labels[1]][1]
    assert tiles['Median wage, California'][0].startswith('$')
    assert tiles['Projected job growth, California'][0].endswith('%')


def test_trend_chart_is_on_the_summary_tab() -> None:
    at = _pt()
    charts = at.get('arrow_vega_lite_chart')
    assert len(charts) >= 1, 'completions trend chart missing'
    assert any('Completions trend' in m.value for m in at.markdown)


def test_every_table_has_a_source_line() -> None:
    at = _pt()
    sources = [c for c in _captions(at) if c.startswith('Source:')]
    # Summary 2, Institutions 2, Market 1, Labor 4 (+1 inside the long-table expander).
    assert len(sources) >= 9, len(sources)
    assert any('BLS OEWS May' in c for c in sources) and any('IPEDS Completions' in c for c in sources)


def test_first_columns_are_frozen_on_every_table() -> None:
    at = _pt()
    assert len(at.dataframe) >= 10
    for df in at.dataframe:
        assert '"pinned": true' in df.proto.columns.replace('":true', '": true'), df.proto.columns[:200]


def test_caveats_are_collapsed_under_how_to_read_this() -> None:
    at = _pt()
    how = [e for e in at.expander if e.label == 'How to read this']
    assert len(how) >= 4, [e.label for e in at.expander]
    assert not any(e.proto.expanded for e in how)
    # No always-open warning boxes carrying the caveats.
    assert not [w for w in at.warning if 'Saturation' in w.value or 'directional' in w.value]


def test_empty_rows_are_hidden_until_asked_for() -> None:
    at = _fresh(mode='state', st='CA', cip='51.2308')
    before = [c for c in _captions(at) if 'empty rows hidden' in c]
    assert before, 'expected a note that empty rows are hidden'
    toggle = [t for t in at.toggle if t.label == 'Show empty rows'][0]
    toggle.set_value(True)
    at.run()
    assert not [c for c in _captions(at) if 'empty rows hidden' in c]


def test_quick_picks_set_award_levels() -> None:
    at = _fresh(mode='state', st='CA', cip='51.2308')
    picks = [g for g in at.sidebar.button_group if g.label == 'Award level quick picks'][0]
    assert list(picks.options) == ["Bachelor's", "Master's", 'Doctoral'] or \
        [getattr(o, 'content', o) for o in picks.options] == ["Bachelor's", "Master's", 'Doctoral']
    picks.set_value(['Doctoral'])
    at.run()
    assert any('filters have changed' in i.value for i in at.info), 'changing a filter must not silently rerun'
    at.sidebar.button[0].click()
    at.run()
    assert not at.exception
    assert at.query_params['aw'] == ['17,18,19']
    scope = [c for c in _captions(at) if 'California ·' in c][0]
    assert "Doctor's degree - professional practice" in scope
    nat = [m for m in at.metric if m.label.endswith('completions, national')][0]
    assert nat.value == '13,509', nat.value   # 873 + 12,223 + 413 in 2025


def test_share_link_carries_the_filters() -> None:
    at = _pt()
    assert at.query_params['cip'] == ['51.2308'] and at.query_params['st'] == ['CA']
    # Opening the link with more filters reproduces them, including the occupation choice.
    at2 = _fresh(mode='state', st='CA', cip='51.2308', aw='18', soc='29-1123')
    assert at2.tabs, 'a link with filters must run its report'
    assert at2.query_params['soc'] == ['29-1123'] and at2.query_params['aw'] == ['18']
    openings = [m for m in at2.metric if m.label.startswith('Job openings')][0]
    both = [m for m in at.metric if m.label.startswith('Job openings')][0]
    assert int(openings.value.replace(',', '')) < int(both.value.replace(',', ''))
    assert any('copy the page address' in c for c in _captions(at2))
    # One occupation counted: the Labor tab says the figures are that occupation's own.
    assert any("that occupation's own" in c for c in _captions(at2))
    assert any('openings are added up' in c for c in _captions(at))


def test_labor_data_is_loaded_at_startup() -> None:
    source = (SRC / 'app_v2.py').read_text()
    main = source[source.index('def main()'):]
    assert main.index('cached_load_labor_sources()') < main.index('render_sidebar('), \
        'labor data must be read before the first report is asked for'


def test_other_selection_modes_run() -> None:
    at = _fresh(mode='national', cip='51.2308', aw='18')
    assert at.tabs and [m.label for m in at.metric][3].endswith('U.S.')
    at = _fresh(mode='state', st='CA,NV', cip='51.2308')
    assert at.tabs and any('California, Nevada' in c for c in _captions(at))


def test_four_ways_to_choose_institutions() -> None:
    at = _fresh()
    radio = [r for r in at.sidebar.radio if r.label == 'Which institutions'][0]
    assert list(radio.options) == ['By state', 'Peer set', 'All U.S. institutions', 'Pick institutions']
    assert not [t for t in at.sidebar.text_input if 'name' in t.label.lower()]


def test_pick_institutions_finds_any_school_by_name() -> None:
    """The picker lists every institution, so a name search mode is not needed."""
    at = _fresh(mode='unitids', ids='109785', cip='51.2308')
    assert at.tabs
    picker = [m for m in at.sidebar.multiselect if m.label == 'Institutions'][0]
    assert len(picker.options) > 5000
    assert any(o.startswith('Azusa Pacific University') for o in picker.value)
    # One California institution, so California labor figures are used.
    assert any(m.label == 'Median wage, California' for m in at.metric)


def test_links_to_retired_options_open_safely() -> None:
    for params in (dict(mode='name', q='Azusa Pacific', cip='51.2308'), dict(mode='config', cip='51.2308')):
        at = _fresh(**params)
        assert not at.tabs, 'a retired link must not run a report on its own'
        assert any('no longer offers' in i.value and 'Peer set' in i.value and 'Pick institutions' in i.value
                   for i in at.info), params
        radio = [r for r in at.sidebar.radio if r.label == 'Which institutions'][0]
        assert radio.value == 'By state'


def test_peer_set_mode() -> None:
    at = _fresh(mode='peers', preset='apu_peers', cip='51.2308')
    assert at.tabs, 'a peer-set link must run its report'
    scope = [c for c in _captions(at) if 'APU and peers' in c]
    assert scope, _captions(at)[:3]
    head = [m.value for m in at.markdown if '<h2' in m.value][0]
    assert 'institution' in head
    # All four are in California, so labor figures are California's and the metro table appears.
    assert any(m.label == 'Median wage, California' for m in at.metric)
    assert any('Southern California metro areas' in h.value for h in at.subheader)
    assert at.query_params['preset'] == ['apu_peers']
    assert len(at.query_params['ids'][0].split(',')) == 4


def test_sector_filter_narrows_the_selection() -> None:
    everyone = _pt()
    at = _fresh(mode='state', st='CA', cip='51.2308', sector='2')
    assert any('private nonprofit only' in c for c in _captions(at))

    def selected(app):
        m = [m for m in app.metric if m.label.endswith('completions, selected')][0]
        return int(m.value.replace(',', ''))

    def national(app):
        m = [m for m in app.metric if m.label.endswith('completions, national')][0]
        return int(m.value.replace(',', ''))
    assert 0 < selected(at) < selected(everyone)
    assert national(at) == national(everyone), 'national figures cover every sector'
    sector = [g for g in at.sidebar.button_group if g.label == 'Sector'][0]
    assert len(sector.options) == 3


def test_second_major_toggle() -> None:
    first = _fresh(mode='state', st='CA', cip='45.0601', aw='5')
    both = _fresh(mode='state', st='CA', cip='45.0601', aw='5', major2='1')

    def national(app):
        m = [m for m in app.metric if m.label.endswith('completions, national')][0]
        return int(m.value.replace(',', ''))
    assert national(both) > national(first)
    assert any('first and second majors' in c for c in _captions(both))
    assert both.query_params['major2'] == ['1']


def test_phase4_tables_and_brief_download() -> None:
    at = _pt()
    heads = [h.value for h in at.subheader]
    for wanted in ('Southern California metro areas', 'Size and growth against the average program',
                   'Distance education and tuition'):
        assert wanted in heads, (wanted, heads)
    sources = [c for c in _captions(at) if c.startswith('Source:')]
    assert any('CA EDD regional projections' in c for c in sources)
    assert any('distance education programs' in c and 'charges' in c for c in sources)
    # Still five tabs: the new content sits inside them.
    assert len(at.tabs) == 5
    source = (SRC / 'app_v2.py').read_text()
    assert "'Download program brief (Word)'" in source
    downloads = at.get('download_button')
    assert len(downloads) == 2, 'workbook and brief'


def test_workbook_folder_falls_back_when_the_disk_is_read_only() -> None:
    """Some hosts run the app on a read-only file system; the workbook then goes to a temp folder."""
    import importlib
    import tempfile
    from pathlib import Path
    app = importlib.import_module('app_v2')
    with tempfile.TemporaryDirectory() as tmp:
        ok = Path(tmp) / 'reports'
        assert app.writable_reports_dir(ok) == ok and ok.is_dir()
        blocked = Path(tmp) / 'a_file'
        blocked.write_text('x')                      # a file where a folder is wanted: cannot be created
        fallback = app.writable_reports_dir(blocked / 'reports')
        assert fallback != blocked / 'reports' and fallback.is_dir()
    source = (SRC / 'app_v2.py').read_text()
    assert "os.environ.get('IPEDS_REPORTS_DIR')" in source


def test_each_workbook_is_written_in_its_own_folder() -> None:
    """Two reports built in the same second must not share a file (names are stamped to the second)."""
    source = (SRC / 'app_v2.py').read_text()
    body = source[source.index('def cached_workbook('):source.index('# Institution selection')]
    assert "tempfile.mkdtemp(prefix='workbook_'" in body and 'shutil.rmtree(work_dir' in body
    # Nothing is left behind after a report is built.
    at = _pt()
    assert at.tabs
    import importlib
    app = importlib.import_module('app_v2')
    leftovers = [p for p in app.writable_reports_dir().glob('workbook_*')]
    assert not leftovers, leftovers


def test_program_with_no_occupation_link_says_so() -> None:
    at = _fresh(mode='state', st='CA', cip='01.0508')
    assert not at.exception
    assert any('links these programs to no occupation' in w.value for w in at.warning)


if __name__ == '__main__':
    sys.exit(run_all(globals()))
