"""Native app shell: the primary way to run HungryHungry.

Starts both backend servers (the Plaid Link helper and Streamlit) as
subprocesses, waits for them to come up, then opens the dashboard in a
single chromeless native window (pywebview) - no browser tabs, no visible
URL bar, no "make sure the servers are running" instructions for the user.

A background thread polls for "open a Link window" requests written by the
Streamlit page (see ipc.py) and opens each as its own native window - has to
be a real top-level window, not an iframe, because OAuth banks (Chase, BofA,
etc.) redirect the whole window to their login page and back, which a
sandboxed iframe silently blocks. See plaid_link_server.py's module
docstring and docs/decisions.md for the history here.

Run with: python -m hungryhungry.native_app (or scripts/launch_app.py)
"""

from __future__ import annotations

import atexit
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

import webview

from hungryhungry import config, ipc
from hungryhungry.logging_setup import get_logger

logger = get_logger(__name__)

STREAMLIT_URL = "http://localhost:8501"
PLAID_HELPER_HEALTH_URL = "https://localhost:8765/docs"
LINK_POLL_INTERVAL_SECONDS = 0.5

_processes: list[subprocess.Popen] = []
_stop_polling = threading.Event()


def _wait_until_up(url: str, timeout: float = 30.0, verify_tls: bool = True) -> bool:
    ctx = None if verify_tls else ssl._create_unverified_context()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            urllib.request.urlopen(url, timeout=2, context=ctx)
            return True
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError):
            time.sleep(0.5)
    return False


def _start_backend_servers() -> None:
    python = sys.executable  # this process's own interpreter (the conda env's)

    uvicorn_proc = subprocess.Popen(
        [
            python,
            "-m",
            "uvicorn",
            "hungryhungry.plaid_link_server:app",
            "--port",
            "8765",
            "--ssl-certfile",
            str(config.TLS_CERT_PATH),
            "--ssl-keyfile",
            str(config.TLS_KEY_PATH),
        ]
    )
    _processes.append(uvicorn_proc)

    app_py = config.REPO_ROOT / "src" / "hungryhungry" / "app.py"
    streamlit_proc = subprocess.Popen(
        [python, "-m", "streamlit", "run", str(app_py), "--server.headless", "true"]
    )
    _processes.append(streamlit_proc)

    if not _wait_until_up(PLAID_HELPER_HEALTH_URL, verify_tls=False):
        logger.warning("Plaid Link helper did not come up within timeout")
    if not _wait_until_up(STREAMLIT_URL):
        logger.warning("Streamlit did not come up within timeout")


def _stop_backend_servers() -> None:
    _stop_polling.set()
    for proc in _processes:
        proc.terminate()
    for proc in _processes:
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


_LABEL_BY_KIND = {"bank": "Bank Account", "brokerage": "Investment Account"}


def _open_link_window(kind: str) -> None:
    label = _LABEL_BY_KIND.get(kind, "Account")
    webview.create_window(
        f"Add {label}",
        url=f"https://localhost:8765/link?kind={kind}",
        width=480,
        height=760,
    )


def _poll_link_requests() -> None:
    while not _stop_polling.is_set():
        for kind in ipc.consume_pending_link_requests():
            _open_link_window(kind)
        time.sleep(LINK_POLL_INTERVAL_SECONDS)


def main() -> None:
    _start_backend_servers()
    atexit.register(_stop_backend_servers)

    threading.Thread(target=_poll_link_requests, daemon=True).start()

    webview.create_window("HungryHungry", url=STREAMLIT_URL, width=1280, height=860)
    webview.start()

    _stop_backend_servers()


if __name__ == "__main__":
    main()
