# Crash Report Categoriser

An incremental, app-agnostic crash-triage system that ingests sequential weekly mobile crash report dumps, groups noisy and evolving stack traces into immutable issues, tracks weekly lifecycle statuses (`new`, `ongoing`, `back`, `quiet`), and ranks issues by active user impact.

State is persisted in a local **SQLite** database (WAL mode) across both CLI runs and application restarts, exposed through a **Typer + Rich CLI** and a self-contained **FastAPI Web Dashboard** with zero external database or Node.js dependencies.

---

## How it works

The CLI and dashboard share one importer. Each file is one atomic SQLite transaction. The parser validates before deduplicating and stages accepted reports on disk in input order. Package inference uses only accepted reports. A second pass matches one report at a time using normalised messages, frames and indexed structural candidates. SQLite retains exact cumulative users and releases. See [DESIGN.md](DESIGN.md) for the tradeoffs.

## Installation

If you have the updated ZIP, extract it, open the directory containing `pyproject.toml` and skip the clone and cd commands. If you received a Git patch, apply it on the original checkout with `git am /path/to/inito-fixes.patch` before installing.

Requires **Python 3.11+**. Install [uv](https://docs.astral.sh/uv/getting-started/installation/) for option A or use Python with pip for option B. No external database or frontend build step is needed.

### Option A — Using `uv` (Recommended)

```bash
git clone https://github.com/Shivam6035/inito_task.git
cd inito_task
uv sync --extra dev --frozen
```

### Option B — Using `pip` & `venv`

**Windows (PowerShell):**
```powershell
git clone https://github.com/Shivam6035/inito_task.git
cd inito_task
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pip install -e .
```

**macOS / Linux:**
```bash
git clone https://github.com/Shivam6035/inito_task.git
cd inito_task
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install -e .
```

---

## Running on the Weekly Files in Order

*(If using `uv`, prefix commands with `uv run`. If using an activated `venv`, run `crash-categoriser` directly. Pass `--db path/to/state.db` to override the default `./crash_categoriser.db`.)*

### 1. Command-Line Interface (CLI)

```bash
# Clear any previous state before starting
uv run crash-categoriser reset

# Process the four weekly files sequentially
uv run crash-categoriser ingest crash-report-categoriser/data/reports-week1.txt --top 15
uv run crash-categoriser ingest crash-report-categoriser/data/reports-week2.txt --top 15
uv run crash-categoriser ingest crash-report-categoriser/data/reports-week3.txt --top 15
uv run crash-categoriser ingest crash-report-categoriser/data/reports-week4.txt --top 15
```

After each file, the CLI displays:
* **File Processing Summary:** reports added to issues, duplicates skipped, and invalid reports rejected.
* **Prioritised Issue List:** stable Issue ID, current status (`new` / `ongoing` / `back` / `quiet`), importance score, latest-week and cumulative user/report counts, fatal %, affected releases, and issue title.

**Inspecting issues, viewing all reports, and resetting for another app:**

```bash
# View all tracked issues (optionally filter by status: new | ongoing | back | quiet)
uv run crash-categoriser issues
uv run crash-categoriser issues --status back

# Inspect one issue's cumulative stats, first/last timestamps, example stack trace, and reports
uv run crash-categoriser show ISS-0005 --reports-limit 25
uv run crash-categoriser show ISS-0005 --all-reports

# View processing history across weekly files
uv run crash-categoriser batches

# Wipe all state cleanly before running on another app's dataset
uv run crash-categoriser reset
```

### 2. Interactive Web Dashboard & REST API

```bash
uv run crash-categoriser reset
uv run crash-categoriser serve --host 127.0.0.1 --port 8000
```

Open **http://127.0.0.1:8000** in a browser:
1. Upload `reports-week1.txt` through `reports-week4.txt` in order using **Ingest Weekly File**.
2. Review the live file summary cards, processed-batch pills, status filter tabs (`new`, `ongoing`, `back`, `quiet`), and ranked issue table.
3. Click any issue row to view cumulative metrics, first/last timestamps, affected releases, learned cross-release aliases, example stack trace, and use **Previous** and **Next** to inspect linked reports in pages of 100.
4. Click **Reset All State** to clear the SQLite database for a fresh dataset.

| Endpoint | Method | Purpose |
| --- | --- | --- |
| `/` | `GET` | Serves the single-page triage dashboard. |
| `/api/ingest` | `POST` | Multipart `.txt` upload; returns batch summary and updated ranked issues. |
| `/api/issues` | `GET` | Returns ranked issues (supports `?status=new\|ongoing\|back\|quiet`) and batch history. |
| `/api/issues/{issue_id}` | `GET` | Returns issue metadata, learned aliases, and reports (`?limit=100&offset=0` or `?all_reports=true`). |
| `/api/batches` | `GET` | Lists all processed files and ingestion counts. |
| `/api/reset` | `POST` | Resets all SQLite tables and sequences to an empty state. |

---

## Testing & Verified Benchmark Results

```bash
# Run automated tests (parser hygiene, zero-hardcoding, unseen-app refactors, lifecycle, API)
uv run pytest -v

# Run the 3-way clustering ablation & 4-week sequential refactor check
uv run python scripts/run_benchmark.py
```

### Clustering Ablation on `labelled-sample.txt` (500 reports, 37 issues)

| Method | Clusters | B-Cubed Prec | B-Cubed Rec | B-Cubed F1 | V-Measure | ARI | Over | Under |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Baseline: Exact Raw Trace | 345 / 37 | 1.0000 | 0.1886 | 0.3173 | 0.7430 | 0.2703 | 0 | 36 |
| Tier-1 Only: Normalized Fingerprint | 44 / 37 | 1.0000 | 0.8957 | 0.9450 | 0.9731 | 0.9216 | 0 | 4 |
| **Full Two-Tier Online Grouper** | **37 / 37** | **1.0000** | **1.0000** | **1.0000** | **1.0000** | **1.0000** | **0** | **0** |

### 4-Week Sequential Verification (`reports-week1.txt` → `reports-week4.txt`)
* **Totals:** 24,410 valid reports grouped into 40 immutable issues, 253 duplicates dropped, 76 invalid blocks rejected (19 per week) with zero crashes.
* **Cross-release identity preserved (`4.3.0`):** `FeedAdapter.bindAuthor` (helper extraction), `DraftRepository.persistDraft` (class + method rename + lambda renumber), and `SyncWorker.mergeRemote` (`NullPointerException` → `IllegalArgumentException`) all bridge onto their original Week 1 Issue IDs via learned SQLite aliases.
* **Prioritisation & lifecycle verified:** High-volume 2-user widget loop (`MoodWidgetRenderer`, 3,014 reports) is demoted to #35 behind broad-impact crashes (`FeedAdapter`, 930 weekly users; `ImageLoader`, 608 weekly users), while `ThemeManager.apply` transitions cleanly across `new` → `quiet` → `back` → `ongoing`.

---

## Reproduce stress tests

Run each test in its own process. The script creates temporary files and a temporary database and checks counts before reporting elapsed time. Allow several gigabytes of free temporary space for large runs. The Linux-only memory limit can be omitted on other systems.

```bash
uv run python scripts/stress_test.py --copies 20 --limit-mib 128
uv run python scripts/stress_test.py --reports 4000 --issues 4000
uv run python scripts/stress_test.py --reports 1000000 --issues 40
```

## Environment, assumptions and AI use

- Original development used Windows 11 and PowerShell. The updated implementation was verified on Linux with uv and Python 3.13. The application supports Python 3.11+.
- The original author used Gemini and IDE assistance for failure analysis, scaffolding and review. ChatGPT/Codex assisted with the streaming importer, matching, database changes, interface updates, tests and documentation in this revision.
- Use one database per application or reset between apps. Imports occur in weekly order. Every completed file advances the lifecycle, including a duplicate-only file. Reset deletes the selected database's tracked state.
- Malformed blocks do not reserve report IDs. Missing users never count as identified users. Timestamps without offsets are interpreted as UTC. The parser accepts standard JVM frames with optional indentation, plus Python and native frame hints. Grouping is designed primarily for JVM traces.
- The API returns lightweight summaries with an empty example trace on list and upload responses. Request an issue by ID for its example trace. The all-reports API streams JSON. Use pagination for interactive browsing.
- The first opening of a previous database backfills counts and UTC times. Previously grouped reports keep their issue IDs. For a fresh evaluation of revised grouping, use a new database or reset before re-importing.
