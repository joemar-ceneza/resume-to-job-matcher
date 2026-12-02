"""
ui/insights_page.py
Insights page: the application funnel, skill demand across stored jobs, and
what to learn next. Logic moved unchanged from dashboard.py.
"""
import pandas as pd
import streamlit as st

import ai_learning
import analytics
import app_settings
import config
import db_handler
import learning
import llm
import skill_extractor
import skill_proposals
import tracked_skills

from ui import shared


# ======================================================
# APPLICATION FUNNEL
# ======================================================
def _pct(value: float | None) -> str:
    """A percentage for a metric tile, or an em dash when there's no sample."""
    return f"{value:.0f}%" if value is not None else "—"


def _render_pipeline() -> None:
    """The application funnel, conversion/response rates, and weekly volume."""
    funnel = analytics.compute(db_handler.all_stage_events())
    st.subheader("Application pipeline")
    if funnel.applied == 0:
        st.caption("No applications tracked yet. Open a job in **Matches** and "
                   "click **Mark applied** (or use `--set-status`) and your funnel, "
                   "conversion rates, and weekly volume appear here.")
        st.divider()
        return

    stages_row = st.columns(4)
    stages_row[0].metric("Applied", funnel.applied)
    stages_row[1].metric("Interviewed", funnel.interviewed)
    stages_row[2].metric("Offers", funnel.offers)
    stages_row[3].metric("Accepted", funnel.accepted)

    rates_row = st.columns(4)
    resolved = funnel.responded + funnel.no_response
    rates_row[0].metric(
        "Response rate", _pct(funnel.response_rate),
        help=f"{funnel.responded} responded of {resolved} resolved · "
             f"{funnel.pending} still pending (not counted)")
    rates_row[1].metric("Applied → Interview",
                        _pct(funnel.applied_to_interview))
    rates_row[2].metric("Interview → Offer", _pct(funnel.interview_to_offer))
    rates_row[3].metric("Offer → Accept", _pct(funnel.offer_to_accept))

    if funnel.weekly_applications:
        st.caption("Applications per week")
        frame = pd.DataFrame(funnel.weekly_applications,
                             columns=["week", "applications"]).set_index("week")
        st.bar_chart(frame, height=200)
    st.divider()


# ======================================================
# SKILL DEMAND
# ======================================================
def _render_analytics() -> None:
    """Skill demand across every stored job — no AI involved."""
    total = db_handler.total_active_jobs()
    if not total:
        st.info("No jobs stored yet.")
        return

    overall = db_handler.skill_demand(limit=15)
    if not overall:
        st.info("No skills extracted yet. Run main.py (or --rescore) to "
                "populate skill demand.")
        return

    st.caption(f"What {total} tracked advertisements ask for. Counts are exact; "
               "percentages appear once the corpus is large enough to mean "
               "something.")
    # A bar column rather than st.bar_chart: the chart sorts by index, which
    # would list these alphabetically and bury the most-demanded skill.
    demand = pd.DataFrame(overall)[["skill", "category", "demand", "in_title"]]
    st.dataframe(
        demand,
        column_config={
            "skill": st.column_config.TextColumn("Skill"),
            "category": st.column_config.TextColumn("Category", width="small"),
            "demand": st.column_config.ProgressColumn(
                "Jobs asking for it", format="%d",
                min_value=0, max_value=int(demand["demand"].max())),
            "in_title": st.column_config.NumberColumn(
                "In title", width="small",
                help="Mentions in the job title, which weigh triple"),
        },
        hide_index=True, width="stretch")

    st.subheader("By category")
    categories = ["language", "framework", "database", "cloud", "ai", "tool"]
    for row_categories in (categories[:3], categories[3:]):
        for column, category in zip(st.columns(3), row_categories):
            rows = db_handler.skill_demand(category=category, limit=8)
            with column:
                st.markdown(f"**{category.title()}**")
                if not rows:
                    st.caption("Nothing found yet.")
                    continue
                for row in rows:
                    share = (f" · {round(row['demand'] / total * 100)}%"
                             if total >= config.CALIBRATION_MIN_JOBS
                             and row["demand"] / total >= 0.01 else "")
                    st.caption(f"`{row['demand']:>3}` {row['skill']}{share}")

    _render_cooccurrence(overall)
    _render_skill_proposals()


def _render_cooccurrence(demand_rows: list[dict]) -> None:
    """What else the jobs wanting a given skill ask for — a self-join, no AI."""
    st.divider()
    st.subheader("What goes with what")
    skills = [row["skill"] for row in demand_rows]
    if not skills:
        return
    skill = st.selectbox("Jobs asking for…", skills, key="cooc_skill")
    result = db_handler.skill_cooccurrence(skill, limit=8)
    base = result["base"]
    if not result["rows"]:
        st.caption(f"No other skills recorded alongside {skill}.")
        return

    quotable = base >= config.COOCCURRENCE_MIN_BASE
    st.caption(f"Across the {base} posting(s) that ask for {skill}"
               + ("" if quotable else
                  f" — too few to quote a percentage from "
                  f"(need {config.COOCCURRENCE_MIN_BASE}), so these are "
                  f"raw counts"))
    for row in result["rows"]:
        share = (f"{round(row['together'] / base * 100)}% also want "
                 if quotable else f"{row['together']} also want ")
        st.markdown(f"- {share}**{row['skill']}**")


