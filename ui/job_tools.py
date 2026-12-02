"""
ui/job_tools.py
The per-job tools shown under a selected job: summary, salary read, score
explanation, resume tailoring, cover letter, interview prep, portfolio pick,
company read, resume comparison, and the stage/notes control.

Moved unchanged from dashboard.py; ui/job_panel.py arranges
them into tabs.
"""
import os

import pandas as pd
import streamlit as st

import ai_company
import ai_cover_letter
import ai_explain
import ai_interview
import ai_portfolio
import ai_rewrite
import ai_salary
import ai_summary
import app_settings
import company
import config
import cover_letter
import db_handler
import documents
import explain
import interview
import llm
import optimizer
import portfolio
import resumes
import salary_bands
import stages
import summary

from ui import shared


# ======================================================
# SUMMARY & SALARY
# ======================================================
def render_summary(job: dict) -> None:
    """Scannable job summary — sections and red flags, with optional AI."""
    result = summary.summarise(job)

    facts = [result.work_arrangement]
    if result.salary_text:
        facts.append(result.salary_text)
    if result.required_years:
        facts.append(f"{result.required_years}+ yrs")
    st.markdown(" · ".join(facts))

    for flag in result.red_flags:
        st.warning(f"⚠ {flag}")

    labels = [("responsibilities", "What you'd do"),
              ("requirements", "What they require"),
              ("nice_to_have", "Nice to have"),
              ("benefits", "What they offer")]
    for attribute, heading in labels:
        items = getattr(result, attribute)
        if items:
            st.markdown(f"**{heading}**")
            for item in items:
                st.markdown(f"- {item}")

    if not result.has_sections():
        st.info("This advert has no clear sections to extract — read the full "
                "posting via the job title link.")

    _render_ai_summary(job, result)
    _render_salary(job)


def _render_salary(job: dict) -> None:
    """Band this job's pay against similar roles you track, with optional AI."""
    corpus = db_handler.salaried_jobs(job.get("search_keyword") or None)
    assessment = salary_bands.assess(job, corpus)

    st.divider()
    st.markdown("**Salary**")
    if not assessment.has_salary:
        st.caption("This advert states no salary.")
        return

    figures = st.columns(4)
    figures[0].metric("Monthly", f"₱{assessment.monthly:,}")
    figures[1].metric("Yearly", f"₱{assessment.yearly:,}")
    figures[2].metric("With 13th", f"₱{assessment.yearly_13th:,}")
    figures[3].metric("Hourly", f"₱{assessment.hourly:,}")

    if assessment.enough_sample:
        marker = {"Below": "🔻", "Competitive": "➖",
                  "Above": "🔺"}.get(assessment.band, "")
        st.markdown(
            f"{marker} **{assessment.band}** versus {assessment.sample_size} "
            f"“{assessment.role}” postings you track — median "
            f"₱{assessment.corpus_median:,}, middle half "
            f"₱{assessment.p25:,}–₱{assessment.p75:,}.")
    else:
        st.caption(f"Only {assessment.sample_size} “{assessment.role}” "
                   f"posting(s) with a salary tracked — too few to call it "
                   f"competitive (need {config.SALARY_MIN_SAMPLES}).")

    _render_ai_salary(job, assessment)


def _render_ai_salary(job: dict, base) -> None:
    """Optional AI reading of the pay — competitiveness, negotiation, seniority."""
    provider = llm.get_provider(db_handler)
    if not base.has_salary or not provider.is_available():
        return

    key = f"ai_salary_{job['job_key']}"
    triggered = st.button("Read the pay with AI", key=f"btn_{key}")
    if triggered or (key not in st.session_state
                     and app_settings.mode_for("salary") == "ai"):
        with st.spinner("Reading the pay…"):
            st.session_state[key] = ai_salary.enrich(
                job, base, provider, effort=config.AI_EFFORT)

    result = st.session_state.get(key)
    if result is None:
        return
    if not result.ai_used:
        if result.note:
            st.caption(f"AI read unavailable: {result.note}")
        return
    st.markdown(f"**AI read** · {result.model}"
                + (" · cached" if result.from_cache else ""))
    st.markdown(result.competitiveness)
    if result.negotiation:
        st.markdown(f"**Negotiation** — {result.negotiation}")
    if result.seniority_read:
        st.markdown(f"**Vs seniority** — {result.seniority_read}")


