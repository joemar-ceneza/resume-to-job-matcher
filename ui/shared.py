"""
ui/shared.py
Data and state helpers used by more than one dashboard page: loading and
filtering jobs, the "New / Shortlisted / ..." views, the selected resume, and
remembering generated documents per job.
"""
import os
from datetime import date
from datetime import timedelta

import pandas as pd
import streamlit as st

import config
import db_handler
import resume_model
import resume_parser
import resumes
import stages

JOB_COLUMNS = ["status", "score_percent", "title", "company", "location",
               "source", "work_arrangement", "salary", "listing_date",
               "matched_skills", "first_seen", "url"]

# Session key holding the job the job panel should show when no table row is
# selected — set by "Details" on the Pipeline page.
FOCUS_JOB_KEY = "focus_job_key"

# How the Matches page groups stages. A freshly scraped job is stored as
# "saved", so in the UI "saved" means "New — not looked at yet".
VIEWS: dict[str, frozenset] = {
    "New": frozenset({stages.Stage.SAVED}),
    "Shortlisted": frozenset({stages.Stage.INTERESTED}),
    "In progress": frozenset(stages.AWAITING_REPLY | {stages.Stage.OFFER}),
    "Closed": stages.TERMINAL,
}
ALL_VIEW = "All"

# Friendlier names for stages wherever they are shown to the user.
STAGE_LABELS = {
    stages.Stage.SAVED: "New",
    stages.Stage.INTERESTED: "Shortlisted",
}


# ======================================================
# JOBS
# ======================================================
def stage_label(stage: stages.Stage) -> str:
    """The name a stage is shown under ('saved' reads as 'New')."""
    return STAGE_LABELS.get(stage, str(stage).title())


def load_jobs(include_archived: bool) -> pd.DataFrame:
    """Loads stored jobs into a DataFrame, highest score first."""
    db_handler.init_db()
    rows = db_handler.fetch_all_jobs(include_archived=include_archived)
    if not rows:
        return pd.DataFrame(columns=["job_key"] + JOB_COLUMNS)
    frame = pd.DataFrame(rows)
    # Normalise legacy values ('new', 'no answer') to current stage names so
    # the board, filters, and counts all agree on what a row means.
    frame["status"] = frame["status"].map(lambda value: str(stages.parse(value)))
    frame["score_percent"] = frame["score_percent"].fillna(0)
    return frame.sort_values("score_percent", ascending=False)


def posted_within(frame: pd.DataFrame, days: int | None,
                  today: date | None = None) -> pd.DataFrame:
    """
    Rows posted in the last `days` days; every row when `days` is None.

    Rows with no posted date are kept: an unknown date is not evidence of an
    old ad, and hiding them would silently drop every job from a site whose
    date parsing broke. The filter exists because OnlineJobs keeps listing ads
    from years ago (2013 onwards) that still match well — on 2026-12-02, 21 of
    the top 50 matches had been posted before 2026.
    """
    if days is None or "listing_date" not in frame.columns:
        return frame
    cutoff = ((today or date.today()) - timedelta(days=days)).isoformat()
    posted = frame["listing_date"].fillna("").astype(str)
    return frame[(posted == "") | (posted >= cutoff)]


def apply_filters(frame: pd.DataFrame, search_text: str, sources: list[str],
                  min_score: float, min_salary: int,
                  hide_duplicates: bool = True,
                  posted_within_days: int | None = None) -> pd.DataFrame:
    """Applies the Matches page filters (everything except the view)."""
    frame = posted_within(frame, posted_within_days)
    if hide_duplicates and "duplicate_of" in frame.columns:
        frame = frame[frame["duplicate_of"].isna()]
    if search_text:
        needle = search_text.lower()
        frame = frame[
            frame["title"].str.lower().str.contains(needle, na=False, regex=False)
            | frame["company"].str.lower().str.contains(needle, na=False,
                                                        regex=False)
            | frame["matched_skills"].str.lower().str.contains(
                needle, na=False, regex=False)
        ]
    if sources:
        frame = frame[frame["source"].isin(sources)]
    if min_score > 0:
        frame = frame[frame["score_percent"] >= min_score]
    if min_salary > 0:
        frame = frame[frame["salary_max"].fillna(0) >= min_salary]
    return frame


def in_view(frame: pd.DataFrame, view: str) -> pd.DataFrame:
    """The rows belonging to one of VIEWS (or every row for ALL_VIEW)."""
    if view == ALL_VIEW:
        return frame
    wanted = {str(stage) for stage in VIEWS[view]}
    return frame[frame["status"].isin(wanted)]


# ======================================================
# RESUME
# ======================================================
@st.cache_data(show_spinner=False)
def _load_resume(path: str, mtime: float):
    """
    Reads one resume, keyed by path and file mtime so edits are picked up
    without restarting Streamlit.
    """
    resume = resume_model.load(path)
    skills = resume_parser.find_matching_skills(
        resume.full_text(), resume_parser.load_skills(config.DEFAULT_SKILLS_FILE))
    return resume, skills


def selected_resume():
    """
    The resume chosen in the sidebar and its matched skills, or (None, None)
    when none exist yet.
    """
    references = resumes.available()
    if not references:
        return None, None
    chosen = st.session_state.get("resume_name") or resumes.default_name()
    reference = resumes.get(chosen) or references[0]
    return _load_resume(reference.path, os.path.getmtime(reference.path))


def render_resume_picker() -> None:
    """Sidebar control for which resume the document tools use."""
    references = resumes.available()
    if not references:
        st.sidebar.caption("No resume yet — import one from **Search & tools**.")
        return
    names = [reference.name for reference in references]
    default = resumes.default_name()
    st.sidebar.selectbox(
        "Resume in use", names,
        index=names.index(default) if default in names else 0,
        key="resume_name",
        help=f"Markdown files in {config.RESUMES_DIR}. Add one to compare "
             "versions against a job.")


# ======================================================
# GENERATED DOCUMENTS
# ======================================================
def remember(slot: str, job_key: str, paths: list[str]) -> None:
    """Records generated files against the job they belong to."""
    st.session_state[slot] = {"job_key": job_key, "paths": paths}


def offer_downloads(slot: str, job_key: str) -> None:
    """
    One download button per generated file, but only for the job currently
    selected. Without the job check the buttons linger after switching jobs
    and quietly offer the previous job's documents — which is how someone
    sends the wrong cover letter.
    """
    stored = st.session_state.get(slot)
    if not stored or stored["job_key"] != job_key:
        return
    for column, path in zip(st.columns(len(stored["paths"])),
                            stored["paths"]):
        if not os.path.exists(path):
            continue
        with open(path, "rb") as handle:
            data = handle.read()
        column.download_button(
            f"Download {os.path.splitext(path)[1].lstrip('.').upper()}",
            data=data, file_name=os.path.basename(path),
            key=f"{slot}_{path}", width="stretch")
