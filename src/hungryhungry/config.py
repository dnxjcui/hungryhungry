"""Loads .env and exposes typed configuration constants.

This is the only place environment variables should be read. Every other
module imports values from here rather than calling os.environ directly.
"""

from __future__ import annotations

import datetime as dt
import os
import re
import shutil
import uuid
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]
ENV_PATH = REPO_ROOT / ".env"

load_dotenv(ENV_PATH)


def backup_env_file() -> Path | None:
    """Copies .env to a timestamped backup file before it's about to be
    written to. MUST be called by every code path that writes to .env
    (currently plaid_link_server.py's exchange_public_token and
    institutions.unlink_institution) - added after an access token was
    accidentally overwritten with no way to recover it (see
    docs/decisions.md). Returns the backup path, or None if .env doesn't
    exist yet (nothing to back up)."""
    if not ENV_PATH.exists():
        return None
    # Suffixed with a short random token, not just a microsecond timestamp -
    # Windows' clock resolution can be coarser than true microseconds, so
    # two calls in quick succession can otherwise produce the identical
    # filename and silently overwrite one backup with another (caught by
    # this module's own tests running back-to-back).
    timestamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    backup_path = ENV_PATH.with_name(f".env.backup.{timestamp}_{uuid.uuid4().hex[:8]}")
    shutil.copy2(ENV_PATH, backup_path)
    return backup_path


def _get(name: str, default: str | None = None) -> str | None:
    return os.environ.get(name, default)


def _get_float(name: str, default: float) -> float:
    value = os.environ.get(name)
    return float(value) if value else default


def _get_int(name: str, default: int) -> int:
    value = os.environ.get(name)
    return int(value) if value else default


# --- Plaid ---
PLAID_CLIENT_ID = _get("PLAID_CLIENT_ID")
PLAID_SECRET = _get("PLAID_SECRET")
PLAID_ENV = _get("PLAID_ENV", "development")

# Fixed OAuth redirect target (see plaid_link_server.py's /link route). Must
# be registered exactly in the Plaid Dashboard under Team Settings > API >
# Allowed redirect URIs before OAuth institutions (Chase, BofA, etc.) work.
# Plaid requires HTTPS even for localhost - see docs/setup_plaid.md for the
# self-signed cert this points at.
PLAID_REDIRECT_URI = "https://localhost:8765/api/plaid/link"
TLS_CERT_PATH = REPO_ROOT / "data" / "certs" / "localhost-cert.pem"
TLS_KEY_PATH = REPO_ROOT / "data" / "certs" / "localhost-key.pem"


def env_var_for_institution(institution_name: str) -> str:
    """Deterministically derives a .env var name from any institution name,
    e.g. "Bank of America" -> "PLAID_ACCESS_TOKEN_BANK_OF_AMERICA". Not
    limited to a fixed list of banks - any institution Plaid Link supports
    can be linked via the Link Bank page."""
    slug = re.sub(r"[^A-Za-z0-9]+", "_", institution_name.strip()).strip("_").upper()
    if not slug:
        raise ValueError("institution_name must contain at least one alphanumeric character")
    return f"PLAID_ACCESS_TOKEN_{slug}"

# --- Ollama ---
OLLAMA_BASE_URL = _get("OLLAMA_BASE_URL", "http://localhost:11434/v1")
OLLAMA_MODEL = _get("OLLAMA_MODEL", "qwen2.5:3b")
OLLAMA_MODEL_PRODUCTION = _get("OLLAMA_MODEL_PRODUCTION", "qwen2.5:7b")

# --- OCR ---
TESSERACT_CMD_PATH = _get(
    "TESSERACT_CMD_PATH", r"C:\Program Files\Tesseract-OCR\tesseract.exe"
)

# --- Receipts ---
RECEIPTS_WATCH_FOLDER = _get("RECEIPTS_WATCH_FOLDER")

# --- Database ---
DB_PATH = REPO_ROOT / _get("DB_PATH", "data/finance.db")
RECEIPTS_DATA_DIR = REPO_ROOT / "data" / "receipts"
# Split so an unprocessed receipt only ever lives in one small folder
# (pending/) regardless of how many receipts have been processed overall -
# lets "Reprocess" move a single receipt back into the queue without
# touching anything else, and makes "what's left to process" visible in the
# filesystem at a glance. Processed receipts move to processed/ once
# process_llm.parse_receipts() finishes with them.
RECEIPTS_PENDING_DIR = RECEIPTS_DATA_DIR / "pending"
RECEIPTS_PROCESSED_DIR = RECEIPTS_DATA_DIR / "processed"
LOCKS_DIR = REPO_ROOT / "data" / "locks"
LOGS_DIR = REPO_ROOT / "logs"
IPC_DIR = REPO_ROOT / "data" / "ipc"

# --- Nightly automation ---
WAKE_TIME = _get("WAKE_TIME", "03:00")

# --- Matching / discrepancy tolerances ---
RECEIPT_MATCH_AMOUNT_TOLERANCE = _get_float("RECEIPT_MATCH_AMOUNT_TOLERANCE", 0.50)
RECEIPT_MATCH_DATE_WINDOW_DAYS = _get_int("RECEIPT_MATCH_DATE_WINDOW_DAYS", 3)
ITEM_PRICE_DISCREPANCY_TOLERANCE = _get_float("ITEM_PRICE_DISCREPANCY_TOLERANCE", 0.02)

# --- Projections (hardcoded per the original design; not DB-backed) ---
# Fill these in with real recurring amounts before relying on the Projections
# chart (Phase 6). Each entry: (label, amount, day_of_month). Positive amount
# = income, negative = expense.
UPCOMING_INCOME: list[tuple[str, float, int]] = []
UPCOMING_EXPENSES: list[tuple[str, float, int]] = []
