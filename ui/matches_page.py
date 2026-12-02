"""
ui/matches_page.py
Matches page: every scored job, grouped into views (New / Shortlisted /
In progress / Closed), filterable, with the selected job's panel right below
the table.
"""
import pandas as pd
import streamlit as st

import config
import stages

from ui import job_panel
from ui import shared

_TABLE_HEIGHT = 420
# Views where rows can be in different stages, so a Stage column is useful.
_VIEWS_WITH_STAGE = {"In progress", "Closed", shared.ALL_VIEW}

# "Posted within" choices, in days; None means any time.
_POSTED_WITHIN_OPTIONS = [30, 90, 365, None]


# ======================================================
# FILTERS
# ======================================================
def _posted_within_label(days: int | None) -> str:
    """How a "Posted within" choice reads in the picker."""
    if days is None:
        return "Any time"
    return "Last year" if days == 365 else f"Last {days} days"


def _render_posted_within(column) -> int | None:
    """The "Posted within" picker, defaulting to config.MATCHES_POSTED_WITHIN_DAYS."""
    default = config.MATCHES_POSTED_WITHIN_DAYS
    index = (_POSTED_WITHIN_OPTIONS.index(default)
             if default in _POSTED_WITHIN_OPTIONS else len(_POSTED_WITHIN_OPTIONS) - 1)
    return column.selectbox(
        "Posted", _POSTED_WITHIN_OPTIONS, index=index,
        format_func=_posted_within_label, key="filter_posted",
        help="Some sites keep years-old ads listed. Jobs without a posted "
             "date are always shown.")


def _render_filters(frame: pd.DataFrame) -> dict:
    """The filter row above the table; returns the chosen values."""
    known_sources = sorted(set(config.DEFAULT_SITES)
                           | {source for source in frame["source"].dropna().unique()
                              if source})
    (search_column, site_column, posted_column, score_column,
     salary_column) = st.columns([3, 2, 2, 2, 2], vertical_alignment="bottom")
    filters = {
        "posted_within_days": _render_posted_within(posted_column),
        "search_text": search_column.text_input(
            "Search", placeholder="Title, company or skill",
            key="filter_search"),
        "sources": site_column.multiselect(
            "Sites", known_sources, placeholder="All sites",
            key="filter_sites"),
        "min_score": score_column.slider(
            "Minimum match %", 0, 100, 0, 5, key="filter_score"),
        "min_salary": salary_column.number_input(
            "Min salary (PHP/month)", min_value=0, step=5000,
            key="filter_salary", help="0 = no minimum"),
    }
    with st.expander("More filters"):
        filters["hide_duplicates"] = st.checkbox(
            "Hide repeat postings", value=True, key="filter_dupes",
            help="Same role posted more than once by the same employer. "
                 "Hidden, never deleted — a repost can mean it is still open.")
        filters["include_archived"] = st.checkbox(
            "Include archived jobs", key="filter_archived",
            help="Jobs that have dropped out of search results for a while.")
    return filters


def _render_view_picker(filtered: pd.DataFrame) -> str:
    """The New / Shortlisted / ... switch, each labelled with its count."""
    counts = {view: len(shared.in_view(filtered, view)) for view in shared.VIEWS}
    counts[shared.ALL_VIEW] = len(filtered)
    options = [*shared.VIEWS, shared.ALL_VIEW]
    view = st.segmented_control(
        "View", options, default="New", key="matches_view",
        format_func=lambda name: f"{name}  {counts[name]:,}",
        label_visibility="collapsed")
    return view or "New"


# ======================================================
# TABLE
# ======================================================
# Left to right: what decides whether a job is worth opening comes first and
# fits a laptop-width window (~900px); the rest is a scroll away. Widths are
# pixels. The old order put Salary, Setup and Posted off-screen.
_TABLE_COLUMNS = ["job_key", "score_percent", "title", "company", "salary",
                  "work_arrangement", "listing_date", "location", "source",
                  "matched_skills", "url"]


