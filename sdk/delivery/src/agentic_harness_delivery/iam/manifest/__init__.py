"""Canonical IAM requirement inventory and application-extension compiler."""

from agentic_harness_delivery.iam.manifest.compiler import (
    audit_role_catalog,
    compiled_manifest_document,
)
from agentic_harness_delivery.iam.manifest.loader import (
    load_iam_manifest,
    load_packaged_iam_manifest,
)
from agentic_harness_delivery.iam.manifest.models import (
    IamManifest,
    IamPermissionRequirement,
    IamRoleInventoryEntry,
    IamRoleSource,
)
from agentic_harness_delivery.iam.manifest.run_time import (
    IamRunTimePermission,
    RunTimeNeed,
    load_run_time_permissions,
    run_time_needs,
)

__all__ = [
    "IamManifest",
    "IamPermissionRequirement",
    "IamRoleInventoryEntry",
    "IamRoleSource",
    "IamRunTimePermission",
    "RunTimeNeed",
    "audit_role_catalog",
    "compiled_manifest_document",
    "load_iam_manifest",
    "load_packaged_iam_manifest",
    "load_run_time_permissions",
    "run_time_needs",
]
