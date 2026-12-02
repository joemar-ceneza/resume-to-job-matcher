"""
ui/search_page.py
Search & tools page: the scrape/score form and the maintenance commands —
full parity with the main.py CLI. Logic moved unchanged from dashboard.py.
"""
import subprocess
import sys

import streamlit as st

import config


_SITE_OPTIONS = ["jobstreet", "onlinejobs", "linkedin", "indeed", "kalibrr"]

# Shown next to the sites that are opt-in for a reason, so choosing them is an
# informed choice (README "Job sites" has the detail).
_SITE_CAVEATS = {
    "linkedin": "limited, rate-limits",
    "indeed": "often blocked",
}


def _site_label(site: str) -> str:
    """A site's name in the picker, with its caveat when it has one."""
    caveat = _SITE_CAVEATS.get(site)
    return f"{site} ({caveat})" if caveat else site


# ======================================================
# RUNNING main.py
# ======================================================
def _quote(arg: str) -> str:
    """Renders a command argument for display, quoting anything with spaces."""
    return f'"{arg}"' if " " in arg else arg


def _run_cli(arg_list: list[str]) -> None:
    """
    Runs `python main.py <args>` as a subprocess and streams its output live.
    This is the same code path as the terminal — the dashboard just builds the
    command from the form — so anything the CLI does is reachable from the UI.
    """
    command = [sys.executable, "main.py"] + arg_list
    st.caption("Running: python " + " ".join(_quote(part) for part in
                                              ["main.py"] + arg_list))
    output = st.empty()
    lines: list[str] = []
    try:
        process = subprocess.Popen(
            command, cwd=config.BASE_DIR, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, bufsize=1)
    except OSError as error:
        st.error(f"Could not start the command: {error}")
        return

    for line in process.stdout:
        lines.append(line.rstrip())
        output.code("\n".join(lines[-500:]))
    process.wait()
    output.code("\n".join(lines[-500:]) or "(no output)")
    if process.returncode == 0:
        st.success("Done. Open **Matches** to see the refreshed jobs.")
    else:
        st.error(f"Exited with code {process.returncode} — see the output "
                 "above.")


