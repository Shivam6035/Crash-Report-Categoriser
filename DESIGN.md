# Crash Report Categoriser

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
