from agentic_harness.execution.durable import DurableEngine
from agentic_harness.shared.observability import IdentityEvidence


class _Store:
    def __init__(self):
        self.done = set()

    def completed_steps(self, _run_id):
        return set(self.done)

    def checkpoint(self, _run_id, step):
        self.done.add(step)

    def record_attempt(self, *_args):
        return 1

    def mark_dead_letter(self, *_args):
        return None

    def should_skip(self, *_args):
        return False


class _Runner:
    async def run_step(self, _run_id, _step):
        return None


async def test_durable_reloads_and_authorizes_current_authority_per_step():
    versions = iter((1, 2, 3))
    checked = []
    engine = DurableEngine(
        _Runner(),
        _Store(),
        ("one", "two"),
        identity_evidence_provider=lambda _run: IdentityEvidence(
            authority_ref="authority-1",
            authority_version=next(versions),
        ),
        authorize_step=lambda run, step, evidence: checked.append(
            (run, step, evidence.authority_version)
        ),
    )
    await engine.run("run-1")
    assert checked == [("run-1", "one", 2), ("run-1", "two", 3)]
