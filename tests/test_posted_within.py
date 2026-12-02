"""
Tests for the Matches page's "Posted within" filter.

Why it exists: OnlineJobs keeps listing ads posted years ago (2013 onwards),
and they still score well — on 2026-12-02, 21 of the top 50 matches had been
posted before 2026. The filter hides them by default without deleting them.

The rule that must hold: a job with NO posted date is never hidden. An unknown
date is not evidence of an old ad, and hiding those would silently drop every
job from a site whose date parsing broke.
"""
import os
import sys
from datetime import date

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from ui import shared

TODAY = date(2026, 12, 2)


def jobs(*posted: str) -> pd.DataFrame:
    return pd.DataFrame({"job_key": [f"k{i}" for i in range(len(posted))],
                         "listing_date": list(posted)})


def kept(frame: pd.DataFrame) -> list[str]:
    return frame["listing_date"].tolist()


def test_old_ads_are_hidden():
    frame = jobs("2026-11-30", "2016-10-01", "2013-06-03")
    assert kept(shared.posted_within(frame, 90, TODAY)) == ["2026-11-30"]


def test_the_window_edge_is_inclusive():
    frame = jobs("2026-09-03", "2026-09-02")          # 90 and 91 days back
    assert kept(shared.posted_within(frame, 90, TODAY)) == ["2026-09-03"]


def test_jobs_without_a_posted_date_are_never_hidden():
    frame = jobs("", None, "2016-10-01")
    assert len(shared.posted_within(frame, 30, TODAY)) == 2


def test_any_time_keeps_everything():
    frame = jobs("2013-06-03", "2026-11-30")
    assert len(shared.posted_within(frame, None, TODAY)) == 2


def test_a_frame_without_dates_is_left_alone():
    frame = pd.DataFrame({"job_key": ["k1"]})
    assert len(shared.posted_within(frame, 30, TODAY)) == 1


def test_apply_filters_honours_the_window():
    frame = pd.DataFrame({
        "job_key": ["new", "old"], "listing_date": ["2099-01-01", "2013-06-03"],
        "title": ["Python Dev", "Python Dev"], "company": ["A", "B"],
        "matched_skills": ["Python", "Python"], "source": ["onlinejobs"] * 2,
        "score_percent": [50.0, 50.0], "salary_max": [None, None]})
    result = shared.apply_filters(frame, "", [], 0, 0, hide_duplicates=False,
                                  posted_within_days=90)
    assert result["job_key"].tolist() == ["new"]


def test_the_default_window_is_one_the_picker_offers():
    from ui import matches_page
    assert config.MATCHES_POSTED_WITHIN_DAYS in matches_page._POSTED_WITHIN_OPTIONS
