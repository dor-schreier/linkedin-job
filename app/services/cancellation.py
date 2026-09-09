"""Shared cancellation primitives for long-running background tasks.

One `TaskController` per task type owns the lock, stop flag and status dict for
that task, so every entry point (HTTP route, APScheduler job, run-now button)
drives the same state instead of keeping a private copy.
"""
import logging
import threading
import time
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

# Set once during app shutdown. Every controller and helper honours it, so the
# shutdown path doesn't need to know which tasks happen to be in flight.
SHUTDOWN = threading.Event()


class TaskController:
    """Owns the lock, stop event and status for one kind of background task.

    The lock is held for the whole run (`try_start()` acquires, `finish()`
    releases), so status is mutated under the GIL rather than the same lock.
    """

    def __init__(self, name: str):
        self.name = name
        self.stop_event = threading.Event()
        self._lock = threading.Lock()
        self._status: dict = {
            "running": False,
            "stop_requested": False,
            "error": None,
            "last_result": None,
            "last_run_at": None,
            "progress": None,
        }

    def try_start(self) -> bool:
        """Claim the task. Returns False if it is already running."""
        if not self._lock.acquire(blocking=False):
            return False
        self.stop_event.clear()
        self._status.update(
            running=True, stop_requested=False, error=None, progress=None
        )
        return True

    def request_stop(self) -> None:
        self.stop_event.set()
        self._status["stop_requested"] = True
        logger.info("Stop requested for %s", self.name)

    def is_stopped(self) -> bool:
        return self.stop_event.is_set() or SHUTDOWN.is_set()

    def is_running(self) -> bool:
        return bool(self._status["running"])

    def set_progress(self, state: Optional[dict]) -> None:
        self._status["progress"] = state

    def finish(self, result: Optional[dict] = None, error: Optional[str] = None) -> None:
        """Record the outcome and release the lock. Safe to call when not started."""
        from datetime import datetime, timezone

        self._status.update(
            running=False,
            stop_requested=False,
            progress=None,
            error=error,
            last_result=result,
            last_run_at=datetime.now(timezone.utc),
        )
        self.stop_event.clear()
        try:
            self._lock.release()
        except RuntimeError:
            pass

    def snapshot(self) -> dict:
        return dict(self._status)


SCRAPE = TaskController("scrape")
CLEANUP = TaskController("cleanup")


def _live(events) -> tuple:
    return tuple(e for e in events if e is not None) + (SHUTDOWN,)


def sleep_or_stop(seconds: float, *events: Optional[threading.Event], poll: float = 0.1) -> bool:
    """Sleep up to `seconds`. Returns False as soon as any event (or SHUTDOWN) fires."""
    watched = _live(events)
    deadline = time.monotonic() + seconds
    while True:
        if any(e.is_set() for e in watched):
            return False
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return True
        time.sleep(min(poll, remaining))


def run_cancellable(
    fn: Callable[[], Any],
    *events: Optional[threading.Event],
    poll: float = 0.25,
    label: str = "task",
) -> tuple[bool, Any]:
    """Run `fn` on a daemon thread; abandon it the moment a stop event fires.

    Returns (True, result) when `fn` completed, (False, None) when stop was
    requested first. JobSpy/Playwright/LLM calls have no cancel hook, so the
    abandoned thread runs on until it finishes or the process exits — it is a
    daemon, so it never blocks shutdown. Exceptions from `fn` are re-raised in
    the caller, matching a plain call.
    """
    watched = _live(events)
    box: dict = {}

    def _target() -> None:
        try:
            box["result"] = fn()
        except BaseException as exc:  # noqa: BLE001 — re-raised below
            box["error"] = exc

    thread = threading.Thread(target=_target, daemon=True, name=f"cancellable-{label}")
    thread.start()

    while True:
        thread.join(poll)
        if not thread.is_alive():
            if "error" in box:
                raise box["error"]
            return True, box.get("result")
        if any(e.is_set() for e in watched):
            logger.info("Stop requested — abandoning in-flight %s", label)
            return False, None


def request_shutdown(timeout: float = 5.0) -> dict:
    """Signal shutdown, stop in-flight tasks, and wait briefly for them to unwind.

    Returns {task_name: exited_cleanly} for the tasks that were actually running.
    Anything still alive is left to its daemon thread — the process exits anyway.
    """
    SHUTDOWN.set()
    inflight = [c for c in (SCRAPE, CLEANUP) if c.is_running()]
    for controller in inflight:
        controller.request_stop()

    deadline = time.monotonic() + timeout
    while inflight and time.monotonic() < deadline:
        if not any(c.is_running() for c in inflight):
            break
        time.sleep(0.1)

    return {c.name: not c.is_running() for c in inflight}
