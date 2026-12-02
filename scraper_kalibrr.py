"""
scraper_kalibrr.py
Scrapes job listings from Kalibrr Philippines (kalibrr.com) for given
search terms using Playwright.

IMPORTANT (please read):
- Kalibrr's HTML/selectors change periodically. If a page yields zero
  results, its HTML is saved automatically to logs/debug_*.html -- open it,
  inspect the job card elements, and update SELECTORS["kalibrr"] in
  config.py.
- This scrapes publicly visible search-result pages only (no login, no
  personal data). Keep request volume low and keep the delays to avoid
  getting rate-limited or blocked. Personal/non-commercial use only.
- Kalibrr uses "Load More" button instead of pagination pages.
"""
import argparse
import logging
import re
import time
import urllib.parse

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

import config
import utils
from scraper_common import (AntiBotBlockedError, JobListing, dig,
                            extract_embedded_json, fetch_full_descriptions,
                            html_to_text, is_blocked, iso_date_from_timestamp,
                            make_job_key, parse_relative_date, save_debug_html,
                            save_error_screenshot, element_from, query_all,
                            text_from)

SOURCE = "kalibrr"
_SELECTORS = config.SELECTORS[SOURCE]
_JOB_ID_PATTERN = re.compile(r"/jobs/(\d+)/")


class SearchUnavailableError(Exception):
    """
    Raised when Kalibrr's search box cannot be found.

    This has to be fatal rather than a warning. Kalibrr filters by typing into
    an input rather than by URL, so if the input is missing the page still shows
    the full unfiltered job board — and scraping that would tag hundreds of
    unrelated listings with the keyword you searched for. `search_keyword` is
    the column salary banding, skill demand and --learn all group by, so
    carrying on quietly poisons those for every future run.
    """


# ======================================================
# URL HELPERS
# ======================================================
def probe_url(keyword: str = "") -> str:
    """
    One representative URL, for --check-selectors. The unfiltered board, so
    the probe exercises the same card markup the "Load More" fallback reads.
    """
    return _build_search_url()


def _build_search_url(keyword: str = "") -> str:
    """
    The Kalibrr job board URL, filtered server-side to `keyword` when given
    (config.KALIBRR_SEARCH_PATH), or the unfiltered board when not.
    """
    if not keyword.strip():
        return f"{config.KALIBRR_BASE_URL}/home/all-jobs"
    slug = urllib.parse.quote(re.sub(r"\s+", "-", keyword.strip().lower()))
    return config.KALIBRR_BASE_URL + config.KALIBRR_SEARCH_PATH.format(slug=slug)


# ======================================================
# EMBEDDED STATE (preferred)
# ======================================================
_TEASER_CHARS = 240
# Jobs per search-API page — what Kalibrr's own "Load More" requests.
_API_PAGE_SIZE = 15


def _normalise_query(text: str) -> str:
    """Lower-cased, with hyphens and runs of spaces collapsed to one space."""
    return re.sub(r"[\s-]+", " ", text or "").strip().lower()


def _location_from_state(job: dict) -> str:
    """'City, Region' from the job's address, or 'Remote' for WFH-only ads."""
    address = dig(job, "googleLocation", "addressComponents", default={})
    parts = [dig(address, "city", default="").strip(),
             dig(address, "region", default="").strip()]
    location = ", ".join(dict.fromkeys(part for part in parts if part))
    if not location and dig(job, "isWorkFromHome", default=False):
        return "Remote"
    return location


def _salary_from_state(job: dict) -> str:
    """'PHP 30,000 - 40,000 per month', or '' when hidden or unstated."""
    low = dig(job, "baseSalary")
    high = dig(job, "maximumSalary")
    if not dig(job, "salaryShown", default=False) or not (low or high):
        return ""
    amount = (f"{low:,.0f} - {high:,.0f}" if low and high and low != high
              else f"{(low or high):,.0f}")
    currency = dig(job, "salaryCurrency", default="")
    interval = dig(job, "salaryInterval", default="")
    return " ".join(part for part in
                    (currency, amount, f"per {interval}" if interval else "")
                    if part)


def _full_text_from_state(job: dict) -> str:
    """The advert's description followed by its qualifications, as text."""
    description = html_to_text(dig(job, "description", default=""))
    qualifications = html_to_text(dig(job, "qualifications", default=""))
    if qualifications:
        return f"{description}\n\nQualifications\n{qualifications}".strip()
    return description


