# Aggressive Retry Loop Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the OCI sniper retry faster and more persistently without ever failing because of capacity, throttling, network, or quota errors.

**Architecture:** Keep the single-file Python script and GitHub Actions workflow. Extract pure helpers for shape alternation, capped 429 backoff, and error classification/handling so the "never fail" policy is unit-testable. Rewire `run()` to try one shape per attempt and to treat all error classes as retry+backoff, with `done=true` reserved for genuine success only. Tune the cron and repository Variables.

**Tech Stack:** Python 3.12, `oci>=2.130.0`, pytest, GitHub Actions, `gh` CLI.

**Spec:** `docs/superpowers/specs/2026-11-29-aggressive-retry-design.md`

## Global Constraints
- Never request more than 2 OCPU / 12 GB; keep `SHAPE_CONFIGS` at `2:12,1:6` and `SHAPE` at `VM.Standard.A1.Flex`.
- `timeout-minutes: 35`; therefore `RUN_MINUTES=34` maximum.
- `RETRY_INTERVAL_SECONDS=20`; 429 backoff sequence 30 → 60 → 120 seconds, capped at 120.
- Only a genuinely created instance may set `done=true` and disable the workflow.
- Missing required secrets / 401 remain a hard configuration error (approved decision).
- Every log line still goes through `redact()`; secrets and OCIDs must never be printed.

## Review Focus
1. Two rapid launch calls per cycle caused 429s → `test_next_shape_config_alternates_and_wraps` in Task 1 pins one shape per attempt.
2. Unbounded 429 backoff could stall forever → `test_backoff_delay_caps_at_120` and `test_backoff_delay_resets` in Task 1 pin the sequence.
3. `LimitExceeded` previously set `done=true` and disabled the workflow → `test_limit_error_never_stops` in Task 1 pins retry-only behaviour.
4. Auth errors must alert once but not produce a red failure loop → `test_auth_error_warns_once_then_retries` in Task 1.
5. Success must still be the only stop condition → `test_classify_launch_error_priorities` in Task 1 plus the live-workflow check in Task 3.

---

### Task 1: Pure retry helpers with tests

**Files:**
- Modify: `oracle_sniper.py` (add helpers after `is_capacity_error`, around line 179)
- Create: `tests/test_retry.py`
- Commit: `docs/superpowers/specs/2026-11-29-aggressive-retry-design.md` (approved design doc)

**Interfaces:**
- Consumes: existing `is_capacity_error(err)`, `RETRY_INTERVAL` module global.
- Produces:
  - `next_shape_config(index: int, configs: list[tuple[float, float]]) -> tuple[float, float]`
  - `backoff_delay(consecutive_429: int, base: int, maximum: int = 120) -> int`
  - `classify_launch_error(err) -> str` returning one of `"rate_limited"`, `"capacity"`, `"limit"`, `"auth"`, `"transient"`
  - `handle_launch_error(err, consecutive_429: int, email_sent: bool) -> tuple[str, int, int, bool]` where the first element is `"retry"` or `"warn"` — never `"stop"`.

- [ ] **Step 1: Ensure test dependencies exist**

Run: `python3 -m pip install --user 'oci>=2.130.0' pytest`
Expected: both importable (`python3 -c "import oci, pytest"` exits 0).

- [ ] **Step 2: Write the failing tests**

Create `tests/test_retry.py` with `types.SimpleNamespace` fake errors. The module validates required settings at import time, so the test file must set harmless dummy values before importing:

