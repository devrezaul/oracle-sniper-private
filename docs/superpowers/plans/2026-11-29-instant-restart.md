# Instant Restart Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the sniper start its next run immediately when the current full job finishes without an instance, while keeping cron as a fallback.

**Architecture:** Add one guarded step to the existing GitHub Actions workflow that self-dispatches `workflow_dispatch` using the built-in `GITHUB_TOKEN`. The new run queues behind the active one via the existing concurrency group and starts as soon as it completes. The Python launcher is unchanged.

**Tech Stack:** GitHub Actions YAML, `gh` CLI, pytest (text-level workflow assertions).

**Spec:** `docs/superpowers/specs/2026-11-29-instant-restart-design.md`

## Global Constraints
- `if: steps.snipe.outputs.done != 'true'` — only a run without a created instance may dispatch another.
- `continue-on-error: true` on the dispatch step; a failed dispatch must not turn the run red.
- `GH_TOKEN: ${{ github.token }}`; no new secrets or PATs.
- Keep `schedule: */5`, `concurrency.group: oci-sniper`, `cancel-in-progress: false`, `timeout-minutes: 35`, and the "Disable this workflow (instance obtained)" step unchanged.
- Keep `RUN_MINUTES=34` and `RETRY_INTERVAL_SECONDS=20` as repository Variables at the end of verification.
- Do not change `oracle_sniper.py`.

## Review Focus
1. Success must never dispatch another run — pinned in Task 1 by asserting the dispatch step is guarded by `steps.snipe.outputs.done != 'true'`.
2. No-capacity completion must dispatch a follow-up — pinned in Task 2 by the live run showing a new run starting without a cron tick.
3. Dispatch failure must not fail the run — pinned in Task 1 by asserting `continue-on-error: true` on the dispatch step.
4. Runs must never overlap — pinned in Task 1 by asserting the concurrency block is unchanged.
5. Cron fallback must remain — pinned in Task 1 by asserting `cron: "*/5 * * * *"` is still present.

---

### Task 1: Guarded self-dispatch step

**Files:**
- Modify: `.github/workflows/oci-sniper.yml`
- Create: `tests/test_workflow.py`
- Commit: `docs/superpowers/specs/2026-11-29-instant-restart-design.md`

**Interfaces:**
- Consumes: `steps.snipe.outputs.done` from the existing "Try to launch instance" step (`id: snipe`), and `permissions.actions: write` already in the workflow.
- Produces: a step named "Queue next run (no instance yet)" that runs `gh workflow run oci-sniper.yml --repo "${{ github.repository }}" --ref main`.

- [ ] **Step 1: Write the failing test**

Create `tests/test_workflow.py` that reads `.github/workflows/oci-sniper.yml` as text (no YAML dependency) and asserts:
- the string `name: Queue next run (no instance yet)` is present;
- within that step's block (up to the next `      - name:` or end of file), the strings `if: steps.snipe.outputs.done != 'true'`, `continue-on-error: true`, `GH_TOKEN: ${{ github.token }}`, and `gh workflow run oci-sniper.yml` are present;
- `cron: "*/5 * * * *"`, `group: oci-sniper`, `cancel-in-progress: false`, `timeout-minutes: 35`, and `name: Disable this workflow (instance obtained)` are still present.

- [ ] **Step 2: Run the test and confirm it fails**

Run: `/tmp/opencode/oci-sniper-venv/bin/python -m pytest tests/test_workflow.py -v`
Expected: FAIL because "Queue next run (no instance yet)" is absent.

- [ ] **Step 3: Add the workflow step**

Insert the new step in `.github/workflows/oci-sniper.yml` after "Try to launch instance" and before "Disable this workflow (instance obtained)":

```yaml
      - name: Queue next run (no instance yet)
        if: steps.snipe.outputs.done != 'true'
        continue-on-error: true
        env:
          GH_TOKEN: ${{ github.token }}
        run: gh workflow run oci-sniper.yml --repo "${{ github.repository }}" --ref main
```

- [ ] **Step 4: Run the test and confirm it passes**

Run: `/tmp/opencode/oci-sniper-venv/bin/python -m pytest tests/test_workflow.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add .github/workflows/oci-sniper.yml tests/test_workflow.py docs/superpowers/specs/2026-11-29-instant-restart-design.md
git commit -m "feat: queue the next sniper run when no instance was created"
```

### Task 2: Push and verify instant restart live

**Files:** none (remote Actions state only)

**Interfaces:**
- Consumes: the pushed workflow from Task 1 and the existing `RUN_MINUTES` Variable.
- Produces: evidence that a completed no-capacity run is followed by a new run within ~2 minutes, and `RUN_MINUTES=34` restored.

- [ ] **Step 1: Push the commit**

Run: `git push origin main`
Expected: `main -> main` succeeds.

- [ ] **Step 2: Confirm GitHub has the new step**

Run: `gh api repos/devrezaul/oracle-sniper-private/contents/.github/workflows/oci-sniper.yml --jq '.content' | base64 -d | grep -A 5 'Queue next run'`
Expected: the guarded step with `gh workflow run` is visible.

- [ ] **Step 3: Set a short test window and trigger a run**

```bash
gh variable set RUN_MINUTES --body "1" --repo devrezaul/oracle-sniper-private
gh workflow run oci-sniper.yml --repo devrezaul/oracle-sniper-private --ref main
```

- [ ] **Step 4: Wait for completion and check for the follow-up run**

Watch the triggered run to completion, then run `gh run list --repo devrezaul/oracle-sniper-private --limit 5`.
Expected: the triggered run is `completed`, and a newer run with event `workflow_dispatch` was created within ~2 minutes of the first run's completion.

- [ ] **Step 5: Stop the test chain and restore settings**

Cancel any in-progress or queued runs, then:

```bash
gh variable set RUN_MINUTES --body "34" --repo devrezaul/oracle-sniper-private
gh variable list --repo devrezaul/oracle-sniper-private
gh api repos/devrezaul/oracle-sniper-private/actions/workflows --jq '.workflows[] | [.name,.state] | @tsv'
```

Expected: `RUN_MINUTES 34`, `RETRY_INTERVAL_SECONDS 20`, `OCI_REGION ap-singapore-1`; workflow state `active`.

- [ ] **Step 6: Final test suite and tree check**

```bash
/tmp/opencode/oci-sniper-venv/bin/python -m pytest -v
git status -sb
```

Expected: all tests pass and `main...origin/main` is clean.