def _render_ai_summary(job: dict, base) -> None:
    """Optional AI reading — overview, pros/cons, growth, subtler red flags."""
    provider = llm.get_provider(db_handler)
    if not provider.is_available():
        st.caption("AI mode is off. Set a provider in `.env` for a plain-English "
                   "read with pros, cons, and subtler red flags.")
        return

    st.divider()
    key = f"ai_summary_{job['job_key']}"
    triggered = st.button("Summarise with AI", key=f"btn_{key}")
    if triggered or (key not in st.session_state
                     and app_settings.mode_for("summary") == "ai"):
        with st.spinner("Reading the advert…"):
            st.session_state[key] = ai_summary.enrich(
                job, base, provider, effort=config.AI_EFFORT)

    result = st.session_state.get(key)
    if result is None:
        return
    if not result.ai_used:
        st.warning("The AI summary was unavailable, so only the sections above "
                   "are shown."
                   + (f"\n\nReason: {result.note}" if result.note else ""))
        return

    st.markdown(f"**AI summary** · {result.model}"
                + (" · cached" if result.from_cache else ""))
    st.markdown(result.overview)
    if result.pros:
        st.markdown("**Pros** — " + "; ".join(result.pros))
    if result.cons:
        st.markdown("**Cons** — " + "; ".join(result.cons))
    if result.growth:
        st.markdown(f"**Growth** — {result.growth}")
    for flag in result.red_flags:
        st.warning(f"⚠ {flag}")


# ======================================================
# WHY THIS SCORE
# ======================================================
def render_score_explanation(job: dict, resume_skills: list[str],
                              resume_text: str = "") -> None:
    """Why this job scored what it scored — deterministic, with optional AI."""
    result = explain.explain_job(job, resume_skills, resume_text)
    for line in result.lines:
        st.markdown(f"- {line}")

    if result.title_matches or result.body_matches:
        st.caption("Matched skills")
        chips = ([f"**{skill}** (title)" for skill in result.title_matches]
                 + list(result.body_matches))
        st.markdown(" · ".join(chips))

    _render_ai_narrative(job, resume_skills, resume_text)


def _render_ai_narrative(job: dict, resume_skills: list[str],
                         resume_text: str) -> None:
    """The optional AI narrative, grounded in the deterministic facts above."""
    provider = llm.get_provider(db_handler)
    if not provider.is_available():
        st.caption("AI mode is off. Set a provider in `.env` "
                   "(see `.env.example`) to add a written explanation here.")
        return

    key = f"ai_explain_{job['job_key']}"
    triggered = st.button("Explain with AI", key=f"btn_{key}")
    if triggered or (key not in st.session_state
                     and app_settings.mode_for("explain") == "ai"):
        with st.spinner("Asking the model (about 15 seconds)…"):
            st.session_state[key] = ai_explain.enrich(
                job, resume_skills, resume_text, provider,
                effort=config.AI_EFFORT)

    result = st.session_state.get(key)
    if result is None or not getattr(result, "ai_used", False):
        if result is not None:
            note = getattr(result, "note", "")
            st.warning("The AI narrative was unavailable, so only the "
                       "deterministic explanation above is shown."
                       + (f"\n\nReason: {note}" if note else ""))
        return

    st.divider()
    st.markdown(f"**AI take** · {result.model}"
                + (" · cached" if result.from_cache else ""))
    st.markdown(result.summary)
    if result.strengths:
        st.markdown("**Strengths** — " + "; ".join(result.strengths))
    if result.weaknesses:
        st.markdown("**Weak areas** — " + "; ".join(result.weaknesses))
    if result.improvements:
        st.markdown("**Do next** — " + "; ".join(result.improvements))
    if result.advice:
        st.caption(result.advice)


