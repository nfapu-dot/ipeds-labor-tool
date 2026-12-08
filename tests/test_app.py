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


def _param(at, key: str) -> str:
    """One page-address value as text. Older Streamlit test clients hand it back in a list."""
    value = at.query_params[key]
    if isinstance(value, (list, tuple)):
        assert len(value) == 1, (key, value)
        value = value[0]
    return value


def _element_types(at) -> list:
    """(type name, element) for everything on the page and in the sidebar."""
    found = []

    def walk(node) -> None:
        for child in getattr(node, 'children', {}).values():
            found.append((str(getattr(child, 'type', '')), child))
            walk(child)
    walk(at.main)
    walk(at.sidebar)
    return found


def _charts(at) -> list:
    """The charts on the page. Streamlit has changed the element's name between releases."""
    return [el for kind, el in _element_types(at) if 'vega_lite' in kind or kind.endswith('chart')]


def test_opens_with_instructions_and_no_report() -> None:
    at = _fresh()
    assert not at.tabs, 'no report before Generate is pressed'
    assert any('Generate report' in i.value for i in at.info)


def test_filter_panel_starts_closed_on_a_phone() -> None:
    """
    On a phone the open panel covers the report, so a shared link showed the
    filters instead. 'auto' opens it on a computer and closes it on a phone.
    """
    source = (SRC / 'app_v2.py').read_text()
    assert "initial_sidebar_state='auto'" in source and "initial_sidebar_state='expanded'" not in source
    at = _fresh()
    assert any('On a phone, tap » at the top left to open the filters.' in i.value for i in at.info)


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
    charts = _charts(at)
    assert len(charts) >= 1, ('completions trend chart missing', sorted({k for k, _ in _element_types(at)}))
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
    assert _param(at, 'aw') == '17,18,19'
    scope = [c for c in _captions(at) if 'California ·' in c][0]
    assert "Doctor's degree - professional practice" in scope
    nat = [m for m in at.metric if m.label.endswith('completions, national')][0]
    assert nat.value == '13,509', nat.value   # 873 + 12,223 + 413 in 2025


def test_share_link_carries_the_filters() -> None:
    at = _pt()
    assert _param(at, 'cip') == '51.2308' and _param(at, 'st') == 'CA'
    # Opening the link with more filters reproduces them, including the occupation choice.
    at2 = _fresh(mode='state', st='CA', cip='51.2308', aw='18', soc='29-1123')
    assert at2.tabs, 'a link with filters must run its report'
    assert _param(at2, 'soc') == '29-1123' and _param(at2, 'aw') == '18'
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
    assert _param(at, 'preset') == 'apu_peers'
    assert len(_param(at, 'ids').split(',')) == 4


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
    assert _param(both, 'major2') == '1'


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


def _app_module():
    import importlib
    return importlib.import_module('app_v2')


class _Env:
    """Set environment values for one block and put the old ones back after."""
    def __init__(self, **values):
        self.values = values

    def __enter__(self):
        import os
        self.old = {k: os.environ.get(k) for k in self.values}
        os.environ.update(self.values)

    def __exit__(self, *exc):
        import os
        for k, v in self.old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def test_long_tables_keep_their_number_formats() -> None:
    """A table too long to format cell by cell still shows %, $ and thousands separators."""
    import pandas as pd
    app = _app_module()
    df = pd.DataFrame({
        'Program': ['A', 'B', None], 'Note': ['x', None, 'z'],
        'Growth': [0.0558, -0.037, None], 'Openings': [6200.0, None, 78800.0],
        'Wage': [142721.4, 104821.0, None], 'Ratio': [0.426, 1.5, None],
        '2025': pd.array([34, None, 7], dtype='object'),
    })
    formats = {'Growth': app.FMT_PCT, 'Openings': app.FMT_COUNT, 'Wage': app.FMT_MONEY,
               'Ratio': app.FMT_RATIO, '2025': app._fmt_int_blank}
    shown, config = app.long_table(df, formats, app.pinned_columns(df, 1))
    # Growth is held in percentage points so the table prints "+5.6%" and "-3.7%".
    assert [round(v, 2) for v in shown['Growth'][:2]] == [5.58, -3.7] and pd.isna(shown['Growth'][2])
    assert config['Growth']['type_config']['format'] == '%+.1f%%'
    def fmt(col):
        return config[col]['type_config']['format'], config[col]['type_config']['step']
    assert fmt('Openings') == ('localized', 1) and fmt('2025') == ('localized', 1)
    assert fmt('Wage') == ('dollar', 1) and fmt('Ratio') == ('localized', 0.01)
    # Counts stay numbers (so the column still sorts as numbers); blanks stay blank.
    assert shown['2025'].tolist()[0] == 34.0 and pd.isna(shown['2025'][1])
    assert shown['Openings'].tolist()[0] == 6200.0
    # A missing text cell is an empty cell, and the first column is still frozen.
    assert shown['Note'].tolist() == ['x', '', 'z'] and config['Program']['pinned'] is True
    # The original frame is untouched.
    assert df['Growth'][0] == 0.0558
    # The old notice that formatting was switched off is gone.
    assert 'formatting is off' not in (SRC / 'app_v2.py').read_text()


