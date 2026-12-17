"""Spokes: one parent level under the hub, add or tighten only (CTL-2).

A spoke is a business unit under the hub: a Console scope ``spoke:<id>`` whose
parent is the hub scope, an owner and its controls. Its members are the use cases
whose record names it (``UseCase.spoke_ref``, owner decision 2026-12-09); Cedar
enforces it, no Cognito group is needed. With a group directory configured
(EnableSpokeGroups) the saga also creates a group ``spoke-<id>`` in the existing pool. The Controller creates it as one saga with
deterministic names and compensation (S1), then publishes a signed spoke bundle
that names the hub bundle it was resolved on (``hub_ref``).

The deterministic contradiction check here is the gate (L5): a spoke that
removes or weakens a hub item is refused. The Contradiction Check agent (X-12)
only advises. ``resolve_effective`` gives the one resolution of a hub and
spoke pair, the CI and CD baseline included, that Build and Execution read.
"""

from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Protocol

from fastapi import HTTPException
from pydantic import Field

from agentic_harness.core import ControlProfileManifest
from agentic_harness.core.control_bundle import BreachAction, BudgetLevel, ControlBundle
from agentic_harness.core.control_catalog import (
    CatalogLevel,
    CiCdBaseline,
    ControlCatalog,
    McpServerEntry,
    ModelRoute,
    ToolEntry,
)
from agentic_harness.core.control_profiles import ControlMode
from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.catalog_validation import CatalogFinding
from aigp_console_api.contracts import ScopeRef, ScopeType, utc_now

SPOKE_ID = r"^[a-z][a-z0-9-]{1,40}[a-z0-9]$"
_LOCKED_PROFILE_REFS = (
    "identity_profile_ref", "context_profile_ref", "finops_profile_ref", "hitl_profile_ref",
    "observability_profile_ref", "health_profile_ref", "ci_profile_ref", "cd_profile_ref",
    "deployment_profile_ref",
)
_ADDED_PROFILE_REFS = (
    "policy_profile_refs", "contract_profile_refs", "guardrail_profile_refs",
    "rate_limit_profile_refs", "evaluation_profile_refs",
)
_BREACH_STRENGTH = {BreachAction.WARN: 0, BreachAction.THROTTLE: 1, BreachAction.REFUSE: 2}


def group_name(spoke_id: str) -> str:
    """The Cognito group name of a spoke."""
    return f"spoke-{spoke_id}"


def scope_ref(spoke_id: str) -> str:
    """The scope reference of a spoke."""
    return f"spoke:{spoke_id}"


def saga_ref(spoke_id: str, hub_scope_ref: str, owner_ref: str) -> str:
    """Deterministic, so a retry of the same request finds its own group (Cognito groups have no tags)."""
    seed = "\n".join((spoke_id, hub_scope_ref, owner_ref)).encode()
    return f"aigp-saga:spoke:{hashlib.sha256(seed).hexdigest()[:32]}"


def _finding(path: str, reason: str) -> CatalogFinding:
    return CatalogFinding(path=path, reason=reason)


def _in_order(required: tuple[str, ...], actual: tuple[str, ...]) -> bool:
    """``required`` appears in ``actual`` in the same order; added steps may sit anywhere."""
    remaining = iter(actual)
    return all(item in remaining for item in required)


# --- Profiles: one parent level --------------------------------------------------------------


def resolve_profile(hub: ControlProfileManifest, spoke: ControlProfileManifest
                    ) -> tuple[ControlProfileManifest, tuple[CatalogFinding, ...]]:
    """Merge a spoke profile onto its hub profile; hub references are locked, lists only grow."""
    findings: list[CatalogFinding] = []
    update: dict[str, object] = {}
    for name in _LOCKED_PROFILE_REFS:
        mine, theirs = getattr(spoke, name), getattr(hub, name)
        if theirs is not None and mine not in (None, theirs):
            findings.append(_finding(f"profile.{name}", f"replaces the locked hub reference {theirs}"))
        update[name] = theirs if theirs is not None else mine
    for name in _ADDED_PROFILE_REFS:
        update[name] = tuple(dict.fromkeys((*getattr(hub, name), *getattr(spoke, name))))
    if hub.mode is ControlMode.ENFORCE and spoke.mode is not ControlMode.ENFORCE:
        findings.append(_finding("profile.mode", "weakens the hub's ENFORCE mode"))
    if spoke.scope_ref == hub.scope_ref:
        findings.append(_finding("profile.scope_ref", "a spoke has its own scope"))
    return spoke.model_copy(update=update), tuple(findings)