# ======================================================
# DOCUMENTS
# ======================================================
def render_tailor(job: dict, resume) -> None:
    """Standard-mode resume optimiser with export."""
    result = optimizer.optimise(resume, job)

    left, right = st.columns([1, 2])
    left.metric("ATS score", f"{result.ats_score:.0f}/100")
    with right:
        for change in result.changes:
            st.markdown(f"- {change}")

    with st.expander("ATS breakdown"):
        for check in result.checks:
            share = check.points / check.max_points if check.max_points else 0
            st.markdown(f"**{check.name}** — {check.points:.1f} / "
                        f"{check.max_points:.0f}")
            st.progress(min(1.0, share))
            st.caption(check.detail)

    if st.button("Generate tailored resume", key="tailor_go",
                 type="primary", width="stretch"):
        stem = documents.slugify(f"{job['title']}-{job.get('company') or ''}")
        paths = [documents.write(result.resume,
                                 os.path.join(config.DOCUMENTS_DIR,
                                              f"{stem}.{fmt}"), fmt)
                 for fmt in config.DOCUMENT_FORMATS]
        shared.remember("tailor_files", job["job_key"], paths)
        st.success(f"Written to {config.DOCUMENTS_DIR}")

    shared.offer_downloads("tailor_files", job["job_key"])
    _render_ai_rewrite(job, result.resume)


def _render_ai_rewrite(job: dict, tailored) -> None:
    """AI bullet rewriting, with the fabrication verifier's verdict shown."""
    provider = llm.get_provider(db_handler)
    if not provider.is_available():
        st.caption("AI mode is off. Set a provider in `.env` to rewrite the "
                   "wording of these bullets for the job.")
        return

    st.divider()
    st.caption("AI mode can rewrite the bullet wording for this job. It never "
               "invents: any rewrite that adds a number or skill not in your "
               "resume is rejected and your original kept.")
    key = f"rewrite_{job['job_key']}"
    if st.button("Improve wording with AI", key=f"btn_{key}"):
        with st.spinner("Rewriting and fact-checking each bullet…"):
            st.session_state[key] = ai_rewrite.rewrite_for_job(
                tailored, job, provider, effort=config.AI_EFFORT)

    result = st.session_state.get(key)
    if result is None:
        return
    if not result.ai_used:
        st.warning("The AI rewrite was unavailable — your tailored resume "
                   "above is unchanged.")
        return

    st.markdown(f"Rewrote **{result.rewritten}** bullet(s), kept "
                f"**{result.kept_original}** as written · {result.model}"
                + (" · cached" if result.from_cache else ""))
    if result.rejections:
        with st.expander(f"{len(result.rejections)} rewrite(s) rejected as "
                         "fabricated — your originals were kept"):
            for rejection in result.rejections:
                st.caption(rejection)

    stem = documents.slugify(
        f"rewritten-{job['title']}-{job.get('company') or ''}")
    if st.button("Save rewritten resume", key=f"save_{key}", type="primary",
                 width="stretch"):
        paths = [documents.write(result.resume,
                                 os.path.join(config.DOCUMENTS_DIR,
                                              f"{stem}.{fmt}"), fmt)
                 for fmt in config.DOCUMENT_FORMATS]
        shared.remember("rewrite_files", job["job_key"], paths)
        st.success(f"Written to {config.DOCUMENTS_DIR}. Review every line "
                   "before sending.")
    shared.offer_downloads("rewrite_files", job["job_key"])


def render_cover_letter(job: dict, resume) -> None:
    """Standard-mode cover letter with export."""
    tones = cover_letter.available_tones()
    if not tones:
        st.warning(f"No templates found in {config.COVER_LETTER_TEMPLATE_DIR}.")
        return

    controls = st.columns([1, 1])
    tone = controls[0].selectbox(
        "Tone", tones,
        index=tones.index(config.COVER_LETTER_TONE)
        if config.COVER_LETTER_TONE in tones else 0)
    recipient = controls[1].text_input(
        "Addressed to", value=config.COVER_LETTER_RECIPIENT)

    provider = llm.get_provider(db_handler)
    use_ai = False
    if provider.is_available():
        use_ai = st.checkbox(
            "Write the body with AI",
            value=app_settings.mode_for("cover_letter") == "ai",
            help="The model writes the letter from your real accomplishments. "
                 "Any paragraph that invents a number or skill not in your "
                 "resume is rejected and the template letter used instead. "
                 "Default set in Settings.")

    if use_ai:
        with st.spinner("Writing and fact-checking the letter…"):
            letter = ai_cover_letter.compose(
                resume, job, provider, tone=tone, recipient=recipient,
                effort=config.AI_EFFORT)
    else:
        letter = cover_letter.compose(resume, job, tone=tone,
                                      recipient=recipient)

    st.text_area("Draft", letter.to_text(), height=340,
                 label_visibility="collapsed")
    if letter.ai_used:
        st.caption(f"Body written by AI ({letter.model}"
                   + (" · cached" if letter.from_cache else "")
                   + ") and checked against your resume. Read it before "
                   "sending — the wording is the model's, the facts are yours.")
    else:
        if use_ai:
            st.warning("The AI letter couldn't be used — showing the template "
                       "letter instead.")
        st.caption("Read it before sending — a template letter reads like one, "
                   "and the opening line is usually worth rewriting yourself.")

    if st.button("Save cover letter", key="letter_go", type="primary",
                 width="stretch"):
        stem = documents.slugify(
            f"cover-letter-{job['title']}-{job.get('company') or ''}")
        paths = [documents.write_letter(letter,
                                        os.path.join(config.DOCUMENTS_DIR,
                                                     f"{stem}.{fmt}"), fmt)
                 for fmt in config.DOCUMENT_FORMATS]
        shared.remember("letter_files", job["job_key"], paths)
        st.success(f"Written to {config.DOCUMENTS_DIR}")

    shared.offer_downloads("letter_files", job["job_key"])


