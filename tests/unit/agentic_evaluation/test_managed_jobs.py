"""Tests for the Evaluation-owned asynchronous managed-job lifecycle."""

import pytest

from agentic_harness.governance.evaluation import JobFailed, JobTimeout, run_job_to_completion


def test_job_polls_until_success() -> None:
    statuses = iter(["InProgress", "InProgress", "Completed"])
    polls = {"count": 0}

    def poll(job_id: str) -> dict[str, str]:
        polls["count"] += 1
        return {"jobId": job_id, "status": next(statuses)}

    result = run_job_to_completion(
        launch=lambda: "job-1",
        poll=poll,
        status_of=lambda response: response["status"],
        poll_interval_s=0,
        sleep=lambda _seconds: None,
    )

    assert result["status"] == "Completed"
    assert polls["count"] == 3


def test_job_raises_on_failure_state() -> None:
    with pytest.raises(JobFailed) as exc_info:
        run_job_to_completion(
            launch=lambda: "job-2",
            poll=lambda _job_id: {
                "status": "Failed",
                "failureMessage": "bad dataset",
            },
            status_of=lambda response: response["status"],
            sleep=lambda _seconds: None,
        )

    assert exc_info.value.status == "failed"
    assert "bad dataset" in str(exc_info.value)


def test_job_times_out_after_max_attempts() -> None:
    with pytest.raises(JobTimeout):
        run_job_to_completion(
            launch=lambda: "job-3",
            poll=lambda _job_id: {"status": "InProgress"},
            status_of=lambda response: response["status"],
            max_attempts=3,
            poll_interval_s=0,
            sleep=lambda _seconds: None,
        )


def test_custom_terminal_states_support_managed_provider_lifecycles() -> None:
    result = run_job_to_completion(
        launch=lambda: "configuration-1",
        poll=lambda _job_id: {"status": "ACTIVE"},
        status_of=lambda response: response["status"],
        success_states={"active"},
        failure_states={"create_failed"},
        sleep=lambda _seconds: None,
    )

    assert result["status"] == "ACTIVE"