# --- Bundles and catalogs: the contradiction check -------------------------------------------


def contradiction_findings(hub: tuple[ControlBundle, ControlCatalog],
                           spoke: tuple[ControlBundle, ControlCatalog]) -> tuple[CatalogFinding, ...]:
    """Every way the spoke removes or weakens a hub item; empty means it only adds or tightens.

    List rules (evaluations, standards, denied IAM actions, Guardrails, interceptors, sinks,
    encryption types, call context) are merged as unions, so a spoke cannot drop them.
    """
    hub_bundle, hub_catalog = hub
    bundle, catalog = spoke
    findings: list[CatalogFinding] = []

    def refuse(path: str, reason: str) -> None:
        findings.append(_finding(path, reason))

    if hub_catalog.level is not CatalogLevel.HUB or catalog.level is not CatalogLevel.SPOKE:
        refuse("catalog.level", "a spoke catalog is checked against the hub catalog")
    if bundle.hub_ref != hub_bundle.ref:
        refuse("bundle.hub_ref", f"the spoke was resolved on {bundle.hub_ref}, not the loaded hub {hub_bundle.ref}")
    if hub_bundle.mode is ControlMode.ENFORCE and bundle.mode is not ControlMode.ENFORCE:
        refuse("bundle.mode", "weakens the hub's ENFORCE mode")
    if bundle.stages and not _in_order(hub_bundle.stages, bundle.stages):
        refuse("bundle.stages", "removes or reorders a hub stage")

    # Allow lists: a spoke may narrow them, never widen them.
    hub_ids = {*(m.model_id for m in hub_catalog.models), *(t.tool_id for t in hub_catalog.tools),
               *(s.server_id for s in hub_catalog.mcp_servers)}
    for index, pick in enumerate(catalog.picks):
        if pick not in hub_ids:
            refuse(f"catalog.picks[{index}]", f"{pick} is not in the hub catalog")
    for name in ("approved_idp_refs",):
        extra = set(getattr(bundle.identity, name)) - set(getattr(hub_bundle.identity, name))
        if getattr(hub_bundle.identity, name) and extra:
            refuse(f"bundle.identity.{name}", f"adds {sorted(extra)} outside the hub's list")
    extra_keys = set(bundle.keys_storage.kms_key_arns) - set(hub_bundle.keys_storage.kms_key_arns)
    if hub_bundle.keys_storage.kms_key_arns and extra_keys:
        refuse("bundle.keys_storage.kms_key_arns", f"adds {sorted(extra_keys)} outside the hub's KMS baseline")

    # Checks that are on at the hub stay on.
    if hub_bundle.identity.on_behalf_of_allowed is False and bundle.identity.on_behalf_of_allowed:
        refuse("bundle.identity.on_behalf_of_allowed", "allows on-behalf-of calls the hub refuses")
    if hub_bundle.sinks.xray_tracing_required and not bundle.sinks.xray_tracing_required:
        refuse("bundle.sinks.xray_tracing_required", "drops the hub's tracing check")
    if hub_bundle.keys_storage.customer_managed_keys_required and not bundle.keys_storage.customer_managed_keys_required:
        refuse("bundle.keys_storage.customer_managed_keys_required", "drops the hub's customer-managed key check")

    # Thresholds: never lower.
    hub_days, days = hub_bundle.keys_storage.retention_days, bundle.keys_storage.retention_days
    if hub_days is not None and days is not None and days < hub_days:
        refuse("bundle.keys_storage.retention_days", f"lowers the hub's retention of {hub_days} days to {days}")
    hub_budgets = {(rule.level, rule.scope_ref): rule for rule in hub_bundle.budgets}
    for index, rule in enumerate(bundle.budgets):
        same = hub_budgets.get((rule.level, rule.scope_ref))
        if rule.level is BudgetLevel.ACCOUNT:
            refuse(f"bundle.budgets[{index}]", "the hub owns the account budget")
        elif same is not None and (rule.limit_usd > same.limit_usd
                                 or _BREACH_STRENGTH[rule.breach_action] < _BREACH_STRENGTH[same.breach_action]):
            refuse(f"bundle.budgets[{index}]", "raises the hub's limit or weakens its breach action")
    for name in ("resilience", "memory_rules"):
        mine = getattr(bundle, name)
        if mine != type(mine)() and mine != getattr(hub_bundle, name):
            refuse(f"bundle.{name}", "the hub owns these values; a spoke inherits them")

    # CI and CD: add or tighten steps, never remove or weaken one (v26).
    base, steps = hub_catalog.ci_cd, catalog.ci_cd
    if base is not None and steps is not None:
        missing = [gate.value for gate in base.ci_required_gates if gate not in steps.ci_required_gates]
        if missing:
            refuse("catalog.ci_cd.ci_required_gates", f"removes the hub gates {missing}")
        if not _in_order(base.cd_stages, steps.cd_stages):
            refuse("catalog.ci_cd.cd_stages", "removes or reorders a hub CD stage")
        if not _in_order(base.flow_steps, steps.flow_steps):
            refuse("catalog.ci_cd.flow_steps", "removes or reorders a hub hook-up flow step")
        dropped = sorted({item.item_ref for item in base.required_evidence}
                         - {item.item_ref for item in steps.required_evidence})
        if dropped:
            refuse("catalog.ci_cd.required_evidence", f"removes the hub evidence items {dropped}")
        for name in ("rollback_rule_ref", "retirement_rule_ref"):
            if getattr(steps, name) != getattr(base, name):
                refuse(f"catalog.ci_cd.{name}", "replaces the hub's rule")
    return tuple(findings)