# ======================================================
# INTERVIEW, PORTFOLIO, COMPANY
# ======================================================
def render_interview(job: dict, resume, resume_skills: list[str]) -> None:
    """Likely interview questions and talking points — deterministic, no AI."""
    explanation = explain.explain_job(job, resume_skills, resume.full_text())
    prep = interview.prepare(resume, job, explanation)

    if prep.strengths:
        st.markdown("**Lead with these** — the advert asks for them and your "
                    "resume shows them:")
        for point in prep.strengths:
            st.markdown(f"- **{point.skill}**"
                        + (f" — {point.bullet}" if point.bullet
                           else " — _have a concrete example ready_"))
    else:
        st.info("This advert names none of your skills. Prepare to show "
                "transferable experience and genuine interest in the role.")

    if prep.gaps:
        st.warning("Expect to be pressed on what you don't list: "
                   + ", ".join(prep.gaps) + ".")

    st.divider()
    labels = {"Experience": "Your experience", "Gap": "Filling the gaps",
              "Behavioural": "Behavioural"}
    for category, heading in labels.items():
        group = [q for q in prep.questions if q.category == category]
        if not group:
            continue
        st.markdown(f"**{heading}**")
        for question in group:
            st.markdown(f"- {question.prompt}")
            if question.hint:
                st.caption(f"→ {question.hint}")

    st.caption("These are talking points from your own resume — rehearse them "
               "in your words, don't read them.")

    _render_ai_answers(job, resume, prep)


def _render_ai_answers(job: dict, resume, prep) -> None:
    """Optional AI-drafted answers, each verified against the resume."""
    provider = llm.get_provider(db_handler)
    if not provider.is_available():
        st.caption("AI mode is off. Set a provider in `.env` to draft a full "
                   "answer for each question.")
        return

    st.divider()
    st.caption("AI mode can draft a suggested answer for each question, written "
               "from your real accomplishments. Any answer that claims a skill "
               "or number not in your resume is dropped.")
    key = f"interview_ai_{job['job_key']}"
    triggered = st.button("Draft answers with AI", key=f"btn_{key}")
    if triggered or (key not in st.session_state
                     and app_settings.mode_for("interview") == "ai"):
        with st.spinner("Drafting and fact-checking each answer…"):
            st.session_state[key] = ai_interview.enrich(
                resume, job, prep, provider, effort=config.AI_EFFORT)

    result = st.session_state.get(key)
    if result is None:
        return
    if not result.ai_used:
        st.warning("AI answers were unavailable — the talking points above "
                   "stand."
                   + (f"\n\nReason: {result.note}" if result.note else ""))
        return

    st.markdown(f"**AI-drafted answers** · {result.model}"
                + (" · cached" if result.from_cache else ""))
    for answer in result.answers:
        st.markdown(f"**{answer.prompt}**")
        st.markdown(answer.answer)
    st.caption("Rehearse these in your own words — the facts are yours, the "
               "phrasing is a starting point.")


