"""Thin CLI launcher. Real logic lives in hungryhungry.receipt_watcher.run().

Intended to be launched via pythonw.exe (no console window) from a Startup-
folder shortcut or an "at logon" scheduled task - see
docs/setup_hfs_tailscale.md.
"""

from hungryhungry.receipt_watcher import run

if __name__ == "__main__":
    run()
