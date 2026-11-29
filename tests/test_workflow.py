from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[1] / ".github/workflows/oci-sniper.yml"
QUEUE_STEP = "      - name: Queue next run (no instance yet)"


def workflow_text():
    return WORKFLOW.read_text(encoding="utf-8")


def queue_step_block():
    text = workflow_text()
    assert QUEUE_STEP in text, "missing 'Queue next run' step"
    start = text.index(QUEUE_STEP) + len(QUEUE_STEP)
    rest = text[start:]
    end = rest.find("\n      - name:")
    return rest if end == -1 else rest[:end]


def test_queue_next_run_step_is_guarded_and_tolerates_dispatch_failure():
    block = queue_step_block()

    assert "if: steps.snipe.outputs.done != 'true'" in block
    assert "continue-on-error: true" in block
    assert "GH_TOKEN: ${{ github.token }}" in block
    assert 'gh workflow run oci-sniper.yml --repo "${{ github.repository }}" --ref main' in block


def test_existing_workflow_controls_are_unchanged():
    text = workflow_text()

    assert 'cron: "*/5 * * * *"' in text
    assert "group: oci-sniper" in text
    assert "cancel-in-progress: false" in text
    assert "timeout-minutes: 35" in text
    assert "name: Disable this workflow (instance obtained)" in text
