"""Independent approval-scope validation at the execution boundary."""

from datetime import datetime

from agentic_harness_delivery.deployment.console import StepError
from agentic_harness_delivery.deployment.contracts import DeploymentPlan, TeardownPlan
from agentic_harness_delivery.deployment.integrations.ports import (
    AuthorizationContext,
    ChangeApprovalEvidence,
)


def validate_approval_scope(
    plan: DeploymentPlan | TeardownPlan,
    digest: str,
    context: AuthorizationContext,
    approval: ChangeApprovalEvidence,
    *,
    now: datetime,
) -> None:
    """Do not delegate invariant equality or expiry-at-use to an approval adapter."""
    if (
        not isinstance(approval, ChangeApprovalEvidence)
        or approval.plan_digest != digest
        or approval.application_id != plan.application_id
        or approval.account_id != context.account_id
        or approval.environment != context.environment
        or approval.change_ref != context.change_ref
        or approval.executor_principal_arn != context.principal_arn
        or approval.resource_ids
        != tuple(dict.fromkeys(step.resource.resource_id for step in plan.steps))
        or not approval.approved_at <= now < approval.expires_at
        or context.principal_arn.split(":", 5)[4] != context.account_id
    ):
        raise StepError(
            "approval scope or validity does not match deployment execution",
            "obtain approval for this exact plan, target, executor, and resource scope",
        )


__all__ = ["validate_approval_scope"]
