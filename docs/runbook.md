# Runbook

_Status: placeholder — to be filled in as each piece is built, and finalized
in Phase 9 (Hardening)._

## Planned outline

- Manually re-triggering the nightly batch for testing
  (`python scripts/sync_plaid.py && python scripts/process_llm.py`, or
  `Start-ScheduledTask` for the full scheduled-task path).
- Reading `batch_runs` to check the status/result of the last sync or LLM run.
- Failure recovery: what to do if a nightly run fails partway (which steps
  are safe to re-run, which aren't).
- Plaid re-authentication: handling `ITEM_LOGIN_REQUIRED` via Link's update
  mode for an already-linked institution.
- Recovering from a missed nightly wake (e.g. laptop was fully powered off).
