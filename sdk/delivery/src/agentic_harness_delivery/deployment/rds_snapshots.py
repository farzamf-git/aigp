"""Exact-resource cleanup for RDS snapshots created by stack deletion.

CloudFormation's ``DeletionPolicy: Snapshot`` creates a manual DB snapshot only
after stack deletion starts. A safe hard teardown therefore records the exact
manual snapshots that already exist for each stack-owned DB instance, waits for
the stack to be confirmed absent, and deletes only the single newly-created
snapshot whose copied tags prove ownership.

All AWS clients are created lazily. Callers may inject clients for testing.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from agentic_harness_delivery.deployment.console import StepError

_SNAPSHOT_WAITER_CONFIG = {"Delay": 15, "MaxAttempts": 80}


@dataclass(frozen=True)
class RdsSnapshotBaseline:
    """Pre-delete snapshot inventory for one exact CloudFormation DB resource."""

    stack_name: str
    logical_resource_id: str
    db_instance_identifier: str
    snapshot_identifiers: frozenset[str]
    required_tags: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class RdsSnapshotCleanupPlan:
    """Stack resources plus RDS baselines captured before destructive work."""

    stack_name: str
    stack_resources: tuple[dict, ...]
    baselines: tuple[RdsSnapshotBaseline, ...]


def _client(service: str, region: str):
    import boto3

    return boto3.client(service, region_name=region)


def _manual_snapshots(rds_client: Any, db_instance_identifier: str) -> dict[str, dict]:
    """Return manual snapshots for one exact source DB identifier."""
    snapshots: dict[str, dict] = {}
    paginator = rds_client.get_paginator("describe_db_snapshots")
    pages = paginator.paginate(
        DBInstanceIdentifier=db_instance_identifier,
        SnapshotType="manual",
    )
    for page in pages:
        for snapshot in page.get("DBSnapshots", ()):
            source = snapshot.get("DBInstanceIdentifier")
            if source != db_instance_identifier:
                raise StepError(
                    "RDS returned a snapshot outside the exact DB filter",
                    f"expected source '{db_instance_identifier}', received '{source}'",
                )
            snapshot_id = snapshot.get("DBSnapshotIdentifier")
            if snapshot_id:
                snapshots[snapshot_id] = snapshot
    return snapshots


def capture_stack_rds_snapshot_cleanup_plan(
    stack_name: str,
    region: str,
    *,
    required_snapshot_tags: Mapping[str, str],
    cloudformation_client: Any | None = None,
    rds_client: Any | None = None,
) -> RdsSnapshotCleanupPlan:
    """Capture stack resources and exact pre-delete RDS snapshot inventories."""
    from botocore.exceptions import ClientError

    if not stack_name:
        raise ValueError("stack_name must not be empty")
    if not required_snapshot_tags:
        raise ValueError("required_snapshot_tags must not be empty")
    cloudformation = cloudformation_client or _client("cloudformation", region)
    resources: list[dict] = []
    try:
        paginator = cloudformation.get_paginator("list_stack_resources")
        for page in paginator.paginate(StackName=stack_name):
            resources.extend(page.get("StackResourceSummaries", ()))
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ValidationError":
            return RdsSnapshotCleanupPlan(stack_name, (), ())
        raise

    required_tags = tuple(
        sorted((str(key), str(value)) for key, value in required_snapshot_tags.items())
    )
    rds_resources = [
        resource for resource in resources if resource.get("ResourceType") == "AWS::RDS::DBInstance"
    ]
    rds = (rds_client or _client("rds", region)) if rds_resources else None
    baselines: list[RdsSnapshotBaseline] = []
    for resource in rds_resources:
        db_identifier = resource.get("PhysicalResourceId")
        logical_id = resource.get("LogicalResourceId")
        if not db_identifier or not logical_id:
            raise StepError(
                f"cannot safely inventory RDS snapshots for stack '{stack_name}'",
                "an RDS stack resource is missing its physical or logical identifier",
            )
        existing = _manual_snapshots(rds, db_identifier)
        baselines.append(
            RdsSnapshotBaseline(
                stack_name=stack_name,
                logical_resource_id=logical_id,
                db_instance_identifier=db_identifier,
                snapshot_identifiers=frozenset(existing),
                required_tags=required_tags,
            )
        )
    return RdsSnapshotCleanupPlan(
        stack_name=stack_name,
        stack_resources=tuple(resources),
        baselines=tuple(baselines),
    )


def capture_stack_rds_snapshot_baselines(
    stack_name: str,
    region: str,
    *,
    required_snapshot_tags: Mapping[str, str],
    cloudformation_client: Any | None = None,
    rds_client: Any | None = None,
) -> tuple[RdsSnapshotBaseline, ...]:
    """Capture exact pre-delete manual snapshots for stack-owned DB instances."""
    return capture_stack_rds_snapshot_cleanup_plan(
        stack_name,
        region,
        required_snapshot_tags=required_snapshot_tags,
        cloudformation_client=cloudformation_client,
        rds_client=rds_client,
    ).baselines


def confirm_stack_deleted(
    stack_name: str,
    region: str,
    *,
    cloudformation_client: Any | None = None,
) -> None:
    """Fail closed unless CloudFormation confirms the exact stack is absent."""
    from botocore.exceptions import ClientError

    cloudformation = cloudformation_client or _client("cloudformation", region)
    try:
        response = cloudformation.describe_stacks(StackName=stack_name)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ValidationError":
            return
        raise
    if response.get("Stacks"):
        status = response["Stacks"][0].get("StackStatus", "unknown")
        raise StepError(
            f"CloudFormation stack '{stack_name}' is not deleted",
            f"current status is {status}; retained RDS snapshots were not touched",
        )


def _snapshot_tags(rds_client: Any, snapshot: Mapping[str, Any]) -> dict[str, str]:
    arn = snapshot.get("DBSnapshotArn")
    if not arn:
        raise StepError(
            "cannot verify RDS snapshot ownership",
            "the candidate snapshot response did not include DBSnapshotArn",
        )
    response = rds_client.list_tags_for_resource(ResourceName=arn)
    return {
        str(tag["Key"]): str(tag.get("Value", ""))
        for tag in response.get("TagList", ())
        if tag.get("Key")
    }


def _verify_owned_snapshot(
    rds_client: Any,
    baseline: RdsSnapshotBaseline,
    snapshot: Mapping[str, Any],
) -> None:
    snapshot_id = snapshot.get("DBSnapshotIdentifier", "<unknown>")
    if snapshot.get("DBInstanceIdentifier") != baseline.db_instance_identifier:
        raise StepError(
            f"refusing to delete RDS snapshot '{snapshot_id}'",
            "its source DB does not match the exact CloudFormation resource",
        )
    actual_tags = _snapshot_tags(rds_client, snapshot)
    missing = {key: value for key, value in baseline.required_tags if actual_tags.get(key) != value}
    if missing:
        # RDS can return a CloudFormation final snapshot without copied tags
        # even when CopyTagsToSnapshot is enabled. Accept that service edge
        # case only when all tags are absent and the candidate also matches the
        # exact CloudFormation stack + logical-resource naming convention. The
        # caller has already proven that it is the sole new snapshot for the
        # exact source DB and that the stack is deleted.
        cloudformation_prefix = (
            f"{baseline.stack_name}-snapshot-{baseline.logical_resource_id.lower()}-"
        )
        if not actual_tags and str(snapshot_id).startswith(cloudformation_prefix):
            return
        expected = ", ".join(f"{key}={value}" for key, value in sorted(missing.items()))
        raise StepError(
            f"refusing to delete RDS snapshot '{snapshot_id}'",
            f"copied ownership tags did not match: {expected}",
        )


def delete_new_owned_stack_snapshots(
    baselines: tuple[RdsSnapshotBaseline, ...],
    region: str,
    *,
    rds_client: Any | None = None,
    discovery_attempts: int = 12,
    discovery_delay_seconds: float = 5,
) -> list[str]:
    """Delete only newly-created, unambiguously owned stack snapshots.

    Exactly one new manual snapshot must exist for each baseline. Zero snapshots
    means the CloudFormation final snapshot cannot yet be proven; more than one
    is ambiguous and is never resolved by guessing.
    """
    from botocore.exceptions import WaiterError

    if discovery_attempts < 1:
        raise ValueError("discovery_attempts must be at least one")
    rds = rds_client or _client("rds", region)
    candidates: list[tuple[RdsSnapshotBaseline, dict]] = []

    for baseline in baselines:
        new_snapshots: dict[str, dict] = {}
        for attempt in range(discovery_attempts):
            current = _manual_snapshots(rds, baseline.db_instance_identifier)
            new_ids = set(current).difference(baseline.snapshot_identifiers)
            new_snapshots = {snapshot_id: current[snapshot_id] for snapshot_id in new_ids}
            if new_snapshots or attempt + 1 == discovery_attempts:
                break
            time.sleep(discovery_delay_seconds)
        if len(new_snapshots) != 1:
            raise StepError(
                f"cannot safely identify the CloudFormation snapshot for "
                f"'{baseline.db_instance_identifier}'",
                f"expected one new manual snapshot, found {len(new_snapshots)}; "
                "no candidate was deleted",
            )
        snapshot = next(iter(new_snapshots.values()))
        _verify_owned_snapshot(rds, baseline, snapshot)
        candidates.append((baseline, snapshot))

    removed: list[str] = []
    for baseline, snapshot in candidates:
        snapshot_id = snapshot["DBSnapshotIdentifier"]
        try:
            rds.get_waiter("db_snapshot_available").wait(
                DBSnapshotIdentifier=snapshot_id,
                WaiterConfig=_SNAPSHOT_WAITER_CONFIG,
            )
        except WaiterError as exc:
            raise StepError(
                f"RDS snapshot '{snapshot_id}' did not become available",
                "the snapshot was not deleted; inspect RDS and rerun hard teardown",
            ) from exc

        refreshed = rds.describe_db_snapshots(DBSnapshotIdentifier=snapshot_id).get(
            "DBSnapshots", ()
        )
        if len(refreshed) != 1:
            raise StepError(
                f"cannot re-verify RDS snapshot '{snapshot_id}'",
                f"expected one exact snapshot response, received {len(refreshed)}",
            )
        _verify_owned_snapshot(rds, baseline, refreshed[0])
        rds.delete_db_snapshot(DBSnapshotIdentifier=snapshot_id)
        try:
            rds.get_waiter("db_snapshot_deleted").wait(
                DBSnapshotIdentifier=snapshot_id,
                WaiterConfig=_SNAPSHOT_WAITER_CONFIG,
            )
        except WaiterError as exc:
            raise StepError(
                f"RDS snapshot '{snapshot_id}' deletion did not complete",
                "do not schedule its KMS key for deletion; inspect RDS and retry",
            ) from exc
        removed.append(f"RDS CloudFormation snapshot '{snapshot_id}'")
    return removed
