"""Streamlit web dashboard for the Crash Report Categoriser."""

from __future__ import annotations

import io
import sys
import tempfile
import uuid
from pathlib import Path

import pandas as pd
import streamlit as st

# Ensure the src/ layout package is importable on Streamlit Community Cloud
REPO_ROOT = Path(__file__).resolve().parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from inito_task.service import CategoriserService  # noqa: E402

SAMPLE_DATA_DIR = REPO_ROOT / "crash-report-categoriser" / "data"
SAMPLE_WEEK_FILES = [
    SAMPLE_DATA_DIR / f"reports-week{w}.txt" for w in range(1, 5)
]

st.set_page_config(
    page_title="Crash Report Categoriser",
    page_icon="🛠️",
    layout="wide",
    initial_sidebar_state="expanded",
)


def get_service() -> CategoriserService:
    """Create an isolated SQLite database per browser session."""
    if "session_db_path" not in st.session_state:
        sid = uuid.uuid4().hex[:12]
        st.session_state["session_db_path"] = str(
            Path(tempfile.gettempdir()) / f"crash_categoriser_{sid}.db"
        )
    return CategoriserService(st.session_state["session_db_path"])


def _ingest_uploaded_file(service: CategoriserService, uploaded) -> None:
    uploaded.seek(0)
    wrapper = io.TextIOWrapper(uploaded, encoding="utf-8-sig", errors="replace")
    try:
        batch = service.ingest_stream(uploaded.name, wrapper)
    finally:
        wrapper.detach()
    st.session_state["last_toast"] = (
        f"Processed Batch #{batch.batch_id} ({batch.filename}): "
        f"{batch.added_count:,} added, {batch.duplicate_count:,} duplicates, "
        f"{batch.invalid_count:,} invalid."
    )


