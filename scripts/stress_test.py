"""Create a temporary large week, ingest and verify it. Never touches application state."""

from __future__ import annotations

import argparse
import re
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from inito_task.service import CategoriserService


def write_sample(path, copies):
    source = ROOT / "crash-report-categoriser/data/reports-week1.txt"
    header = re.compile(r"^=== report (\S+) ===$")
    with path.open("w", encoding="utf-8", newline="\n") as out:
        for copy in range(copies):
            with source.open(encoding="utf-8") as src:
                for line in src:
                    match = header.match(line)
                    out.write(f"=== report copy{copy}_{match[1]} ===\n" if match else line)
            out.write("\n")


def write_synthetic(path, count, issues):
    with path.open("w", encoding="utf-8") as out:
        for i in range(count):
            print(
                f"""=== report r_{i} ===
time: 2026-11-02T09:23:00Z
release: 1
user: u_{i}
device: Pixel
crashed: yes

java.lang.IllegalStateException: bad state
    at org.shop.app.View{i % issues}.bind(View.kt:1)
    at android.os.Looper.loop(Looper.java:100)
""",
                file=out,
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--copies", type=int, help="Week 1 copies with independent report IDs")
    group.add_argument("--reports", type=int, default=100000, help="Synthetic report count")
    parser.add_argument("--issues", type=int, default=40)
    parser.add_argument("--limit-mib", type=int, help="Linux process address-space limit")
    args = parser.parse_args()
    if min(args.reports, args.issues) < 1 or (args.copies is not None and args.copies < 1):
        parser.error("Use positive sizes")
    if args.limit_mib:
        if not sys.platform.startswith("linux") or args.limit_mib < 1:
            parser.error("Use a positive Linux address-space limit")
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (args.limit_mib * 1024**2,) * 2)
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "input.txt"
        if args.copies:
            write_sample(path, args.copies)
            expected = (5525 * args.copies, 54 * args.copies, 19 * args.copies, 37)
        else:
            write_synthetic(path, args.reports, args.issues)
            expected = (args.reports, 0, 0, min(args.issues, args.reports))
        svc = CategoriserService(Path(folder) / "test.db")
        start = time.perf_counter()
        batch = svc.ingest_file(path)
        issues = svc.list_issues()
        elapsed = time.perf_counter() - start
        actual = (batch.added_count, batch.duplicate_count, batch.invalid_count, len(issues))
        if actual != expected or sum(i.total_reports for i in issues) != expected[0]:
            raise RuntimeError(f"Unexpected counts {actual}, expected {expected}")
        print(
            f"PASS added/duplicates/invalid/issues={actual} file={path.stat().st_size / 2**20:.2f} MiB time={elapsed:.2f}s"
        )
        if sys.platform.startswith("linux"):
            import resource

            print(f"Peak RSS {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024:.2f} MiB")


if __name__ == "__main__":
    main()
