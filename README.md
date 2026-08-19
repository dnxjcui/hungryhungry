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
5. One-time, if linking OAuth banks (Chase, BofA, etc.) — see
   [docs/setup_plaid.md](docs/setup_plaid.md) for the full "One-time OAuth
   setup" section: register `https://localhost:8765/link` in the Plaid
   Dashboard, and run `mkcert -install` (interactive - installs a locally
   trusted cert so no "Not secure" warning ever appears).
6. Run the app:
   ```
   python scripts/launch_app.py
   ```
   Starts both backend servers itself and opens the dashboard in a single
   native window - nothing else to run manually. A desktop shortcut for
   this will be added in Phase 6.

For the nightly wake/sync/process automation and the receipt-upload setup
(HFS + Tailscale), see [docs/windows_wake_sleep.md](docs/windows_wake_sleep.md)
and [docs/setup_hfs_tailscale.md](docs/setup_hfs_tailscale.md).

## Status

Early scaffolding — see the phased plan in
[docs/architecture.md](docs/architecture.md) for what's built vs. planned.
