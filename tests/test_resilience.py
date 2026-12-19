"""Independent reports and regression cases for imports, matching, and delivery."""

import sqlite3
from itertools import chain

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from inito_task.cli import app
from inito_task.service import CategoriserService
from inito_task.web.app import create_app


def report(rid, msg="cart empty", time="2026-03-01T01:00:00Z", user="first", method="Checkout.validate"):
    return f"""=== report {rid} ===
time: {time}
release: 1.0
device: phone
user: {user}
crashed: yes

java.lang.IllegalStateException: {msg}
at org.example.store.{method}(Store.kt:28)
"""


@pytest.fixture
def svc(tmp_path):
    return CategoriserService(tmp_path / "test.db")


def test_validate_first_bom_replay_and_reset(svc):
    invalid = report("one").replace("device: phone", "")
    a = svc.ingest_text("first", "\ufeff" + invalid + report("one") * 2)
    assert (a.added_count, a.duplicate_count, a.invalid_count) == (1, 1, 1)
    b = svc.ingest_text("again", report("one"))
    assert b.duplicate_count == 1 and svc.list_issues()[0].status == "quiet"
    svc.reset()
    b = svc.ingest_text("other", report("one", method="Login.start").replace("org.example", "io.unrelated"))
    assert b.batch_id == b.added_count == 1
    assert svc.list_issues()[0].total_users == 1
    assert "Login.start" in svc.list_issues()[0].title


def test_times_are_instants_and_fractional_seconds_sort(svc):
    svc.ingest_text(
        "one", report(1, time="2026-03-01T10:00:00+05:30") + report(2, time="2026-03-01T06:00:00Z")
    )
    svc.ingest_text("two", report(3, time="2026-03-01T06:00:00.125Z"))
    (issue,) = svc.list_issues()
    assert issue.first_seen == "2026-03-01T04:30:00Z"
    assert issue.last_seen == "2026-03-01T06:00:00.125000Z"
    assert [r["report_id"] for r in svc.db.iter_issue_reports(issue.issue_id)] == ["3", "2", "1"]


def test_bad_offset_overflow_is_isolated(svc):
    b = svc.ingest_text("one", report(1, time="0001-01-01T00:01:00+10:00") + report(2))
    assert b.invalid_count == b.added_count == 1


@pytest.mark.parametrize(
    "left,right",
    [
        ("Payment token expired", "Cart is empty"),
        ("Permission denied: CAMERA", "Permission denied: LOCATION"),
        (
            "HTTP 401 on GET /v1/query during retry after timeout",
            "HTTP 500 on GET /v1/query during retry after timeout",
        ),
    ],
)
def test_shared_throw_site_different_causes(svc, left, right):
    svc.ingest_text("one", report(1, left) + report(2, right))
    assert len(svc.list_issues()) == 2


def test_incremental_counts_survive_restart(svc):
    batch = svc.ingest_stream(
        "first",
        chain.from_iterable(
            report(i, f"user {i} missing", user=str(i % 11)).splitlines(keepends=True) for i in range(1500)
        ),
    )
    assert batch.added_count == 1500
    svc = CategoriserService(svc.db.db_path)
    b = svc.ingest_text(
        "second",
        report(0) + report(1500, "user 33 missing", user="") + report(1501, "user 44 missing", user="10"),
    )
    assert b.duplicate_count == 1
    (issue,) = svc.list_issues()
    assert (issue.total_reports, issue.total_users, issue.current_week_users) == (1502, 11, 1)
    assert issue.status == "ongoing"


def test_atomic_failure_and_retry(svc, monkeypatch):
    svc.ingest_text("first", report(1))
    before = svc.list_issues()

    def fail(*args):
        raise sqlite3.OperationalError("simulated disk failure")

    with monkeypatch.context() as m:
        m.setattr(svc, "_finish_week", fail)
        with pytest.raises(sqlite3.OperationalError):
            svc.ingest_text("second", report(2, "other issue"))
    assert svc.list_issues() == before and len(svc.list_batches()) == 1
    assert svc.ingest_text("retry", report(2, "other issue")).added_count == 1
    assert svc.list_issues()[0].issue_id == "ISS-0002"


def test_long_stack_retains_complete_example(svc):
    body = report("one") + "".join(f"at org.example.store.C{i}.run(C.kt:1)\n" for i in range(4000))
    svc.ingest_text("deep", body)
    (issue,) = svc.list_issues()
    assert "C3999.run" in issue.example_stack_trace


def test_spooled_upload_pagination_and_export(tmp_path):
    client = TestClient(create_app(tmp_path / "api.db"))
    data = "".join(report(i) for i in range(180)).encode()
    # Force disk spooling with padding between blocks.
    data = data.replace(b"device: phone", b"device: phone" + b" " * 7000)
    response = client.post("/api/ingest", files={"file": ("week.txt", data)})
    assert response.json()["batch"]["added_count"] == 180
    url = "/api/issues/ISS-0001"
    first = client.get(url).json()
    last = client.get(url + "?offset=100").json()
    assert first["returned_reports"] == 100 and last["returned_reports"] == 80
    assert first["reports"] + last["reports"] == client.get(url + "?all_reports=true").json()["reports"]


def test_cli_literal_text_and_export(tmp_path):
    runner = CliRunner()
    src = tmp_path / "week.txt"
    src.write_text(report(1, "[/bold] literal") + report(2, "[/bold] literal"), encoding="utf-8")
    db = str(tmp_path / "cli.db")
    for args in [["ingest", str(src)], ["show", "ISS-0001", "--all-reports"]]:
        result = runner.invoke(app, [*args, "--db", db])
        assert result.exit_code == 0, result.exception
    assert "Checkout.validate" in result.output


def test_uploaded_weekly_totals_and_restart(tmp_path):
    from pathlib import Path

    folder = Path(__file__).resolve().parents[1] / "crash-report-categoriser/data"
    expected = [(5525, 54, 37), (6275, 71, 39), (6272, 52, 40), (6338, 76, 40)]
    database = tmp_path / "weeks.db"
    for week, (added, dup, n) in enumerate(expected, 1):
        app_service = CategoriserService(database)
        b = app_service.ingest_file(folder / f"reports-week{week}.txt")
        assert (b.added_count, b.duplicate_count, b.invalid_count) == (added, dup, 19)
        assert len(app_service.list_issues()) == n
    with sqlite3.connect(database) as conn:
        totals = conn.execute(
            "SELECT issue_id,COUNT(*),COUNT(DISTINCT user_id) FROM reports GROUP BY issue_id"
        )
        assert {iid: (r, u) for iid, r, u in totals} == {
            i.issue_id: (i.total_reports, i.total_users) for i in app_service.list_issues()
        }
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
