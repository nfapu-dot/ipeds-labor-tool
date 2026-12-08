---
title: IPEDS Completions + Labor
emoji: 📊
colorFrom: red
colorTo: gray
sdk: docker
app_port: 7860
pinned: false
---

# IPEDS Completions + Labor Market Tool

A strategic-planning tool that joins **IPEDS Completions** (awards conferred, by program and
award level) with the **labor market** those programs feed: wages, employment, ten-year
projections and job openings. For any program (CIP code) it answers two questions side by
side:

- **Student demand** — how many graduates, growing or shrinking, at the institutions you
  choose and nationally?
- **Labor demand** — what do the linked occupations pay, how fast are they growing, how many
  openings a year, and how do completions compare with openings?

It runs as a web app, from the command line, and writes an Excel workbook and a one-page
Word brief.

Live app: <https://nforrey-ipeds-labor-tool.hf.space/>

---

## Launching

### Web app
Double-click **`Launch IPEDS Tool v2.command`**. A Terminal window opens (leave it open) and
your browser opens to `http://localhost:8502`. The first visit takes about 20 seconds while
the data loads; after that a report takes a second or two.

### Command line
```bash
python3 src/main_v2.py --state CA --cip 51.2308 --yes
python3 src/main_v2.py --preset apu_peers --cip 51.2308 --brief --yes
python3 src/main_v2.py --state CA --control 2 --cip 51.3801 --soc 29-1141 --yes
```
`--yes` stops it from asking questions. `python3 src/main_v2.py --help` lists every option.
Output goes to `output/reports/`.

---

## Using the web app

**Sidebar**

1. **Generate report** — the button is at the top. Change filters, then press it.
2. **Institutions** — by state, a peer set (`config/peer_presets.yaml`), all U.S.
   institutions, or hand-picked (type a name to find any school). A **Sector**
   filter (public, private nonprofit, private for-profit) narrows state and national
   selections. To reuse a group such as a university system, add it as a peer set.
3. **Programs** — CIP codes, searchable by title. **Award level quick picks** for bachelor's,
   master's and doctoral; other levels in the list below them.
4. **Occupations counted toward job openings** — appears once a program is chosen. Every
   linked occupation counts until you remove one.
5. **More options** — count second majors too; include "other / not classified" rows; how to
   combine wages across occupations.

**Results** open with the number of programs found, then five tabs:

| Tab | What is on it |
|---|---|
| **Summary** | Completions and change since the first year (selected vs national), selected share of national, median wage, projected job growth, annual openings, a completions trend chart, and a by-program table |
| **Institutions** | Institutions with completions (with tuition), completions by institution and program with yearly growth, distance-education flags |
| **Market** | Selected vs national: completions and number of institutions offering each program; size and growth against the average program |
| **Labor** | Growth and openings (one U.S. row, one state row), each linked occupation, Southern California metro areas (California reports), wage range, completions compared with openings |
| **Notes** | How to read the report, sources and their release dates, a source note to paste into reports, definitions |

Every table names its source and release on the line beneath it. Caveats sit under
**How to read this**. Empty rows are hidden unless you switch them on.

**Sharing a report.** After Generate, the page address holds your filters. Copy it; opening
the link rebuilds the same report.

**Downloads.** *Download Excel workbook* always. *Download program brief (Word)* when 1 to 12
programs are chosen: one page per program in APU brand style.

**Very large reports** (no program chosen, or thousands of rows) appear in a few seconds, and
the button reads *Prepare Excel workbook*: the workbook is written only when you ask, because
writing it takes longer than building the report (about half a minute for a whole state).
Tables with more than 2,000 rows keep their number formats but lose the colour shading on
growth rates; the workbook keeps the shading. An empty number cell shows a grey "None",
which is how the table marks a blank.

---

## What is in the workbook

`IPEDS_Completions_COMBINED_{label}_{timestamp}.xlsx`