def test_every_number_column_has_a_format() -> None:
    """
    Strict mode stops the page if any table shows a number column with no
    format chosen. Run with tables at their usual size and again with every
    table forced down the long-table path.
    """
    app = _app_module()
    import pandas as pd
    assert app.unformatted_number_columns(
        pd.DataFrame({'IPEDS ID': [1], 'Growth': [0.1], 'Name': ['x'], 'Wage': [1.0]}), {'Wage': app.FMT_MONEY},
    ) == ['Growth']
    for rows in ('2000', '3'):
        with _Env(IPEDS_STRICT_TABLES='1', IPEDS_LONG_TABLE_ROWS=rows):
            for params in (dict(mode='state', st='CA', cip='51.2308'),
                           dict(mode='state', st='TX', cip='51.3801,52.0201'),
                           dict(mode='national', cip='51.2308')):
                at = _fresh(**params)
                assert at.tabs and len(at.dataframe) >= 10, (rows, params)


def test_program_with_no_title_is_labelled() -> None:
    import pandas as pd
    app = _app_module()
    out = app.label_untitled_programs(pd.DataFrame({'CIP Code': ['49.0109', '51.2308'], 'Program': [None, 'PT']}))
    assert out['Program'].tolist() == [app.NO_TITLE, 'PT']
    same = pd.DataFrame({'Program': ['PT']})
    assert app.label_untitled_programs(same) is same


def test_very_large_report_prepares_its_workbook_on_request() -> None:
    """The report shows first; the workbook is written only when asked for."""
    with _Env(IPEDS_WORKBOOK_ON_REQUEST_ROWS='10'):
        at = _fresh(mode='state', st='CA', cip='51.2308')
        assert at.tabs, 'the report is on screen'
        labels = [d.label for d in at.get('download_button')]
        assert labels == ['Download program brief (Word)'], labels
        prepare = [b for b in at.button if b.label == 'Prepare Excel workbook']
        assert len(prepare) == 1
        prepare[0].click().run()
        assert not at.exception, [str(e.value)[:300] for e in at.exception]
        labels = [d.label for d in at.get('download_button')]
        assert 'Download Excel workbook' in labels and len(labels) == 2, labels
        assert not [b for b in at.button if b.label == 'Prepare Excel workbook']
    # An ordinary report gets its workbook straight away.
    assert 'Download Excel workbook' in [d.label for d in _pt().get('download_button')]
    assert not [b for b in _pt().button if b.label == 'Prepare Excel workbook']


def test_report_past_the_size_limit_offers_no_workbook() -> None:
    """
    Writing the all-U.S. workbook stopped the campus copy for lack of memory.
    Past the limit the page says so and offers neither the workbook nor the
    button that prepares one.
    """
    app = _app_module()
    assert app.WORKBOOK_MAX_PROGRAMS == 100_000
    source = (SRC / 'app_v2.py').read_text()
    assert "os.environ.get('IPEDS_WORKBOOK_MAX_PROGRAMS')" in source
    body = source[source.index('def cached_workbook('):source.index('# Institution selection')]
    assert 'with _WORKBOOK_LOCK:' in body, 'one workbook at a time'
    with _Env(IPEDS_WORKBOOK_MAX_PROGRAMS='10', IPEDS_WORKBOOK_ON_REQUEST_ROWS='10'):
        at = _fresh(mode='state', st='CA', cip='51.2308')        # 24 programs
        assert at.tabs, 'the report itself is on screen'
        assert [d.label for d in at.get('download_button')] == ['Download program brief (Word)']
        assert not [b for b in at.button if b.label == 'Prepare Excel workbook']
        notes = [c for c in _captions(at) if c.startswith('This report is too large to download')]
        assert len(notes) == 1 and '24 programs' in notes[0] and 'the limit is 10' in notes[0], notes
    # Under the limit nothing changes.
    assert 'Download Excel workbook' in [d.label for d in _pt().get('download_button')]
    assert not [c for c in _captions(_pt()) if c.startswith('This report is too large')]


