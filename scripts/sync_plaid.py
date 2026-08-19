"""Thin CLI entry point. Real logic lives in hungryhungry.sync_plaid.run_sync(),
shared with the Streamlit "Sync Now" button — do not duplicate it here."""

from hungryhungry.sync_plaid import run_sync

if __name__ == "__main__":
    run_sync()
