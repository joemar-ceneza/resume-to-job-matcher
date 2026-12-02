"""
Embedded page-state extraction, tested against the saved real pages.

JobStreet, Kalibrr and Indeed render their search results from a JSON blob in
the page (found with REA on 2026-12-02). The scrapers read that first and only
fall back to SELECTORS when it is missing, so this file pins two things:

  - the JSON still yields complete listings from each saved page, and
  - when the JSON is absent, the readers say so ([] / None) instead of
    returning half-built listings — that is what triggers the fallback.

Pure Python: no browser, no network. The fixtures are the same captured pages
test_extraction_against_saved_html.py uses for the selector path.
"""
import gzip
import os
import pathlib
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
import scraper_common
import scraper_indeed
import scraper_jobstreet
import scraper_kalibrr

FIXTURES = pathlib.Path(__file__).parent / "fixtures"


def load_fixture(site: str, page: str = "search") -> str:
    path = FIXTURES / f"{site}_{page}.html.gz"
    if not path.exists():
        pytest.skip(f"no saved fixture for {site} ({page} page)")
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        return handle.read()


def read_state(site: str, page_html: str, keyword: str = "developer"):
    """Each scraper's state reader, called the way production calls it."""
    if site == "kalibrr":
        # The saved Kalibrr page is the unfiltered board, whose echoed filter
        # is empty — so the empty keyword is the one it is confirmed for.
        return scraper_kalibrr._listings_from_state(page_html, "", True)
    module = {"jobstreet": scraper_jobstreet, "indeed": scraper_indeed}[site]
    return module._listings_from_state(page_html, keyword)


STATE_SITES = ["jobstreet", "kalibrr", "indeed"]

# Fields the JSON must fill on every listing — stricter than the selector
# tests' "majority", because a JSON field is present or the contract changed.
ALWAYS_FILLED = {
    "jobstreet": ["title", "company", "location", "teaser", "url", "listing_date"],
    "kalibrr": ["title", "company", "url", "listing_date", "teaser", "description"],
    "indeed": ["title", "company", "location", "teaser", "url", "listing_date"],
}


# ======================================================
# THE GENERIC HELPERS
# ======================================================
def test_extract_embedded_json_handles_braces_inside_strings():
    page = 'x <script>window.S = {"a": "} not the end {", "b": {"c": 1}};</script>'
    assert scraper_common.extract_embedded_json(page, "window.S") == {
        "a": "} not the end {", "b": {"c": 1}}


@pytest.mark.parametrize("marker", [None, "", "window.MISSING"])
def test_extract_embedded_json_returns_none_without_its_marker(marker):
    assert scraper_common.extract_embedded_json('{"a": 1}', marker) is None


def test_extract_embedded_json_returns_none_on_truncated_json():
    assert scraper_common.extract_embedded_json('window.S = {"a": [1, 2', "window.S") is None


def test_dig_survives_missing_steps_and_nulls():
    data = {"a": [{"b": None}]}
    assert scraper_common.dig(data, "a", 0, "b", default="x") == "x"
    assert scraper_common.dig(data, "a", 5, "b", default="x") == "x"
    assert scraper_common.dig(None, "a", default=[]) == []


def test_iso_date_accepts_iso_strings_and_epoch_milliseconds():
    assert scraper_common.iso_date_from_timestamp("2026-08-04T02:30:59.000Z")[:7] == "2026-08"
    assert scraper_common.iso_date_from_timestamp(1785646800000)[:4] == "2026"
    assert scraper_common.iso_date_from_timestamp("4h ago") == ""
    assert scraper_common.iso_date_from_timestamp(None) == ""


def test_html_to_text_keeps_line_breaks_and_decodes_entities():
    text = scraper_common.html_to_text("<p>Python &amp; SQL</p><ul><li>Django</li></ul>")
    assert text.splitlines() == ["Python & SQL", "Django"]


# ======================================================
# EXTRACTION FROM THE SAVED PAGES
# ======================================================
@pytest.mark.parametrize("site", STATE_SITES)
def test_state_yields_listings(site):
    listings = read_state(site, load_fixture(site))
    assert listings, f"{site}: embedded state produced no listings"