def main() -> None:
    service = get_service()

    st.title("Crash Report Categoriser")
    st.caption(
        "App-agnostic incremental crash grouping, weekly lifecycle tracking "
        "(new / ongoing / back / quiet), and active-impact prioritisation backed by SQLite."
    )

    if st.session_state.get("last_toast"):
        st.success(st.session_state.pop("last_toast"))

    # --- Sidebar: Upload, Quick Sample Loader, and Reset ---
    with st.sidebar:
        st.header("1. Ingest Weekly File")
        uploaded = st.file_uploader(
            "Upload a weekly crash report file",
            type=["txt", "log"],
            key=f"uploader_{st.session_state.get('uploader_nonce', 0)}",
        )
        if st.button(
            "Ingest Uploaded File",
            type="primary",
            use_container_width=True,
            disabled=uploaded is None,
        ):
            with st.spinner(f"Processing {uploaded.name}..."):
                _ingest_uploaded_file(service, uploaded)
            st.session_state["uploader_nonce"] = (
                st.session_state.get("uploader_nonce", 0) + 1
            )
            st.rerun()

        available_samples = [p for p in SAMPLE_WEEK_FILES if p.exists()]
        if available_samples:
            st.divider()
            st.header("2. Quick Sample Demo")
            processed_names = {b.filename for b in service.list_batches()}
            next_sample = next(
                (p for p in available_samples if p.name not in processed_names),
                None,
            )
            if next_sample is not None:
                if st.button(
                    f"Ingest Next Sample ({next_sample.name})",
                    use_container_width=True,
                ):
                    with st.spinner(f"Ingesting {next_sample.name}..."):
                        batch = service.ingest_file(next_sample)
                    st.session_state["last_toast"] = (
                        f"Processed Batch #{batch.batch_id} ({batch.filename}): "
                        f"{batch.added_count:,} added, {batch.duplicate_count:,} duplicates, "
                        f"{batch.invalid_count:,} invalid."
                    )
                    st.rerun()
            else:
                st.info("All 4 sample weeks have been ingested.")

        st.divider()
        st.header("3. State Control")
        if st.button("Reset All State", type="secondary", use_container_width=True):
            service.reset()
            st.session_state["uploader_nonce"] = (
                st.session_state.get("uploader_nonce", 0) + 1
            )
            st.session_state["last_toast"] = (
                "All state cleared. Ready to process files from scratch."
            )
            st.rerun()

    # --- Top File Processing Summary ---
    batches = service.list_batches()
    latest = batches[-1] if batches else None
    issues = service.list_issues(include_traces=False)

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Latest File", f"#{latest.batch_id} {latest.filename}" if latest else "—")
    c2.metric("Added (Latest)", f"{latest.added_count:,}" if latest else "0")
    c3.metric("Duplicates (Latest)", f"{latest.duplicate_count:,}" if latest else "0")
    c4.metric("Invalid (Latest)", f"{latest.invalid_count:,}" if latest else "0")
    c5.metric("Tracked Issues", f"{len(issues):,}")

    if batches:
        with st.expander(f"Processed Files History ({len(batches)} batch(es))", expanded=False):
            batch_df = pd.DataFrame(
                [
                    {
                        "Batch #": b.batch_id,
                        "Filename": b.filename,
                        "Processed At (UTC)": b.processed_at,
                        "Added": b.added_count,
                        "Duplicates": b.duplicate_count,
                        "Invalid": b.invalid_count,
                    }
                    for b in batches
                ]
            )
            st.dataframe(batch_df, use_container_width=True, hide_index=True)

    if not issues:
        st.info(
            "No crash reports ingested yet. Upload a weekly `.txt` file in the sidebar "
            "or use **Quick Sample Demo** to walk through Weeks 1-4."
        )
        return

    # --- Filters & Prioritised Issue List ---
    st.subheader("Prioritised Issues (Most Urgent Right Now First)")
    fcol1, fcol2 = st.columns([1, 2])
    status_choice = fcol1.selectbox(
        "Filter by Status",
        options=["All", "new", "ongoing", "back", "quiet"],
        index=0,
    )
    query = fcol2.text_input(
        "Search by Issue ID, title, or release",
        placeholder="e.g. ISS-0005, FeedAdapter, 4.3.0",
    ).strip().lower()

    filtered = [
        iss
        for iss in issues
        if (status_choice == "All" or iss.status == status_choice)
        and (
            not query
            or query in iss.issue_id.lower()
            or query in iss.title.lower()
            or query in " ".join(iss.releases).lower()
        )
    ]

    if not filtered:
        st.warning("No issues match the current filter.")
        return

    issues_df = pd.DataFrame(
        [
            {
                "Rank": rank,
                "Issue ID": iss.issue_id,
                "Status": iss.status,
                "Score": round(iss.importance_score, 2),
                "Latest Wk Users": iss.current_week_users,
                "Latest Wk Reports": iss.current_week_reports,
                "Total Users": iss.total_users,
                "Total Reports": iss.total_reports,
                "Fatal %": f"{int(round(iss.crashed_ratio * 100))}%",
                "Releases": ", ".join(iss.releases),
                "First Seen": iss.first_seen,
                "Last Seen": iss.last_seen,
                "Title": iss.title,
            }
            for rank, iss in enumerate(filtered, 1)
        ]
    )
    st.dataframe(issues_df, use_container_width=True, hide_index=True)

    # --- Issue Detail & All Associated Reports Inspector ---
    st.divider()
    st.subheader("Issue Detail & Associated Reports")

    option_map = {
        f"{iss.issue_id} [{iss.status}] — {iss.title}": iss.issue_id
        for iss in filtered
    }
    selected_label = st.selectbox("Select an issue to inspect", options=list(option_map.keys()))
    selected_id = option_map[selected_label]

    col_lim, col_all = st.columns([2, 1])
    load_all = col_all.checkbox("Load ALL associated reports", value=False)
    report_limit = None if load_all else col_lim.slider("Reports to display", 10, 500, 50, step=10)

    detail = service.get_issue_detail(selected_id, report_limit=report_limit)
    if detail is None:
        st.error(f"Could not load details for {selected_id}.")
        return

    iss = detail["issue"]
    aliases = detail["aliases"]
    reports = detail["reports"]

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Issue ID & Status", f"{iss.issue_id} ({iss.status.upper()})")
    m2.metric("Cumulative Reports / Users", f"{iss.total_reports:,} / {iss.total_users:,}")
    m3.metric("Latest Week Reports / Users", f"{iss.current_week_reports:,} / {iss.current_week_users:,}")
    m4.metric("Learned Aliases", f"{len(aliases)}")

    st.markdown(
        f"**Title:** `{iss.title}`  \n"
        f"**First Seen:** `{iss.first_seen}` | **Last Seen:** `{iss.last_seen}`  \n"
        f"**Affected Releases:** `{', '.join(iss.releases)}`"
    )

    if aliases:
        with st.expander(f"Learned Fingerprints & Refactor Aliases ({len(aliases)})", expanded=False):
            st.dataframe(pd.DataFrame(aliases), use_container_width=True, hide_index=True)

    st.markdown("**Example Stack Trace**")
    st.code(iss.example_stack_trace, language="text")

    st.markdown(f"**Associated Reports** (showing {len(reports):,} of {iss.total_reports:,})")
    rep_df = pd.DataFrame(
        [
            {
                "Report ID": r["report_id"],
                "Batch": f"#{r['batch_id']} ({r['batch_filename']})",
                "Timestamp": r["timestamp"],
                "Release": r["release"],
                "User": r["user_id"] or "—",
                "Device": r["device"],
                "Crashed": "yes" if r["crashed"] else "no",
            }
            for r in reports
        ]
    )
    st.dataframe(rep_df, use_container_width=True, hide_index=True)

    if reports:
        rep_lookup = {
            f"{r['report_id']} | {r['timestamp']} | rel {r['release']} | user {r['user_id'] or 'anon'}": r
            for r in reports
        }
        chosen_rep_key = st.selectbox("Inspect individual report stack trace", options=list(rep_lookup.keys()))
        st.code(rep_lookup[chosen_rep_key]["raw_stack_trace"], language="text")


if __name__ == "__main__":
    main()