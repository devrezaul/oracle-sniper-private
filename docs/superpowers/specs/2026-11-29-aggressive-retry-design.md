# Aggressive retry loop — short design (2026-11-29)

## Intent
The user wants the sniper to grab an OCI Always Free A1 instance sooner. They chose
approach B (smarter loop) and added a hard constraint: **"it will never fail."**

## Goals
- More genuine launch attempts per unit of time.
- Fewer HTTP 429 responses (the last run was throttled on nearly every cycle).
- No run ends in failure because of capacity, throttling, network, or quota errors.
- Only a genuinely created instance stops the loop and disables the workflow.

## Non-goals / anti-goals
- Never request more than 2 OCPU / 12 GB or any billable shape.
- No AD rotation: `ap-singapore-1` has one availability domain.
- No overlapping runs (keep the existing concurrency group).
- Do not turn the loop into an unbounded hot request stream.

## Approaches considered
- **A — config only** (`RUN_MINUTES=34`, `RETRY_INTERVAL_SECONDS=30`, cron `*/5`):
  simple, but still fires two launch calls 3 s apart every cycle, which is what
  provoked the 429s. Rejected.
- **B — smarter loop** (chosen): one shape per attempt, capped backoff, retryable
  errors. More real attempts with less throttling.

## Design
1. **Workflow** (`.github/workflows/oci-sniper.yml`): cron `*/5 * * * *`; keep
   `timeout-minutes: 35` and `concurrency.group: oci-sniper`. Add **Variables**
   `RUN_MINUTES=34` and `RETRY_INTERVAL_SECONDS=20`; delete the ignored secrets
   with those names.
2. **Script** (`oracle_sniper.py`):
   - Try **one** configured size per attempt, alternating `2:12` / `1:6`, instead
     of both back-to-back. Remove the 3-second sleep after a capacity error.
   - Capacity error → wait `RETRY_INTERVAL_SECONDS`.
   - HTTP 429 → capped exponential backoff: 30 s → 60 s → 120 s max, reset after
     any non-429 response.
   - `LimitExceeded` → email a warning **once**, keep retrying, do **not** set
     `done=true` (the workflow must stay enabled).
   - Transient/network `ServiceError` and unexpected exceptions during a launch
     → log and retry with backoff, never abort the run.
   - Success path unchanged: wait for RUNNING, email IP/OCID, set `done=true`,
     workflow self-disables.
3. **Failure policy**: capacity, 429, network, and quota paths never produce a
   non-zero exit and never disable the workflow. Missing required secrets remain a
   hard configuration error because retrying cannot fix them (open point for the
   user: whether that too must "never fail").
4. **Tests** (new `tests/test_retry.py`): alternating size selection, capped backoff
   sequence, and no-failure behaviour for capacity / 429 / LimitExceeded. Tests must
   be seen failing before implementation, then pass before push.

## Files touched
`.github/workflows/oci-sniper.yml`, `oracle_sniper.py`, `tests/test_retry.py` (new),
plus repository Variables/Secrets via `gh`.
