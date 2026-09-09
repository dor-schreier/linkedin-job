"""Cancellation primitives and the stop paths through run_scrape/run_cleanup."""
import threading
import time

import pytest

from app.services.cancellation import (
    CLEANUP,
    SCRAPE,
    TaskController,
    run_cancellable,
    sleep_or_stop,
)


@pytest.fixture(autouse=True)
def _reset_controllers():
    """Controllers are module singletons — hand each test a clean one."""
    yield
    for c in (SCRAPE, CLEANUP):
        if c.is_running():
            c.finish()


# ── run_cancellable ──────────────────────────────────────────────────────────

def test_run_cancellable_returns_result_when_fn_completes():
    done, result = run_cancellable(lambda: 42)
    assert (done, result) == (True, 42)


def test_run_cancellable_abandons_slow_thread_when_stopped():
    """A stop mid-call returns promptly instead of waiting out the blocking fn."""
    stop = threading.Event()
    started = threading.Event()

    def _slow():
        started.set()
        time.sleep(30)  # stands in for a JobSpy/Playwright call
        return "never"

    threading.Timer(0.2, stop.set).start()
    t0 = time.monotonic()
    done, result = run_cancellable(_slow, stop, poll=0.05)
    elapsed = time.monotonic() - t0

    assert started.is_set()
    assert (done, result) == (False, None)
    assert elapsed < 2.0, f"stop took {elapsed:.1f}s — the thread was joined, not abandoned"


def test_run_cancellable_reraises_exception():
    def _boom():
        raise ValueError("kaboom")

    with pytest.raises(ValueError, match="kaboom"):
        run_cancellable(_boom)


def test_run_cancellable_returns_immediately_when_already_stopped():
    stop = threading.Event()
    stop.set()
    done, result = run_cancellable(lambda: time.sleep(5), stop, poll=0.05)
    assert (done, result) == (False, None)


# ── sleep_or_stop ────────────────────────────────────────────────────────────

def test_sleep_or_stop_sleeps_full_duration_when_no_stop():
    t0 = time.monotonic()
    assert sleep_or_stop(0.3) is True
    assert time.monotonic() - t0 >= 0.25


def test_sleep_or_stop_returns_false_as_soon_as_event_fires():
    stop = threading.Event()
    threading.Timer(0.1, stop.set).start()
    t0 = time.monotonic()
    assert sleep_or_stop(10, stop) is False
    assert time.monotonic() - t0 < 1.0


# ── TaskController ───────────────────────────────────────────────────────────

def test_try_start_is_exclusive_until_finished():
    c = TaskController("t")
    assert c.try_start() is True
    assert c.try_start() is False, "a second start must not claim a running task"
    c.finish(result={"ok": True})
    assert c.snapshot()["running"] is False
    assert c.snapshot()["last_result"] == {"ok": True}
    assert c.try_start() is True


def test_request_stop_sets_flag_and_clears_on_finish():
    c = TaskController("t")
    c.try_start()
    c.request_stop()
    assert c.is_stopped() is True
    assert c.snapshot()["stop_requested"] is True
    c.finish(result={})
    assert c.is_stopped() is False
    assert c.snapshot()["stop_requested"] is False


# ── run_scrape / run_cleanup honour a pre-set stop event ─────────────────────

def test_run_scrape_returns_stopped_when_event_preset(monkeypatch):
    """A stop set before the run means no JobSpy call is ever issued."""
    import app.scraper as scraper

    calls = []
    monkeypatch.setattr(
        "jobspy.scrape_jobs",
        lambda **kw: calls.append(kw),
    )

    stop = threading.Event()
    stop.set()
    config = type("Cfg", (), {
        "id": 1, "keywords": "engineer", "location": "NYC", "country": "usa",
        "max_age_hours": 72, "results_wanted": 10, "include_remote": False,
        "include_comeet": False, "role_level": None, "experience_level": None,
        "work_mode": None, "exclude_keywords": None, "blocked_companies": None,
        "min_salary": None,
    })()

    result = scraper.run_scrape(config=config, stop_event=stop)

    assert result.get("stopped") is True
    assert calls == [], "scrape_jobs must not be called once stop is requested"
    assert result["inserted"] == 0


def test_run_cleanup_returns_stopped_when_event_preset(monkeypatch):
    from app.services import cleanup_service

    checked = []

    class _FakeRepo:
        def __init__(self, *a, **kw):
            pass

        def get_cleanup_sources(self):
            return None

        def get_scheduler_config(self):
            return type("C", (), {"cleanup_limit": None, "cleanup_skip_validated_hours": None})()

        def list_active_jobs_for_cleanup(self, **kw):
            return [type("J", (), {"id": 1, "apply_url": "https://example.com/a"})()]

    monkeypatch.setattr(cleanup_service, "JobRepository", _FakeRepo, raising=False)
    monkeypatch.setattr("app.repository.JobRepository", _FakeRepo)
    monkeypatch.setattr(
        cleanup_service, "_PlaywrightChecker",
        lambda **kw: (_ for _ in ()).throw(RuntimeError("no browser in tests")),
    )
    monkeypatch.setattr(
        cleanup_service, "check_job_active",
        lambda url: checked.append(url) or "active",
    )

    stop = threading.Event()
    stop.set()
    summary = cleanup_service.run_cleanup(stop_event=stop)

    assert summary["stopped"] is True
    assert summary["checked"] == 0
    assert checked == [], "no URL should be checked once stop is requested"