On the web, a report with more than 100,000 programs (in practice: all U.S. institutions with
no program chosen) is shown on screen but offers no workbook, because writing one that size
needs more memory than the campus host has. The command line writes any size.

**Completions**
| Sheet | Contents |
|---|---|
| `Institutions` | Selected institutions with control, level and Carnegie labels |
| `Completions_<year>` | One sheet per year: institution × program × award level, total / men / women |
| `CAGR_by_Institution` | Institution × program × award level, year columns, yearly growth rate and a flag |
| `Market_View` | Per program and award level: completions and institution counts, selected and national |

**Labor market**
| Sheet | Contents |
|---|---|
| `Labor_View_Long` | One row per program × geography × source × metric |
| `Occupations_by_CIP` | Each linked occupation with its own openings and typical entry education, and the total of the ones counted |
| `Labor_Detail_by_State` | One row per program × geography: wages blended, openings summed |
| `Combined_Wide_Drilldown` | Completions and labor in one wide row per program × award level |
| `Labor_Flat_SOC_Level` | Per-occupation wage percentiles and employment |
| `Saturation_by_CIP` | Completions ÷ openings, with a plain-language reading |
| `Growth_Categories` | Each program against the average program at its award level |
| `Program_Detail` | Distance-education flags and tuition by institution × program |
| `Metro_SoCal`, `Metro_by_Occupation` | Los Angeles, Orange County, Inland Empire and San Diego (California reports) |
| `Unmatched_CIPs` | Programs the crosswalk links to no occupation |
| `Disclosure` | Every source and release used, the method, and the caveats |

Every count on every sheet is a whole number of people or jobs.

---

## Reading the numbers

**Openings are added up, never averaged.** A program is linked to one or more occupations.
The tool shows each occupation's own openings and adds up the ones you count. Linked
occupations hire from many programs, so the total overstates the jobs open to one program's
graduates. Remove an occupation when few of its hires come from the program (college teachers
for a clinical degree, for example).

