"""Authorization-ready IAM planning, convergence, and teardown orchestration."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from hashlib import sha256

from agentic_harness_delivery.iam.contracts import (
    AssumedRoleSession,
    AssumeRoleSessionRequest,
    AwsPolicyType,
    AwsPolicyValidationFinding,
    IamFinding,
    IamFindingSeverity,
    IamPlan,
    PolicySimulationEvidence,
    PolicySimulationExpectation,
    PolicySimulationRequest,
    RoleSimulationPlan,
    RoleSnapshot,
    RoleSpec,
)
from agentic_harness_delivery.iam.documents import inline_policy, trust_policy
from agentic_harness_delivery.iam.errors import IamProviderError, IamValidationError
from agentic_harness_delivery.iam.evidence import IamOperationEvidence, IamOperationStatus
from agentic_harness_delivery.iam.integrations.deployment import IamReporter, NullIamReporter
from agentic_harness_delivery.iam.integrations.policies import (
    IamValidationHook,
    apply_validation_hooks,
)
from agentic_harness_delivery.iam.planning import plan_catalog, plan_role
from agentic_harness_delivery.iam.profiles import IamProfile
from agentic_harness_delivery.iam.providers import IamProvider
from agentic_harness_delivery.iam.validation import validate_catalog

EvidenceHook = Callable[[IamOperationEvidence], None]


@dataclass(frozen=True, slots=True)
class IamOperationResult:
    """Result of one governed IAM lifecycle operation."""

    role_arn: str | None
    plan: IamPlan
    simulations: tuple[PolicySimulationEvidence, ...] = ()


class IamLifecycleService:
    """Compose pure validation/planning with an injected IAM provider."""

    def __init__(
        self,
        provider: IamProvider,
        *,
        profile: IamProfile | None = None,
        reporter: IamReporter | None = None,
        evidence_hook: EvidenceHook | None = None,
        validation_hooks: Iterable[IamValidationHook] = (),
    ) -> None:
        self._provider = provider
        self._profile = profile or IamProfile.standard()
        self._reporter = reporter or NullIamReporter()
        self._evidence_hook = evidence_hook
        self._validation_hooks = tuple(validation_hooks)

    @property
    def profile(self) -> IamProfile:
        """Return the immutable enforcement profile."""

        return self._profile

    def _emit(self, evidence: IamOperationEvidence) -> None:
        if self._evidence_hook is None:
            return
        try:
            self._evidence_hook(evidence)
        except Exception:
            return

    def _enforce(self, findings: Iterable[IamFinding]) -> None:
        blocked = [
            item
            for item in findings
            if item.severity is IamFindingSeverity.ERROR
            or (self._profile.fail_on_warnings and item.severity is IamFindingSeverity.WARNING)
        ]
        if blocked:
            summary = "; ".join(
                f"{item.role_name}/{item.statement_id}: {item.code}" for item in blocked
            )
            raise IamValidationError(f"IAM validation blocked apply: {summary}")

    def _validate_with_access_analyzer(
        self,
        spec: RoleSpec,
        *,
        source_account: str,
    ) -> tuple[IamFinding, ...]:
        if not self._profile.validate_with_access_analyzer:
            return ()
        identity_findings = self._provider.validate_policy(
            inline_policy(spec),
            policy_type=AwsPolicyType.IDENTITY_POLICY,
        )
        trust_findings = self._provider.validate_policy(
            trust_policy(
                spec.assumed_by,
                principal_type=spec.trust_principal_type,
                source_account=source_account,
                actions=spec.trust_actions,
                conditions=spec.trust_conditions,
                source_arn_patterns=spec.source_arn_patterns,
                require_source_identity=spec.require_source_identity,
                source_identity_pattern=spec.source_identity_pattern,
                allowed_session_tag_keys=spec.allowed_session_tag_keys,
                transitive_session_tag_keys=spec.transitive_session_tag_keys,
            ),
            policy_type=AwsPolicyType.TRUST_POLICY,
        )
        combined = (*identity_findings, *trust_findings)
        blocking = [
            item
            for item in combined
            if item.finding_type in self._profile.access_analyzer_blocking_types
        ]
        if blocking:
            codes = ", ".join(sorted({item.issue_code for item in blocking}))
            raise IamValidationError(f"IAM Access Analyzer blocked apply: {codes}")
        return tuple(_access_analyzer_finding(spec, item) for item in combined)

    def _validate_simulation_plan(
        self,
        spec: RoleSpec,
        plan: RoleSimulationPlan,
    ) -> None:
        documents = (
            inline_policy(spec),
            *(
                document
                for request in plan.requests
                for document in (
                    *request.permissions_boundary_policy_documents,
                    *(
                        document
                        for level in request.ordered_organization_policy_documents
                        for document in level
                    ),
                )
            ),
        )
        required = set(self._provider.required_context_keys(documents))
        supplied = {
            key
            for request in plan.requests
            for key, _value_type, _values in request.context_entries
        }
        missing = required - supplied
        if missing:
            raise IamValidationError(
                f"IAM simulation is missing required context keys: {sorted(missing)}"
            )

    def _assert_expected(
        self,
        evidence: Iterable[PolicySimulationEvidence],
        expectations: tuple[PolicySimulationExpectation, ...],
        *,
        phase: str,
    ) -> None:
        observed: dict[tuple[str, str], list[tuple[int, PolicySimulationEvidence]]] = {}
        observed_by_action: dict[str, list[tuple[int, PolicySimulationEvidence]]] = {}
        for index, item in enumerate(evidence):
            indexed = (index, item)
            observed.setdefault((item.action_ref, item.resource_ref), []).append(indexed)
            observed_by_action.setdefault(item.action_ref, []).append(indexed)
        consumed: set[int] = set()
        failures: list[str] = []
        for expected in expectations:
            key = (expected.action, _opaque_ref(expected.resource))
            candidates = [
                indexed for indexed in observed.get(key, ()) if indexed[0] not in consumed
            ]
            if not candidates and expected.resource == "*":
                # Some AWS simulators replace a requested wildcard with one
                # synthetic service ARN in EvalResourceName (WAFv2 list
                # actions are one example). A single result for the same
                # action is still unambiguous wildcard evidence; concrete
                # resource expectations continue to require an exact match.
                candidates = [
                    indexed
                    for indexed in observed_by_action.get(expected.action, ())
                    if indexed[0] not in consumed
                ]
                if len(candidates) != 1:
                    candidates = []
            if not candidates:
                failures.append(f"{expected.action}:missing")
                continue
            # The same action/resource pair can be simulated under multiple
            # condition contexts (for example one allowed guardrail identifier
            # and one deny canary). Preserve every result and consume the one
            # matching this expectation instead of overwriting by tuple key.
            selected = next(
                (
                    indexed
                    for indexed in candidates
                    if indexed[1].decision is expected.decision
                    and not indexed[1].missing_context_keys
                    and indexed[1].boundary_allowed is not False
                    and indexed[1].organizations_allowed is not False
                ),
                candidates[0],
            )
            index, actual = selected
            consumed.add(index)
            if actual.missing_context_keys:
                failures.append(f"{expected.action}:missing-context")
            elif actual.decision is not expected.decision:
                failures.append(
                    f"{expected.action}:{actual.decision.value}!={expected.decision.value}"
                )
            elif actual.boundary_allowed is False:
                failures.append(f"{expected.action}:permissions-boundary-deny")
            elif actual.organizations_allowed is False:
                failures.append(f"{expected.action}:organizations-deny")
        if failures:
            raise IamValidationError(
                f"IAM {phase} simulation failed: {', '.join(sorted(set(failures)))}"
            )

    def _source_account(self) -> str:
        """Return the account binding selected by the immutable profile."""

        if not self._profile.require_source_account_trust:
            return ""
        return self._provider.account_id()

    def plan_role(
        self,
        spec: RoleSpec,
        *,
        source_account: str | None = None,
    ) -> IamPlan:
        """Inspect and plan one desired role without mutation."""

        observed = self._provider.get_role(spec.name)
        account_id = self._source_account() if source_account is None else source_account
        base = plan_role(spec, observed, source_account=account_id)
        integration_findings = apply_validation_hooks(spec, self._validation_hooks)
        return IamPlan(
            changes=base.changes,
            findings=(*base.findings, *integration_findings),
        )

    def plan_catalog(
        self,
        specs: Iterable[RoleSpec],
        *,
        observed: Mapping[str, RoleSnapshot] | None = None,
    ) -> IamPlan:
        """Plan a catalog using supplied snapshots or bounded provider reads."""

        desired = tuple(specs)
        observed_roles = (
            dict(observed)
            if observed is not None
            else {
                spec.name: snapshot
                for spec in desired
                if (snapshot := self._provider.get_role(spec.name)) is not None
            }
        )
        plan = plan_catalog(
            desired,
            observed_roles,
            source_account=self._source_account(),
            include_deletes=self._profile.allow_catalog_deletes,
        )
        integration_findings = tuple(
            finding
            for spec in desired
            for finding in apply_validation_hooks(spec, self._validation_hooks)
        )
        return IamPlan(
            changes=plan.changes,
            findings=(*plan.findings, *integration_findings),
        )

    def apply_role(
        self,
        spec: RoleSpec,
        *,
        simulations: Iterable[PolicySimulationRequest] = (),
        simulation_plan: RoleSimulationPlan | None = None,
    ) -> IamOperationResult:
        """Validate, plan, converge, and optionally simulate one role."""

        self._reporter.start(f"Create IAM role: {spec.name}", f"assumed by {spec.assumed_by}")
        source_account = self._source_account()
        plan = self.plan_role(spec, source_account=source_account)
        if self._profile.validate_before_apply:
            self._enforce(plan.findings)
        if not spec.policy_statements:
            self._reporter.warning(f"{spec.name}: placeholder role, skipping (no reviewed policy)")
            self._emit(
                IamOperationEvidence(
                    operation="apply-role",
                    status=IamOperationStatus.SKIPPED,
                    role_ref=spec.name,
                    finding_codes=tuple(item.code for item in plan.findings),
                )
            )
            return IamOperationResult(role_arn=None, plan=plan)
        if not self._profile.allow_mutation:
            raise IamValidationError(
                f"IAM profile {self._profile.name} is plan-only and forbids mutation"
            )
        simulation_requests = tuple(simulations)
        if (
            self._profile.simulate_before_apply or self._profile.simulate_after_apply
        ) and simulation_plan is None:
            raise IamValidationError(
                "IAM profile requires an explicit expected simulation plan before apply"
            )
        analyzer_findings = self._validate_with_access_analyzer(
            spec,
            source_account=source_account,
        )
        if analyzer_findings:
            plan = IamPlan(
                changes=plan.changes,
                findings=(*plan.findings, *analyzer_findings),
            )
            self._enforce(analyzer_findings)
        if simulation_plan is not None:
            self._validate_simulation_plan(spec, simulation_plan)
        pre_evidence: tuple[PolicySimulationEvidence, ...] = ()
        if self._profile.simulate_before_apply and simulation_plan is not None:
            pre_evidence = tuple(
                item
                for request in simulation_plan.requests
                for item in self._provider.simulate_custom(
                    request,
                    policy_documents=(inline_policy(spec),),
                )
            )
            self._assert_expected(
                pre_evidence,
                simulation_plan.expected,
                phase="pre-mutation custom-policy",
            )
        pre_image = self._provider.get_role(spec.name)
        try:
            arn = self._provider.upsert_role(
                spec,
                source_account=source_account,
            )
            legacy_simulation_evidence = tuple(
                result
                for request in simulation_requests
                for result in self._provider.simulate(request)
            )
            post_evidence: tuple[PolicySimulationEvidence, ...] = ()
            if self._profile.simulate_after_apply and simulation_plan is not None:
                post_evidence = tuple(
                    item
                    for request in simulation_plan.requests
                    for item in self._provider.simulate(
                        PolicySimulationRequest(
                            policy_source_arn=arn,
                            actions=request.actions,
                            resources=request.resources,
                            context_entries=request.context_entries,
                        )
                    )
                )
                self._assert_expected(
                    post_evidence,
                    simulation_plan.expected,
                    phase="post-mutation principal-policy",
                )
            simulation_evidence = (
                *pre_evidence,
                *legacy_simulation_evidence,
                *post_evidence,
            )
        except Exception as exc:
            try:
                self._provider.restore_role(pre_image, role_name=spec.name)
            except Exception as rollback_error:
                self._emit(
                    IamOperationEvidence(
                        operation="apply-role",
                        status=IamOperationStatus.FAILED,
                        role_ref=spec.name,
                        finding_codes=tuple(item.code for item in plan.findings),
                        error_code="rollback-failed",
                    )
                )
                raise IamValidationError(
                    "IAM transactional apply failed and complete pre-image rollback failed"
                ) from rollback_error
            if isinstance(exc, IamProviderError):
                error_code = exc.error_code or exc.operation
            elif isinstance(exc, IamValidationError):
                error_code = "simulation-validation"
            else:
                error_code = "transaction-failed"
            self._emit(
                IamOperationEvidence(
                    operation="apply-role",
                    status=IamOperationStatus.FAILED,
                    role_ref=spec.name,
                    finding_codes=tuple(item.code for item in plan.findings),
                    error_code=error_code,
                )
            )
            raise
        self._reporter.success(f"converged role {arn}")
        self._emit(
            IamOperationEvidence(
                operation="apply-role",
                status=IamOperationStatus.APPLIED,
                role_ref=spec.name,
                change_count=len(plan.changes),
                finding_codes=tuple(item.code for item in plan.findings),
            )
        )
        return IamOperationResult(
            role_arn=arn,
            plan=plan,
            simulations=simulation_evidence,
        )

    def simulate(self, request: PolicySimulationRequest) -> tuple[PolicySimulationEvidence, ...]:
        """Run one explicit principal-policy simulation."""

        return self._provider.simulate(request)

    def apply_catalog(
        self,
        specs: Iterable[RoleSpec],
        *,
        simulations_by_role: Mapping[str, Iterable[PolicySimulationRequest]] | None = None,
        simulation_plans_by_role: Mapping[str, RoleSimulationPlan] | None = None,
    ) -> list[str]:
        """Converge every non-placeholder role after catalog validation."""

        desired = tuple(specs)
        requested_simulations = simulations_by_role or {}
        requested_plans = simulation_plans_by_role or {}
        if self._profile.validate_before_apply:
            findings = [
                *validate_catalog(desired),
                *(
                    finding
                    for spec in desired
                    for finding in apply_validation_hooks(spec, self._validation_hooks)
                ),
            ]
            self._enforce(findings)
        arns: list[str] = []
        for spec in desired:
            result = self.apply_role(
                spec,
                simulations=requested_simulations.get(spec.name, ()),
                simulation_plan=requested_plans.get(spec.name),
            )
            if result.role_arn:
                arns.append(result.role_arn)
        return arns

    def resolve_role_arn(self, role_name: str) -> str:
        """Resolve an existing role ARN through the provider."""

        return self._provider.resolve_role_arn(role_name)

    def account_id(self) -> str:
        """Return the provider account used for concrete application bindings."""

        return self._provider.account_id()

    def delete_role(self, role_name: str) -> None:
        """Delete one role idempotently."""

        self._reporter.start(
            f"Delete IAM role: {role_name}",
            "detach inline and managed policies before deletion",
        )
        self._provider.delete_role(role_name)
        self._reporter.success(f"deleted role {role_name}")
        self._emit(
            IamOperationEvidence(
                operation="delete-role",
                status=IamOperationStatus.DELETED,
                role_ref=role_name,
            )
        )

    def ensure_instance_profile(self, role_name: str) -> str:
        """Ensure one same-name instance profile."""

        return self._provider.ensure_instance_profile(role_name)

    def delete_instance_profile(self, profile_name: str) -> None:
        """Delete one instance profile idempotently."""

        self._provider.delete_instance_profile(profile_name)

    def attach_managed_policy(self, role_name: str, policy_arn: str) -> None:
        """Attach one managed policy through the provider."""

        self._provider.attach_managed_policy(role_name, policy_arn)

    def assume_role_session(self, request: AssumeRoleSessionRequest) -> AssumedRoleSession:
        """Issue a concrete STS session carrying opaque identity attribution."""

        return self._provider.assume_role_session(request)


def _opaque_ref(value: str) -> str:
    return f"sha256:{sha256(value.encode('utf-8')).hexdigest()[:16]}"


def _access_analyzer_finding(
    spec: RoleSpec,
    finding: AwsPolicyValidationFinding,
) -> IamFinding:
    severity = {
        "ERROR": IamFindingSeverity.ERROR,
        "SECURITY_WARNING": IamFindingSeverity.WARNING,
        "WARNING": IamFindingSeverity.WARNING,
        "SUGGESTION": IamFindingSeverity.INFO,
    }.get(finding.finding_type, IamFindingSeverity.WARNING)
    return IamFinding(
        code=f"access_analyzer.{finding.issue_code.lower()}",
        severity=severity,
        role_name=spec.name,
        statement_id=finding.locations[0] if finding.locations else "policy",
        message=f"Access Analyzer {finding.finding_type} finding",
        remediation="review the issue code and official IAM Access Analyzer guidance",
    )
