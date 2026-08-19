# Decisions Log

A running record of judgment calls made during implementation, and the
`AskUserQuestion` answers that resolved them. Newest at the bottom.

## 2026-08-18 — Initial design decisions

Resolved via `AskUserQuestion` during planning (see the plan file at
`C:\Users\dnxjc\.claude\plans\here-are-some-notes-joyful-panda.md` for full
context on each):

- Receipt upload: HFS (third-party, user-run) + a `watchdog`-based Python
  service that watches the HFS folder and registers new receipts, rather than
  building a custom upload server.
- OCR: `pytesseract`, dual-pass (two preprocessing pipelines) with per-item
  price discrepancy detection. Discrepant items are excluded from totals until
  manually reviewed.
- Plaid: Development environment, read-only products only, multiple
  institutions (BofA, Chase, Fidelity).
- LLM backend: Ollama, not LM Studio — headless service with native
  `keep_alive:0` unload support, no GUI dependency. Default model
  `qwen2.5:3b` for dev speed, `qwen2.5:7b` available via config for
  production-quality categorization.
- Receipt↔transaction FK direction: stored only as `transactions.matched_receipt_id`
  (one direction), to avoid a dual-write FK pair drifting out of sync. Reverse
  lookups go through `matching.py`.
- Sleep/wake model: normal idle sleep during the day (HFS/uploads work
  whenever awake); Task Scheduler wakes the laptop nightly (default 3am,
  configurable via `WAKE_TIME`) to run sync + LLM batch, then forces sleep
  again via a `finally`-blocked `SetSuspendState` call.
- Dependency management: conda (`environment.yml`), not plain venv/pip.
- HEIC photos: `pillow-heif` dependency added, rather than requiring an
  iPhone camera setting change.
- Dashboard launch: manual, via a desktop shortcut — not auto-launch at logon.