**Wages and growth are blended.** Across the counted occupations, weighted by employment by
default. Each geography uses its own mix of jobs: U.S. figures are weighted by each
occupation's U.S. employment, and a state's wage (and California's projected growth) by the
state's employment in each occupation. Where a state publishes no employment for an
occupation, that occupation's U.S. employment, scaled to the state's size, stands in. With
one occupation counted, the figures are that occupation's own.

**Award levels use NCES's labels.** Doctor's degrees come in three kinds: research/scholarship,
professional practice, and other.

**Completions are first majors** unless "Count second majors too" is on; then they count
majors awarded, and a double major is counted under both programs.

**Revised and provisional data.** NCES publishes each year twice. The tool uses the revised
file wherever one exists; a year still on its provisional release is named as provisional
everywhere it appears.

**No percentage on a tiny base.** "Change since" the first year is left blank, and no trend
line is drawn, when the first year had fewer than 10 completions (1 to 12 completions would
read as +1100%). The counts themselves are always shown. The size-and-growth table labels
such a program "First-year base under 10". The cutoff is `MIN_BASE_FOR_CHANGE` in
`src/reports/summary.py`. The yearly growth rate (CAGR) on the Institutions and Market tabs
is not affected: it sits beside the yearly counts it comes from.

**Two counts of institutions.** "Conferring awards" means at least one completion that year.
"Reporting the program" includes programs with no graduates yet, which catches new programs
before their first class finishes.

**New Program, No Completions, Program Ended, Missing Data.** Growth-rate flags. A row that is
zero in both the first and last year is "No Completions", not a new program.

**Completions compared with openings** is a directional signal. Completions follow your
award-level filter; openings cover every education level; graduates move across state lines.

**Different years.** Completions, wages and projections each have their own release year.
Read each as a level; do not compare year-to-year movement across them. The Notes tab and the
Disclosure sheet list every release.

**Geography.** Wages are available for every state. State projections exist for California
only; elsewhere, growth and openings shown are for the U.S. and labeled so. When every
selected institution is in one state (a peer set, for example), that state is used.

**Metro areas.** The federal wage survey treats Los Angeles and Orange counties as one area,
so the two share a wage figure. Their projections are separate.

**Distance education and tuition** come from the NCES files kept with the IPEDS master
dataset. The flag says the institution reports a program in that field and level that can be
completed entirely by distance education. Tuition is the institution-wide published average,
not a program's own rate.

---

## Annual data refresh

Every source is a free public download. No scraping, no paid data.

**1. See what is out of date**

```bash
python3 scripts/check_freshness.py
```

It compares each bundled release with the publisher's page and prints a table. The two BLS
rows read "check by hand" unless `BLS_CONTACT_EMAIL=` is set in `.env` (bls.gov refuses
scripts that do not name a contact). Open the two BLS links it prints; if the bundled
release is still the newest, record that:

```bash
python3 scripts/check_freshness.py --confirm oews projections
```

**2. Replace only what is stale.** Save the new file under the name shown. The tool reads
the newest file in each folder and takes the release year from the file itself, so no code
or label needs editing.

| Source | Download from | Save as |
|---|---|---|
| NCES Completions (new year, or a revised `_rv` file) | [NCES IPEDS data files](https://nces.ed.gov/ipeds/datacenter/DataFiles.aspx) → Completions → `C<YEAR>_A` | `data/raw/c<YEAR>_a.csv` and, when the zip has one, `data/raw/c<YEAR>_a_rv.csv`. Also `hd<YEAR>.csv` for a new year. Then run `python3 scripts/build_processed_parquet.py` and set `years` and `provisional_years` in `config/years.yaml` to match what it prints |
| NCES Completions dictionary | same page → Dictionary | `data/dictionary/varlist.xlsx` |
| BLS OEWS wages | [OEWS tables](https://www.bls.gov/oes/tables.htm) → National, State (and Metropolitan) XLSX | `data/raw_labor/oews/national_M<YEAR>_dl.xlsx`, `state_M<YEAR>_dl.xlsx`. For metro: `python3 scripts/build_metro_wages.py <path to MSA_M<YEAR>_dl.xlsx>` |
| BLS Employment Projections | [Table 1.2](https://www.bls.gov/emp/tables/occupational-projections-and-characteristics.htm) → XLSX | `data/raw_labor/projections/occupation_<BASE>-<TARGET>.xlsx` |
| CA EDD statewide projections | [EDD employment projections](https://labormarketinfo.edd.ca.gov/data/employment-projections.html) → California → Occupational | `data/raw_labor/edd/edd_long_term_occ_projections_<BASE>-<TARGET>.xlsx` |
| CA EDD regional projections | same page → Los Angeles, Orange, Riverside, San Diego counties → Occupational | `data/raw_labor/edd/regional/<la|oran|rive|sand>_occ_projections_<BASE>-<TARGET>.xlsx` |
| Census ACS 5-year | run `python3 scripts/fetch_census.py <YEAR>` (needs the key in `.env`) | written for you: `data/raw_labor/census/acs5_<YEAR>_state.json` |

Move the file you replaced out of the project (for example into `Claude outputs/_superseded_data/`).
If a publisher changes a workbook's layout, the loader stops with a message naming the
missing column instead of loading wrong numbers.

**3. Check, test, publish**

```bash
python3 scripts/check_freshness.py      # should now say every source is the latest release
python3 scripts/run_tests.py            # about 3 minutes
git add -A && git commit -m "Refresh <source> to <release>"
git push origin main
python3 scripts/deploy_space.py         # runs the tests again, then updates the live app
```

The report footer says "latest release available when last checked on <date>" only when
`check_freshness.py` found every source current; the date is the day it ran.

---

## Requirements and setup

- Python 3.9 or later; `pip install -r requirements.txt`
- `requirements.txt` gives the ranges the code works with. The two hosts install the exact
  versions in `tested-versions.txt` (see "Running the tests").
- Everything the app reads is in the repository. A Census API key (free) in `.env` is needed
  only to fetch a new population year — see [.env.example](.env.example).
- For the APU logo on Word briefs, put `APU_Logo_H_Brick_Black.png` in `config/brand/`. The
  file is not committed because the repository is public; without it the brief sets the
  university's name in type.

---

## Project layout

```
├── Launch IPEDS Tool v2.command   Double-click to start the web app (port 8502)
├── README.md  DEPLOYMENT.md  SPEC.md
├── requirements.txt               Packages the code needs, as ranges
├── tested-versions.txt            The exact versions the hosts install (from a passing GitHub run)
├── config/
│   ├── years.yaml                 Years covered; which are provisional
│   ├── peer_presets.yaml          Peer sets (APU and peers)
│   ├── metros.yaml                Metro areas and their wage areas
│   ├── cip_filter.yaml  institutions.csv
├── data/
│   ├── raw/                       NCES directory files (completions CSVs stay local)
│   ├── processed/                 Completions, distance-ed and tuition files the app reads
│   ├── dictionary/                NCES Completions dictionary, CIP-SOC crosswalk
│   └── raw_labor/                 oews/ · projections/ · edd/ (+ regional/) · census/ · freshness.json
├── scripts/
│   ├── check_freshness.py         Are the bundled releases still the latest?
│   ├── run_tests.py               Run every test file
│   ├── report_fingerprint.py      Every figure in seven reports, as text, to compare two machines
│   ├── deploy_space.py            Test, then update the live app
│   ├── build_processed_parquet.py Rebuild completions from NCES files
│   ├── build_program_extras.py    Rebuild distance-ed and tuition files
│   ├── build_metro_wages.py       Rebuild metro wages from the BLS metro workbook
│   └── fetch_census.py            Add a Census year
├── src/
│   ├── loader.py joiner.py aggregator.py reporter.py resolver.py   Completions engine
│   ├── core/crosswalk.py          CIP-SOC crosswalk loader
│   ├── labor/                     loaders/ · aggregator · occupations · metro · vintages
│   ├── reports/                   combine (orchestrator) · summary · categories · extras ·
│   │                              selection · brief · writer · labels
│   ├── app_v2.py                  Web app
│   ├── main_v2.py                 Command line
│   └── main.py                    Entry point for the completions regression test only
├── tests/                         One script per area; see below
└── docs/                          Design notes from when the tool was built
```

---

## Running the tests

```bash
python3 scripts/run_tests.py          # everything, about 4 minutes
python3 scripts/run_tests.py --fast   # skip the end-to-end files
python3 tests/test_occupations.py     # or any one file
```

After editing the completions engine (`loader`, `joiner`, `aggregator`, `reporter`,
`resolver`), `tests/test_v1_regression.py` must still pass. Replace its baseline only when
the change in output is intended.

**On GitHub.** Every push runs the same suite on GitHub with the Python version both hosts
use (3.12), once with pandas 2 and once with pandas 3. A third job builds seven reports on
each and fails if any cell differs between the two (`scripts/report_fingerprint.py`).
Results are on the repository's Actions tab. This Mac has an older Python and an older
Streamlit than the hosts, so GitHub's run is the one that matches what users get.

**The hosts install only tested versions.** `tested-versions.txt` lists the exact version of
every package from a GitHub run that passed. The pandas 3 job installs from it, and so do both
host images, so a rebuild cannot pick up a release no test has seen. To move to newer
packages: GitHub → Actions → Tests → Run workflow → tick "newest". If that run is green,
download its `installed-pandas3` file, save it as `tested-versions.txt`, commit and push.
`tests/test_deploy.py` fails if a package in `requirements.txt` has no fixed version or the
images stop using the file.

```bash
python3 scripts/report_fingerprint.py out_a            # write every figure in seven reports
python3 scripts/report_fingerprint.py --compare out_a out_b
```

To publish, see [DEPLOYMENT.md](DEPLOYMENT.md).