def _listing_from_state_job(job: dict, search_keyword: str,
                            include_description: bool) -> JobListing | None:
    """
    One JobListing from a job in __NEXT_DATA__. The full advert text is always
    present here, but it is only stored as `description` when full
    descriptions were asked for — scores are calibrated per text depth, so
    silently scoring Kalibrr on full text and the others on teasers would
    skew the ranking.
    """
    job_id = str(dig(job, "id", default=""))
    title = (dig(job, "name", default="") or "").strip()
    company_code = dig(job, "company", "code", default="")
    if not job_id or not title or not company_code:
        return None
    company = (dig(job, "companyName", default="") or "").strip()
    full_text = _full_text_from_state(job)
    return JobListing(
        job_key=make_job_key(SOURCE, job_id, title, company),
        title=title,
        company=company,
        location=_location_from_state(job),
        teaser=full_text[:_TEASER_CHARS].rsplit(" ", 1)[0] if full_text else "",
        url=(f"{config.KALIBRR_BASE_URL}/c/{company_code}/jobs/{job_id}/"
             f"{dig(job, 'slug', default='')}"),
        source=SOURCE,
        salary=_salary_from_state(job),
        description=full_text if include_description else "",
        listing_date=iso_date_from_timestamp(
            dig(job, "activationDate") or dig(job, "createdAt")),
        search_keyword=search_keyword,
    )


def _description_from_detail_state(page_html: str) -> str:
    """
    The full advert from a job detail page's __NEXT_DATA__, or "" when absent.
    Used by --full-desc ahead of the detail selector, which stopped matching
    Kalibrr's markup (checked live 2026-12-02: 0 characters extracted while
    props.pageProps.job held the whole advert).
    """
    state = extract_embedded_json(page_html,
                                  config.EMBEDDED_STATE_MARKERS.get(SOURCE))
    job = dig(state, "props", "pageProps", "job")
    return _full_text_from_state(job) if isinstance(job, dict) else ""


def _listings_from_state(page_html: str, keyword: str,
                         include_description: bool) -> list[JobListing] | None:
    """
    The listings in the page's __NEXT_DATA__, or None when they cannot be
    trusted to be results for `keyword`: state missing, or the filter Kalibrr
    echoes back (filters.text) is not this keyword. That check is the same
    guarantee SearchUnavailableError gives the typed search — never label the
    unfiltered board as matches. [] means a confirmed search with no results.
    """
    state = extract_embedded_json(page_html,
                                  config.EMBEDDED_STATE_MARKERS.get(SOURCE))
    page_props = dig(state, "props", "pageProps")
    if page_props is None:
        return None
    applied = _normalise_query(dig(page_props, "filters", "text", default=""))
    if applied != _normalise_query(keyword):
        return None
    listings = (_listing_from_state_job(job, keyword, include_description)
                for job in dig(page_props, "jobs", default=[]))
    return [listing for listing in listings if listing]


# ======================================================
# SEARCH API (what "Load More" itself requests)
# ======================================================
# Found 2026-12-02 by recording the button's network traffic: it fetches
# config.KALIBRR_SEARCH_API with limit/offset/text and gets the same job
# records as __NEXT_DATA__ — full description included — with snake_case
# keys. Reading that replaces clicking, card-scraping and one detail-page
# visit per job.
def _camel_case(key: str) -> str:
    """'google_location' -> 'googleLocation' (the __NEXT_DATA__ spelling)."""
    head, *rest = key.split("_")
    return head + "".join(part[:1].upper() + part[1:] for part in rest)


def _camelise(node):
    """A JSON value with every dict key camel-cased, recursively."""
    if isinstance(node, dict):
        return {_camel_case(key): _camelise(value) for key, value in node.items()}
    if isinstance(node, list):
        return [_camelise(value) for value in node]
    return node


def _listings_from_api(data: dict | None, keyword: str,
                       include_description: bool) -> list[JobListing] | None:
    """
    The listings in one search-API response, or None when the response is
    unusable or was not filtered to `keyword` (the API echoes search_text —
    the same guard the page-data path applies to filters.text).
    """
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
        return None
    if _normalise_query(data.get("search_text", "")) != _normalise_query(keyword):
        return None
    listings = (_listing_from_state_job(_camelise(job), keyword,
                                        include_description)
                for job in data["jobs"])
    return [listing for listing in listings if listing]


def _fetch_api_page(page, keyword: str, offset: int) -> dict | None:
    """One search-API page through the browser session, or None on failure."""
    try:
        response = page.request.get(
            config.KALIBRR_BASE_URL + config.KALIBRR_SEARCH_API,
            params={"limit": _API_PAGE_SIZE, "offset": offset, "text": keyword},
            timeout=config.PAGE_LOAD_TIMEOUT_MS)
        return response.json() if response.ok else None
    except Exception as error:
        logging.warning("[kalibrr] Search API request failed: %s", error)
        return None


