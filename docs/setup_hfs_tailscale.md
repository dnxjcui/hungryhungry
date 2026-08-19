# HFS + Tailscale Setup (Receipt Upload)

_Status: placeholder — to be completed in Phase 7. This is manual GUI setup,
not code — `receipt_watcher.py` is the only code-side piece._

## Planned outline

- Installing Tailscale on this Windows laptop and confirming it joins the
  same tailnet as the phone (which already has Tailscale installed).
- Installing HFS (http://www.rejetto.com/hfs/) and configuring it to accept
  uploads (not just serve downloads) into a folder matching
  `RECEIPTS_WATCH_FOLDER` in `.env`.
- Finding the laptop's Tailscale IP/hostname to use from the phone's browser.
- Security note: this is reachable only within the private tailnet, not the
  open internet.
- Starting `receipt_watcher.py` continuously (Startup-folder shortcut or an
  "at logon" scheduled task running `pythonw.exe`, no console window) so new
  uploads get registered in the DB whenever the laptop is awake.
