# Windows Wake / Sleep Automation

_Status: placeholder — to be completed in Phase 8, once `run_nightly.ps1` and
`setup_scheduled_task.ps1` exist and have been validated on this machine._

## Planned outline

- One-time setup (`scripts/setup_scheduled_task.ps1`, run elevated): enabling
  wake timers on the active power plan (`powercfg /setacvalueindex ... RTCWAKE 1`),
  registering the nightly task with `-WakeToRun` and "run whether user is
  logged on or not."
- **Laptop-specific:** confirming lid-close is set to "Sleep" (not
  Hibernate-only or "Do nothing") in Windows power settings — required for
  scheduled wake timers to work reliably.
- `run_nightly.ps1`'s structure: sync → LLM batch → forced sleep in a
  `finally` block, so a crash never leaves the laptop running all night.
- Validation checklist to run once real automation exists:
  - `powercfg /a` — confirm legacy S3 sleep vs. Modern Standby (S0); behavior
    can differ subtly between the two.
  - `Start-ScheduledTask` manually once, to confirm `SetSuspendState` behaves
    the same under the non-interactive "run whether logged on or not"
    security context as it does interactively.
  - After a real scheduled wake: check `powercfg /lastwake` and Event Viewer
    (Power-Troubleshooter source, Event ID 1) to confirm Task Scheduler was
    the wake source, and confirm by eye that the display never lit up.