def _load_more_via_api(page, keyword: str,
                       unique_listings: dict[str, JobListing], max_loads: int,
                       include_description: bool) -> bool:
    """
    Fetches up to max_loads further pages from the search API into
    unique_listings. Returns False when the very first page is unusable, so
    the caller can fall back to clicking "Load More".
    """
    offset = len(unique_listings)
    for load_num in range(1, max_loads + 1):
        listings = _listings_from_api(_fetch_api_page(page, keyword, offset),
                                      keyword, include_description)
        if listings is None:
            if load_num == 1:
                logging.info("[kalibrr] Search API unusable — falling back to "
                             "clicking 'Load More'.")
                return False
            break
        before = len(unique_listings)
        for listing in listings:
            unique_listings.setdefault(listing.job_key, listing)
        logging.info("[kalibrr] API page %d/%d: +%d new jobs (total: %d)",
                     load_num, max_loads, len(unique_listings) - before,
                     len(unique_listings))
        if len(listings) < _API_PAGE_SIZE:
            break                               # that was the last page
        offset += _API_PAGE_SIZE
        page.wait_for_timeout(config.KALIBRR_API_PAUSE_MS)   # stay polite
    return True


# ======================================================
# SEARCH RESULT CARDS (fallback, and everything after "Load More")
# ======================================================
def _title_and_company(card) -> tuple[str, str]:
    """
    Title and company from a card, preferring selectors over line position.

    Reading lines[0] and lines[1] out of the card text works right up until a
    card carries a "Featured" or "Urgent Hiring" badge, which shifts every field
    by one and files the real title as the company. Selectors are tried first;
    the line split stays as a fallback for cards that lack them.
    """
    title = text_from(card, _SELECTORS.get("job_title"))
    company = text_from(card, _SELECTORS.get("job_company"))
    if title and company:
        return title, company

    lines = [line.strip() for line in card.inner_text().split("\n")
             if line.strip()]
    if len(lines) < 2:
        return title, company
    return title or lines[0], company or lines[1]


def _extract_listing(card, search_keyword: str) -> JobListing | None:
    """Extracts one JobListing from a search-result card element."""
    link_el = element_from(card, _SELECTORS["job_link"])
    if not link_el:
        return None                        # not a job card

    title, company = _title_and_company(card)
    if not title:
        return None

    href = link_el.get_attribute("href") or ""
    job_url = href if href.startswith("http") else config.KALIBRR_BASE_URL + href
    job_url = job_url.split("?")[0]        # drop tracking parameters

    id_match = _JOB_ID_PATTERN.search(job_url)
    return JobListing(
        job_key=make_job_key(SOURCE, id_match.group(1) if id_match else "",
                             title, company),
        title=title,
        company=company,
        location=text_from(card, _SELECTORS.get("job_location")),
        teaser=text_from(card, _SELECTORS.get("job_teaser")),
        url=job_url,
        source=SOURCE,
        salary=text_from(card, _SELECTORS.get("job_salary")),
        listing_date=parse_relative_date(
            text_from(card, _SELECTORS.get("job_listing_date"))),
        search_keyword=search_keyword,
    )


def _apply_search(page, keyword: str) -> None:
    """
    Types the keyword into Kalibrr's search box. Raises when the box is missing,
    because the alternative is silently scraping the unfiltered board.
    """
    if not keyword:
        return
    logging.info("[kalibrr] Searching for: '%s'", keyword)
    search_input = page.query_selector(_SELECTORS["search_input"])
    if not search_input:
        html_path = save_debug_html(page, "kalibrr_no_search_input")
        raise SearchUnavailableError(
            f"Kalibrr's search input {_SELECTORS['search_input']!r} was not "
            f"found, so '{keyword}' could not be applied. Refusing to scrape "
            f"the unfiltered job board — every listing would be mislabelled as "
            f"a match for this keyword. Inspect {html_path} and update "
            f"SELECTORS['kalibrr']['search_input'] in config.py.")
    search_input.fill(keyword)
    page.keyboard.press("Enter")
    page.wait_for_timeout(config.KALIBRR_RENDER_WAIT_MS)


