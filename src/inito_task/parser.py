"""Defensive streaming parser and strict validator for weekly crash report files."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Optional

from .models import ParsedReport, ParseResult
from .normalizer import JVM_FRAME_RE

HEADER_START_RE = re.compile(r"^=== ")
VALID_HEADER_RE = re.compile(r"^=== report (\S+) ===$")
OTHER_FRAME_RE = re.compile(r'^\s*(?:File\s+".+",\s+line\s+\d+|#\d+\s+0x[0-9a-fA-F]+)')
REQUIRED_FIELDS = ("time", "release", "device", "crashed")


def utc_timestamp(value: str) -> str | None:
    """Fixed precision makes SQLite text ordering match chronological order."""
    try:
        timestamp = datetime.fromisoformat(value)
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=timezone.utc)
        return timestamp.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
    except (ValueError, OverflowError):
        return None


def _iter_raw_blocks(lines: Iterable[str]) -> Iterable[list[str]]:
    """Stream report blocks delimited by lines beginning with '=== '."""
    current: list[str] = []
    for raw_line in lines:
        line = raw_line.lstrip("\ufeff").rstrip("\r\n")
        if HEADER_START_RE.match(line):
            if current:
                yield current
            current = [line]
        else:
            if current or line.strip():
                current.append(line)
    if current:
        yield current


def parse_block(block_lines: list[str]) -> Optional[ParsedReport]:
    """Validate and parse a single report block. Returns None if invalid."""
    while block_lines and not block_lines[-1].strip():
        block_lines.pop()
    if not block_lines:
        return None

    header_match = VALID_HEADER_RE.match(block_lines[0].strip())
    if not header_match:
        return None
    report_id = header_match.group(1)

    meta: dict[str, str] = {}
    body_start: Optional[int] = None
    for idx in range(1, len(block_lines)):
        line = block_lines[idx]
        if line.strip() == "":
            body_start = idx + 1
            break
        if ":" not in line:
            return None
        key, val = line.split(":", 1)
        key = key.strip().lower()
        val = val.strip()
        if not key:
            return None
        meta[key] = val

    if body_start is None:
        return None

    for req in REQUIRED_FIELDS:
        if not meta.get(req):
            return None

    timestamp = utc_timestamp(meta["time"])
    if timestamp is None:
        return None

    crashed_val = meta["crashed"].lower()
    if crashed_val not in ("yes", "no"):
        return None

    body = "\n".join(block_lines[body_start:]).strip()
    if not body:
        return None

    # Reject non-stack-trace payloads (e.g. HTML 502 error pages)
    if not any(JVM_FRAME_RE.match(line) or OTHER_FRAME_RE.match(line) for line in body.splitlines()):
        return None

    return ParsedReport(
        report_id=report_id,
        timestamp=timestamp,
        release=meta["release"],
        user_id=meta.get("user") or None,
        device=meta["device"],
        crashed=(crashed_val == "yes"),
        raw_stack_trace=body,
        issue_id_label=meta.get("issue_id") or None,
    )


def iter_reports(lines: Iterable[str]) -> Iterable[ParsedReport | None]:
    """One result per block. None records invalid input without reserving an ID."""
    for block in _iter_raw_blocks(lines):
        yield parse_block(block)


def parse_report_stream(
    lines: Iterable[str],
    existing_report_ids: Optional[set[str]] = None,
) -> ParseResult:
    """Validate before deduplicating so malformed blocks never poison seen report IDs."""
    seen_ids: set[str] = set(existing_report_ids) if existing_report_ids else set()
    valid_reports: list[ParsedReport] = []
    invalid_count = 0
    duplicate_count = 0
    total_blocks = 0

    for parsed in iter_reports(lines):
        total_blocks += 1
        if parsed is None:
            invalid_count += 1
            continue
        if parsed.report_id in seen_ids:
            duplicate_count += 1
            continue
        seen_ids.add(parsed.report_id)
        valid_reports.append(parsed)

    return ParseResult(
        valid_reports=valid_reports,
        invalid_count=invalid_count,
        duplicate_count=duplicate_count,
        total_blocks=total_blocks,
    )


def parse_report_file(
    file_path: str | Path,
    existing_report_ids: Optional[set[str]] = None,
) -> ParseResult:
    """Parse a crash report text file defensively without crashing on encoding issues."""
    path = Path(file_path)
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        return parse_report_stream(fh, existing_report_ids=existing_report_ids)
