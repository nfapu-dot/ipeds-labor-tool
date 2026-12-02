# Putting the tool on the web (Hugging Face Spaces)

The live app runs on a free Hugging Face Space:

- App: <https://nforrey-ipeds-labor-tool.hf.space/>
- Space page (build log, settings): <https://huggingface.co/spaces/nforrey/ipeds-labor-tool>
- Source of record: <https://github.com/nfapu-dot/ipeds-labor-tool> (GitHub)

GitHub holds the full project, tests included. The Space holds only what the running app
needs. They are two separate copies with separate histories, so an update has two steps:
push to GitHub, then upload to the Space.

## Why Hugging Face

A broad report (every institution in a state, every program) needs about 1.8 GB of memory
while it writes the Excel workbook. Hugging Face's free tier gives 16 GB. Streamlit
Community Cloud's free tier stops at about 1 GB and ended those reports with an error.

## How the Space runs the app

- The Space uses the **Docker** option. `Dockerfile` at the project root installs
  `requirements.txt` and starts `streamlit run src/app_v2.py` on port 7860.
- The block at the top of `README.md` (`sdk: docker`, `app_port: 7860`) is the Space's
  configuration. Leave it in place.
- `.dockerignore` keeps tests, raw NCES files and local working folders out of the image.

## Updating the live app

### 1. Run the tests

```bash
python3 scripts/run_tests.py
```

Do not upload if anything fails.

### 2. Push to GitHub

```bash
git push origin main
```

If git asks for a password, paste a GitHub personal access token (GitHub → Settings →
Developer settings → Tokens), not the account password. With the GitHub command-line tool
installed, `gh auth login` once and git stops asking.

### 3. Upload to the Space

Never use `git push` for the Space. Its data files live in Hugging Face's large-file
storage, and a plain git push is rejected. Use the Hugging Face upload library instead:

```bash
python3 scripts/deploy_space.py
```

That script runs the tests, shows which files differ from the Space, and uploads them as
one commit. The Space rebuilds on its own in two to three minutes.

The first time on a new machine, sign in once (paste a **Write** token from
<https://huggingface.co/settings/tokens>; answer **n** to "add token as git credential"):

```bash
python3 -c "from huggingface_hub import login; login()"
```

### 4. Check the live app

Open <https://nforrey-ipeds-labor-tool.hf.space/>, run California + CIP 51.2308, and
confirm the Notes tab shows the source vintages you expect. If the page shows a build
error, open the Space page and read the **Logs** tab.

## What is not uploaded to the Space

| Left out | Why |
|---|---|
| `tests/` | Not needed to run the app |
| `data/raw/c*_a.csv`, `c*_a_rv.csv` | Raw NCES files; the app reads `data/processed/*.parquet` |
| `data/raw_labor/oews/*.zip` | Original BLS downloads; the app reads the extracted workbooks |
| `.env` | Holds the Census key. Never uploaded, never committed |
| `Claude outputs/`, `output/reports/` | Working files and generated workbooks |
| `*.command`, `.git*`, `.claude/` | Local launcher and tooling |

## About the Census key

The app does not need a key to run. State population figures ship with the project
(`data/raw_labor/census/acs5_<YEAR>_state.json`). The key in `.env` is only used when you
fetch a new year (see "Annual data refresh" in `README.md`).

## If a build fails

1. Space page → **Logs** → read the last lines of the build log.
2. Most failures are a missing package: add it to `requirements.txt`, then repeat steps 1–3.
3. To return to the previous version, open the Space page → **Files** → **History**, find the
   last good commit, and use "Revert".