class EffectiveControls(ImmutableSchema):
    """One resolved hub and spoke pair: what Build and Execution apply in the spoke."""

    hub_ref: str
    spoke_ref: str
    bundle: ControlBundle
    models: tuple[ModelRoute, ...] = ()
    tools: tuple[ToolEntry, ...] = ()
    mcp_servers: tuple[McpServerEntry, ...] = ()
    ci_cd: CiCdBaseline


class ContradictionRefused(ValueError):
    """A spoke catalog that contradicts the hub."""
    def __init__(self, findings: tuple[CatalogFinding, ...]):
        self.findings = findings
        super().__init__("; ".join(f"{item.path}: {item.reason}" for item in findings))


def _union(*values: tuple) -> tuple:
    return tuple(dict.fromkeys(item for value in values for item in value))


def resolve_effective(hub: tuple[ControlBundle, ControlCatalog],
                      spoke: tuple[ControlBundle, ControlCatalog]) -> EffectiveControls:
    """Resolve one parent level; refuse the pair on any contradiction (the gate)."""
    findings = contradiction_findings(hub, spoke)
    if findings:
        raise ContradictionRefused(findings)
    (hub_bundle, hub_catalog), (bundle, catalog) = hub, spoke
    picks = set(catalog.picks)
    models = tuple(m for m in hub_catalog.models if m.model_id in picks)
    tools = tuple(t for t in hub_catalog.tools if t.tool_id in picks)
    servers = (*(s for s in hub_catalog.mcp_servers if s.server_id in picks), *catalog.mcp_servers)
    picked = hub_catalog.model_copy(update={  # reuses named_arns for the picked hub entries
        "models": models, "tools": tools,
        "mcp_servers": tuple(s for s in hub_catalog.mcp_servers if s.server_id in picks)})
    identity, sinks, keys = bundle.identity, bundle.sinks, bundle.keys_storage
    hub_identity, hub_sinks, hub_keys = hub_bundle.identity, hub_bundle.sinks, hub_bundle.keys_storage
    spoke_budgets = {(rule.level, rule.scope_ref) for rule in bundle.budgets}
    merged = bundle.model_copy(update={
        "stages": bundle.stages or hub_bundle.stages,
        "catalog_arns": _union(picked.named_arns(), bundle.catalog_arns),
        "evaluation_refs": _union(hub_bundle.evaluation_refs, bundle.evaluation_refs),
        "security_standard_refs": _union(hub_bundle.security_standard_refs, bundle.security_standard_refs),
        "best_practice_refs": _union(hub_bundle.best_practice_refs, bundle.best_practice_refs),
        "denied_iam_actions": _union(hub_bundle.denied_iam_actions, bundle.denied_iam_actions),
        "guardrails": _union(hub_bundle.guardrails, bundle.guardrails),
        "interceptors": _union(hub_bundle.interceptors, bundle.interceptors),
        "budgets": (*bundle.budgets, *(r for r in hub_bundle.budgets if (r.level, r.scope_ref) not in spoke_budgets)),
        "resilience": hub_bundle.resilience,
        "memory_rules": hub_bundle.memory_rules,
        "identity": identity.model_copy(update={
            "approved_idp_refs": identity.approved_idp_refs or hub_identity.approved_idp_refs,
            "workload_identity_rules": _union(hub_identity.workload_identity_rules, identity.workload_identity_rules),
            "on_behalf_of_allowed": hub_identity.on_behalf_of_allowed and identity.on_behalf_of_allowed,
            "required_call_context": _union(hub_identity.required_call_context, identity.required_call_context),
        }),
        "sinks": sinks.model_copy(update={
            "log_group_arns": _union(hub_sinks.log_group_arns, sinks.log_group_arns),
            "cloudtrail_trail_arns": _union(hub_sinks.cloudtrail_trail_arns, sinks.cloudtrail_trail_arns),
            "archive_refs": _union(hub_sinks.archive_refs, sinks.archive_refs),
            "xray_tracing_required": hub_sinks.xray_tracing_required or sinks.xray_tracing_required,
        }),
        "keys_storage": keys.model_copy(update={
            "kms_key_arns": keys.kms_key_arns or hub_keys.kms_key_arns,
            "key_policy_pattern_ref": hub_keys.key_policy_pattern_ref or keys.key_policy_pattern_ref,
            "customer_managed_keys_required": hub_keys.customer_managed_keys_required
            or keys.customer_managed_keys_required,
            "encryption_required_resource_types": _union(hub_keys.encryption_required_resource_types,
                                                         keys.encryption_required_resource_types),
            "retention_days": max((d for d in (hub_keys.retention_days, keys.retention_days) if d), default=None),
        }),
    })
    return EffectiveControls(
        hub_ref=hub_bundle.ref, spoke_ref=bundle.ref, bundle=ControlBundle.model_validate(merged.model_dump()),
        models=models, tools=tools, mcp_servers=servers,
        ci_cd=catalog.ci_cd or hub_catalog.ci_cd,
    )


