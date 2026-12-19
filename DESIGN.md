# Crash Report Categoriser

This document explains the four core architectural decisions behind the Crash Report Categoriser: how reports are grouped, how issues are prioritised, how identity survives code refactors, and where the design breaks at 1,000× scale.

## 1. When do reports belong together?

An issue describes a likely code defect. The matcher first selects an actionable exception from the cause chain, skips suppressed branches and strips line numbers, generated Kotlin indices, UUIDs and volatile numeric values. It infers frequent two-segment package prefixes from validated, unique reports. If none of those prefixes occur in a trace, it reconsiders non-framework frames. A frequently failing third-party library can still look like application code.

An exact lookup uses the exception, up to six application frames and normalised message. With framework frames alone, it uses up to four frames and a message excerpt. Raw matching splits a bug whenever a runtime value changes. Location alone can hide distinct failures such as “Payment token expired” and “Cart is empty” raised in the same validator. Tests cover that distinction, user IDs embedded in messages, HTTP codes and permissions.

On the 500 supplied labels, raw matching gave 345 clusters and B-Cubed F1 of 0.3173. Normalisation gave 44 and 0.9450. Structural matching gave 37 and 1.0000. Labels are used for evaluation only. These figures describe the supplied sample. Other applications may use different conventions.

## 2. Which issues matter now?

Active issues always precede quiet ones. The score starts with distinct users in the latest file. A square-root term estimates anonymous impact for ranking only, and a small logarithmic report bonus reduces the influence of crash loops. Severity ranges from 0.25 for all caught errors to 1 for all fatal errors. Returning issues get a 15% boost and new issues 10%. Historical volume breaks close ties. These weights are judgement calls.

Cumulative counts alone would favour old incidents. Report volume alone would favour a single device retrying endlessly. A test checks that 15 affected users outrank 50 crashes from one user. Anonymous reports increase report counts only. Unique issue-user pairs and issue-release pairs in SQLite preserve exact cumulative totals.

## 3. How does identity survive a change?

A missed fingerprint triggers candidate lookup by exception family and shared top or terminal frame, with extra keys for contention errors. The scorer checks helper insertion, common callers, compatible null-check exceptions and message similarity. A score of at least 0.80 teaches an alias for the original ID. Registration order resolves ties. Rebuilding clusters every week could renumber old issues. A completely rewritten call chain can still split an issue when no reliable anchor survives.

In the weekly data the feed helper extraction, draft repository rename and sync null-check change keep their original IDs. Each file commits once. Dates describe event times in UTC, while statuses use import order. A failed transaction rolls back reports, counters and aliases. An empty or duplicate-only file is a completed week, so previous issues become quiet.

## 4. What breaks at 1,000×?

About six million reports per week would put pressure on temporary disk space, SQLite write throughput and import duration. A single writer holds the transaction while valid reports are staged on disk, read in order and indexed. Streaming avoids historical ID sets and weekly Python lists. Dropping old IDs or estimating user counts would sacrifice exactness.

On Linux, 20 copies of Week 1 with independent IDs produced 110,500 accepted reports in 222.43 MiB. The included stress script completed under a 128 MiB address-space limit in 41 seconds with 24.59 MiB peak RSS. A separate 4,000-distinct-issue test took under a second. Timing varies by machine. Neither test establishes 1,000× capacity.

Memory still grows with the largest report, package vocabulary, issue signatures and aliases. Popular shared anchors can produce near-exhaustive scans. Deep application chains retain 48 leading and 16 trailing frames for matching. Original traces remain accessible. At higher volume I would move raw traces to compressed storage, partition exact ID indexes and publish staged weekly results atomically after worker processing.


### What We Chose
An **app-agnostic, two-tier online grouping pipeline** (`normalizer.py` + `grouper.py`):
1. **Normalization:** Dynamically infer in-app package prefixes per batch (any non-system 2-segment prefix accounting for ≥5% of non-library frames — zero hardcoded app names). Unwrap `Caused by:` chains, ignore `Suppressed:` blocks for primary grouping, collapse `StackOverflowError` recursion cycles, strip line numbers and Kotlin synthetic lambda/coroutine indices (`$lambda$3`, `$onTextChanged$2`), and scrub volatile message literals (UUIDs, numbers, timestamps, dates, URL queries, JSON indices, object hashes, locales, uppercase enums) while preserving semantic tokens such as HTTP status codes (`HTTP 500` vs `HTTP 401`).
2. **Tier-1 Exact Fingerprint ($O(1)$):** Hash `(primary_exception, full_in_app_chain[:6])` (plus normalized message for HTTP/permission errors, or top 4 non-boilerplate framework frames when zero in-app frames exist). Keeping the full in-app chain rather than truncating to top-2 frames prevents shared wrappers (`BaseFragment`, `ApiClient`, `Dates`) from over-grouping unrelated callers.
3. **Tier-2 Conservative Structural Matcher (triggered only on Tier-1 miss):** Compares the report against existing issue signatures using high-precision rules — helper extraction (contiguous suffix), same-package shared tail (for OOM leaf drift), concurrency/DB-lock contention anchors, framework-only ReBucket-style Position-Dependent Model (PDM) sequence similarity, and refactor anchors — gating merges strictly on compatible severity (`crashed`) and message consistency. Matched fingerprints are persisted as Tier-1 aliases.