```python
import os
from types import SimpleNamespace

os.environ.setdefault("OCI_TENANCY_OCID", "ocid1.tenancy.oc1..test")
os.environ.setdefault("OCI_USER_OCID", "ocid1.user.oc1..test")
os.environ.setdefault("OCI_FINGERPRINT", "aa:bb")
os.environ.setdefault("OCI_PRIVATE_KEY", "dummy")
os.environ.setdefault("SSH_PUBLIC_KEY", "ssh-rsa dummy")
os.environ["RETRY_INTERVAL_SECONDS"] = "20"

import oracle_sniper
from oracle_sniper import (
    backoff_delay,
    classify_launch_error,
    handle_launch_error,
    next_shape_config,
)


def test_next_shape_config_alternates_and_wraps():
    configs = [(2.0, 12.0), (1.0, 6.0)]
    assert next_shape_config(0, configs) == (2.0, 12.0)
    assert next_shape_config(1, configs) == (1.0, 6.0)
    assert next_shape_config(2, configs) == (2.0, 12.0)

def test_backoff_delay_caps_at_120():
    assert backoff_delay(0, 20) == 30
    assert backoff_delay(1, 20) == 60
    assert backoff_delay(2, 20) == 120
    assert backoff_delay(9, 20) == 120

def test_backoff_delay_resets():
    assert backoff_delay(0, 20) == 30

def test_classify_launch_error_priorities():
    def err(status, code, message):
        return SimpleNamespace(status=status, code=code, message=message)
    assert classify_launch_error(err(429, "TooManyRequests", "out of capacity")) == "rate_limited"
    assert classify_launch_error(err(400, "Capacity", "Out of host capacity")) == "capacity"
    assert classify_launch_error(err(400, "LimitExceeded", "limit exceeded")) == "limit"
    assert classify_launch_error(err(401, "NotAuthenticated", "bad key")) == "auth"
    assert classify_launch_error(err(500, "InternalError", "oops")) == "transient"

def test_limit_error_never_stops():
    err = SimpleNamespace(status=400, code="LimitExceeded", message="limit exceeded")
    action, wait, streak, warned = handle_launch_error(err, 0, False)
    assert action == "warn" and warned is True
    action, wait, streak, warned = handle_launch_error(err, 0, True)
    assert action == "retry" and warned is True

def test_auth_error_warns_once_then_retries():
    err = SimpleNamespace(status=401, code="NotAuthenticated", message="bad key")
    assert handle_launch_error(err, 0, False)[0] == "warn"
    assert handle_launch_error(err, 0, True)[0] == "retry"

def test_rate_limit_uses_capped_backoff():
    err = SimpleNamespace(status=429, code="TooManyRequests", message="slow down")
    assert handle_launch_error(err, 0, False)[1] == 30
    assert handle_launch_error(err, 1, False)[1] == 60
    assert handle_launch_error(err, 5, False)[1] == 120

def test_capacity_uses_short_interval():
    err = SimpleNamespace(status=400, code="Capacity", message="out of host capacity")
    assert handle_launch_error(err, 3, True) == ("retry", 20, 0, True)
```

- [ ] **Step 3: Run the tests and confirm they fail**

Run: `python3 -m pytest tests/test_retry.py -v`
Expected: FAIL with `ImportError`/`NameError` for the new helpers.

- [ ] **Step 4: Implement the four helpers**

In `oracle_sniper.py`, implement exactly the signatures listed in Interfaces. `classify_launch_error` checks 429 first, then `"capacity"` in `f"{err.code} {err.message}".lower()`, then `"limit"` / `LimitExceeded`, then 401/404, else `"transient"`. `handle_launch_error` returns `"warn"` the first time a `"limit"` or `"auth"` error is seen, `"retry"` thereafter, and never returns `"stop"`. Capacity resets `consecutive_429` to 0; 429 increments it; other classes reset it to 0. Waits: 429 → `backoff_delay(n, RETRY_INTERVAL)`, capacity → `RETRY_INTERVAL`, limit/auth → 300, transient → `RETRY_INTERVAL * 2`.

- [ ] **Step 5: Run the tests and confirm they pass**

Run: `python3 -m pytest tests/test_retry.py -v`
Expected: PASS (all 8 tests).

- [ ] **Step 6: Commit**

```bash
git add oracle_sniper.py tests/test_retry.py docs/superpowers/specs/2026-11-29-aggressive-retry-design.md
git commit -m "test: pin retry helpers and never-fail error policy"
```

### Task 2: Rewire `run()` to use the helpers

**Files:**
- Modify: `oracle_sniper.py:275-372`
- Test: `tests/test_retry.py`