def render_portfolio(job: dict) -> None:
    """Which of your projects to show for this job, ranked by the job scorer."""
    projects = portfolio.load()
    if not projects:
        st.info("No projects yet. Add them to "
                f"`{os.path.relpath(config.PORTFOLIO_FILE, config.BASE_DIR)}` "
                "— each one tagged with the technologies it demonstrates — and "
                "they'll be ranked against every job here.")
        return

    result = portfolio.match_job(job, projects)
    best = result.best
    if best and best.score_percent > 0:
        st.success(f"**Lead with {best.project.name}** — it shows "
                   f"{', '.join(best.matched[:3])}, which this advert asks for.")
    else:
        st.warning("None of your projects use what this advert asks for. Lead "
                   "with the closest one and be explicit about the "
                   "transferable parts.")

    for match in result.matches:
        project = match.project
        heading = (f"**{project.name}** — {match.score_percent}%"
                   + (f"  ·  [link]({project.url})" if project.url else ""))
        st.markdown(heading)
        if project.summary:
            st.caption(project.summary)
        if match.matched:
            st.markdown("Demonstrates: "
                        + " · ".join(f"**{tag}**" if tag in match.title_matches
                                     else tag for tag in match.matched))
        if match.unmatched:
            st.caption("Also uses: " + ", ".join(match.unmatched))
        st.divider()

    _render_ai_portfolio(job, result)


def _render_ai_portfolio(job: dict, base) -> None:
    """Optional AI pitches — verified against what each project actually states."""
    provider = llm.get_provider(db_handler)
    if not provider.is_available():
        st.caption("AI mode is off. Set a provider in `.env` for a written "
                   "pitch on why each project fits this role.")
        return

    key = f"ai_portfolio_{job['job_key']}"
    triggered = st.button("Pitch these projects with AI", key=f"btn_{key}")
    if triggered or (key not in st.session_state
                     and app_settings.mode_for("portfolio") == "ai"):
        with st.spinner("Writing and fact-checking each pitch…"):
            st.session_state[key] = ai_portfolio.enrich(
                job, base, provider, effort=config.AI_EFFORT)

    result = st.session_state.get(key)
    if result is None:
        return
    if not result.ai_used:
        if result.note:
            st.caption(f"AI pitches unavailable: {result.note}")
        return

    st.markdown(f"**AI pitches** · {result.model}"
                + (" · cached" if result.from_cache else ""))
    for pitch in result.pitches:
        st.markdown(f"**{pitch.match.project.name}** — {pitch.why_it_fits}")
        if pitch.lead_with:
            st.caption(f"Lead with: {pitch.lead_with}")
    st.caption("Any pitch claiming something a project doesn't state is "
               "dropped, so what's here is defensible in an interview.")


def render_company(job: dict) -> None:
    """What your own corpus knows about this employer — the honest subset."""
    name = (job.get("company") or "").strip()
    if not name:
        st.info("This advert names no company — common on OnlineJobs.ph, and "
                "worth treating as a small red flag in itself.")
        return

    postings = db_handler.jobs_by_company(name)
    profile = company.profile(name, postings)
    if not profile.postings:
        st.info(f"Nothing else tracked from {name} yet.")
        return

    figures = st.columns(3)
    figures[0].metric("Postings tracked", profile.postings)
    figures[1].metric("Avg advertised pay",
                      f"₱{profile.average_salary:,}"
                      if profile.average_salary else "—")
    figures[2].metric("Avg match to you",
                      f"{profile.average_score}%"
                      if profile.average_score is not None else "—")

    if profile.posts_per_month:
        st.markdown(f"Advertising for **{profile.days_active} days** — about "
                    f"**{profile.posts_per_month} posting(s) a month**.")
    repeated = [(role, count) for role, count in profile.repeated_roles
                if count > 1]
    if repeated:
        st.markdown("**Repeatedly hiring for:** "
                    + ", ".join(f"{role} ×{count}" for role, count in repeated))
        st.caption("A role posted again and again is either growing or "
                   "churning — worth asking which.")
    if profile.locations:
        st.caption("Locations: " + ", ".join(profile.locations))
    if profile.arrangements:
        st.caption("Arrangement: " + ", ".join(profile.arrangements))

    with st.expander(f"Their {profile.postings} tracked posting(s)"):
        for posting in postings:
            st.markdown(f"- [{posting['title']}]({posting.get('url') or '#'})"
                        f" · {posting.get('score_percent') or 0}%"
                        f" · {(posting.get('first_seen') or '')[:10]}")

    st.caption("Company size, ratings, and interview difficulty are "
               "deliberately absent — that data cannot be collected within the "
               "terms of the sites that hold it.")
    _render_ai_company(profile, postings)


