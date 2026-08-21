"""Thread-safe, process-global status for the on-demand LLM batch
("Categorize Now" on the Overview page), so its progress survives
navigating to another Streamlit page and back.

Streamlit reruns a page's entire script on every interaction, and
st.session_state is scoped to a single page's script within a run - neither
carries a background job's live progress across a navigation the way this
needed. But Streamlit's dashboard is one long-lived Python process serving
every page, so a plain module-level object here (guarded by a lock, since
the batch runs on a background thread while any page's script can read it
concurrently) is visible from every page regardless of navigation - no IPC
needed, there's no separate process to cross like there is for native_app.py
(see ipc.py).

This module never runs the batch itself - app.py starts a background
threading.Thread that calls process_llm.run_batch(progress_callback=...),
passing update_progress as the callback.
"""

from __future__ import annotations

import threading

_lock = threading.Lock()
_state: dict = {
    "running": False,
    "done": 0,
    "total": 0,
    "step": "",  # current high-level step label (e.g. "Categorizing", "Running OCR")
    "feed": [],  # list[str], most recent first, capped
    "summary": None,  # process_llm.LLMBatchSummary once finished successfully
    "error": None,  # str, if the background thread raised
}

_FEED_LIMIT = 50


def is_running() -> bool:
    with _lock:
        return _state["running"]


def start() -> bool:
    """Marks a run as started and clears any previous result. Returns False
    (and changes nothing) if a run is already in progress - callers must
    treat that as "don't start a second one", since two concurrent batches
    would both write to the database without coordinating."""
    with _lock:
        if _state["running"]:
            return False
        _state.update(running=True, done=0, total=0, step="", feed=[], summary=None, error=None)
        return True


def set_step(step: str, done: int = 0, total: int = 0) -> None:
    """Updates the current step label and optionally resets done/total counters."""
    with _lock:
        _state["step"] = step
        _state["done"] = done
        _state["total"] = total


def update_progress(done: int, total: int, batch: list[dict]) -> None:
    """The progress_callback signature process_llm.categorize_transactions()
    calls after each batch/merchant-rule pass."""
    with _lock:
        _state["done"] = done
        _state["total"] = total
        for item in reversed(batch):  # most recent first
            _state["feed"].insert(
                0, f"**{item['category']}** - {item['normalized_merchant'] or item['raw_name']}"
            )
        _state["feed"] = _state["feed"][:_FEED_LIMIT]


def finish(summary) -> None:
    with _lock:
        _state["running"] = False
        _state["summary"] = summary


def fail(error: str) -> None:
    with _lock:
        _state["running"] = False
        _state["error"] = error


def clear_result() -> None:
    """Dismisses a finished/failed run's result once the user has seen it -
    otherwise the summary/error would render again on every future visit to
    Overview until the next batch overwrites it."""
    with _lock:
        _state["summary"] = None
        _state["error"] = None


def get_snapshot() -> dict:
    with _lock:
        return dict(_state, feed=list(_state["feed"]))
