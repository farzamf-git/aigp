"""Step Functions Standard backend for the Executor actions (plan WP EXE-9, gap 62 partial).

List runs = ``ListExecutions``, Retry = ``RedriveExecution`` (the same execution ARN restarts at
its failed state, so review tasks bound to the run stay valid), Cancel = ``StopExecution``. The
client is injected (a boto3 ``stepfunctions`` client built with connect and read timeouts), so
this module imports no AWS SDK. Every run must belong to the configured state machine; any other
ARN is refused before a call (fail closed).
"""

from __future__ import annotations

from agentic_harness.execution.durable.errors import DurableValidationError
from agentic_harness.execution.durable.operations import RunState, RunSummary

_STATES = {
    "RUNNING": RunState.RUNNING,
    "SUCCEEDED": RunState.SUCCEEDED,
    "FAILED": RunState.FAILED,
    "TIMED_OUT": RunState.TIMED_OUT,
    "ABORTED": RunState.CANCELLED,
    "PENDING_REDRIVE": RunState.PENDING_REDRIVE,
}


def _state(value: str) -> RunState:
    if value not in _STATES:
        raise DurableValidationError(f"unknown Step Functions status {value!r}")
    return _STATES[value]


class StepFunctionsRunBackend:
    def __init__(self, client, state_machine_arn: str) -> None:
        if ":stateMachine:" not in state_machine_arn:
            raise DurableValidationError("a Step Functions state machine ARN is required")
        self._client, self._machine = client, state_machine_arn
        self._prefix = state_machine_arn.replace(":stateMachine:", ":execution:", 1) + ":"

    def _owned(self, run_ref: str) -> str:
        name = run_ref.removeprefix(self._prefix)
        if name == run_ref or not name or ":" in name:
            raise DurableValidationError("run does not belong to the configured state machine")
        return name

    def list_runs(self, *, limit: int) -> tuple[RunSummary, ...]:
        if not 1 <= limit <= 1000:
            raise DurableValidationError("limit must be 1 to 1000")
        page = self._client.list_executions(stateMachineArn=self._machine, maxResults=limit)
        return tuple(RunSummary(item["executionArn"], item["name"], _state(item["status"]))
                     for item in page["executions"] if item["executionArn"].startswith(self._prefix))

    def describe(self, run_ref: str) -> RunSummary:
        name = self._owned(run_ref)
        return RunSummary(run_ref, name, _state(self._client.describe_execution(executionArn=run_ref)["status"]))

    def retry(self, run_ref: str, *, client_token: str) -> RunState:
        self._owned(run_ref)
        self._client.redrive_execution(executionArn=run_ref, clientToken=client_token)
        return RunState.RUNNING

    def cancel(self, run_ref: str, *, cause: str) -> RunState:
        self._owned(run_ref)
        self._client.stop_execution(executionArn=run_ref, error="AIGP.ExecutorCancel", cause=cause[:32768])
        return RunState.CANCELLED


__all__ = ["StepFunctionsRunBackend"]
