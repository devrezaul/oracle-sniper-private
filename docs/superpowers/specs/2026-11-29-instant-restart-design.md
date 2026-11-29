# Instant restart between sniper runs — short design (2026-11-29)

## Intent
GitHub's `schedule` trigger is not firing reliably (last scheduled run was
`07:34 UTC`; none since, despite `*/5` on `main`), and the user wants the next
run to start immediately when the previous full job finishes, not eventually
on a cron tick.

## Goals
- When a run finishes without creating an instance, the next run starts within seconds.
- When a run succeeds, no next run is dispatched and the workflow disables itself.
- Keep the `*/5` cron as a fallback if a run is cancelled or a dispatch fails.

## Non-goals / anti-goals
- No new secrets or PATs.
- No change to the Python launcher or its retry/backoff logic.
- No overlapping runs; the existing concurrency group stays.
- No billing-shape changes and no change to `RUN_MINUTES=34` / `RETRY_INTERVAL_SECONDS=20`.

## Approaches
- **A — final workflow step (chosen):** a guarded `gh workflow run` step after
  the launch step. Transparent in the Actions log, uses the existing
  `actions: write` permission and `GH_TOKEN`, minimal code.
- **B — dispatch from Python:** rejected, mixes orchestration into the launcher
  and requires passing the token into the script.
- **C — `workflow_run` trigger:** rejected, `GITHUB_TOKEN`-initiated runs do not
  trigger other workflows, so it would need a separate PAT.

## Design
1. Add a step to `.github/workflows/oci-sniper.yml` after "Try to launch instance":
   `if: steps.snipe.outputs.done != 'true'`, `continue-on-error: true`,
   `GH_TOKEN: ${{ github.token }}`, running
   `gh workflow run oci-sniper.yml --repo "${{ github.repository }}" --ref main`.
2. Leave `schedule: */5`, `concurrency.group: oci-sniper`,
   `cancel-in-progress: false`, `timeout-minutes: 35`, and the existing
   "Disable this workflow (instance obtained)" step unchanged.
3. Because the new run is created while the current one still holds the
   concurrency group, GitHub queues it as pending and starts it as soon as the
   current job completes. A cron trigger arriving at the same time is replaced
   by the pending run (queue is single) — harmless.
4. `done=true` is set only after a real instance reaches a non-terminal state,
   so the success path never dispatches another run.

## Verification
- Confirm the workflow YAML on `main` contains the new guarded step.
- Live test: set `RUN_MINUTES=1`, trigger a manual run, watch it complete, and
  confirm a follow-up run starts automatically without a cron tick. Cancel the
  follow-up, restore `RUN_MINUTES=34`, and leave the workflow active.