@pytest.mark.parametrize("site", STATE_SITES)
def test_state_fills_every_core_field(site):
    listings = read_state(site, load_fixture(site))
    for field in ALWAYS_FILLED[site]:
        empty = [listing.title for listing in listings
                 if not getattr(listing, field)]
        assert not empty, f"{site}.{field} empty on {len(empty)} listing(s)"


@pytest.mark.parametrize("site", STATE_SITES)
def test_state_keys_use_the_site_id(site):
    listings = read_state(site, load_fixture(site))
    assert all(listing.job_key.startswith(f"{site}:id:") for listing in listings)
    assert len({listing.job_key for listing in listings}) == len(listings)


@pytest.mark.parametrize("site", STATE_SITES)
def test_state_urls_are_absolute(site):
    listings = read_state(site, load_fixture(site))
    assert all(listing.url.startswith("https://") for listing in listings)


@pytest.mark.parametrize("site", STATE_SITES)
def test_state_matches_the_id_pattern_the_db_normalises_urls_with(site):
    """
    --set-status accepts a URL and turns it back into a job_key with each
    scraper's _JOB_ID_PATTERN, so the URLs built from state must still match it.
    """
    module = {"jobstreet": scraper_jobstreet, "kalibrr": scraper_kalibrr,
              "indeed": scraper_indeed}[site]
    for listing in read_state(site, load_fixture(site)):
        match = module._JOB_ID_PATTERN.search(listing.url)
        assert match and listing.job_key.endswith(f":id:{match.group(1)}")


@pytest.mark.parametrize("site", STATE_SITES)
def test_missing_state_means_fallback_not_garbage(site):
    """A page without the marker must trigger the selector fallback."""
    page = "<html><body><article>no state here</article></body></html>"
    assert not read_state(site, page)


def test_marker_can_be_switched_off_per_site(monkeypatch):
    monkeypatch.setitem(config.EMBEDDED_STATE_MARKERS, "jobstreet", None)
    assert scraper_jobstreet._listings_from_state(
        load_fixture("jobstreet"), "developer") == []


# ======================================================
# SITE-SPECIFIC GUARANTEES
# ======================================================
def test_kalibrr_state_is_refused_when_not_filtered_to_the_keyword():
    """
    The saved page is the unfiltered board. Accepting it for a keyword would
    mislabel every job on it as a match — the exact failure
    SearchUnavailableError exists to prevent on the typed-search path.
    """
    assert scraper_kalibrr._listings_from_state(
        load_fixture("kalibrr"), "python developer", True) is None


def test_kalibrr_description_is_only_kept_when_asked_for():
    page = load_fixture("kalibrr")
    with_text = scraper_kalibrr._listings_from_state(page, "", True)
    without = scraper_kalibrr._listings_from_state(page, "", False)
    assert all(listing.description for listing in with_text)
    assert not any(listing.description for listing in without)
    assert all(listing.teaser for listing in without)   # teaser either way


def test_kalibrr_fills_location_the_selectors_cannot():
    """SELECTORS['kalibrr']['job_location'] is None — state is the only source."""
    listings = scraper_kalibrr._listings_from_state(load_fixture("kalibrr"), "", False)
    with_location = [listing for listing in listings if listing.location]
    assert len(with_location) > len(listings) // 2


def test_kalibrr_search_url_carries_the_keyword():
    assert scraper_kalibrr._build_search_url("Python Developer").endswith(
        "/home/te/python-developer")
    assert scraper_kalibrr._build_search_url("").endswith("/home/all-jobs")


def test_indeed_salary_comes_from_the_parsed_amounts_when_text_is_missing():
    result = {"extractedSalary": {"min": 25000, "max": 30000, "type": "MONTHLY"}}
    assert scraper_indeed._salary_from_state(result) == "PHP 25,000 - PHP 30,000 a month"
    assert scraper_indeed._salary_from_state({}) == ""


def test_state_and_selectors_agree_on_which_jobs_are_on_the_page():
    """
    Both paths must describe the same jobs, or switching between them (when a
    marker disappears) would churn the database with phantom new/vanished ads.
    """
    page = load_fixture("jobstreet")
    from_state = {listing.job_key for listing in
                  scraper_jobstreet._listings_from_state(page, "developer")}
    ids_in_markup = {f"jobstreet:id:{job_id}" for job_id in
                     scraper_jobstreet._JOB_ID_PATTERN.findall(page)}
    assert from_state <= ids_in_markup