def test_no_warning_ahead_of_the_all_us_report() -> None:
    """
    The all-U.S., every-program report used to open under a warning about its
    size. It appears in well under a minute with a progress message, and the
    download row already says it is too large for a workbook, so the warning
    was removed (owner's decision, 8 December 2026).
    """
    source = (SRC / 'app_v2.py').read_text()
    body = source[source.index('def render_results('):source.index('# Sign-in (only where')]
    before_report = body[:body.index("st.spinner('Building the report…')")]
    assert 'st.warning(' not in before_report
    assert 'very large report' not in source
    # What replaces it: the progress message, and the note in the download row.
    assert 'This report is too large to download as one Excel workbook' in source


def test_brief_file_name_carries_the_report_label() -> None:
    import re
    app = _app_module()
    assert re.fullmatch(r'Program_Brief_CA_\d{8}_\d{6}\.docx', app.brief_file_name('CA'))
    assert app.brief_file_name('').startswith('Program_Brief_custom_')


def test_chart_width_uses_the_option_this_streamlit_understands() -> None:
    """Streamlit renamed the full-width option; the app must work before and after the old name goes."""
    import inspect
    import streamlit as st
    app = _app_module()
    known = inspect.signature(st.altair_chart).parameters
    assert set(app.CHART_FULL_WIDTH) <= set(known), (app.CHART_FULL_WIDTH, list(known))
    if 'width' in known:
        assert app.CHART_FULL_WIDTH == {'width': 'stretch'}
    source = (SRC / 'app_v2.py').read_text()
    assert 'use_container_width=True' not in source
    assert not _pt().exception and _charts(_pt())


def test_program_with_no_occupation_link_says_so() -> None:
    at = _fresh(mode='state', st='CA', cip='01.0508')
    assert not at.exception
    assert any('links these programs to no occupation' in w.value for w in at.warning)


def test_no_downloads_when_no_programs_are_found() -> None:
    at = _fresh(mode='state', st='CA', cip='01.0508')
    heads = [m.value for m in at.markdown if '<h2' in m.value]
    assert heads and heads[0].startswith("<h2 style='margin-bottom: 0;'>0 programs found"), heads
    assert not at.get('download_button'), 'nothing to download from an empty report'
    assert not [b for b in at.button if b.label == 'Prepare Excel workbook']
    assert any('no workbook or brief to download' in i.value for i in at.info)
    assert len(at.tabs) == 5, 'national and labor figures are still shown'
    # A report with programs keeps both downloads.
    assert len(_pt().get('download_button')) == 2


def test_no_change_is_shown_on_a_tiny_base() -> None:
    """
    Every base is 'tiny' when the minimum is raised, so the page can be checked
    on real data. The selection is one no other check uses: reports are kept.
    """
    from reports import summary
    kept = summary.MIN_BASE_FOR_CHANGE
    summary.MIN_BASE_FOR_CHANGE = 10 ** 9
    try:
        at = _fresh(mode='state', st='CA', cip='51.0912')
    finally:
        summary.MIN_BASE_FOR_CHANGE = kept
    tiles = [m for m in at.metric if 'completions,' in m.label]
    assert len(tiles) == 2 and not any(m.delta for m in tiles), [(m.label, m.delta) for m in tiles]
    assert all(m.value not in ('', 'n/a') for m in tiles), 'the counts themselves stay'
    notes = [c for c in _captions(at) if c.startswith('No change since')]
    assert len(notes) == 1, notes
    assert 'selected completions were' in notes[0] and 'national completions were' in notes[0], notes
    assert any('a trend line cannot be drawn' in i.value for i in at.info)
    assert not _charts(at)

    # Where the base is large the change is shown as before, with no such note.
    pt = _pt()
    assert all('since' in m.delta for m in pt.metric if 'completions,' in m.label)
    assert not any(c.startswith('No change since') for c in _captions(pt))
    # The rule is stated on the Summary, Market and Notes tabs.
    assert (SRC / 'app_v2.py').read_text().count('reports_summary.SMALL_BASE_NOTE') == 3


if __name__ == '__main__':
    sys.exit(run_all(globals()))