# --- The spoke saga --------------------------------------------------------------------------


class GroupExists(Exception):
    """The directory already has a group of that name (Cognito ``GroupExistsException``)."""


class SpokeGroupDirectory(Protocol):
    """Create, read and delete groups only: no membership calls exist on this port (L3)."""

    def create_group(self, name: str, *, description: str) -> None:
        """Create the group with its description."""

    def group_description(self, name: str) -> str | None:
        """The group's description, ``None`` if it does not exist."""

    def delete_group(self, name: str) -> None:
        """Delete the group; an absent group is already deleted."""


# Create a spoke under a hub scope.
class SpokeRequest(ImmutableSchema):
    spoke_id: str = Field(pattern=SPOKE_ID)
    display_name: str = Field(min_length=1, max_length=256)
    hub_scope_ref: str = Field(min_length=1, max_length=512)
    owner_ref: str = Field(min_length=1, max_length=512)


# A spoke, its scope and its group.
class SpokeRecord(ImmutableSchema):
    version: int = 1
    spoke_id: str = Field(pattern=SPOKE_ID)
    display_name: str
    group_name: str | None = None  # None: created without a group directory (membership is the use-case records)
    scope_ref: str
    hub_scope_ref: str
    owner_ref: str
    saga_ref: str
    created_by_ref: str
    created_at: datetime