**Interfaces:**
- Consumes: all four helpers from Task 1, `NO_RETRY`, `send_email`, `set_github_output`, `wait_until_running`, `public_ip_of`.
- Produces: unchanged external interface — `run()` still returns normally on no capacity, sets `done=true` only on success.

- [ ] **Step 1: Replace the loop**

Rewrite the body of `run()` after `log(f"Region ...")` so that:
- `attempt` increments once per outer loop and selects `next_shape_config(attempt - 1, SHAPE_CONFIGS)` — one launch call per attempt.
- `consecutive_429` and `email_sent` are persistent across attempts; both start at `False`/`0`.
- `oci.exceptions.ServiceError` is passed to `handle_launch_error`; on `"warn"`, call `send_email` with a short subject containing the error class, then sleep the returned wait; never call `fail()` or `set_github_output("done", "true")` on any error path.
- `Exception` during launch is treated as `"transient"` via `handle_launch_error`.
- Success path keeps the existing RUNNING wait, email content, and `set_github_output("done", "true")`.
- The deadline check stays: `if time.time() + wait > deadline: log("No capacity this run ..."); return`.
- Remove the old `limit_hits` block and the `time.sleep(3)` after capacity errors.

- [ ] **Step 2: Run all tests**

Run: `python3 -m pytest tests/test_retry.py -v`
Expected: PASS.

- [ ] **Step 3: Syntax and commit**

Run: `python3 -m py_compile oracle_sniper.py`
Expected: exit 0, no output.

```bash
git add oracle_sniper.py
git commit -m "feat: retry one shape per attempt with capped backoff"
```

### Task 3: Workflow tuning and live verification

**Files:**
- Modify: `.github/workflows/oci-sniper.yml` (cron line only)
- Remote state: repository Variables and Secrets

**Interfaces:**
- Consumes: the pushed code from Tasks 1–2.
- Produces: a live workflow that runs every 5 minutes with `RUN_MINUTES=34`, `RETRY_INTERVAL_SECONDS=20`.

- [ ] **Step 1: Change the cron**

Edit `.github/workflows/oci-sniper.yml` line 11 from `cron: "*/15 * * * *"` to `cron: "*/5 * * * *"`. Keep `timeout-minutes: 35` and the concurrency block unchanged.

- [ ] **Step 2: Set real Variables and remove ignored Secrets**

```bash
gh variable set RUN_MINUTES --body "34" --repo devrezaul/oracle-sniper-private
gh variable set RETRY_INTERVAL_SECONDS --body "20" --repo devrezaul/oracle-sniper-private
gh secret delete RUN_MINUTES --repo devrezaul/oracle-sniper-private
gh secret delete RETRY_INTERVAL_SECONDS --repo devrezaul/oracle-sniper-private
```

Expected: each command exits 0.

- [ ] **Step 3: Verify remote settings**

```bash
gh variable list --repo devrezaul/oracle-sniper-private
```
Expected: includes `OCI_REGION ap-singapore-1`, `RUN_MINUTES 34`, `RETRY_INTERVAL_SECONDS 20`.

- [ ] **Step 4: Commit and push**

```bash
git add .github/workflows/oci-sniper.yml
git commit -m "chore: retry every five minutes"
git push origin main
```

- [ ] **Step 5: Verify live with a short run**

Temporarily set `RUN_MINUTES=2`, trigger `gh workflow run oci-sniper.yml --repo devrezaul/oracle-sniper-private --ref main`, wait for completion, then inspect the log with `gh run view <id> --log`. Expected in the log: alternating `2 OCPU/12 GB` and `1 OCPU/6 GB` attempts, no `ERROR:` line, and no workflow disable step. Restore `RUN_MINUTES=34` afterwards.

- [ ] **Step 6: Confirm a fresh full run exists**

`gh run list --repo devrezaul/oracle-sniper-private --limit 3` should show a completed short verification run and a workflow state of `active` via `gh api repos/devrezaul/oracle-sniper-private/actions/workflows --jq '.workflows[] | [.name,.state] | @tsv'`.
