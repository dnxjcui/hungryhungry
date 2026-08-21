"""Native app shell: the primary way to run HungryHungry.

Starts the unified FastAPI server (which serves both the API and the React
frontend) as a subprocess, waits for it to come up, then opens the dashboard
in a single chromeless native window (pywebview).

The Plaid Link flow uses pywebview's JS API bridge — React calls
window.pywebview.api.open_link_window('bank') directly, and this module
opens a second native window for it. No file-based IPC needed.

Run with: python -m hungryhungry.native_app (or scripts/launch_app.py)
"""

from __future__ import annotations

import atexit
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request

import webview

from hungryhungry import config
from hungryhungry.logging_setup import get_logger

logger = get_logger(__name__)

APP_URL = "https://localhost:8765"
HEALTH_URL = f"{APP_URL}/api/health"

_processes: list[subprocess.Popen] = []

_LABEL_BY_KIND = {"bank": "Bank Account", "brokerage": "Investment Account"}


class _JsApi:
    """Methods exposed to the React frontend via window.pywebview.api."""

    def open_link_window(self, kind: str) -> None:
        label = _LABEL_BY_KIND.get(kind, "Account")
        webview.create_window(
            f"Add {label}",
            url=f"{APP_URL}/api/plaid/link?kind={kind}",
            width=480,
            height=760,
        )


def _wait_until_up(url: str, timeout: float = 30.0) -> bool:
    ctx = ssl._create_unverified_context()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            urllib.request.urlopen(url, timeout=2, context=ctx)
            return True
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError):
            time.sleep(0.5)
    return False


def _start_server() -> None:
    python = sys.executable
    proc = subprocess.Popen(
        [
            python,
            "-m",
            "uvicorn",
            "hungryhungry.api.app:app",
            "--port",
            "8765",
            "--ssl-certfile",
            str(config.TLS_CERT_PATH),
            "--ssl-keyfile",
            str(config.TLS_KEY_PATH),
        ]
    )
    _processes.append(proc)

    if not _wait_until_up(HEALTH_URL):
        logger.warning("FastAPI server did not come up within timeout")


def _stop_server() -> None:
    for proc in _processes:
        proc.terminate()
    for proc in _processes:
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


def main() -> None:
    _start_server()
    atexit.register(_stop_server)

    webview.create_window(
        "HungryHungry",
        url=APP_URL,
        width=1280,
        height=860,
        js_api=_JsApi(),
        text_select=True,
    )
    webview.start()

    _stop_server()


if __name__ == "__main__":
    main()