# ======================================================
# FORMS
# ======================================================
def _render_search_form() -> None:
    """The full scrape/score pipeline — every search flag main.py accepts."""
    st.subheader("Search for jobs")
    st.caption("Runs the same pipeline as `python main.py` — scrape the "
               "selected sites, score new jobs against your skills, and save "
               "them to the database.")

    resume_pdf = st.text_input("Resume PDF path", key="run_pdf",
                               placeholder=r"C:\path\to\resume.pdf")
    keyword = st.text_input(
        "Keywords (comma-separated)", key="run_kw",
        placeholder="python developer, automation engineer")

    row1 = st.columns(3)
    location = row1[0].text_input("Location", key="run_loc",
                                  placeholder="Metro Manila")
    pages = row1[1].number_input("Pages per keyword", 1, 20,
                                 value=int(config.DEFAULT_PAGES), key="run_pages")
    # 0 means "let each site use its own delay" — passing one number here would
    # override the per-site values and hit LinkedIn at JobStreet's pace.
    delay = row1[2].number_input("Delay between pages (s) — 0 = per site",
                                 0.0, 30.0, value=0.0, step=0.5,
                                 key="run_delay",
                                 help="Leave at 0 to use each site's own "
                                      "politeness delay (LinkedIn and Indeed "
                                      "get a longer one). Any other value "
                                      "applies to every site.")
    sites = st.multiselect(
        "Sites", _SITE_OPTIONS, default=list(config.DEFAULT_SITES),
        key="run_sites", format_func=_site_label,
        help="JobStreet, OnlineJobs and Kalibrr are the reliable three. "
             "LinkedIn rate-limits hard; Indeed often answers with a "
             "verification challenge (sometimes from page 1), which the "
             "tool reports and does not try to get around.")

    row2 = st.columns(3)
    max_years = row2[0].number_input("Your years of experience (0 = no filter)",
                                     0, 50, value=0, key="run_years")
    min_score = row2[1].number_input("Min score % (0 = no filter)", 0, 100,
                                     value=0, key="run_minscore")
    min_salary = row2[2].number_input("Min salary PHP (0 = no filter)", 0,
                                      1_000_000, value=0, step=5000,
                                      key="run_minsalary")

    row3 = st.columns(4)
    full_desc = row3[0].checkbox("Full descriptions", key="run_fulldesc",
                                 help="Visit each job's page (slower, richer).")
    only_new = row3[1].checkbox("Export only new", key="run_onlynew")
    rescore = row3[2].checkbox("Re-score stored", key="run_rescore")
    email = row3[3].checkbox("Email digest", key="run_email")

    skills_path = st.text_input("Skills file", value=config.DEFAULT_SKILLS_FILE,
                                key="run_skills")

    if st.button("Run search", type="primary", key="run_search_btn"):
        if not resume_pdf or not keyword:
            st.error("A resume PDF path and at least one keyword are required.")
            return
        if not sites:
            st.error("Select at least one site.")
            return
        args = [resume_pdf, keyword, "--site", ",".join(sites),
                "--pages", str(int(pages))]
        if delay > 0:
            args += ["--delay", str(delay)]
        if location:
            args += ["--location", location]
        if skills_path and skills_path != config.DEFAULT_SKILLS_FILE:
            args += ["--skills", skills_path]
        if max_years:
            args += ["--max-years", str(int(max_years))]
        if min_score:
            args += ["--min-score", str(int(min_score))]
        if min_salary:
            args += ["--min-salary", str(int(min_salary))]
        if full_desc:
            args.append("--full-desc")
        if only_new:
            args.append("--only-new")
        if rescore:
            args.append("--rescore")
        if email:
            args.append("--email")
        with st.spinner("Scraping and scoring — this can take a few minutes…"):
            _run_cli(args)


def _render_maintenance() -> None:
    """The one-shot CLI commands, as buttons — no terminal needed."""
    st.subheader("Maintenance & tools")
    pdf = st.session_state.get("run_pdf", "")

    row1 = st.columns(3)
    if row1[0].button("Backup database", key="run_backup",
                      width="stretch"):
        _run_cli(["--backup"])
    if row1[1].button("Calibrate score scale", key="run_calibrate",
                      width="stretch"):
        _run_cli(["--calibrate"])
    if row1[2].button("List stalled applications", key="run_stalled",
                      width="stretch"):
        _run_cli(["--stalled"])

    row2 = st.columns(3)
    if row2[0].button("Show AI usage", key="run_aiusage", width="stretch"):
        _run_cli(["--ai-usage"])
    if row2[1].button("List resumes", key="run_listresumes", width="stretch"):
        _run_cli(["--list-resumes"])
    prune_days = row2[2].number_input("Prune jobs older than (days)", 1, 365,
                                      value=30, key="run_prunedays")
    if row2[2].button("Prune old jobs", key="run_prune", width="stretch"):
        _run_cli(["--prune-days", str(int(prune_days))])

    st.caption("These operate on the current database. The two below read your "
               "resume PDF — set the path in the search form above first.")
    row3 = st.columns(2)
    if row3[0].button("Generate skills from PDF", key="run_genskills",
                      width="stretch"):
        if pdf:
            _run_cli([pdf, "--generate-skills"])
        else:
            st.error("Enter your resume PDF path in the search form first.")
    if row3[1].button("Import resume from PDF", key="run_importresume",
                      width="stretch"):
        if pdf:
            _run_cli([pdf, "--import-resume"])
        else:
            st.error("Enter your resume PDF path in the search form first.")


# ======================================================
# PUBLIC ENTRY POINT
# ======================================================
def render() -> None:
    """The Search & tools page — full parity with the main.py CLI."""
    st.header("Search & tools", anchor=False)
    _render_search_form()
    st.divider()
    _render_maintenance()
    st.caption("Live progress is also written to `logs/automation.log`.")
