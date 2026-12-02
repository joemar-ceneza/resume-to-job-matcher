"""
ui/settings_page.py
Settings page: AI provider status, per-feature default mode, notification
rules, and the cost meter. Logic moved unchanged from dashboard.py.
"""
import streamlit as st

import app_settings
import config
import db_handler
import llm
import notifications


_CAPABILITY_LABELS = {
    "explain": "Score explanation",
    "summary": "Job summary",
    "cover_letter": "Cover letter",
    "interview": "Interview prep",
    "salary": "Salary read",
    "learning": "Learning roadmap",
    "portfolio": "Portfolio pitch",
    "company": "Company read",
}


# ======================================================
# NOTIFICATIONS
# ======================================================
def _render_notification_settings() -> None:
    """The quiet rules, and a way to see what they'd announce right now."""
    st.subheader("Notifications")
    start, end = config.NOTIFY_QUIET_HOURS
    channels = ", ".join(config.NOTIFY_CHANNELS) or "none"
    st.caption(f"Channels: **{channels}** · only jobs at "
               f"**{config.NOTIFY_MIN_SCORE:.0f}%+** · at most "
               f"**{config.NOTIFY_MAX_PER_RUN}** per run · quiet between "
               f"**{start}:00 and {end}:00**. Edit these in `config.py`; a job "
               "you've been told about is never announced twice.")

    if st.button("Show what would be sent now", key="notify_preview"):
        jobs = db_handler.fetch_all_jobs()
        keys = [job.get("job_key", "") for job in jobs if job.get("job_key")]
        plan = notifications.select(
            jobs, seen=db_handler.already_notified(keys))
        if plan.quiet:
            st.info("Quiet hours — nothing would be sent right now.")
        elif not plan.has_anything:
            st.info("Nothing new worth announcing.")
        else:
            st.success(f"{len(plan.selected)} job(s) would be announced:")
            for job in plan.selected:
                st.markdown(f"- **{job.get('score_percent') or 0}%** — "
                            f"{job.get('title', '')} @ "
                            f"{job.get('company') or 'unknown'}")
        if plan.suppressed:
            st.caption("Held back: " + ", ".join(
                f"{count} {reason}"
                for reason, count in sorted(plan.suppressed.items())))
        if not config.NOTIFY_CHANNELS:
            st.caption("This is a preview — no channel is configured, so "
                       "nothing was sent and nothing was marked as announced.")


# ======================================================
# PROVIDER, MODES, COST
# ======================================================
def _render_settings() -> None:
    """Provider status, per-capability default mode, and the cost meter."""
    provider = llm.get_provider(db_handler)
    usage = app_settings.usage_summary()

    st.subheader("AI provider")
    if provider.is_available():
        st.success(f"Provider ready: **{usage['provider']}** · model "
                   f"`{usage['model']}`")
    else:
        st.info("AI mode is off — no provider configured. Set one in `.env` "
                "(see `.env.example`); until then every feature runs in "
                "Standard mode regardless of the settings below.")

    st.subheader("Default mode per feature")
    st.caption("Standard is deterministic and free. Set a feature to AI to run "
               "its enrichment by default — it still falls back to Standard if "
               "no provider is configured or a call fails. You can always "
               "override per action.")
    for capability in app_settings.CAPABILITIES:
        current = app_settings.mode_for(capability)
        choice = st.radio(
            _CAPABILITY_LABELS.get(capability, capability),
            ["standard", "ai"],
            index=0 if current == "standard" else 1,
            horizontal=True, key=f"mode_{capability}")
        if choice != current:
            app_settings.set_mode(capability, choice)
            st.rerun()

    _render_notification_settings()

    st.subheader("Cost meter")
    columns = st.columns(3)
    columns[0].metric("AI calls (cached)", f"{usage['calls']:,}")
    columns[1].metric("Input tokens", f"{usage['input_tokens']:,}")
    columns[2].metric("Output tokens", f"{usage['output_tokens']:,}")
    if usage["local"]:
        st.caption("Estimated cost: **$0.00** — a local model, nothing billed.")
    elif usage["cost_usd"] is not None:
        st.caption(f"Estimated cost: **${usage['cost_usd']:.2f}** at list price "
                   f"for `{usage['model']}` (cached calls cost nothing to "
                   "re-run).")
    else:
        st.caption(f"Estimated cost: unknown — no list price on file for "
                   f"`{usage['model']}`.")


# ======================================================
# PUBLIC ENTRY POINT
# ======================================================
def render() -> None:
    """The Settings page."""
    st.header("Settings", anchor=False)
    _render_settings()
    st.divider()
    st.caption(f"Database: `{config.DB_PATH}`")
