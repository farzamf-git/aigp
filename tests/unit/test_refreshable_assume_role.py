"""Refreshable assumed-role process tests without AWS access."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta

import pytest

from agentic_harness_delivery.ci.integrations.aws import (
    AssumeRoleHop,
    RefreshableAssumedRoleChain,
    RefreshableAssumedRoleProcess,
    RefreshableAssumedRoleSession,
)
from agentic_harness_testing.aws_shapes import shaped


@shaped("sts")
class _Sts:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.sequence = 0

    def assume_role(self, **request):
        self.calls.append(request)
        self.sequence += 1
        suffix = str(self.sequence)
        return {
            "Credentials": {
                "AccessKeyId": f"access-{suffix}",
                "SecretAccessKey": f"secret-{suffix}",
                "SessionToken": f"token-{suffix}",
                "Expiration": datetime.now(UTC) + timedelta(hours=1),
            }
        }


class _BootstrapSession:
    def __init__(self, sts: _Sts) -> None:
        self.sts = sts
        self.client_calls: list[dict] = []

    def client(self, service_name: str, **kwargs):
        self.client_calls.append({"service_name": service_name, **kwargs})
        return self.sts


def test_refreshable_role_updates_sdk_and_subprocess_credentials() -> None:
    sts = _Sts()
    environment = {
        "AWS_ACCESS_KEY_ID": "bootstrap-access",
        "AWS_REGION": "ap-southeast-1",
    }
    original_session = object()
    installed = {"session": original_session}
    process = RefreshableAssumedRoleProcess(
        role_arn="arn:aws:iam::123456789012:role/consumer-certification",
        region_name="us-west-2",
        session_name="consumer-live-certification",
        session_tags=(("workload", "example-agent"),),
        bootstrap_session=_BootstrapSession(sts),
        environment=environment,
        poll_seconds=3600,
        default_session_setter=lambda session: installed.__setitem__("session", session),
        default_session_getter=lambda: installed["session"],
    )

    session = process.activate()
    try:
        assert installed["session"] is session
        assert environment["AWS_ACCESS_KEY_ID"] == "access-1"
        assert environment["AWS_SESSION_TOKEN"] == "token-1"
        assert environment["AWS_REGION"] == "us-west-2"
        assert sts.calls == [
            {
                "RoleArn": "arn:aws:iam::123456789012:role/consumer-certification",
                "RoleSessionName": "consumer-live-certification",
                "Tags": [{"Key": "workload", "Value": "example-agent"}],
            }
        ]

        process._refresh()
        assert environment["AWS_ACCESS_KEY_ID"] == "access-2"
        assert environment["AWS_SESSION_TOKEN"] == "token-2"
    finally:
        process.close()
    assert installed["session"] is original_session
    assert environment == {
        "AWS_ACCESS_KEY_ID": "bootstrap-access",
        "AWS_REGION": "ap-southeast-1",
    }


def test_refreshable_role_does_not_clobber_process_state_replaced_by_another_owner() -> None:
    sts = _Sts()
    environment: dict[str, str] = {}
    installed = {"session": object()}
    process = RefreshableAssumedRoleProcess(
        role_arn="arn:aws:iam::123456789012:role/consumer-certification",
        region_name="us-west-2",
        session_name="consumer-live-certification",
        bootstrap_session=_BootstrapSession(sts),
        environment=environment,
        poll_seconds=3600,
        default_session_setter=lambda session: installed.__setitem__("session", session),
        default_session_getter=lambda: installed["session"],
    )

    process.activate()
    replacement_session = object()
    environment["AWS_ACCESS_KEY_ID"] = "replacement-access"
    installed["session"] = replacement_session
    process.close()

    assert environment["AWS_ACCESS_KEY_ID"] == "replacement-access"
    assert installed["session"] is replacement_session
    assert "AWS_SECRET_ACCESS_KEY" not in environment
    assert "AWS_SESSION_TOKEN" not in environment


def test_late_refresh_after_close_cannot_reinstall_process_credentials() -> None:
    sts = _Sts()
    environment = {"AWS_ACCESS_KEY_ID": "bootstrap-access"}
    process = RefreshableAssumedRoleProcess(
        role_arn="arn:aws:iam::123456789012:role/consumer-certification",
        region_name="us-west-2",
        session_name="consumer-live-certification",
        bootstrap_session=_BootstrapSession(sts),
        environment=environment,
        poll_seconds=3600,
        default_session_setter=lambda _session: None,
        default_session_getter=lambda: None,
    )

    process.activate()
    process.close()
    process._refresh()

    assert environment == {"AWS_ACCESS_KEY_ID": "bootstrap-access"}


def test_refreshable_explicit_session_never_installs_process_credentials(
    monkeypatch,
) -> None:
    sts = _Sts()
    keys = (
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
        "AWS_REGION",
        "AWS_DEFAULT_REGION",
    )
    for key in keys:
        monkeypatch.setenv(key, f"original-{key.lower()}")

    process = RefreshableAssumedRoleSession(
        role_arn="arn:aws:iam::123456789012:role/consumer-evaluation",
        region_name="us-west-2",
        session_name="consumer-evaluation-owner",
        source_identity="consumer-evaluation-lifecycle",
        session_tags=(("workload", "example-agent"),),
        bootstrap_session=_BootstrapSession(sts),
        poll_seconds=3600,
    )
    session = process.activate()
    try:
        assert session.region_name == "us-west-2"
        assert sts.calls[0]["SourceIdentity"] == "consumer-evaluation-lifecycle"
    finally:
        process.close()

    for key in keys:
        assert os.environ[key] == f"original-{key.lower()}"


def test_refreshable_role_rejects_invalid_identity_inputs() -> None:
    with pytest.raises(ValueError, match="valid IAM role ARN"):
        RefreshableAssumedRoleProcess(
            role_arn="not-an-arn",
            region_name="us-west-2",
            session_name="valid-session",
        )
    with pytest.raises(ValueError, match="session tag keys must be unique"):
        RefreshableAssumedRoleProcess(
            role_arn="arn:aws:iam::123456789012:role/consumer-certification",
            region_name="us-west-2",
            session_name="valid-session",
            session_tags=(("workload", "one"), ("workload", "two")),
        )


def test_refreshable_role_chain_downscopes_before_attributed_final_hop() -> None:
    bootstrap = object()
    bridge_session = object()
    owner_session = object()
    calls: list[dict] = []
    processes = []

    class _Process:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.closed = False
            calls.append(kwargs)
            processes.append(self)

        def activate(self):
            return bridge_session if len(processes) == 1 else owner_session

        def close(self):
            self.closed = True

    chain = RefreshableAssumedRoleChain(
        hops=(
            AssumeRoleHop(
                role_arn="arn:aws:iam::123456789012:role/evaluation-operator",
                session_name="evaluation-operator",
            ),
            AssumeRoleHop(
                role_arn="arn:aws:iam::123456789012:role/evaluation-runner",
                session_name="evaluation-owner",
                source_identity="consumer-evaluation-lifecycle",
                session_tags=(("workload", "example-agent"),),
            ),
        ),
        region_name="us-west-2",
        bootstrap_session=bootstrap,
        process_factory=_Process,
    )

    assert chain.activate() is owner_session
    assert chain.activate() is owner_session
    assert calls[0]["bootstrap_session"] is bootstrap
    assert calls[0]["source_identity"] is None
    assert calls[0]["session_tags"] == ()
    assert calls[1]["bootstrap_session"] is bridge_session
    assert calls[1]["source_identity"] == "consumer-evaluation-lifecycle"
    assert calls[1]["session_tags"] == (("workload", "example-agent"),)

    chain.close()
    chain.close()

    assert processes[0].closed is True
    assert processes[1].closed is True


def test_refreshable_role_chain_closes_prior_hops_when_activation_fails() -> None:
    processes = []

    class _Process:
        def __init__(self, **_kwargs):
            self.closed = False
            processes.append(self)

        def activate(self):
            if len(processes) == 2:
                raise RuntimeError("final role denied")
            return object()

        def close(self):
            self.closed = True

    chain = RefreshableAssumedRoleChain(
        hops=(
            AssumeRoleHop(
                role_arn="arn:aws:iam::123456789012:role/evaluation-operator",
                session_name="evaluation-operator",
            ),
            AssumeRoleHop(
                role_arn="arn:aws:iam::123456789012:role/evaluation-runner",
                session_name="evaluation-owner",
            ),
        ),
        region_name="us-west-2",
        bootstrap_session=object(),
        process_factory=_Process,
    )

    with pytest.raises(RuntimeError, match="final role denied"):
        chain.activate()

    assert [process.closed for process in processes] == [True, True]