def _column_config() -> dict:
    """How each table column is labelled and drawn."""
    text = st.column_config.TextColumn
    return {
        "job_key": None,
        "score_percent": st.column_config.ProgressColumn(
            "Match", format="%.0f%%", min_value=0, max_value=100, width=90),
        "stage": text("Stage", width=100),
        "title": text("Job", width=300),
        "company": text("Company", width=150),
        "salary": text("Salary", width=140),
        "work_arrangement": text("Setup", width=80),
        "listing_date": text("Posted", width=90),
        "location": text("Location", width=160),
        "source": text("Site", width=90),
        "matched_skills": text("Matched skills", width=220),
        "url": st.column_config.LinkColumn("Ad", display_text="open",
                                           width=60),
    }


def _table_frame(visible: pd.DataFrame, view: str) -> pd.DataFrame:
    """The columns shown for a view, with stages under their display names."""
    columns = _TABLE_COLUMNS
    table = visible.reindex(columns=columns).copy()
    if view in _VIEWS_WITH_STAGE:
        table.insert(2, "stage", visible["status"].map(
            lambda value: shared.stage_label(stages.parse(value))).values)
    return table


def _table_key(filters: dict, view: str) -> str:
    """
    A key that changes whenever the rows change. Streamlit keeps a row
    selection by position, so without this a filter change would silently
    point the selection at a different job.
    """
    version = st.session_state.get(job_panel.MATCHES_TABLE_VERSION_KEY, 0)
    signature = (view, filters["search_text"], tuple(filters["sources"]),
                 filters["min_score"], filters["min_salary"],
                 filters["hide_duplicates"], filters["include_archived"],
                 filters["posted_within_days"], version)
    return f"matches_table_{abs(hash(signature))}"


def _render_table(visible: pd.DataFrame, view: str, filters: dict) -> str | None:
    """The jobs table; returns the job_key of the selected row, if any."""
    event = st.dataframe(
        _table_frame(visible, view), column_config=_column_config(),
        hide_index=True, width="stretch", height=_TABLE_HEIGHT,
        on_select="rerun", selection_mode="single-row",
        key=_table_key(filters, view))
    rows = event.selection.rows if event else []
    if not rows:
        return None
    return visible.iloc[rows[0]]["job_key"]


def _filtered_jobs(frame: pd.DataFrame, filters: dict) -> tuple[pd.DataFrame, int]:
    """
    The jobs passing every filter, and how many the "Posted" window alone
    hid — reported on the page so older ads never vanish without a trace.
    """
    def apply(days: int | None) -> pd.DataFrame:
        return shared.apply_filters(
            frame, filters["search_text"], filters["sources"],
            filters["min_score"], filters["min_salary"],
            filters["hide_duplicates"], posted_within_days=days)

    filtered = apply(filters["posted_within_days"])
    if filters["posted_within_days"] is None:
        return filtered, 0
    return filtered, len(apply(None)) - len(filtered)


# ======================================================
# PUBLIC ENTRY POINT
# ======================================================
def render() -> None:
    """The Matches page."""
    st.header("Matches", anchor=False)
    include_archived = st.session_state.get("filter_archived", False)
    frame = shared.load_jobs(include_archived=include_archived)
    if frame.empty:
        st.info("No jobs yet. Open **Search & tools** in the sidebar and run "
                "a search to fill this page.")
        return

    filters = _render_filters(frame)
    filtered, hidden_as_old = _filtered_jobs(frame, filters)
    if hidden_as_old:
        st.caption(f"{hidden_as_old:,} older job(s) hidden by **Posted** — "
                   "choose *Any time* to see them.")
    view = _render_view_picker(filtered)
    visible = shared.in_view(filtered, view).reset_index(drop=True)

    if visible.empty:
        st.info(f"No jobs in **{view}** with these filters.")
    else:
        selected = _render_table(visible, view, filters)
        if selected:
            st.session_state[job_panel.MATCHES_FOCUS_KEY] = selected
    focus = st.session_state.get(job_panel.MATCHES_FOCUS_KEY)
    if focus:
        job_panel.render_job_panel(focus)
    elif not visible.empty:
        st.caption("Select a row to see why it scored, tailor your resume, "
                   "or write a cover letter.")