### What We Rejected and Why
- **Exact raw stack-trace hashing:** Breaks on every OS line-number shift, dynamic UUID/byte count, or release edit.
- **Top-K frame truncation (e.g., top 2 in-app frames):** Catastrophically **over-groups** distinct bugs routed through shared base classes or clients (e.g., `ApiClient.check` for HTTP 500 vs 401; `Dates.parseInstant` for `BackupImporter` vs `SyncWorker`). In crash triage, over-grouping is far more dangerous than under-grouping because the merged defect silently disappears from developer visibility.
- **Batch clustering (K-Means / hierarchical) or off-the-shelf LLM embeddings:** Batch re-clustering mutates cluster boundaries and issue IDs across weekly imports; general-purpose text embeddings add heavy latency/API dependencies and blur subtle caller-frame differences on boilerplate-heavy JVM traces.

### Evidence
Three-way ablation on `labelled-sample.txt` (500 reports, 37 ground-truth issues) executed via `scripts/run_benchmark.py`:

| Method | Clusters | B-Cubed Prec | B-Cubed Rec | B-Cubed F1 | V-Measure | ARI | Over-Grouped | Under-Grouped |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Baseline: Exact Raw Trace | 345 / 37 | 1.0000 | 0.1886 | 0.3173 | 0.7430 | 0.2703 | 0 | 36 |
| Tier-1 Only: Normalized Fingerprint | 44 / 37 | 1.0000 | 0.8957 | 0.9450 | 0.9731 | 0.9216 | 0 | 4 |
| **Full Two-Tier Online Grouper** | **37 / 37** | **1.0000** | **1.0000** | **1.0000** | **1.0000** | **1.0000** | **0** | **0** |

The Tier-1→Tier-2 jump resolves all 4 multi-shape issues (`ImageLoader` OOM across `readAll`/`decode`/`scale`, `SQLiteDatabaseLockedException` across `insert`/`update` and two callers, `EntryCache.prune` across two threads, and truncated `TagTree` recursion) while keeping **0 over-grouped clusters**. A synthetic unseen-app test suite (`org.acme.commerce.*`) and a zero-hardcoding test confirm generalization beyond the supplied app.

---

##  Importance: Measuring Which Issues Hurt the Most People Right Now

### What We Chose
An **active-impact composite score** (`prioritizer.py`) that strictly ranks active issues (`new`, `ongoing`, `back`) ahead of `quiet` issues:

$$\text{Score}_{\text{active}} = \Big(\text{EffectiveReach}_{\text{curr}} + 0.15\ln(1 + R_{\text{curr}})\Big) \times \big(0.25 + 0.75 \cdot r_{\text{fatal}}\big) \times M_{\text{status}} + 0.01\ln(1 + U_{\text{tot}} + R_{\text{tot}})$$

- **$\text{EffectiveReach}_{\text{curr}}$:** Unique users affected in the **latest weekly file**. When reports lack a `user` ID, they contribute a dampened $0.5\sqrt{R_{\text{anon}}}$ fallback (or $+0.25\sqrt{R_{\text{anon}}}$ alongside known users) so anonymous crashes still surface without distorting user counts.
- **Severity:** Fatal crashes (`crashed: yes`) weigh $1.00$; caught non-fatal errors (`crashed: no`) weigh $0.25$.
- **Lifecycle multiplier ($M_{\text{status}}$):** `back` ($1.15$, regression alert) > `new` ($1.10$) > `ongoing` ($1.00$). `quiet` issues use a strongly decayed log score ($0.05 \times \ln(1 + U_{\text{hist}})$) and are partitioned strictly below active issues.

### What We Rejected and Why
- **Ranking by raw report volume:** A single device stuck in a crash loop swamps real user-facing outages.
- **Ranking by cumulative unique users:** Pins large historical bugs fixed weeks ago (`quiet`) at the top of the triage queue, hiding active regressions.
- **Treating fatal and caught errors equally:** Background non-fatal sync exceptions (`crashed: no`) would displace hard UI crashes that terminate the user's session.

