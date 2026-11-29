from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[1] / ".github/workflows/oci-sniper.yml"
QUEUE_STEP = "      - name: Queue next run (no instance yet)"
DISABLE_STEP = "      - name: Disable this workflow (instance obtained)"


def workflow_text():
    return WORKFLOW.read_text(encoding="utf-8")


def step_block(marker):
    text = workflow_text()
    assert marker in text, f"missing step: {marker.strip()}"
    start = text.index(marker) + len(marker)
    rest = text[start:]
    end = rest.find("\n      - name:")
    return rest if end == -1 else rest[:end]


def test_queue_next_run_step_is_guarded_and_tolerates_dispatch_failure():
    block = step_block(QUEUE_STEP)

    assert "if: ${{ !cancelled() && steps.snipe.outputs.done != 'true' }}" in block
    assert "continue-on-error: true" in block
    assert "GH_TOKEN: ${{ github.token }}" in block
    assert 'gh workflow run oci-sniper.yml --repo "${{ github.repository }}" --ref main' in block


def test_snipe_output_and_dispatch_permission_are_pinned():
    text = workflow_text()

    assert "      - name: Try to launch instance\n        id: snipe\n" in text
    assert "  actions: write" in text
    assert "if: steps.snipe.outputs.done == 'true'" in step_block(DISABLE_STEP)


def test_existing_workflow_controls_are_unchanged():
    text = workflow_text()

    assert 'cron: "*/5 * * * *"' in text
    assert "group: oci-sniper" in text
    assert "cancel-in-progress: false" in text
    assert "timeout-minutes: 35" in text
    assert DISABLE_STEP in text
    assert text.index(QUEUE_STEP) < text.index(DISABLE_STEP)