def _apply_skill_proposal(canonical: str, category: str,
                          aliases: list[str]) -> None:
    """Approve a skill and rebuild job_skills so its demand shows immediately."""
    tracked_skills.add(canonical, category, tuple(aliases))
    jobs = db_handler.fetch_all_jobs()
    db_handler.replace_job_skills(
        skill_extractor.extract_for_rows(jobs, tracked_skills.additions()))


def _render_skill_proposals() -> None:
    """Feature 16 — suggest in-demand skills the dictionary doesn't track yet."""
    proposals = skill_proposals.propose(
        db_handler.fetch_all_jobs(), min_occurrences=3,
        extra_tracked=tracked_skills.additions())
    st.divider()
    st.subheader("Suggested skills to track")
    if not proposals:
        st.caption("Your dictionary already covers what your corpus asks for — "
                   "nothing to suggest.")
        return
    st.caption("Skills your ads ask for that you don't track yet. Add the ones "
               "worth counting — it re-extracts your corpus so their demand "
               "shows above.")
    for proposal in proposals[:20]:
        columns = st.columns([4, 1])
        with columns[0]:
            st.markdown(f"**{proposal.canonical}** · {proposal.category}")
            st.caption(f"{proposal.rationale} Seen as: "
                       + ", ".join(proposal.merge_from))
        if columns[1].button(f"Track ({proposal.occurrences})",
                             key=f"addskill_{proposal.canonical}",
                             width="stretch"):
            with st.spinner(f"Adding {proposal.canonical} and re-extracting…"):
                _apply_skill_proposal(proposal.canonical, proposal.category,
                                      proposal.merge_from)
            st.success(f"Now tracking {proposal.canonical}.")
            st.rerun()


# ======================================================
# LEARNING
# ======================================================
def _render_learning() -> None:
    """What to learn next — demand-ranked, in prerequisite order."""
    st.divider()
    st.subheader("What to learn next")
    resume, _skills = shared.selected_resume()
    if resume is None:
        st.caption("Create a resume to get study recommendations — the plan is "
                   "built from the gap between it and what your tracked jobs "
                   "ask for.")
        return

    demand_rows = db_handler.skill_demand(limit=200)
    if not demand_rows:
        st.caption("No skill demand recorded yet. Run a search (or `--rescore`) "
                   "to populate it.")
        return

    limit = st.slider("How many gaps to plan for", 1, 10, 5, key="learn_limit")
    result = learning.plan(resume.full_text(), demand_rows, limit=limit)
    if not result.steps:
        st.success("Nothing to recommend — your resume already covers what "
                   "your tracked jobs ask for most.")
        return

    st.caption(f"Ordered so foundations come first. Roughly "
               f"**{result.total_hours} hours** to close all "
               f"{len(result.steps)}.")
    for index, step in enumerate(result.steps, 1):
        detail = []
        if step.demand:
            detail.append(f"{step.demand} job(s)")
        if step.difficulty:
            detail.append(step.difficulty)
        if step.hours:
            detail.append(f"~{step.hours}h")
        foundation = (f" — foundation for {', '.join(step.unlocks)}"
                      if step.is_prerequisite and step.unlocks else "")
        st.markdown(f"**{index}. {step.skill}**"
                    + (f"  ·  {' · '.join(detail)}" if detail else "")
                    + foundation)
        for label, url in step.resources:
            st.caption(f"[{label}]({url})")
        if not step.mapped:
            st.caption("No study estimate on file for this one yet.")

    _render_ai_learning(result, resume)


def _render_ai_learning(base, resume) -> None:
    """Optional AI roadmap around the computed plan — never its own links."""
    provider = llm.get_provider(db_handler)
    if not provider.is_available():
        st.caption("AI mode is off. Set a provider in `.env` for a week-by-week "
                   "plan and project ideas around this.")
        return

    key = "ai_learning_plan"
    triggered = st.button("Write a study roadmap with AI", key=f"btn_{key}")
    if triggered or (key not in st.session_state
                     and app_settings.mode_for("learning") == "ai"):
        with st.spinner("Writing the roadmap…"):
            st.session_state[key] = ai_learning.enrich(
                base, resume.listed_skills(), provider,
                effort=config.AI_EFFORT)

    result = st.session_state.get(key)
    if result is None:
        return
    if not result.ai_used:
        if result.note:
            st.caption(f"AI roadmap unavailable: {result.note}")
        return

    st.markdown(f"**AI roadmap** · {result.model}"
                + (" · cached" if result.from_cache else ""))
    st.markdown(result.roadmap)
    if result.weekly_plan:
        for week in result.weekly_plan:
            st.markdown(f"- {week}")
    if result.projects:
        st.markdown("**Project ideas**")
        for project in result.projects:
            st.markdown(f"- {project}")
    st.caption("Links above come from the curated map, not the model — it is "
               "not allowed to supply its own.")


# ======================================================
# PUBLIC ENTRY POINT
# ======================================================
def render() -> None:
    """The Insights page."""
    st.header("Insights", anchor=False)
    applications_tab, demand_tab, learning_tab = st.tabs(
        ["Applications", "Skill demand", "What to learn"])
    with applications_tab:
        _render_pipeline()
    with demand_tab:
        _render_analytics()
    with learning_tab:
        _render_learning()
