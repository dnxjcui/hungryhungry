"""Minimal file-based signaling between the Streamlit process and the
native_app.py process that hosts it.

Streamlit and native_app.py are separate OS processes (Streamlit is spawned
as a subprocess), so a Streamlit button click can't call back into
native_app.py's pywebview instance directly. Rather than rely on pywebview's
JS bridge reaching into Streamlit's sandboxed component iframe (unverified
and awkward to test), Streamlit just writes a small request file; native_app
polls for it and acts (opening a new native window) from its own process.
"""

from __future__ import annotations

import json
import time
import uuid

from hungryhungry import config

_REQUEST_PREFIX = "open_link_"


def request_open_link(kind: str) -> None:
    """Called from Streamlit (pages/5_Link_Bank.py) when the user clicks an
    'Add ...' button."""
    config.IPC_DIR.mkdir(parents=True, exist_ok=True)
    path = config.IPC_DIR / f"{_REQUEST_PREFIX}{uuid.uuid4().hex}.json"
    path.write_text(json.dumps({"kind": kind, "requested_at": time.time()}))


def consume_pending_link_requests() -> list[str]:
    """Called from native_app.py's poll loop. Returns the list of requested
    kinds since the last call, deleting each request file as it's read."""
    if not config.IPC_DIR.exists():
        return []

    kinds = []
    for path in sorted(config.IPC_DIR.glob(f"{_REQUEST_PREFIX}*.json")):
        try:
            data = json.loads(path.read_text())
            kinds.append(data["kind"])
        finally:
            path.unlink(missing_ok=True)
    return kinds