# Publish a spoke's catalog and rules on the hub it was drafted on.
class PublishSpokeBundle(ImmutableSchema):
    expected_hub_ref: str = Field(min_length=1, max_length=512)  # S2: Confirm only on the hub it was drafted on
    catalog: ControlCatalog
    rules: ControlBundle | None = None  # rule fields only; the publisher sets identity and hub_ref
    reason: str | None = Field(default=None, min_length=1, max_length=1024)  # the why in the publish receipt


class SpokeService:
    """Creates, deletes, reads and publishes spokes."""
    def __init__(self, state, *, groups: SpokeGroupDirectory | None, publisher=None) -> None:
        self._state, self._groups, self._publisher = state, groups, publisher

    def create(self, request: SpokeRequest, *, actor_ref: str) -> SpokeRecord:
        """Create the spoke, its scope and its group."""
        from aigp_console_api.work import commit_records

        hub = self._state.scopes.get(request.hub_scope_ref)
        if hub is None:
            raise HTTPException(422, "The hub scope is not registered.")
        saga = saga_ref(request.spoke_id, request.hub_scope_ref, request.owner_ref)
        existing = self._state.spokes.get(request.spoke_id)
        if existing is not None:
            if existing.saga_ref != saga:
                raise HTTPException(409, "That spoke already exists for another hub or owner.")
            return existing
        name, created = None, False
        if self._groups is not None:
            name = group_name(request.spoke_id)
            try:
                self._groups.create_group(name, description=saga)
                created = True
            except GroupExists:
                if self._groups.group_description(name) != saga:
                    raise HTTPException(409, "The spoke group exists and belongs to another saga.") from None
        record = SpokeRecord(
            spoke_id=request.spoke_id, display_name=request.display_name, group_name=name,
            scope_ref=scope_ref(request.spoke_id), hub_scope_ref=request.hub_scope_ref,
            owner_ref=request.owner_ref, saga_ref=saga, created_by_ref=actor_ref, created_at=utc_now(),
        )
        scope = ScopeRef(scope_type=ScopeType.ORGANISATION, safe_ref=record.scope_ref,
                         display_name=request.display_name, parent_ref=hub.safe_ref,
                         security_domain_ref=hub.security_domain_ref, environment=hub.environment)
        try:
            commit_records(self._state, (("scopes", record.scope_ref, scope, None),
                                         ("spokes", record.spoke_id, record, None)))
        except BaseException:
            if created:  # compensation: only the group this attempt created
                self._groups.delete_group(name)
            raise
        return record

    def delete(self, spoke_id: str) -> SpokeRecord:
        """Delete the spoke and its group."""
        record = self.get(spoke_id)
        if record.group_name is not None:
            if self._groups is None:
                raise HTTPException(503, "This spoke has a group but this Console has no spoke group directory.")
            if self._groups.group_description(record.group_name) not in (None, record.saga_ref):
                raise HTTPException(409, "The spoke group belongs to another saga; it is not deleted.")
            self._groups.delete_group(record.group_name)
        del self._state.spokes[spoke_id]
        if record.scope_ref in self._state.scopes:
            del self._state.scopes[record.scope_ref]
        return record

    def get(self, spoke_id: str) -> SpokeRecord:
        """The spoke, or 404."""
        record = self._state.spokes.get(spoke_id)
        if record is None:
            raise HTTPException(404, "Spoke not found.")
        return record

    def _pair(self, scope: str) -> tuple:
        head = self._state.control_bundle_heads.get(scope)
        if head is None or self._publisher is None:
            raise HTTPException(409, f"{scope} has no published control bundle.")
        bundle, catalog = self._publisher.read_pair(head)
        if catalog is None:
            raise HTTPException(409, f"{scope} has no published control catalog.")
        return head, (bundle, catalog)

    def effective(self, spoke_id: str) -> EffectiveControls:
        """The hub and spoke controls merged."""
        record = self.get(spoke_id)
        hub_head, hub = self._pair(record.hub_scope_ref)
        _spoke_head, spoke = self._pair(record.scope_ref)
        if spoke[0].hub_ref != hub_head.bundle_ref:  # I6: the spoke was resolved on another hub
            raise HTTPException(409, "The spoke bundle names another hub version; republish it on the current hub.")
        try:
            return resolve_effective(hub, spoke)
        except ContradictionRefused as error:
            raise HTTPException(422, {"code": "spoke_contradicts_hub", "findings": [
                item.model_dump(mode="json") for item in error.findings]}) from None

    def publish(self, spoke_id: str, request: PublishSpokeBundle, actor: str = "actor:unknown"):
        """Publish the spoke bundle after the contradiction check."""
        from aigp_console_api.work import commit_records

        record = self.get(spoke_id)
        hub_head, hub = self._pair(record.hub_scope_ref)
        if request.expected_hub_ref != hub_head.bundle_ref:
            raise HTTPException(409, "The hub moved since this spoke was drafted; resolve it on the current hub.")
        activation = self._state.activations.get(record.scope_ref)
        if activation is None:
            raise HTTPException(409, "Activate the spoke's Control profile before publishing its bundle.")
        manifest = self._state.profiles[activation.profile_ref]
        from aigp_console_api.catalog_validation import CatalogRefused

        try:  # the publisher runs the contradiction gate and CTL-3's validation before any write
            published = self._publisher.head_record(
                self._state, manifest=manifest, activation_version=activation.version,
                catalog=request.catalog, rules=request.rules, hub=hub)
        except CatalogRefused as error:
            raise HTTPException(422, {"code": "spoke_bundle_refused", "findings": [
                item.model_dump(mode="json") for item in error.findings]}) from None
        except LookupError as error:  # a resource kind with no read-only lookup
            raise HTTPException(422, str(error)) from None
        commit_records(self._state, (published, self._publisher.receipt_record(
            self._state, published[2], approver=actor, reason=request.reason)))
        return published[2]


