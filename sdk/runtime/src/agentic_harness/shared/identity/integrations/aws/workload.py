"""Resolve the current AWS caller into a stable workload identity."""

from __future__ import annotations

from agentic_harness.shared.identity.actors.models import WorkloadIdentity, WorkloadKind
from agentic_harness.shared.identity.integrations.aws.clients import AwsClientOptions


class AwsWorkloadResolver:
    def __init__(
        self,
        *,
        sts_client=None,
        kind: WorkloadKind = WorkloadKind.IAM,
        aws_options: AwsClientOptions | None = None,
        session=None,
    ) -> None:
        if sts_client is None:
            sts_client = (aws_options or AwsClientOptions()).client("sts", session=session)
        self._sts = sts_client
        self._kind = kind

    def resolve(
        self, *, environment: str | None = None, region: str | None = None
    ) -> WorkloadIdentity:
        response = self._sts.get_caller_identity()
        arn = response["Arn"]
        stable_arn = arn
        marker = ":assumed-role/"
        if marker in arn:
            prefix, role_and_session = arn.split(marker, 1)
            role_name = role_and_session.split("/", 1)[0]
            account_id = prefix.rsplit(":", 1)[-1]
            partition = prefix.split(":", 2)[1]
            stable_arn = f"arn:{partition}:iam::{account_id}:role/{role_name}"
        return WorkloadIdentity(
            workload_id=stable_arn,
            kind=self._kind,
            role_arn=stable_arn,
            account_id=response.get("Account"),
            region=region,
            environment=environment,
        )
