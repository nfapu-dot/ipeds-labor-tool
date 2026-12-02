"""
reports — v2 orchestrator that joins v1 completions output with v2 labor data.

`combine.build_combined_dataset` calls v1's existing pipeline (loader, joiner,
aggregator, reporter) AND v2's labor pipeline (core.crosswalk, labor.loaders,
labor.aggregator), then produces a per-(CIP, geography) joined frame plus
the full v1 + v2 source data ready for Excel export.

`writer.write_combined_workbook` writes the combined Excel — the completions
engine assembles its own sheets (unchanged), the labor and combined sheets are
added to the same workbook, and the file is saved once.

See docs/PHASE_PLAN.md §Phase 5 for the design.
"""