### Evidence
Across Weeks 1–4, `ISS-0009` (`MoodWidgetRenderer.render`, `issue-24` in the sample) generates **3,014 cumulative fatal reports** (886 in Week 4 alone) from just **2 users** stuck in an `AppWidgetProvider` update loop. Ranking by report count puts it #2 overall. Our scorer demotes it to **#35** (`score = 4.10`), while placing `ISS-0005` (`FeedAdapter` NPE — **930 weekly users**, `score = 931.96`) at #1 and `ISS-0004` (`ImageLoader` OOM — **608 weekly users**, `score = 609.72`) at #2. Similarly, `ISS-0021` (`ThemeManager.apply`) drops to the bottom when `quiet` in Week 2 (`score = 0.20`) and immediately rises to #11 when it regresses as `back` in Week 3 (77 users, `score = 89.36`).

---

##  Identity: Surviving Moved or Renamed Code Across Releases

### What We Chose
**Immutable append-only Issue IDs (`ISS-XXXX`) backed by a persistent SQLite `issue_aliases` table.** Existing Issue IDs are never recomputed or reassigned. When a new release introduces shifted, extracted, or renamed frames, Tier-1 misses and Tier-2 evaluates three structural invariants:
1. **Helper extraction:** One in-app stack is a contiguous suffix (offset ≤ 2) of an existing signature with matching exception and normalized message.
2. **Class/method rename:** Matching exception, specific normalized message (≥ 3 tokens), same package, and shared canonical caller frame (with Kotlin lambda indices normalized).
3. **Null-check refactor:** Identical in-app stack and severity transitioning between `NullPointerException` (`!!`) and `IllegalArgumentException: Required value was null.` (`requireNotNull`).

Upon matching, the new release's Tier-1 fingerprint is saved to `issue_aliases` pointing to the original Issue ID, so every subsequent report from the new release resolves in $O(1)$.

### What We Rejected and Why
- **Stateless exact-signature hashing:** Splits every refactored bug into a spurious `new` issue while falsely marking the original issue `quiet`, breaking lifecycle accuracy and cumulative counts.
- **Fuzzy class/method string similarity alone (e.g., Levenshtein on names):** Fails completely when a refactor changes both names with zero lexical overlap (`DraftStore.autosave` → `DraftRepository.persistDraft`) and risks false merges between similarly named sibling classes.

### Evidence
Processing `reports-week1.txt` through `reports-week4.txt` sequentially bridges all three `4.3.0` refactors automatically without creating duplicate issues:
- `FeedAdapter.bindEntry` → `FeedAdapter.bindAuthor` bridged to `ISS-0005` (`tier2_helper_extraction`).
- `DraftStore.autosave` (`$onTextChanged$1`) → `DraftRepository.persistDraft` (`$onTextChanged$2`) bridged to `ISS-0007` (`tier2_rename_caller_msg_anchor`).
- `SyncWorker.mergeRemote` `NullPointerException` → `IllegalArgumentException: Required value was null.` bridged to `ISS-0018` (`tier2_null_check_refactor`).

All 40 issues across the 4-week run keep immutable IDs from first appearance through Week 4.

---

##  Scale: What Breaks First at 1,000× Volume

At ~6,000 reports/week today (~24.4k/month), 1,000× growth means **~6 million reports/week** (~24M/month, ~15–25 GB/month of raw stack traces).

### Bottlenecks in Exact Failure Order
1. **In-memory deduplication set & SQLite single-writer lock (breaks first — around 20×–100×):**
   - `get_all_report_ids()` loads all historical `report_id` strings into Python RAM (~2–3 GB at 24M IDs).
   - SQLite allows only one concurrent writer; inserting 6M rows with secondary indexes in a single synchronous transaction will exhaust memory/IOPS and lock out web reads.
2. **Exact `COUNT(DISTINCT user_id)` queries & raw trace storage bloat (breaks second — around 100×–500×):**
   - Storing multi-KB raw stack traces inside SQLite's primary `reports` B-tree inflates DB size into tens of gigabytes, turning `COUNT(DISTINCT user_id)` dashboard queries from milliseconds into multi-second disk scans.
3. **Tier-2 linear scan over issue signatures ($O(K)$ on Tier-1 misses — breaks third):**
   - Even with >99% Tier-1 alias hits, across thousands of apps/releases $K$ grows into tens of thousands of issues, making unindexed pairwise comparisons slow during major release rollouts.

### Rejected Scaling Shortcuts & Chosen Migration Path
- *Rejected:* Sharding local SQLite files per week (breaks cross-week deduplication and cumulative unique-user counts) or sampling/dropping reports (loses rare regressions).
- *Migration path:* (1) Move deduplication to a partitioned key-value/Bloom-backed store (Redis/RocksDB with TTL) and stream-ingest files in bounded micro-batches via worker queues; (2) offload raw stack traces to compressed Parquet/object storage (S3/GCS) referenced by pointer and replace exact `COUNT(DISTINCT user_id)` with **HyperLogLog** sketches per `(issue_id, batch_id)` (constant ~12 KB memory, <1% error) in Postgres or ClickHouse; (3) add an inverted blocking index on `(primary_exception, top_package)` (or MinHash LSH) before Tier-2 scoring so candidate comparisons stay $O(1)$–$O(\log K)$.