RECHECK_PREFIX = "spoke-recheck:"  # state.evidence (validation-evidence partition)


def recheck_records(state, publisher, hub_head) -> tuple:
    """T10.5: on a hub publish, re-check every published spoke of that hub against the new hub and return one
    finding record (evidence, outcome failed) per spoke that would not resolve. A finding only: the Controller
    decides; the outbox's quarantine of an unresolvable pair is the only automatic effect."""
    from agentic_harness.core.control_catalog import CatalogLevel, ControlCatalog
    from aigp_console_api.contracts import EvidenceProjection

    def paired(head, level):
        bundle, catalog = publisher.read_pair(head)
        return bundle, catalog or ControlCatalog(bundle_ref=bundle.ref, bundle_digest=bundle.digest, level=level)

    heads = [(record, state.control_bundle_heads.get(record.scope_ref)) for record in state.spokes.values()
             if record.hub_scope_ref == hub_head.scope_ref]
    heads = [(record, head) for record, head in heads if head is not None]
    if not heads:
        return ()
    hub = paired(hub_head, CatalogLevel.HUB)
    records = []
    for record, head in heads:
        bundle, catalog = paired(head, CatalogLevel.SPOKE)
        # every spoke names the previous hub until republished (I6); check what a republish on this hub would face
        findings = contradiction_findings(hub, (bundle.model_copy(update={"hub_ref": hub[0].ref}), catalog))
        if findings:
            finding = EvidenceProjection(
                evidence_ref=f"{RECHECK_PREFIX}{record.scope_ref}:{hub_head.bundle_ref}", journey_ref="control-bundle-publish",
                category="spoke-recheck", outcome="failed", producer="control:bundle-publisher",
                observed_at=hub_head.published_at, attributes={
                    "spoke_scope_ref": record.scope_ref, "spoke_bundle_ref": head.bundle_ref,
                    "hub_bundle_ref": hub_head.bundle_ref, "findings": [item.model_dump(mode="json") for item in findings]})
            records.append(("evidence", finding.evidence_ref, finding, None))
    return tuple(records)


__all__ = [
    "SPOKE_ID",
    "ContradictionRefused",
    "EffectiveControls",
    "GroupExists",
    "PublishSpokeBundle",
    "SpokeGroupDirectory",
    "SpokeRecord",
    "SpokeRequest",
    "SpokeService",
    "contradiction_findings",
    "recheck_records",
    "group_name",
    "resolve_effective",
    "resolve_profile",
    "saga_ref",
    "scope_ref",
]