def _render_ai_company(profile, postings: list[dict]) -> None:
    """Optional reading of the employer's own adverts — inference, not fact."""
    provider = llm.get_provider(db_handler)
    if not provider.is_available():
        st.caption("AI mode is off. Set a provider in `.env` to read what "
                   "their adverts imply about how they work.")
        return

    key = f"ai_company_{profile.name}"
    triggered = st.button("Read their adverts with AI", key=f"btn_{key}")
    if triggered or (key not in st.session_state
                     and app_settings.mode_for("company") == "ai"):
        with st.spinner("Reading their adverts…"):
            st.session_state[key] = ai_company.enrich(
                profile, postings, provider, effort=config.AI_EFFORT)

    result = st.session_state.get(key)
    if result is None:
        return
    if not result.ai_used:
        if result.note:
            st.caption(f"AI reading unavailable: {result.note}")
        return

    st.divider()
    st.markdown(f"**Inferred from their adverts** · {result.model}"
                + (" · cached" if result.from_cache else ""))
    st.markdown(result.culture)
    if result.interview_process:
        st.markdown(f"**Hiring process** — {result.interview_process}")
    for advantage in result.advantages:
        st.markdown(f"- ✅ {advantage}")
    for concern in result.concerns:
        st.markdown(f"- ⚠️ {concern}")
    st.caption("This is inference from how they write their adverts — not "
               "researched fact. Anything the adverts don't say is dropped.")


# ======================================================
# RESUME COMPARISON & STAGE
# ======================================================
def render_comparison(job: dict) -> None:
    """Ranks every resume against this job — arithmetic, no AI."""
    references = resumes.available()
    if len(references) < 2:
        st.info(f"Only one resume found. Add another `.md` file to "
                f"`{config.RESUMES_DIR}` — a backend-leaning and a full-stack "
                "version, say — and this ranks them against each job.")
        return

    rankings = optimizer.compare(
        job, [(reference.name, reference.load()) for reference in references])

    st.dataframe(
        pd.DataFrame([{
            "Resume": ranking.name,
            "Overall": ranking.combined,
            "Match %": ranking.match_percent,
            "ATS": ranking.ats_score,
            "Evidenced": len(ranking.matched),
            "Missing": ", ".join(ranking.missing[:5]) or "nothing",
        } for ranking in rankings]),
        column_config={
            "Overall": st.column_config.ProgressColumn(
                "Overall", format="%.1f", min_value=0, max_value=100),
        },
        hide_index=True, width="stretch")

    best = rankings[0]
    tied = [ranking.name for ranking in rankings
            if ranking.combined == best.combined]
    if len(tied) > 1:
        st.info(f"**{' and '.join(tied)} score identically** — nothing that "
                "separates them is asked for here, so use whichever you "
                "prefer.")
    else:
        st.success(f"**Use {best.name}** — it evidences "
                   f"{len(best.matched)} of the "
                   f"{len(best.matched) + len(best.missing)} skills this "
                   f"advert names, {best.combined - rankings[1].combined:.1f} "
                   f"points ahead of {rankings[1].name}.")
    if best.unmentioned:
        st.caption("Evidenced in the experience but absent from the Skills "
                   f"section: {', '.join(best.unmentioned)}")


def render_stage_control(job: dict) -> None:
    """Move the application and record a note, from the detail view."""
    current = stages.parse(job.get("status"))
    moves = stages.allowed_moves(current)

    columns = st.columns([1, 2])
    columns[0].markdown(f"Stage  \n**{str(current).title()}**")
    if moves:
        choice = columns[1].selectbox(
            "Move to", ["—", *[str(move) for move in moves]],
            key=f"detail_move_{job['job_key']}")
        if choice != "—":
            db_handler.record_stage(job["job_key"], choice)
            st.rerun()
    else:
        columns[1].caption("This stage is final.")

    note = st.text_area("Notes", value=job.get("notes") or "", height=90,
                        key=f"note_{job['job_key']}")
    if st.button("Save note", key=f"save_note_{job['job_key']}"):
        db_handler.set_note(job["job_key"], note)
        st.success("Note saved.")

    history = db_handler.stage_history(job["job_key"])
    if history:
        with st.expander(f"History ({len(history)})"):
            for event in history:
                st.caption(f"{event['occurred_at'][:16]} — {event['stage']}"
                           + (f" · {event['note']}" if event["note"] else ""))