def _harvest(page, keyword: str,
             unique_listings: dict[str, JobListing], seen_cards: int) -> int:
    """
    Extracts cards added since the last pass into unique_listings.
    Returns the new total card count, so each card is only ever parsed once.
    """
    cards = query_all(page, _SELECTORS["job_card"])
    for card in cards[seen_cards:]:
        listing = _extract_listing(card, keyword)
        if listing and listing.job_key not in unique_listings:
            unique_listings[listing.job_key] = listing
    return len(cards)


def _click_load_more(page, card_count: int) -> bool:
    """
    Clicks "Load More" and waits for the card count to actually grow.

    Waiting on the DOM rather than a fixed sleep is what makes this reliable:
    a fixed wait is a bet that rendering finishes in time, and losing that bet
    looks exactly like "no more results".
    Returns False when there is no button left to click.
    """
    button = page.query_selector(_SELECTORS["load_more"])
    if not button:
        return False
    button.click()
    page.wait_for_function(
        "([selector, previous]) => "
        "document.querySelectorAll(selector).length > previous",
        arg=[_SELECTORS["job_card"], card_count],
        timeout=config.LOAD_MORE_TIMEOUT_MS)
    return True


def _load_board(page, url: str) -> None:
    """Opens a job-board URL (with retries) and fails fast on a bot challenge."""
    logging.info("[kalibrr] Loading job board: %s", url)
    utils.retry(
        lambda: page.goto(url, wait_until="domcontentloaded",
                          timeout=config.PAGE_LOAD_TIMEOUT_MS),
        retries=config.RETRY_ATTEMPTS,
        delay=config.RETRY_DELAY_SECONDS,
        backoff=config.RETRY_BACKOFF,
    )
    page.wait_for_timeout(config.KALIBRR_RENDER_WAIT_MS)
    if is_blocked(page):
        raise AntiBotBlockedError("Kalibrr served a bot challenge instead of "
                                  "the job board.")


def _initial_results(page, keyword: str,
                     include_description: bool) -> list[JobListing] | None:
    """
    Loads the first batch of results for a keyword. Prefers the keyword URL
    and its embedded state; returns None after falling back to typing into the
    search box, in which case the caller reads the rendered cards instead.
    """
    _load_board(page, _build_search_url(keyword))
    listings = _listings_from_state(page.content(), keyword, include_description)
    if listings is not None:
        logging.info("[kalibrr] Read %d listings from embedded page state.",
                     len(listings))
        return listings

    logging.info("[kalibrr] Embedded state missing or not filtered to '%s' — "
                 "falling back to the search box.", keyword)
    _load_board(page, _build_search_url())
    _apply_search(page, keyword)
    return None


def _scrape_with_keyword(page, keyword: str, debug: bool, max_loads: int,
                         include_description: bool) -> list[JobListing]:
    """Searches for a keyword, expands the results, and returns the listings."""
    initial = _initial_results(page, keyword, include_description)

    if debug:
        save_debug_html(page, f"kalibrr_search_{keyword}")

    unique_listings: dict[str, JobListing] = {}
    if initial is None:
        seen_cards = _harvest(page, keyword, unique_listings, 0)
    else:
        unique_listings = {listing.job_key: listing for listing in initial}
        # The rendered cards are these same jobs; skip them so "Load More"
        # only parses what it adds.
        seen_cards = len(query_all(page, _SELECTORS["job_card"]))
    logging.info("[kalibrr] Initial load: %d jobs", len(unique_listings))

    # The search API is only trusted for keyword searches that page data
    # already confirmed; anything else keeps the proven click path.
    if initial is None or not _load_more_via_api(
            page, keyword, unique_listings, max_loads, include_description):
        _load_more_via_clicks(page, keyword, unique_listings, seen_cards,
                              max_loads)

    if not unique_listings:
        html_path = save_debug_html(page, "kalibrr_no_results")
        logging.warning(
            "[kalibrr] 0 listings extracted — the site may have changed "
            "markup. Inspect %s and update SELECTORS in config.py.", html_path)

    return list(unique_listings.values())


def _load_more_via_clicks(page, keyword: str,
                          unique_listings: dict[str, JobListing],
                          seen_cards: int, max_loads: int) -> None:
    """Clicks "Load More" up to max_loads times, harvesting the new cards."""
    for load_num in range(1, max_loads + 1):
        try:
            if not _click_load_more(page, seen_cards):
                logging.info("[kalibrr] No 'Load More' button after %d load(s)"
                             " — that is all of them.", load_num - 1)
                break
        except PlaywrightTimeoutError:
            logging.info("[kalibrr] 'Load More' added nothing within %dms — "
                         "treating %d jobs as the full set.",
                         config.LOAD_MORE_TIMEOUT_MS, len(unique_listings))
            break
        except Exception as error:
            logging.error("[kalibrr] Failed to load more: %s", error)
            save_error_screenshot(page, "kalibrr_load_more")
            break

        before = len(unique_listings)
        seen_cards = _harvest(page, keyword, unique_listings, seen_cards)
        logging.info("[kalibrr] Load %d/%d: +%d new jobs (total: %d)",
                     load_num, max_loads, len(unique_listings) - before,
                     len(unique_listings))


