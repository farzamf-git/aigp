from agentic_harness.execution.orchestration import (
    PhaseGraph,
    SequentialExecutor,
    Step,
    StepExecutionContext,
)


class _Runner:
    def __init__(self):
        self.calls = []

    async def run_step(self, step_id):
        self.calls.append(step_id)


async def test_orchestration_authorizes_each_dispatched_graph_edge():
    context = StepExecutionContext(
        authority_ref="authority-1",
        authority_version=2,
        actor_binding_ref="binding-1",
    )
    authorized = []
    runner = _Runner()
    await SequentialExecutor(
        PhaseGraph(
            [
                Step("one", "one", lambda _record: True),
                Step("check", "check", lambda _record: True, terminal=True),
            ]
        ),
        runner,
        authorize_step=lambda step, supplied: authorized.append((step, supplied)),
        context=context,
    ).run()
    assert [step for step, _ in authorized] == runner.calls
    assert all(supplied == context for _, supplied in authorized)
