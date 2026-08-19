# HungryHungry

A fully local, privacy-first personal finance dashboard. Pulls read-only account
data from Plaid, OCRs physical receipts, categorizes everything with a
locally-hosted LLM (Ollama), and displays it through a Streamlit dashboard —
all running on your own machine.

See [docs/architecture.md](docs/architecture.md) for the full design, and
[CLAUDE.md](CLAUDE.md) for the working conventions this repo follows.

## Setup

1. Install [Miniconda](https://docs.conda.io/en/latest/miniconda.html) if you
   don't already have conda.
2. Create the environment:
   ```
   conda env create -f environment.yml
   conda activate hungryhungry
   pip install -e .
   ```
3. Copy `.env.example` to `.env` and fill in real values (see
   [docs/setup_plaid.md](docs/setup_plaid.md),
   [docs/setup_ollama.md](docs/setup_ollama.md),
   [docs/setup_tesseract.md](docs/setup_tesseract.md)).
4. Initialize the database:
   ```
   python -m hungryhungry.db.db_setup
   ```
5. Run both local dev servers (dashboard + the Plaid Link helper needed for
   linking banks):
   ```
   bash scripts/run_dev_servers.sh
   ```
   Ctrl+C stops both. Once at least one institution is linked, the dashboard
   alone can be launched via the desktop shortcut created by
   `scripts/create_desktop_shortcut.ps1` (Phase 6).

For the nightly wake/sync/process automation and the receipt-upload setup
(HFS + Tailscale), see [docs/windows_wake_sleep.md](docs/windows_wake_sleep.md)
and [docs/setup_hfs_tailscale.md](docs/setup_hfs_tailscale.md).

## Status

Early scaffolding — see the phased plan in
[docs/architecture.md](docs/architecture.md) for what's built vs. planned.
