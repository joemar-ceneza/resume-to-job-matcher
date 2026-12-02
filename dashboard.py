"""
dashboard.py
Local Streamlit dashboard for browsing scored jobs, working on the ones worth
applying to, and tracking every application — no terminal commands needed.

Run with:
    streamlit run dashboard.py

Reads and writes ONLY the local SQLite database (output/jobs.db). Scraping
runs from the Search & tools page (or main.py, or a scheduled task).

This file only sets up the page and its navigation. Each page lives in
ui/*_page.py and exposes a single render().
"""
import streamlit as st

import db_handler

from ui import insights_page
from ui import matches_page
from ui import pipeline_page
from ui import search_page
from ui import settings_page
from ui import shared


# ======================================================
# NAVIGATION
# ======================================================
def _has_jobs() -> bool:
    """True once at least one job is stored (decides the landing page)."""
    db_handler.init_db()
    return bool(db_handler.total_active_jobs())


def _build_pages() -> list:
    """The sidebar pages, landing on Search & tools until there are jobs."""
    land_on_matches = _has_jobs()
    return [
        st.Page(matches_page.render, title="Matches", icon=":material/work:",
                url_path="matches", default=land_on_matches),
        st.Page(pipeline_page.render, title="Pipeline",
                icon=":material/view_kanban:", url_path="pipeline"),
        st.Page(insights_page.render, title="Insights",
                icon=":material/insights:", url_path="insights"),
        st.Page(search_page.render, title="Search & tools",
                icon=":material/travel_explore:", url_path="search",
                default=not land_on_matches),
        st.Page(settings_page.render, title="Settings",
                icon=":material/settings:", url_path="settings"),
    ]


# ======================================================
# PUBLIC ENTRY POINT
# ======================================================
def run_dashboard() -> None:
    """Entry point — sets up the page, the sidebar, and runs the chosen page."""
    st.set_page_config(page_title="Job Matcher", page_icon=":material/work:",
                       layout="wide")
    page = st.navigation(_build_pages(), position="sidebar")
    shared.render_resume_picker()
    page.run()


run_dashboard()