# ======================================================
# PUBLIC ENTRY POINT
# ======================================================
def run_scraper(keywords: list[str] | str, max_pages: int = config.DEFAULT_PAGES,
                delay_seconds: float = config.DEFAULT_DELAY_SECONDS,
                debug: bool = False, fetch_details: bool = False,
                location: str = "") -> list[JobListing]:
    """
    Scrapes Kalibrr job search results for one or more keywords (all in a
    single browser session), dedupes listings by job_key across keywords,
    and optionally visits each job's detail page for the full description.
    Owns the full browser lifecycle.

    Note: Kalibrr uses "Load More" instead of pagination. max_pages is
    repurposed as the number of "Load More" clicks (default: 5).
    Location parameter is accepted for API compatibility but ignored
    (Kalibrr doesn't support location filtering).
    """
    if isinstance(keywords, str):
        keywords = [keywords]
    keywords = [keyword.strip() for keyword in keywords if keyword.strip()]

    unique_listings: dict[str, JobListing] = {}
    browser = None
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=config.HEADLESS and not debug)
            context = browser.new_context(user_agent=config.USER_AGENT)
            page = context.new_page()

            for index, keyword in enumerate(keywords):
                logging.info("[kalibrr] Searching keyword %d/%d: '%s'",
                             index + 1, len(keywords), keyword)
                try:
                    listings = _scrape_with_keyword(
                        page, keyword, debug, max_loads=max_pages,
                        include_description=fetch_details)
                except (SearchUnavailableError, AntiBotBlockedError) as error:
                    # Neither is fixable by trying the next keyword, and both
                    # need to be seen rather than buried among page warnings.
                    logging.error("[kalibrr] %s", error)
                    break

                for listing in listings:
                    if listing.job_key not in unique_listings:
                        unique_listings[listing.job_key] = listing

                if index < len(keywords) - 1:
                    time.sleep(delay_seconds)  # pause between keyword searches too

            logging.info("[kalibrr] Total unique jobs: %d", len(unique_listings))

            # Listings read from page state already carry the full advert, so
            # only the ones added by "Load More" need a detail-page visit.
            needs_details = [listing for listing in unique_listings.values()
                             if not listing.description]
            if fetch_details and needs_details:
                logging.info("[kalibrr] %d of %d jobs already have their full "
                             "description from page state.",
                             len(unique_listings) - len(needs_details),
                             len(unique_listings))
                fetch_full_descriptions(
                    SOURCE, _SELECTORS, context, needs_details, delay_seconds,
                    description_from_state=_description_from_detail_state)
        finally:
            if browser:
                browser.close()
                logging.info("[kalibrr] Browser closed cleanly.")

    return list(unique_listings.values())


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s - %(levelname)s - %(message)s")

    parser = argparse.ArgumentParser(description="Scrape Kalibrr job listings")
    parser.add_argument("keyword", help="Job title/keyword(s) to search, "
                        "comma-separated, e.g. 'python developer, automation engineer'")
    parser.add_argument("--pages", type=int, default=5,
                        help="Number of 'Load More' clicks (default: 5)")
    parser.add_argument("--delay", type=float, default=config.DEFAULT_DELAY_SECONDS,
                        help="Delay in seconds between keyword searches")
    parser.add_argument("--full-desc", action="store_true",
                        help="Fetch full job descriptions from detail pages (slower)")
    parser.add_argument("--debug", action="store_true",
                        help="Run browser visibly and save page HTML")

    args = parser.parse_args()
    keywords_list = [k.strip() for k in args.keyword.split(",")]
    results = run_scraper(keywords_list, args.pages, args.delay, args.debug,
                          args.full_desc)

    print(f"\n{'='*60}")
    print(f"Scraped {len(results)} unique listings from Kalibrr")
    print(f"{'='*60}\n")
    for job in results[:5]:  # show first 5
        print(f"* {job.title} at {job.company}")
        print(f"  {job.location} | {job.salary or 'No salary listed'}")
        print(f"  {job.url}\n")
