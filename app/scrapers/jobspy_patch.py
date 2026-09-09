"""Runtime patches for JobSpy bugs we can't fix upstream.

Each patch is idempotent and best-effort: if JobSpy's internals change shape,
the patch logs a warning and leaves the library untouched rather than breaking
the scrape.

## linkedin-listdate-new

JobSpy's LinkedIn card parser reads the posting date from::

    metadata_card.find("time", class_="job-search-card__listdate")

LinkedIn renders that element with a *different* class for postings younger
than ~24h — ``job-search-card__listdate--new`` — which is a separate class
token, so BeautifulSoup's exact-token match misses it and ``date_posted``
comes back None. The ``datetime="YYYY-MM-DD"`` attribute is present and
correct on both variants; only the selector is wrong.

Net effect without the patch: the *freshest* LinkedIn jobs — the ones that
matter most — are the only ones with no posting date.
"""
from __future__ import annotations

import datetime as _dt
import logging

logger = logging.getLogger(__name__)

_applied = False


def _card_date(job_card) -> _dt.date | None:
    """Parse a posting date from any <time datetime="YYYY-MM-DD"> in the card.

    Tolerant by design: matches the tag by its ``datetime`` attribute rather
    than by class, so it survives further LinkedIn class-name churn.
    """
    for tag in job_card.find_all("time"):
        raw = (tag.get("datetime") or "").strip()
        if not raw:
            continue
        try:
            return _dt.date.fromisoformat(raw[:10])
        except ValueError:
            continue
    return None


def _patch_linkedin_listdate() -> None:
    """Backfill JobPost.date_posted when JobSpy's class selector misses it."""
    from jobspy.linkedin import LinkedIn

    original = LinkedIn._process_job
    if getattr(original, "_listdate_patched", False):
        return

    def _process_job(self, job_card, job_id, full_descr):
        post = original(self, job_card, job_id, full_descr)
        if post is not None and post.date_posted is None:
            recovered = _card_date(job_card)
            if recovered is not None:
                post.date_posted = recovered
                logger.debug(
                    "linkedin: recovered date_posted=%s for %s (listdate--new card)",
                    recovered,
                    post.id,
                )
        return post

    _process_job._listdate_patched = True
    LinkedIn._process_job = _process_job
    logger.info("Applied JobSpy patch: linkedin-listdate-new")


def apply_jobspy_patches() -> None:
    """Apply all JobSpy patches once per process. Safe to call repeatedly."""
    global _applied
    if _applied:
        return
    try:
        _patch_linkedin_listdate()
    except Exception:
        logger.warning(
            "Could not apply JobSpy LinkedIn date_posted patch — "
            "LinkedIn jobs posted within ~24h will have no date_posted",
            exc_info=True,
        )
    _applied = True