# ======================================================
# DETAIL PAGES (--full-desc)
# ======================================================
def test_kalibrr_detail_page_data_holds_the_full_advert():
    """
    Live check 2026-12-02: the detail selector extracted 0 characters from
    this page while its __NEXT_DATA__ held the whole advert.
    """
    text = scraper_kalibrr._description_from_detail_state(
        load_fixture("kalibrr", page="detail"))
    assert len(text) > 1000
    assert "Qualifications" in text


def test_kalibrr_detail_reader_returns_nothing_without_page_data():
    assert scraper_kalibrr._description_from_detail_state("<html></html>") == ""


# ======================================================
# KALIBRR SEARCH API (what "Load More" requests)
# ======================================================
def load_api_fixture() -> dict:
    import json
    path = FIXTURES / "kalibrr_search_api.json.gz"
    if not path.exists():
        pytest.skip("no saved Kalibrr search API response")
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        return json.load(handle)


def test_kalibrr_api_jobs_become_complete_listings():
    listings = scraper_kalibrr._listings_from_api(
        load_api_fixture(), "python developer", True)
    assert len(listings) == 15
    for field in ("title", "company", "location", "url", "listing_date",
                  "teaser", "description"):
        assert all(getattr(listing, field) for listing in listings), field


def test_kalibrr_api_listings_match_the_page_data_format():
    """Same key and URL shape as page data, so the two paths never duplicate a job."""
    for listing in scraper_kalibrr._listings_from_api(
            load_api_fixture(), "python developer", False):
        match = scraper_kalibrr._JOB_ID_PATTERN.search(listing.url)
        assert match and listing.job_key == f"kalibrr:id:{match.group(1)}"
        assert listing.description == ""          # only with --full-desc


def test_kalibrr_api_is_refused_for_a_different_keyword():
    assert scraper_kalibrr._listings_from_api(
        load_api_fixture(), "accountant", True) is None


@pytest.mark.parametrize("response", [None, {}, {"jobs": "x"}, []])
def test_kalibrr_api_garbage_is_refused(response):
    assert scraper_kalibrr._listings_from_api(response, "x", True) is None


def test_camel_case_matches_the_page_data_spelling():
    assert scraper_kalibrr._camelise(
        {"google_location": {"address_components": {"city": "Manila"}}}
    ) == {"googleLocation": {"addressComponents": {"city": "Manila"}}}


class FakeApiPage:
    """A page whose request.get serves queued search-API responses."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.offsets = []
        self.request = self

    def get(self, url, params=None, timeout=None):
        self.offsets.append(params["offset"])
        body = self.responses.pop(0) if self.responses else None

        class Response:
            ok = body is not None

            def json(self):
                return body
        return Response()

    def wait_for_timeout(self, ms):
        pass


def api_page(job_ids: list[int], keyword: str = "python developer") -> dict:
    jobs = [{"id": job_id, "name": f"Job {job_id}", "company_name": "Acme",
             "company": {"code": "acme"}, "slug": f"job-{job_id}",
             "description": "<p>Python</p>"} for job_id in job_ids]
    return {"search_text": keyword, "jobs": jobs}


def test_api_paging_stops_at_a_short_page_and_advances_the_offset():
    page = FakeApiPage([api_page(list(range(100, 115))), api_page([200, 201])])
    found: dict = {}
    assert scraper_kalibrr._load_more_via_api(page, "python developer", found,
                                              max_loads=5,
                                              include_description=False)
    assert len(found) == 17
    assert page.offsets == [0, 15]                # stopped after the short page


def test_api_paging_falls_back_when_the_first_page_is_unusable():
    page = FakeApiPage([None])
    assert not scraper_kalibrr._load_more_via_api(
        page, "python developer", {}, max_loads=3, include_description=False)


def test_api_paging_never_relabels_another_keywords_results():
    page = FakeApiPage([api_page([1, 2], keyword="accountant")])
    found: dict = {}
    assert not scraper_kalibrr._load_more_via_api(
        page, "python developer", found, max_loads=3, include_description=False)
    assert found == {}
