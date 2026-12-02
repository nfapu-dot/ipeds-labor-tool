"""
labor.loaders — one module per external labor data source.

Each module exposes a public `load_<source>()` function that returns a
long-format DataFrame with a documented schema. See module docstrings
for column lists. Suppressed / sentinel values are normalized to NaN.

Every loader reads its release label from the file it loads (file name or
column headers), so the newest file in each folder is what the tool reports.

Sources:
- oews        BLS OEWS (wages + employment by SOC × state / metro)
- projections BLS Employment Projections (national, 10-year)
- edd         CA EDD Long-term Occupational Projections (statewide + regions)
- census      Census ACS 5-year (state demographics)

See docs/LABOR_SOURCES_INSPECTION.md for the source structural details
that drove these contracts.
"""
