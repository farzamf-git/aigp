# AIGP AIGP Delivery SDK

Install the exact matching Runtime and Delivery release:

```bash
uv add "aigp-agentic-harness-delivery==<approved-version>"
```

It contains reusable AWS-native:

- deployment planning, lifecycle, ownership, rollback, and teardown;
- least-privilege IAM manifests, simulation, and validation;
- deterministic CI profiles, evidence, evaluation gates, and supply-chain
  controls; and
- governed CD promotion, verification, observation, and rollback.

```python
from agentic_harness_delivery.deployment import DeploymentPlan
from agentic_harness_delivery.iam import IamProfile, load_packaged_iam_manifest
from agentic_harness_delivery.ci import CIProfile
from agentic_harness_delivery.ci.integrations.aws import (
    AssumeRoleHop,
    RefreshableAssumedRoleChain,
)
from agentic_harness_delivery.cd import PromotionCoordinator

# Compose the packaged, application-neutral requirements with an optional
# consumer-owned role/source extension.
iam_manifest = load_packaged_iam_manifest(application_extension_path)

# Enterprise bootstrap sessions can downscope through a constrained bridge
# before creating an attributed workload-owner session.
owner_chain = RefreshableAssumedRoleChain(
    region_name="us-west-2",
    hops=(
        AssumeRoleHop(
            role_arn="arn:aws:iam::123456789012:role/lifecycle-operator",
            session_name="lifecycle-operator",
        ),
        AssumeRoleHop(
            role_arn="arn:aws:iam::123456789012:role/resource-owner",
            session_name="resource-owner",
            source_identity="application-lifecycle",
            session_tags=(("workload", "example"),),
        ),
    ),
)
```

The package metadata pins the exact matching Runtime SDK release.

CloudFormation teardown keeps its approved child inventory immutable while
performing a bounded retry of transient AWS endpoint failures. Consumer
adapters may also resume a partially completed ElastiCache teardown with
`capture_elasticache_ownership(..., missing_ok=True)`; strict ownership capture
remains the default. Stack-specific pre-cleanup adapters can use
`CloudFormationDeployer.stack_outputs(..., missing_ok=True)` when a previous
approved attempt may already have removed that stack; all deployment and
wiring lookups remain strict unless they opt in explicitly.

Consumer IAM manifest extensions may use the bounded
`arn:aws:iam::{account_id}:...` trust-principal placeholder. Catalog audit
resolves it only from the concrete IAM principal ARN; other placeholders and
principal-shape drift remain mismatches.
