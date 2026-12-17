"""Validate a Control bundle and its catalog before Enforce.

Format, allowed Region and existence (through a read-only lookup port) for
every ARN the bundle or its catalog names, plus the catalog rules: model
destinations and tags, the evaluation set, spoke MCP scope, interceptor code
hashes, identity, sinks, the hub key and storage rules and each model's limits
(model-limits.yaml, DR32: the hub's max_tokens within every route's floor and
output maximum). Any finding refuses
Enforce. A lookup that fails raises; an unknown resource is never "absent".
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Protocol

from pydantic import Field

from agentic_harness.core.control_bundle import CallContextField, ControlBundle
from agentic_harness.core.control_catalog import (
    ARN_PATTERN,
    CatalogLevel,
    CiGate,
    ControlCatalog,
)
from agentic_harness.core.refusals import RefusalCode
from agentic_harness.shared.contracts import ImmutableSchema

_ARN = re.compile(ARN_PATTERN)
USE_CASE_TAG = "aigp:use-case"
LOB_TAG = "aigp:lob"
# A custom interceptor serves AIGP's request and response functions (reserved 8 each in
# shared-interceptors.yaml), so it reserves at least their sum or throttles every call (I5).
MIN_INTERCEPTOR_CONCURRENCY = 16
# The one per-model limits file (value-owners.yaml model-answer-floor); build_bundle.py ships it here for the Lambda,
# which has no infra/ folder above the package.
_BUNDLED_MODEL_LIMITS = Path(__file__).resolve().with_name("model-limits.yaml")
MODEL_LIMITS_FILE = (_BUNDLED_MODEL_LIMITS if _BUNDLED_MODEL_LIMITS.is_file()
                     else Path(__file__).resolve().parents[3] / "infra/config/model-limits.yaml")


class ModelLimitRefused(ValueError):
    """A hub names a model without limits in model-limits.yaml, or its model_request.max_tokens is outside them."""


def require_model_limits(model_ids: Iterable[str], max_tokens: int | None, limits_file: Path = MODEL_LIMITS_FILE) -> None:
    """DR32: every hub model has limits, and model_request.max_tokens is within each one's floor and output maximum
    (thinking counts toward max_tokens, so a low cap truncates the agent's JSON answer). The one implementation:
    use_case_kit hub-publish and the Console's catalog activation both call it."""
    import yaml

    limits = yaml.safe_load(limits_file.read_text(encoding="utf-8"))["models"]
    for model in model_ids:
        family = model.rsplit(".", 1)[-1]  # the hub owns the IDs; the limits file keys the family only
        if family not in limits:
            raise ModelLimitRefused(f"{model} has no limits in {limits_file.name}; add it with its sources first")
        low, high = limits[family]["min_max_tokens"], limits[family]["max_output_tokens"]
        if max_tokens is not None and not low <= max_tokens <= high:
            raise ModelLimitRefused(f"model_request.max_tokens {max_tokens} is outside {model}'s {low} to {high} "
                                    f"({limits_file.name}): thinking counts toward max_tokens")


class ResourceFacts(ImmutableSchema):
    """What a read-only lookup observed for one ARN."""

    arn: str
    region: str
    tags: Mapping[str, str] = Field(default_factory=dict)
    destination_arns: tuple[str, ...] = ()
    code_sha256: str | None = None
    reserved_concurrency: int | None = None
    registry_status: str | None = None  # GetRegistryRecord status of a Registry record ARN


class CatalogLookupPort(Protocol):
    def describe(self, arn: str) -> ResourceFacts | None:
        """Return the facts for ``arn``, ``None`` if it does not exist; raise if unknown."""


class CatalogFinding(ImmutableSchema):
    code: RefusalCode = RefusalCode.CONTROL_BUNDLE_INVALID
    path: str
    reason: str


class CatalogRefused(ValueError):
    def __init__(self, findings: tuple[CatalogFinding, ...]):
        self.findings = findings
        super().__init__("; ".join(f"{item.path}: {item.reason}" for item in findings))


def _region(arn: str) -> str:
    return arn.split(":", 4)[3]


def validate_for_enforce(
    bundle: ControlBundle,
    catalog: ControlCatalog,
    *,
    lookups: CatalogLookupPort,
    hub: tuple[ControlBundle, ControlCatalog] | None = None,
) -> tuple[CatalogFinding, ...]:
    """Return every finding; an empty tuple means the pair may be enforced."""

    findings: list[CatalogFinding] = []

    def refuse(path: str, reason: str) -> None:
        findings.append(CatalogFinding(path=path, reason=reason))

    is_spoke = catalog.level is CatalogLevel.SPOKE
    if is_spoke != (bundle.hub_ref is not None):
        refuse("catalog.level", "a spoke catalog belongs to a spoke bundle and a hub catalog to a hub bundle")
    if is_spoke and (hub is None or hub[0].ref != bundle.hub_ref or hub[1].level is not CatalogLevel.HUB):
        raise CatalogRefused((CatalogFinding(path="hub", reason="a spoke is validated against its loaded hub"),))
    hub_catalog = hub[1] if is_spoke else catalog
    if (catalog.bundle_ref, catalog.bundle_digest) != (bundle.ref, bundle.digest):
        refuse("catalog.bundle_ref", "the catalog binds another bundle or digest")

    facts: dict[str, ResourceFacts] = {}

    def check_arn(path: str, arn: str) -> ResourceFacts | None:
        if not _ARN.match(arn):
            refuse(path, "malformed ARN")
            return None
        region = _region(arn)
        if region and region not in hub_catalog.allowed_regions:
            refuse(path, f"Region {region} is not allowed")
            return None
        if arn not in facts:
            found = lookups.describe(arn)
            if found is None:
                refuse(path, "resource does not exist")
                return None
            facts[arn] = found
        return facts[arn]

    for index, arn in enumerate(bundle.catalog_arns):
        check_arn(f"bundle.catalog_arns[{index}]", arn)
    listed = set(bundle.catalog_arns)
    for arn in catalog.named_arns():
        if arn not in listed:
            refuse("catalog", f"{arn} is not in the bundle's catalog_arns")

    for index, model in enumerate(catalog.models):
        path = f"catalog.models[{index}]"
        if model.region not in hub_catalog.allowed_regions or _region(model.inference_profile_arn) != model.region:
            refuse(f"{path}.region", "the route's Region is not allowed or differs from its profile")
        found = facts.get(model.inference_profile_arn)
        if found is not None:
            if set(found.destination_arns) != set(model.destination_model_arns):
                refuse(f"{path}.destination_model_arns", "destinations differ from GetInferenceProfile")
            if (found.tags.get(USE_CASE_TAG), found.tags.get(LOB_TAG)) != (model.use_case_ref, model.lob_ref):
                refuse(f"{path}.inference_profile_arn", "the profile lacks its aigp:use-case and aigp:lob tags")

    for index, server in enumerate(catalog.mcp_servers):
        path = f"catalog.mcp_servers[{index}]"
        # The record's own status (GetRegistryRecord), never the catalog's self-declared lifecycle.
        record = check_arn(f"{path}.registry_record_arn", server.registry_record_arn)
        if record is not None and record.registry_status != "APPROVED":
            refuse(f"{path}.registry_record_arn",
                   f"record not approved ({record.registry_status or 'no status'}); only APPROVED records are enforced")
        if is_spoke:
            if server.allowed_spoke_refs != (bundle.scope_ref,):
                refuse(f"{path}.allowed_spoke_refs", "a spoke server serves only its own spoke")
            for shared in hub_catalog.mcp_servers:
                if server.server_id == shared.server_id or (server.server_arn, server.endpoint) == (
                        shared.server_arn, shared.endpoint):
                    refuse(path, f"contradicts hub server {shared.server_id}; a spoke entry only adds")

    try:
        require_model_limits((item.model_id for item in hub_catalog.models),
                             bundle.model_request.max_tokens if bundle.model_request else None)
    except ModelLimitRefused as error:
        refuse("bundle.model_request.max_tokens", str(error))

    baseline = hub_catalog.ci_cd
    if baseline is not None:
        if CiGate.EVALUATIONS in baseline.ci_required_gates and not bundle.evaluation_refs:
            refuse("bundle.evaluation_refs", "evaluations are on, so the evaluation set cannot be empty")
        if not is_spoke and bundle.stages and bundle.stages != baseline.cd_stages:
            refuse("catalog.ci_cd.cd_stages", "the CD stages differ from the bundle's stages")

    for index, interceptor in enumerate(bundle.interceptors):
        found = check_arn(f"bundle.interceptors[{index}]", interceptor.function_arn)
        if found is not None and found.code_sha256 != interceptor.code_sha256:
            refuse(f"bundle.interceptors[{index}].code_sha256", "the version's CodeSha256 differs")
        if found is not None and (found.reserved_concurrency or 0) < MIN_INTERCEPTOR_CONCURRENCY:
            refuse(f"bundle.interceptors[{index}].function_arn",
                   f"the function reserves under {MIN_INTERCEPTOR_CONCURRENCY} concurrent executions")

    identity = bundle.identity
    if identity.on_behalf_of_allowed and CallContextField.PRINCIPAL_REF not in identity.required_call_context:
        refuse("bundle.identity", "on-behalf-of calls must carry principal_ref")
    for index, ref in enumerate(identity.approved_idp_refs):
        if ref.startswith("arn:"):
            check_arn(f"bundle.identity.approved_idp_refs[{index}]", ref)
        elif not ref.startswith("https://"):
            refuse(f"bundle.identity.approved_idp_refs[{index}]", "an IdP is a pool ARN or an https issuer")
    for name in ("log_group_arns", "cloudtrail_trail_arns"):
        for index, arn in enumerate(getattr(bundle.sinks, name)):
            check_arn(f"bundle.sinks.{name}[{index}]", arn)

    keys = bundle.keys_storage
    for index, arn in enumerate(keys.kms_key_arns):
        check_arn(f"bundle.keys_storage.kms_key_arns[{index}]", arn)
    if not is_spoke and keys.customer_managed_keys_required and not (
            keys.kms_key_arns and keys.key_policy_pattern_ref and keys.encryption_required_resource_types
            and keys.retention_days):
        refuse("bundle.keys_storage", "the hub sets its KMS baseline, key-policy pattern, "
               "encryption-required list and retention")
    return tuple(findings)


def assert_enforceable(bundle, catalog, *, lookups, hub=None) -> None:
    findings = validate_for_enforce(bundle, catalog, lookups=lookups, hub=hub)
    if findings:
        raise CatalogRefused(findings)


__all__ = [
    "MIN_INTERCEPTOR_CONCURRENCY",
    "MODEL_LIMITS_FILE",
    "CatalogFinding",
    "CatalogLookupPort",
    "CatalogRefused",
    "ModelLimitRefused",
    "ResourceFacts",
    "assert_enforceable",
    "require_model_limits",
    "validate_for_enforce",
]
