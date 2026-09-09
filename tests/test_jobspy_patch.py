"""Tests for the JobSpy LinkedIn date_posted patch — no real network access."""
from __future__ import annotations

import datetime

import pytest

from app.scrapers.jobspy_patch import _card_date, apply_jobspy_patches

BeautifulSoup = pytest.importorskip("bs4").BeautifulSoup

# Real LinkedIn guest-search card markup, trimmed to the metadata block.
# The `--new` class variant is what LinkedIn serves for postings younger than
# ~24h, and is what JobSpy's exact-token selector fails to match.
_CARD_NEW = """
<div class="base-search-card">
  <h3 class="base-search-card__title">GenAI Engineering Manager</h3>
  <div class="base-search-card__metadata">
    <span class="job-search-card__location">Tel Aviv, Israel</span>
    <time class="job-search-card__listdate--new" datetime="2026-08-01">16 hours ago</time>
  </div>
</div>
"""

_CARD_OLD = """
<div class="base-search-card">
  <h3 class="base-search-card__title">Staff Software Engineer</h3>
  <div class="base-search-card__metadata">
    <span class="job-search-card__location">Haifa, Israel</span>
    <time class="job-search-card__listdate" datetime="2026-07-30">3 days ago</time>
  </div>
</div>
"""

_CARD_NO_DATE = """
<div class="base-search-card">
  <h3 class="base-search-card__title">Backend Engineer</h3>
  <div class="base-search-card__metadata">
    <span class="job-search-card__location">Remote</span>
  </div>
</div>
"""


def _card(html: str):
    return BeautifulSoup(html, "html.parser").find("div", class_="base-search-card")


class TestCardDate:
    def test_extracts_date_from_new_variant(self):
        """The --new class variant is the one JobSpy misses."""
        assert _card_date(_card(_CARD_NEW)) == datetime.date(2026, 8, 1)

    def test_extracts_date_from_standard_variant(self):
        assert _card_date(_card(_CARD_OLD)) == datetime.date(2026, 7, 30)

    def test_returns_none_when_no_time_tag(self):
        assert _card_date(_card(_CARD_NO_DATE)) is None

    def test_returns_none_on_unparseable_datetime(self):
        card = _card(_CARD_NEW.replace('datetime="2026-08-01"', 'datetime="16 hours ago"'))
        assert _card_date(card) is None

    def test_ignores_empty_datetime_attr_and_keeps_scanning(self):
        html = _CARD_NEW.replace(
            '<time class="job-search-card__listdate--new" datetime="2026-08-01">16 hours ago</time>',
            '<time datetime="">now</time>'
            '<time class="job-search-card__listdate--new" datetime="2026-08-01">16 hours ago</time>',
        )
        assert _card_date(_card(html)) == datetime.date(2026, 8, 1)


@pytest.fixture
def stub_scraper(monkeypatch):
    """Install a stub _process_job, wrap it with the patch, and yield the class.

    Lets us assert on the wrapper's behavior without touching the network or
    JobSpy's real card parser. monkeypatch restores the original on teardown.
    """
    pytest.importorskip("jobspy.linkedin")
    from jobspy.linkedin import LinkedIn
    from jobspy.model import Country, JobPost, Location
    from app.scrapers import jobspy_patch

    calls = []

    def stub(self, job_card, job_id, full_descr):
        calls.append((job_id, full_descr))
        return JobPost(
            id=job_id,
            title="Stub",
            company_name="Acme",
            job_url=f"https://www.linkedin.com/jobs/view/{job_id}",
            location=Location(city="Tel Aviv", country=Country.ISRAEL),
            date_posted=stub.date_posted,
        )

    stub.date_posted = None
    monkeypatch.setattr(LinkedIn, "_process_job", stub)
    jobspy_patch._patch_linkedin_listdate()
    return LinkedIn, stub, calls


class TestPatchApplication:
    def test_backfills_date_when_jobspy_returns_none(self, stub_scraper):
        cls, _stub, calls = stub_scraper
        post = cls._process_job(None, _card(_CARD_NEW), "li-1", False)

        assert post.date_posted == datetime.date(2026, 8, 1)
        assert calls == [("li-1", False)]  # original still called through

    def test_does_not_override_a_date_jobspy_already_found(self, stub_scraper):
        cls, stub, _calls = stub_scraper
        stub.date_posted = datetime.date(2026, 7, 30)

        post = cls._process_job(None, _card(_CARD_NEW), "li-2", False)
        assert post.date_posted == datetime.date(2026, 7, 30)

    def test_leaves_date_none_when_card_has_no_time_tag(self, stub_scraper):
        cls, _stub, _calls = stub_scraper
        post = cls._process_job(None, _card(_CARD_NO_DATE), "li-3", False)
        assert post.date_posted is None

    def test_tolerates_original_returning_none(self, stub_scraper):
        """JobSpy returns None for cards it can't parse; the wrapper must pass it through."""
        cls, _stub, _calls = stub_scraper
        from app.scrapers import jobspy_patch

        cls._process_job = lambda self, card, job_id, full_descr: None
        jobspy_patch._patch_linkedin_listdate()  # re-wrap the None-returning original
        assert cls._process_job(None, _card(_CARD_NEW), "li-4", False) is None

    def test_apply_is_idempotent(self):
        pytest.importorskip("jobspy.linkedin")
        from jobspy.linkedin import LinkedIn

        apply_jobspy_patches()
        first = LinkedIn._process_job
        apply_jobspy_patches()
        assert LinkedIn._process_job is first
