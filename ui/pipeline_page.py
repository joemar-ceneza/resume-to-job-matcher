"""
ui/pipeline_page.py
Pipeline page: every job you have acted on, by stage. Untouched ("New") jobs
live in Matches, not here.
"""
import pandas as pd
import streamlit as st

import config
import db_handler
import stages

from ui import job_panel
from ui import shared

# Cards shown per column before collapsing to a count.
_BOARD_CARD_LIMIT = 8

# Board columns and the stages each holds. Interview rounds share a column —
# four near-empty columns side by side are harder to read than one.
_BOARD_COLUMNS = (
    ("Shortlisted", {stages.Stage.INTERESTED}),
    ("Applied", {stages.Stage.APPLIED}),
    ("Interviewing", {stages.Stage.PHONE_INTERVIEW,
                      stages.Stage.TECHNICAL_INTERVIEW,
                      stages.Stage.HR_INTERVIEW, stages.Stage.FINAL_INTERVIEW}),
    ("Offer", {stages.Stage.OFFER}),
)


# ======================================================
# STALLED APPLICATIONS
# ======================================================
def _render_stalled_notice() -> None:
    """Offers to mark applications the employer has gone quiet on."""
    waiting = db_handler.stalled_jobs()
    if not waiting:
        return
    with st.expander(f"{len(waiting)} application(s) with no reply in "
                     f"{config.GHOSTED_AFTER_DAYS}+ days", expanded=False):
        st.caption("Nobody remembers to record a silence. Mark these ghosted "
                   "so your response rate stays honest.")
        for job in waiting:
            columns = st.columns([6, 2, 2])
            columns[0].write(f"**{job['title']}** — {job['company'] or '—'}")
            columns[1].caption(f"{job['status']} since "
                               f"{(job['status_changed_at'] or '')[:10]}")
            if columns[2].button("Mark ghosted", key=f"ghost_{job['job_key']}"):
                db_handler.record_stage(job["job_key"], str(stages.Stage.GHOSTED),
                                        note="No reply — auto-suggested")
                st.rerun()


# ======================================================
# BOARD
# ======================================================
def _render_card(job: pd.Series, stage: stages.Stage, show_stage: bool) -> None:
    """One job on the board, with its legal moves."""
    with st.container(border=True):
        st.markdown(f"**{job['title']}**")
        details = [f"{job['score_percent']:.0f}%", job["company"] or "—"]
        if show_stage:
            details.append(shared.stage_label(stage))
        st.caption(" · ".join(details))
        moves = stages.allowed_moves(stage)
        if not moves:
            return
        choice = st.selectbox(
            "Move to", ["Move to…", *[str(move) for move in moves]],
            key=f"move_{job['job_key']}", label_visibility="collapsed",
            format_func=lambda value: (value if value == "Move to…"
                                       else shared.stage_label(stages.parse(value))))
        if choice != "Move to…":
            db_handler.record_stage(job["job_key"], choice)
            st.rerun()


def _render_column(title: str, cards: pd.DataFrame, show_stage: bool) -> None:
    """One board column: a heading with its count, then its cards."""
    st.markdown(f"**{title}** · {len(cards)}")
    if cards.empty:
        st.caption("Nothing here.")
    for _, job in cards.head(_BOARD_CARD_LIMIT).iterrows():
        _render_card(job, job["stage"], show_stage)
    if len(cards) > _BOARD_CARD_LIMIT:
        st.caption(f"+{len(cards) - _BOARD_CARD_LIMIT} more — open them from "
                   "**Matches → In progress**.")


def _render_board(active: pd.DataFrame) -> None:
    """The active stages as columns, interview rounds grouped together."""
    for column, (title, members) in zip(st.columns(len(_BOARD_COLUMNS)),
                                        _BOARD_COLUMNS):
        cards = active[active["stage"].isin(members)].sort_values(
            "score_percent", ascending=False)
        with column:
            _render_column(title, cards, show_stage=len(members) > 1)


def _render_closed_summary(closed: pd.DataFrame) -> None:
    """Finished applications as counts — they need no action."""
    if closed.empty:
        return
    counts = closed["stage"].value_counts()
    st.caption("Closed: " + " · ".join(
        f"{shared.stage_label(stage)} {counts.get(stage, 0)}"
        for stage in sorted(stages.TERMINAL, key=stages.BOARD_ORDER.index)
        if counts.get(stage, 0)))


def _was_never_active(job_key: str) -> bool:
    """True when the job went straight from New to withdrawn (a dismissal)."""
    history = db_handler.stage_history(job_key)
    return not any(stages.parse(event["stage"]) not in
                   (stages.Stage.SAVED, stages.Stage.WITHDRAWN)
                   for event in history)


def _render_job_picker(active: pd.DataFrame) -> None:
    """Open one pipeline job's panel below the board."""
    labels = {row["job_key"]: f"{row['title']} · {row['company'] or '—'} "
                              f"({shared.stage_label(row['stage'])})"
              for _, row in active.iterrows()}
    job_key = st.selectbox("Work on a job", list(labels), index=None,
                           format_func=labels.get, key="pipeline_job",
                           placeholder="Choose a job to prepare for…")
    if job_key:
        job_panel.render_job_panel(job_key)


# ======================================================
# PUBLIC ENTRY POINT
# ======================================================
def render() -> None:
    """The Pipeline page."""
    st.header("Pipeline", anchor=False)
    frame = shared.load_jobs(include_archived=True)
    frame["stage"] = frame["status"].map(stages.parse)
    # A job dismissed straight from New was never an application.
    withdrawn = frame.loc[frame["stage"] == stages.Stage.WITHDRAWN, "job_key"]
    dismissed = {job_key for job_key in withdrawn if _was_never_active(job_key)}
    tracked = frame[(frame["stage"] != stages.Stage.SAVED)
                    & ~frame["job_key"].isin(dismissed)]
    if tracked.empty:
        st.info("Nothing in your pipeline yet. Open a job in **Matches** and "
                "click **Shortlist** or **Mark applied** to start tracking it.")
        return

    _render_stalled_notice()
    active = tracked[~tracked["stage"].isin(stages.TERMINAL)]
    _render_board(active)
    _render_closed_summary(tracked[tracked["stage"].isin(stages.TERMINAL)])
    st.divider()
    if active.empty:
        st.caption("No active applications.")
        return
    _render_job_picker(active)
