"""APScheduler service — recurring scrape jobs using AsyncIOScheduler."""
import logging
import threading
from typing import Optional

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from app.services.cancellation import SCRAPE, sleep_or_stop

logger = logging.getLogger(__name__)

_scheduler: Optional[AsyncIOScheduler] = None

JOB_ID = "scheduled_scrape"
CLEANUP_JOB_ID = "scheduled_cleanup"
REMINDERS_JOB_ID = "interview_reminders"


def get_scheduler() -> AsyncIOScheduler:
    global _scheduler
    if _scheduler is None:
        _scheduler = AsyncIOScheduler()
    return _scheduler


def _run_scheduled_scrape() -> None:
    """Synchronous function called by APScheduler — runs all active SearchConfigs.

    Shares the SCRAPE controller with the manual route, so /scrape/status reports
    a scheduled run as running and /scrape/stop can halt it.
    """
    if not SCRAPE.try_start():
        logger.info("Scheduled scrape skipped — previous scrape still running")
        return

    last_result: Optional[dict] = None
    error: Optional[str] = None
    try:
        from app.database import SessionLocal
        from app.repository import JobRepository
        from app.scraper import run_scrape

        with SessionLocal() as session:
            repo = JobRepository(session)
            configs = repo.list_search_configs(active_only=True)

        if not configs:
            logger.info("Scheduled scrape: no active search configs, skipping")
            return

        logger.info("Scheduled scrape starting: %d config(s)", len(configs))

        for i, config in enumerate(configs):
            # stagger configs to respect LinkedIn rate limits — but let Stop cut in
            if i > 0 and not sleep_or_stop(10, SCRAPE.stop_event):
                logger.info("Scheduled scrape stopped before config %d/%d", i + 1, len(configs))
                break
            if SCRAPE.is_stopped():
                break

            with SessionLocal() as session:
                repo = JobRepository(session)
                log = repo.create_scrape_log(config_id=config.id, trigger="scheduled", search_keywords=config.keywords)
                log_id = log.id

            logger.info(
                "Scheduled scrape config %d/%d: keywords=%r location=%r",
                i + 1, len(configs), config.keywords, config.location,
            )

            result = run_scrape(
                config=config,
                stop_event=SCRAPE.stop_event,
                progress_callback=SCRAPE.set_progress,
            )
            last_result = result

            with SessionLocal() as session:
                repo = JobRepository(session)
                if "error" in result:
                    error = result["error"]
                    repo.finish_scrape_log(log_id, jobs_found=0, jobs_new=0, error=error)
                    logger.error("Scheduled scrape config %d failed: %s", config.id, error)
                else:
                    _fs = result.get("fetch_sources") or {}
                    repo.finish_scrape_log(
                        log_id,
                        jobs_found=result.get("total_scraped", 0),
                        jobs_new=result.get("inserted", 0),
                        stopped=bool(result.get("stopped")),
                        linkedin_count=_fs.get("linkedin"),
                        indeed_count=_fs.get("indeed"),
                        glassdoor_count=_fs.get("glassdoor"),
                        comeet_count=result.get("comeet_parsed"),
                        filter_blocked=result.get("filter_blocked_companies"),
                        filter_keywords=result.get("filter_exclude_keywords"),
                        filter_salary=result.get("filter_min_salary"),
                        filter_remote=result.get("remote_filtered"),
                        jobs_scored=result.get("scored"),
                        score_failed=result.get("score_failed"),
                    )
                    logger.info(
                        "Scheduled scrape config %d done: found=%d new=%d stopped=%s",
                        config.id,
                        result.get("total_scraped", 0),
                        result.get("inserted", 0),
                        result.get("stopped", False),
                    )

            if result.get("stopped"):
                logger.info("Scheduled scrape stopped — skipping remaining configs")
                break

    except Exception as e:
        error = str(e)
        logger.error("Scheduled scrape error: %s", e, exc_info=True)
    finally:
        SCRAPE.finish(result=last_result if not error else None, error=error)


def _run_scheduled_cleanup() -> None:
    """Called by APScheduler daily — runs the URL-check cleanup."""
    from app.services.cleanup_service import run_cleanup_now
    if not run_cleanup_now():
        logger.info("Scheduled cleanup skipped — previous cleanup still running")


def _run_interview_reminders() -> None:
    """Called hourly by APScheduler — enqueues due interview reminder notifications."""
    try:
        from app.database import SessionLocal
        from app.services.interview_reminders import enqueue_due_reminders
        with SessionLocal() as session:
            enqueue_due_reminders(session)
    except Exception as e:
        logger.error("Interview reminders error: %s", e, exc_info=True)


def start_scheduler(interval_hours: int = 6) -> None:
    scheduler = get_scheduler()
    if scheduler.running:
        return
    scheduler.add_job(
        _run_scheduled_scrape,
        trigger=IntervalTrigger(hours=interval_hours),
        id=JOB_ID,
        replace_existing=True,
        max_instances=1,
    )
    scheduler.add_job(
        _run_scheduled_cleanup,
        trigger=IntervalTrigger(hours=24),
        id=CLEANUP_JOB_ID,
        replace_existing=True,
        max_instances=1,
    )
    scheduler.add_job(
        _run_interview_reminders,
        trigger=IntervalTrigger(hours=1),
        id=REMINDERS_JOB_ID,
        replace_existing=True,
        max_instances=1,
    )
    scheduler.start()
    logger.info("Scheduler started: interval=%dh", interval_hours)


def stop_scheduler() -> None:
    scheduler = get_scheduler()
    if scheduler.running:
        scheduler.shutdown(wait=False)
        logger.info("Scheduler stopped")


def reschedule(interval_hours: int) -> None:
    scheduler = get_scheduler()
    if not scheduler.running:
        return
    scheduler.reschedule_job(
        JOB_ID,
        trigger=IntervalTrigger(hours=interval_hours),
    )
    logger.info("Scheduler rescheduled: interval=%dh", interval_hours)


def get_next_run_time():
    scheduler = get_scheduler()
    if not scheduler.running:
        return None
    job = scheduler.get_job(JOB_ID)
    return job.next_run_time if job else None


def is_running() -> bool:
    scheduler = get_scheduler()
    return scheduler.running


def run_now() -> bool:
    """Trigger an immediate scrape in a background thread. Returns False if already running."""
    if SCRAPE.is_running():
        return False
    # _run_scheduled_scrape does the real try_start() claim — this only avoids
    # spawning a thread that would immediately bail.
    threading.Thread(target=_run_scheduled_scrape, daemon=True, name="scrape-scheduled").start()
    return True
