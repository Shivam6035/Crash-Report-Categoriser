"""Atomic weekly imports shared by the CLI and web dashboard."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path
from typing import Iterable, Optional

from .db import DEFAULT_DB_PATH, CrashDatabase
from .grouper import IssueSignature, OnlineGrouper
from .models import BatchSummary, IssueSummary, NormalizedTrace
from .normalizer import detect_app_prefixes, normalize_trace
from .parser import iter_reports
from .prioritizer import compute_importance_score


class CategoriserService:
    def __init__(self, db_path: str | Path = DEFAULT_DB_PATH) -> None:
        self.db = CrashDatabase(db_path)

    def reset(self) -> None:
        self.db.reset()

    def ingest_file(self, file_path: str | Path) -> BatchSummary:
        path = Path(file_path)
        with path.open(encoding="utf-8-sig", errors="replace") as stream:
            return self.ingest_stream(path.name, stream)

    def ingest_text(self, filename: str, content: str) -> BatchSummary:
        return self.ingest_stream(filename, StringIO(content, newline=None))

    def ingest_stream(self, filename: str, lines: Iterable[str]) -> BatchSummary:
        """Reserve the writer before reading history. Readers see only complete weeks."""
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.db.transaction() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("""CREATE TEMP TABLE stage (
                report_id TEXT UNIQUE, timestamp TEXT, release TEXT, user_id TEXT,
                device TEXT, crashed INTEGER, raw_stack_trace TEXT)""")
            added = duplicate = invalid = 0

            def accepted_traces() -> Iterable[str]:
                nonlocal added, duplicate, invalid
                for r in iter_reports(lines):
                    if r is None:
                        invalid += 1
                        continue
                    inserted = conn.execute(
                        """
                        INSERT INTO stage SELECT ?,?,?,?,?,?,?
                        WHERE NOT EXISTS (SELECT 1 FROM reports WHERE report_id=?)
                        ON CONFLICT(report_id) DO NOTHING""",
                        (
                            r.report_id,
                            r.timestamp,
                            r.release,
                            r.user_id,
                            r.device,
                            r.crashed,
                            r.raw_stack_trace,
                            r.report_id,
                        ),
                    )
                    if inserted.rowcount:
                        added += 1
                        yield r.raw_stack_trace
                    else:
                        duplicate += 1

            prefixes = self.db.get_app_prefixes() | detect_app_prefixes(accepted_traces())
            cur = conn.execute(
                """INSERT INTO batches
                (filename,processed_at,added_count,duplicate_count,invalid_count)
                VALUES(?,?,?,?,?)""",
                (filename, now, added, duplicate, invalid),
            )
            batch_id = int(cur.lastrowid)
            self.db.save_app_prefixes(conn, prefixes)
            self._group_staged(conn, batch_id, prefixes)
            self._finish_week(conn, batch_id)
        return BatchSummary(batch_id, filename, now, added, duplicate, invalid)

    def _group_staged(self, conn: sqlite3.Connection, batch_id: int, prefixes: set[str]) -> None:
        grouper = OnlineGrouper(self.db.load_issue_signatures())
        seq = self.db.get_next_issue_number(conn)
        # Stream in original order. A cursor holds one report, even for long traces.
        for row in conn.execute("SELECT * FROM stage ORDER BY rowid"):
            trace = normalize_trace(row["raw_stack_trace"], prefixes)
            fatal = bool(row["crashed"])
            iid, reason = grouper.match(trace, fatal)
            if iid is None:
                iid = f"ISS-{seq:04d}"
                seq += 1
                self._create_issue(conn, iid, trace, row, batch_id)
                grouper.register_signature(
                    IssueSignature(
                        iid,
                        trace.primary_exception,
                        trace.normalized_message,
                        trace.in_app_frames,
                        trace.in_app_packages,
                        trace.system_frames,
                        fatal,
                        {trace.exact_fingerprint},
                    )
                )
                reason = "tier1_initial"
            if reason != "tier1_exact":
                conn.execute(
                    "INSERT INTO issue_aliases VALUES(?,?,?,?)",
                    (trace.exact_fingerprint, iid, reason, batch_id),
                )
            conn.execute(
                """INSERT INTO reports
                (report_id,issue_id,batch_id,timestamp,release,user_id,device,crashed,raw_stack_trace)
                VALUES(?,?,?,?,?,?,?,?,?)""",
                (
                    row["report_id"],
                    iid,
                    batch_id,
                    row["timestamp"],
                    row["release"],
                    row["user_id"],
                    row["device"],
                    fatal,
                    row["raw_stack_trace"],
                ),
            )
            if row["user_id"] is not None:
                conn.execute(
                    "INSERT INTO issue_users VALUES(?,?) ON CONFLICT DO NOTHING", (iid, row["user_id"])
                )
            conn.execute(
                "INSERT INTO issue_releases VALUES(?,?) ON CONFLICT DO NOTHING", (iid, row["release"])
            )
        self.db.set_issue_sequence(conn, seq - 1)

    @staticmethod
    def _create_issue(
        conn: sqlite3.Connection, iid: str, trace: NormalizedTrace, row: sqlite3.Row, batch_id: int
    ) -> None:
        conn.execute(
            """INSERT INTO issues (
            issue_id,title,primary_exception,normalized_message,in_app_frames_json,
            in_app_pkgs_json,system_frames_json,crashed_default,example_stack_trace,
            first_batch_id,last_batch_id,first_seen,last_seen)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                iid,
                trace.suggested_title,
                trace.primary_exception,
                trace.normalized_message,
                json.dumps(trace.in_app_frames),
                json.dumps(trace.in_app_packages),
                json.dumps(trace.system_frames),
                row["crashed"],
                row["raw_stack_trace"],
                batch_id,
                batch_id,
                row["timestamp"],
                row["timestamp"],
            ),
        )

    @staticmethod
    def _finish_week(conn: sqlite3.Connection, batch_id: int) -> None:
        # Only the new week's rows enter the aggregate. Missing users are never counted.
        for row in conn.execute(
            """SELECT issue_id,COUNT(*) AS n,SUM(crashed) AS fatal,
                COUNT(DISTINCT user_id) AS users, SUM(user_id IS NULL) AS anon,
                MIN(timestamp) AS first,MAX(timestamp) AS last
                FROM reports WHERE batch_id=? GROUP BY issue_id""",
            (batch_id,),
        ):
            conn.execute(
                """INSERT INTO issue_batch_stats VALUES(?,?,?,?,?,?)""",
                (row["issue_id"], batch_id, row["n"], row["fatal"], row["users"], row["anon"]),
            )
            conn.execute(
                """UPDATE issues SET
                status=CASE WHEN first_batch_id=:week THEN 'new'
                            WHEN last_batch_id=:week-1 THEN 'ongoing' ELSE 'back' END,
                prev_last_batch_id=CASE WHEN first_batch_id<>:week THEN last_batch_id END,
                last_batch_id=:week, total_reports=total_reports+:n,
                crashed_reports=crashed_reports+:fatal, first_seen=MIN(first_seen,:first),
                last_seen=MAX(last_seen,:last) WHERE issue_id=:issue_id""",
                dict(row, week=batch_id),
            )
        conn.execute("UPDATE issues SET status='quiet' WHERE last_batch_id<?", (batch_id,))

    def list_issues(
        self, status_filter: Optional[str] = None, *, include_traces: bool = True
    ) -> list[IssueSummary]:
        """Return all issues ordered by active-impact importance (highest first)."""
        latest_batch_id = self.db.get_latest_batch_id()
        if latest_batch_id is None:
            return []

        issue_rows = self.db.fetch_all_issue_rows(include_traces)
        cum_users = self.db.fetch_cumulative_user_counts()
        releases_map = self.db.fetch_issue_releases()
        curr_stats = self.db.fetch_batch_stats(latest_batch_id)

        summaries: list[IssueSummary] = []
        for row in issue_rows:
            status = row["status"]
            if status_filter and status != status_filter:
                continue

            iid = row["issue_id"]
            total_reports = int(row["total_reports"])
            crashed_reports = int(row["crashed_reports"])
            total_users = cum_users.get(iid, 0)
            overall_crashed_ratio = (crashed_reports / total_reports) if total_reports else 0.0

            st = curr_stats.get(iid)
            curr_reports = int(st["report_count"]) if st else 0
            curr_users = int(st["unique_users"]) if st else 0
            curr_anon = int(st["anon_reports"]) if st else 0
            curr_crashed = int(st["crashed_count"]) if st else 0
            curr_crashed_ratio = (curr_crashed / curr_reports) if curr_reports else overall_crashed_ratio

            score = compute_importance_score(
                status=status,
                current_week_users=curr_users,
                current_week_reports=curr_reports,
                current_week_anon_reports=curr_anon,
                current_week_crashed_ratio=curr_crashed_ratio,
                total_users=total_users,
                total_reports=total_reports,
                overall_crashed_ratio=overall_crashed_ratio,
            )

            summaries.append(
                IssueSummary(
                    issue_id=iid,
                    title=row["title"],
                    status=status,
                    importance_score=score,
                    total_reports=total_reports,
                    total_users=total_users,
                    current_week_reports=curr_reports,
                    current_week_users=curr_users,
                    crashed_ratio=round(overall_crashed_ratio, 3),
                    first_seen=row["first_seen"].replace(".000000Z", "Z"),
                    last_seen=row["last_seen"].replace(".000000Z", "Z"),
                    releases=releases_map.get(iid, []),
                    example_stack_trace=row["example_stack_trace"],
                    primary_exception=row["primary_exception"],
                )
            )

        # Active issues always sort strictly ahead of quiet issues, then by score descending
        summaries.sort(
            key=lambda x: (
                0 if x.status != "quiet" else 1,
                -x.importance_score,
                -x.current_week_users,
                -x.total_users,
                x.issue_id,
            )
        )
        return summaries

    def get_issue_detail(
        self,
        issue_id: str,
        report_limit: Optional[int] = None,
        report_offset: int = 0,
    ) -> Optional[dict]:
        """Return full issue metadata, learned aliases, and associated reports."""
        summaries = {s.issue_id: s for s in self.list_issues(include_traces=False)}
        summary = summaries.get(issue_id)
        if summary is None:
            return None

        row = self.db.fetch_issue_row(issue_id)
        if row is None:
            return None
        summary.example_stack_trace = row["example_stack_trace"]
        reports = self.db.fetch_issue_reports(
            issue_id,
            limit=report_limit,
            offset=report_offset,
        )
        aliases = self.db.fetch_issue_aliases(issue_id)
        return {
            "issue": summary,
            "aliases": aliases,
            "reports": reports,
        }

    def list_batches(self) -> list[BatchSummary]:
        return self.db.list_batches()
