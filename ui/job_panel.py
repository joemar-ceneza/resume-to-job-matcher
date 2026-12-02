"""
ui/job_panel.py
The panel shown for one selected job: header, quick stage actions, and the
job tools (summary, score explanation, documents, interview prep, ...) in tabs.
Used by both the Matches and the Pipeline page.
"""
import streamlit as st

import db_handler
import stages

from ui import job_tools
from ui import shared

# Session keys the Matches page reads, so an action taken here keeps the same
# job open even after it moves out of the current view.
MATCHES_FOCUS_KEY = "matches_focus_job"
MATCHES_TABLE_VERSION_KEY = "matches_table_version"

# One-click moves offered above the tabs, in display order. Everything else
# (interview rounds, offers, rejections) is in the Stage & notes tab.
_QUICK_ACTIONS = (
    (stages.Stage.INTERESTED, "Shortlist", "primary"),
    (stages.Stage.APPLIED, "Mark applied", "secondary"),
    (stages.Stage.WITHDRAWN, "Not for me", "tertiary"),
)


# ======================================================
# HEADER & ACTIONS
# ======================================================
def _render_header(job: dict, stage: stages.Stage) -> None:
    """Title, the facts that decide whether to open the ad, and its link."""
    title_column, link_column = st.columns([5, 1], vertical_alignment="center")
    title_column.markdown(f"#### {job['title']}")
    if job.get("url"):
        link_column.link_button("Open ad", job["url"], width="stretch")
    facts = [job.get("company") or "Employer not published",
             job.get("location") or "Location not stated",
             job.get("source") or "",
             job.get("salary") or "No salary stated"]
    st.caption(f"**{(job.get('score_percent') or 0):.0f}% match** · "
               f"{shared.stage_label(stage)} · "
               + " · ".join(fact for fact in facts if fact))


def _move(job: dict, target: stages.Stage, note: str | None = None) -> None:
    """Records a stage change and keeps this job open after the rerun."""
    if db_handler.record_stage(job["job_key"], str(target), note=note):
        st.session_state[MATCHES_FOCUS_KEY] = job["job_key"]
        # A new table key clears the row selection, whose index would
        # otherwise point at a different job once this one leaves the view.
        st.session_state[MATCHES_TABLE_VERSION_KEY] = (
            st.session_state.get(MATCHES_TABLE_VERSION_KEY, 0) + 1)
        st.toast(f"Moved to {shared.stage_label(target)}")
        st.rerun()
    st.error(f"Could not move this job to {shared.stage_label(target)}.")


def _render_quick_actions(job: dict, stage: stages.Stage) -> None:
    """The legal one-click moves for this job's current stage."""
    allowed = set(stages.allowed_moves(stage))
    actions = [action for action in _QUICK_ACTIONS if action[0] in allowed]
    if not actions:
        return
    columns = st.columns(len(actions) + 2)
    for column, (target, label, kind) in zip(columns, actions):
        if column.button(label, key=f"quick_{target}_{job['job_key']}",
                         type=kind, width="stretch"):
            note = "Dismissed from Matches" if target is stages.Stage.WITHDRAWN else None
            _move(job, target, note)


# ======================================================
# TOOLS
# ======================================================
def _render_tools(job: dict) -> None:
    """The per-job tools, one tab each."""
    resume, resume_skills = shared.selected_resume()
    score = f"{(job.get('score_percent') or 0):.0f}%"
    if resume is None:
        st.info("No resume yet. Import one on **Search & tools** to unlock "
                "tailoring and cover letters.")
        explain_tab, stage_tab = st.tabs([f"Why {score}", "Stage & notes"])
        with explain_tab:
            job_tools.render_score_explanation(job, [])
        with stage_tab:
            job_tools.render_stage_control(job)
        return

    (summary_tab, score_tab, tailor_tab, letter_tab, interview_tab,
     portfolio_tab, company_tab, compare_tab, stage_tab) = st.tabs(
        ["Summary", f"Why {score}", "Tailor resume", "Cover letter",
         "Interview prep", "Portfolio", "Company", "Compare resumes",
         "Stage & notes"])
    with summary_tab:
        job_tools.render_summary(job)
    with score_tab:
        job_tools.render_score_explanation(job, resume_skills,
                                            resume.full_text())
    with tailor_tab:
        job_tools.render_tailor(job, resume)
    with letter_tab:
        job_tools.render_cover_letter(job, resume)
    with interview_tab:
        job_tools.render_interview(job, resume, resume_skills)
    with portfolio_tab:
        job_tools.render_portfolio(job)
    with company_tab:
        job_tools.render_company(job)
    with compare_tab:
        job_tools.render_comparison(job)
    with stage_tab:
        job_tools.render_stage_control(job)


# ======================================================
# PUBLIC ENTRY POINT
# ======================================================
def render_job_panel(job_key: str) -> None:
    """Everything about one job: what it is, what to do, and what to send."""
    job = db_handler.get_job(job_key)
    if job is None:
        st.warning("That job is no longer in the database.")
        return
    stage = stages.parse(job.get("status"))
    with st.container(border=True):
        _render_header(job, stage)
        _render_quick_actions(job, stage)
        _render_tools(job)
