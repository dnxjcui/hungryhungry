"""filelock helpers preventing concurrent runs of the same job.

Used so that a user clicking "Sync Now" in the dashboard can't collide with
the nightly batch running the same sync at the same time.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from filelock import FileLock, Timeout

from hungryhungry import config


class AlreadyRunningError(Exception):
    """Raised when a lock can't be acquired because another run holds it."""


@contextmanager
def job_lock(name: str, timeout: float = 5.0) -> Iterator[None]:
    config.LOCKS_DIR.mkdir(parents=True, exist_ok=True)
    lock = FileLock(str(config.LOCKS_DIR / f"{name}.lock"))
    try:
        with lock.acquire(timeout=timeout):
            yield
    except Timeout as exc:
        raise AlreadyRunningError(f"{name} is already running") from exc
