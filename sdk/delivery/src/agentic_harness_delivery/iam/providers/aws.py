"""Injected AWS IAM/STS provider with bounded retries and pagination."""

from __future__ import annotations

import json
from collections.abc import Mapping
from hashlib import sha256
from typing import Any

from agentic_harness.shared.aws import client as aws_client
from agentic_harness_delivery.iam.contracts import (
    AssumedRoleSession,
    AssumeRoleSessionRequest,
    AwsCustomPolicyCheckResult,
    AwsPolicyType,
    AwsPolicyValidationFinding,
    ManagedPolicyAttachment,
    PolicySimulationDecision,
    PolicySimulationEvidence,
    PolicySimulationRequest,
    RoleSnapshot,
    RoleSpec,
    deep_thaw_json,
)
from agentic_harness_delivery.iam.documents import (
    iam_safe_description,
    inline_policy,
    inline_policy_name,
    trust_policy,
)
from agentic_harness_delivery.iam.errors import IamProviderError


class AwsIamProvider:
    """AWS adapter whose clients are injected or built once per environment."""

    def __init__(
        self,
        *,
        iam_client: Any,
        sts_client: Any,
        access_analyzer_client: Any | None = None,
    ) -> None:
        self._iam = iam_client
        self._sts = sts_client
        self._access_analyzer = access_analyzer_client

    @classmethod
    def from_environment(cls, environment: Any) -> AwsIamProvider:
        """Build cached clients from an explicit region or ``AwsEnvironment``."""

        return cls(
            iam_client=aws_client("iam", environment),
            sts_client=aws_client("sts", environment),
            access_analyzer_client=aws_client("accessanalyzer", environment),
        )

    def _provider_error(
        self,
        exc: Exception,
        *,
        operation: str,
        resource_ref: str,
        remediation: str,
    ) -> IamProviderError:
        error_code = _aws_error_code(exc)
        return IamProviderError(
            f"IAM {operation} failed for {resource_ref}"
            + (f" ({error_code})" if error_code else ""),
            operation=operation,
            resource_ref=resource_ref,
            remediation=remediation,
            error_code=error_code or None,
        )

    def account_id(self) -> str:
        """Return the active AWS account id."""

        try:
            return str(self._sts.get_caller_identity()["Account"])
        except Exception as exc:
            raise self._provider_error(
                exc,
                operation="get-caller-identity",
                resource_ref="current-session",
                remediation="verify AWS credentials and sts:GetCallerIdentity access",
            ) from exc

    def get_role(self, role_name: str) -> RoleSnapshot | None:
        """Read a role, every inline policy, managed attachment, and tag."""

        try:
            response = self._iam.get_role(RoleName=role_name)
        except self._iam.exceptions.NoSuchEntityException:
            return None
        except Exception as exc:
            raise self._provider_error(
                exc,
                operation="get-role",
                resource_ref=role_name,
                remediation="verify iam:GetRole and the target role name",
            ) from exc

        inline_policies: list[tuple[str, dict[str, Any]]] = []
        managed_policies: list[ManagedPolicyAttachment] = []
        try:
            paginator = self._iam.get_paginator("list_role_policies")
            for policy_name in paginator.paginate(RoleName=role_name).search("PolicyNames[]"):
                policy = self._iam.get_role_policy(
                    RoleName=role_name,
                    PolicyName=policy_name,
                )
                inline_policies.append((policy_name, policy["PolicyDocument"]))
            paginator = self._iam.get_paginator("list_attached_role_policies")
            for page in paginator.paginate(RoleName=role_name):
                for policy in page.get("AttachedPolicies", []):
                    managed_policies.append(
                        ManagedPolicyAttachment(
                            arn=policy["PolicyArn"],
                            name=policy.get("PolicyName"),
                        )
                    )
            tags = tuple(
                sorted(
                    (item["Key"], item["Value"])
                    for page in self._iam.get_paginator("list_role_tags").paginate(
                        RoleName=role_name
                    )
                    for item in page.get("Tags", [])
                )
            )
        except Exception as exc:
            raise self._provider_error(
                exc,
                operation="inspect-role",
                resource_ref=role_name,
                remediation=(
                    "grant iam:GetRolePolicy, iam:ListRolePolicies, "
                    "iam:ListAttachedRolePolicies, and iam:ListRoleTags"
                ),
            ) from exc

        role = response["Role"]
        return RoleSnapshot(
            name=role_name,
            arn=role["Arn"],
            trust_policy=role["AssumeRolePolicyDocument"],
            inline_policies=tuple(sorted(inline_policies)),
            managed_policies=tuple(sorted(managed_policies, key=lambda item: item.arn)),
            description=role.get("Description", ""),
            path=role.get("Path", "/"),
            maximum_session_seconds=role.get("MaxSessionDuration"),
            tags=tags,
            permissions_boundary_arn=(
                role.get("PermissionsBoundary", {}).get("PermissionsBoundaryArn")
            ),
        )

    def upsert_role(self, spec: RoleSpec, *, source_account: str) -> str:
        """Create or converge a desired role and its stable inline policy."""

        trust = json.dumps(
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
            )
        )
        description = iam_safe_description(spec.description)[:1000]
        kwargs: dict[str, Any] = {
            "RoleName": spec.name,
            "Path": spec.path,
            "AssumeRolePolicyDocument": trust,
            "Description": description,
            "Tags": [{"Key": key, "Value": value} for key, value in spec.tags],
        }
        if spec.maximum_session_seconds is not None:
            kwargs["MaxSessionDuration"] = spec.maximum_session_seconds
        if spec.permissions_boundary_arn is not None:
            kwargs["PermissionsBoundary"] = spec.permissions_boundary_arn
        try:
            try:
                response = self._iam.create_role(**kwargs)
                arn = response["Role"]["Arn"]
                observed = None
            except self._iam.exceptions.EntityAlreadyExistsException:
                observed = self.get_role(spec.name)
                if observed is None:
                    raise IamProviderError(
                        f"role {spec.name} disappeared during convergence",
                        operation="upsert-role",
                        resource_ref=spec.name,
                        remediation="retry after IAM control-plane propagation",
                    )
                arn = observed.arn
                if observed.path != spec.path:
                    raise IamProviderError(
                        f"role {spec.name} has immutable path "
                        f"{observed.path} instead of {spec.path}",
                        operation="upsert-role",
                        resource_ref=spec.name,
                        remediation="replace the role through a reviewed deployment plan",
                    )
                self._iam.update_assume_role_policy(
                    RoleName=spec.name,
                    PolicyDocument=trust,
                )
                self._iam.update_role_description(
                    RoleName=spec.name,
                    Description=description,
                )
                if spec.maximum_session_seconds is not None:
                    self._iam.update_role(
                        RoleName=spec.name,
                        MaxSessionDuration=spec.maximum_session_seconds,
                    )
                if spec.permissions_boundary_arn is not None:
                    if (
                        observed.permissions_boundary_arn is not None
                        and observed.permissions_boundary_arn
                        not in spec.owned_permissions_boundary_arns
                    ):
                        raise IamProviderError(
                            f"role {spec.name} has an externally managed permissions boundary",
                            operation="upsert-role",
                            resource_ref=spec.name,
                            remediation=(
                                "preserve the boundary or explicitly prove ownership "
                                "of its exact ARN"
                            ),
                        )
                    self._iam.put_role_permissions_boundary(
                        RoleName=spec.name,
                        PermissionsBoundary=spec.permissions_boundary_arn,
                    )
                elif (
                    spec.remove_owned_permissions_boundary
                    and observed.permissions_boundary_arn is not None
                ):
                    if (
                        observed.permissions_boundary_arn
                        not in spec.owned_permissions_boundary_arns
                    ):
                        raise IamProviderError(
                            f"role {spec.name} boundary removal lacks ownership proof",
                            operation="upsert-role",
                            resource_ref=spec.name,
                            remediation="add the exact observed boundary to the owned allowlist",
                        )
                    self._iam.delete_role_permissions_boundary(RoleName=spec.name)
                desired_tags = dict(spec.tags)
                observed_tags = dict(observed.tags)
                stale_owned_tags = [
                    key
                    for key in observed_tags
                    if key not in desired_tags
                    and any(key.startswith(prefix) for prefix in spec.owned_tag_prefixes)
                ]
                if stale_owned_tags:
                    self._iam.untag_role(RoleName=spec.name, TagKeys=stale_owned_tags)
                if spec.tags:
                    self._iam.tag_role(
                        RoleName=spec.name,
                        Tags=[{"Key": key, "Value": value} for key, value in spec.tags],
                    )
            self._iam.put_role_policy(
                RoleName=spec.name,
                PolicyName=inline_policy_name(spec),
                PolicyDocument=json.dumps(inline_policy(spec)),
            )
            if observed is not None:
                for policy_name, _ in observed.inline_policies:
                    if policy_name != inline_policy_name(spec) and policy_name.startswith(
                        spec.inline_policy_prefix
                    ):
                        self._iam.delete_role_policy(
                            RoleName=spec.name,
                            PolicyName=policy_name,
                        )
                observed_managed = {item.arn for item in observed.managed_policies}
            else:
                observed_managed = set()
            desired_managed = set(spec.managed_policy_arns)
            for policy_arn in sorted(desired_managed - observed_managed):
                self._iam.attach_role_policy(RoleName=spec.name, PolicyArn=policy_arn)
            for policy_arn in sorted(
                (observed_managed & set(spec.owned_managed_policy_arns)) - desired_managed
            ):
                self._iam.detach_role_policy(RoleName=spec.name, PolicyArn=policy_arn)
            return str(arn)
        except IamProviderError:
            raise
        except Exception as exc:
            raise self._provider_error(
                exc,
                operation="upsert-role",
                resource_ref=spec.name,
                remediation=(
                    "grant the bounded create/get/update/tag/put-role-policy actions "
                    "for this role path and verify the trust principal"
                ),
            ) from exc

    def restore_role(self, snapshot: RoleSnapshot | None, *, role_name: str) -> None:
        """Restore the complete pre-image after a failed transactional apply."""

        if snapshot is None:
            self.delete_role(role_name)
            return
        try:
            self._iam.update_assume_role_policy(
                RoleName=role_name,
                PolicyDocument=json.dumps(deep_thaw_json(snapshot.trust_policy)),
            )
            self._iam.update_role_description(
                RoleName=role_name,
                Description=snapshot.description,
            )
            if snapshot.maximum_session_seconds is not None:
                self._iam.update_role(
                    RoleName=role_name,
                    MaxSessionDuration=snapshot.maximum_session_seconds,
                )

            if snapshot.permissions_boundary_arn is None:
                current = self.get_role(role_name)
                if current is not None and current.permissions_boundary_arn is not None:
                    self._iam.delete_role_permissions_boundary(RoleName=role_name)
            else:
                self._iam.put_role_permissions_boundary(
                    RoleName=role_name,
                    PermissionsBoundary=snapshot.permissions_boundary_arn,
                )

            current = self.get_role(role_name)
            if current is None:
                raise IamProviderError(
                    f"role {role_name} disappeared during rollback",
                    operation="restore-role",
                    resource_ref=role_name,
                    remediation="restore the role from deployment evidence",
                )
            expected_inline = dict(snapshot.inline_policies)
            current_inline = dict(current.inline_policies)
            for policy_name in current_inline.keys() - expected_inline.keys():
                self._iam.delete_role_policy(RoleName=role_name, PolicyName=policy_name)
            for policy_name, document in expected_inline.items():
                self._iam.put_role_policy(
                    RoleName=role_name,
                    PolicyName=policy_name,
                    PolicyDocument=json.dumps(deep_thaw_json(document)),
                )

            expected_managed = {item.arn for item in snapshot.managed_policies}
            current_managed = {item.arn for item in current.managed_policies}
            for policy_arn in current_managed - expected_managed:
                self._iam.detach_role_policy(RoleName=role_name, PolicyArn=policy_arn)
            for policy_arn in expected_managed - current_managed:
                self._iam.attach_role_policy(RoleName=role_name, PolicyArn=policy_arn)

            expected_tags = dict(snapshot.tags)
            current_tags = dict(current.tags)
            if current_tags.keys() - expected_tags.keys():
                self._iam.untag_role(
                    RoleName=role_name,
                    TagKeys=sorted(current_tags.keys() - expected_tags.keys()),
                )
            if expected_tags:
                self._iam.tag_role(
                    RoleName=role_name,
                    Tags=[
                        {"Key": key, "Value": value} for key, value in sorted(expected_tags.items())
                    ],
                )
        except IamProviderError:
            raise
        except Exception as exc:
            raise self._provider_error(
                exc,
                operation="restore-role",
                resource_ref=role_name,
                remediation="restore the complete role pre-image from deployment evidence",
            ) from exc

    def resolve_role_arn(self, role_name: str) -> str:
        """Resolve one role ARN."""

        try:
            return str(self._iam.get_role(RoleName=role_name)["Role"]["Arn"])
        except self._iam.exceptions.NoSuchEntityException as exc:
            raise IamProviderError(
                f"required IAM role not found: {role_name}",
                operation="resolve-role",
                resource_ref=role_name,
                remediation="create the governed role catalog first",
            ) from exc
        except Exception as exc:
            raise self._provider_error(
                exc,
                operation="resolve-role",
                resource_ref=role_name,
                remediation="verify iam:GetRole and the target role name",
            ) from exc

    def delete_role(self, role_name: str) -> None:
        """Delete every inline/managed attachment before deleting the role."""

        try:
            try:
                self._iam.get_role(RoleName=role_name)
            except self._iam.exceptions.NoSuchEntityException:
                return
            inline = self._iam.get_paginator("list_role_policies")
            for policy_name in inline.paginate(RoleName=role_name).search("PolicyNames[]"):
                self._iam.delete_role_policy(RoleName=role_name, PolicyName=policy_name)
            attached = self._iam.get_paginator("list_attached_role_policies")
            for page in attached.paginate(RoleName=role_name):
                for policy in page.get("AttachedPolicies", []):
                    self._iam.detach_role_policy(
                        RoleName=role_name,
                        PolicyArn=policy["PolicyArn"],
                    )
            self._iam.delete_role(RoleName=role_name)
        except Exception as exc:
            raise self._provider_error(
                exc,
                operation="delete-role",
                resource_ref=role_name,
                remediation=(
                    "remove the role from instance profiles, detach policies, "
                    "and verify bounded IAM delete permissions"
                ),
            ) from exc

    def ensure_instance_profile(self, role_name: str) -> str:
        """Ensure a same-name profile contains the requested role."""

        try:
            try:
                self._iam.create_instance_profile(InstanceProfileName=role_name)
            except self._iam.exceptions.EntityAlreadyExistsException:
                pass
            try:
                self._iam.add_role_to_instance_profile(
                    InstanceProfileName=role_name,
                    RoleName=role_name,
                )
            except self._iam.exceptions.LimitExceededException:
                profile = self._iam.get_instance_profile(InstanceProfileName=role_name)
                names = {
                    item["RoleName"] for item in profile.get("InstanceProfile", {}).get("Roles", [])
                }
                if names != {role_name}:
                    raise IamProviderError(
                        f"instance profile {role_name} contains a different role",
                        operation="ensure-instance-profile",
                        resource_ref=role_name,
                        remediation="remove the unexpected role before retrying",
                    )
            return role_name
        except IamProviderError:
            raise
        except Exception as exc:
            raise self._provider_error(
                exc,
                operation="ensure-instance-profile",
                resource_ref=role_name,
                remediation=(
                    "grant bounded instance-profile permissions and ensure the role exists"
                ),
            ) from exc

    def delete_instance_profile(self, profile_name: str) -> None:
        """Remove every role then delete a profile; missing profiles are success."""

        try:
            try:
                response = self._iam.get_instance_profile(InstanceProfileName=profile_name)
            except self._iam.exceptions.NoSuchEntityException:
                return
            for role in response.get("InstanceProfile", {}).get("Roles", []):
                self._iam.remove_role_from_instance_profile(
                    InstanceProfileName=profile_name,
                    RoleName=role["RoleName"],
                )
            self._iam.delete_instance_profile(InstanceProfileName=profile_name)
        except Exception as exc:
            raise self._provider_error(
                exc,
                operation="delete-instance-profile",
                resource_ref=profile_name,
                remediation=("detach the profile from EC2 resources and retry the bounded delete"),
            ) from exc

    def attach_managed_policy(self, role_name: str, policy_arn: str) -> None:
        """Attach one managed policy idempotently."""

        try:
            self._iam.attach_role_policy(RoleName=role_name, PolicyArn=policy_arn)
        except Exception as exc:
            raise self._provider_error(
                exc,
                operation="attach-managed-policy",
                resource_ref=role_name,
                remediation="grant iam:AttachRolePolicy for the exact role and policy",
            ) from exc

    def simulate(self, request: PolicySimulationRequest) -> tuple[PolicySimulationEvidence, ...]:
        """Run all simulator pages and normalize decisions."""

        context_entries = [
            {
                "ContextKeyName": key,
                "ContextKeyType": value_type,
                "ContextKeyValues": list(values),
            }
            for key, value_type, values in request.context_entries
        ]
        evidence: list[PolicySimulationEvidence] = []
        if request.policy_source_arn is None:
            raise ValueError("principal-policy simulation requires policy_source_arn")
        try:
            paginator = self._iam.get_paginator("simulate_principal_policy")
            for page in paginator.paginate(
                PolicySourceArn=request.policy_source_arn,
                ActionNames=list(request.actions),
                ResourceArns=list(request.resources),
                ContextEntries=context_entries,
            ):
                evidence.extend(_simulation_evidence(page))
        except Exception as exc:
            raise self._provider_error(
                exc,
                operation="simulate-principal-policy",
                resource_ref=_opaque_ref(request.policy_source_arn),
                remediation=(
                    "grant iam:SimulatePrincipalPolicy and supply every required context key"
                ),
            ) from exc
        return tuple(evidence)

    def required_context_keys(
        self,
        policy_documents: tuple[Mapping[str, Any], ...],
    ) -> tuple[str, ...]:
        """Discover context keys required by custom policy documents."""

        try:
            response = self._iam.get_context_keys_for_custom_policy(
                PolicyInputList=[
                    json.dumps(deep_thaw_json(document)) for document in policy_documents
                ]
            )
            return tuple(sorted(response.get("ContextKeyNames", [])))
        except Exception as exc:
            raise self._provider_error(
                exc,
                operation="get-context-keys-for-custom-policy",
                resource_ref="policy-set",
                remediation="grant iam:GetContextKeysForCustomPolicy",
            ) from exc

    def simulate_custom(
        self,
        request: PolicySimulationRequest,
        *,
        policy_documents: tuple[Mapping[str, Any], ...],
    ) -> tuple[PolicySimulationEvidence, ...]:
        """Simulate desired policy documents before creating or changing a role."""

        context_entries = [
            {
                "ContextKeyName": key,
                "ContextKeyType": value_type,
                "ContextKeyValues": list(values),
            }
            for key, value_type, values in request.context_entries
        ]
        evidence: list[PolicySimulationEvidence] = []
        try:
            paginator = self._iam.get_paginator("simulate_custom_policy")
            params: dict[str, Any] = {
                "PolicyInputList": [
                    json.dumps(deep_thaw_json(document)) for document in policy_documents
                ],
                "ActionNames": list(request.actions),
                "ResourceArns": list(request.resources),
                "ContextEntries": context_entries,
            }
            if request.permissions_boundary_policy_documents:
                params["PermissionsBoundaryPolicyInputList"] = [
                    json.dumps(deep_thaw_json(document))
                    for document in request.permissions_boundary_policy_documents
                ]
            if request.ordered_organization_policy_documents:
                params["OrderedOrganizationPolicyInputList"] = [
                    {
                        "ServiceControlPolicyInputList": [
                            json.dumps(deep_thaw_json(document)) for document in level
                        ]
                    }
                    for level in request.ordered_organization_policy_documents
                ]
            for page in paginator.paginate(
                **params,
            ):
                evidence.extend(_simulation_evidence(page))
        except Exception as exc:
            raise self._provider_error(
                exc,
                operation="simulate-custom-policy",
                resource_ref="desired-role-policy",
                remediation=(
                    "grant iam:SimulateCustomPolicy and supply every required context key"
                ),
            ) from exc
        return tuple(evidence)

    def validate_policy(
        self,
        document: Mapping[str, Any],
        *,
        policy_type: AwsPolicyType,
    ) -> tuple[AwsPolicyValidationFinding, ...]:
        """Validate an identity or role trust policy with IAM Access Analyzer."""

        if self._access_analyzer is None:
            raise IamProviderError(
                "IAM Access Analyzer validation client is not configured",
                operation="validate-policy",
                resource_ref=policy_type.value,
                remediation="inject an accessanalyzer client for production IAM validation",
            )
        params: dict[str, Any] = {
            "policyDocument": json.dumps(deep_thaw_json(document)),
            "policyType": policy_type.value,
        }
        if policy_type is AwsPolicyType.TRUST_POLICY:
            params["validatePolicyResourceType"] = "AWS::IAM::AssumeRolePolicyDocument"
        findings: list[AwsPolicyValidationFinding] = []
        try:
            try:
                pages = self._access_analyzer.get_paginator("validate_policy").paginate(**params)
            except Exception:
                pages = _manual_validate_policy_pages(self._access_analyzer, params)
            for page in pages:
                for finding in page.get("findings", []):
                    locations = tuple(
                        _format_location(location) for location in finding.get("locations", [])
                    )
                    findings.append(
                        AwsPolicyValidationFinding(
                            finding_type=str(finding.get("findingType", "ERROR")),
                            issue_code=str(finding.get("issueCode", "UNKNOWN")),
                            learn_more_link=finding.get("learnMoreLink"),
                            locations=locations,
                        )
                    )
        except Exception as exc:
            raise self._provider_error(
                exc,
                operation="validate-policy",
                resource_ref=policy_type.value,
                remediation="grant access-analyzer:ValidatePolicy in the deployment Region",
            ) from exc
        return tuple(findings)

    def check_no_new_access(
        self,
        document: Mapping[str, Any],
        *,
        existing_document: Mapping[str, Any],
        policy_type: AwsPolicyType,
    ) -> AwsCustomPolicyCheckResult:
        """Access Analyzer ``CheckNoNewAccess`` against the approved baseline policy."""

        return self._custom_check(
            "check_no_new_access",
            newPolicyDocument=json.dumps(deep_thaw_json(document)),
            existingPolicyDocument=json.dumps(deep_thaw_json(existing_document)),
            policyType=policy_type.value,
        )

    def check_access_not_granted(
        self,
        document: Mapping[str, Any],
        *,
        actions: tuple[str, ...],
        policy_type: AwsPolicyType,
    ) -> AwsCustomPolicyCheckResult:
        """Access Analyzer ``CheckAccessNotGranted``; actions are sent 100 per call (the API limit)."""

        if not actions:
            raise IamProviderError(
                "CheckAccessNotGranted needs at least one denied action",
                operation="check-access-not-granted",
                resource_ref=policy_type.value,
                remediation="pass the hub's denied actions from the Control bundle",
            )
        reasons: list[str] = []
        for start in range(0, len(actions), 100):
            result = self._custom_check(
                "check_access_not_granted",
                policyDocument=json.dumps(deep_thaw_json(document)),
                access=[{"actions": list(actions[start : start + 100])}],
                policyType=policy_type.value,
            )
            reasons += result.reasons if not result.passed else ()
        return AwsCustomPolicyCheckResult(
            check="check_access_not_granted", passed=not reasons, reasons=tuple(reasons)
        )

    def check_no_public_access(
        self,
        document: Mapping[str, Any],
        *,
        resource_type: str,
    ) -> AwsCustomPolicyCheckResult:
        """Access Analyzer ``CheckNoPublicAccess`` for a resource or trust policy."""

        return self._custom_check(
            "check_no_public_access",
            policyDocument=json.dumps(deep_thaw_json(document)),
            resourceType=resource_type,
        )

    def _custom_check(self, operation: str, **params: Any) -> AwsCustomPolicyCheckResult:
        resource_ref = str(params.get("policyType") or params.get("resourceType") or "")
        if self._access_analyzer is None:
            raise IamProviderError(
                "IAM Access Analyzer client is not configured",
                operation=operation.replace("_", "-"),
                resource_ref=resource_ref,
                remediation="inject an accessanalyzer client for custom policy checks",
            )
        try:
            response = getattr(self._access_analyzer, operation)(**params)
        except Exception as exc:
            raise self._provider_error(
                exc,
                operation=operation.replace("_", "-"),
                resource_ref=resource_ref,
                remediation=f"grant access-analyzer:{_pascal(operation)} in the deployment Region",
            ) from exc
        reasons = tuple(
            str(item.get("description") or item.get("statementId") or "unspecified")
            for item in response.get("reasons") or ()
        )
        passed = response.get("result") == "PASS"
        if not passed and not reasons:
            reasons = (str(response.get("message") or f"result {response.get('result')!r}"),)
        return AwsCustomPolicyCheckResult(check=operation, passed=passed, reasons=reasons)

    def assume_role_session(self, request: AssumeRoleSessionRequest) -> AssumedRoleSession:
        """Issue an attributed STS session with source identity and allowed tags."""

        params: dict[str, Any] = {
            "RoleArn": request.role_arn,
            "RoleSessionName": request.session_name,
            "SourceIdentity": request.source_identity,
            "Tags": [{"Key": key, "Value": value} for key, value in request.session_tags],
            "TransitiveTagKeys": list(request.transitive_tag_keys),
        }
        if request.duration_seconds is not None:
            params["DurationSeconds"] = request.duration_seconds
        if request.external_id is not None:
            params["ExternalId"] = request.external_id
        try:
            response = self._sts.assume_role(**params)
        except Exception as exc:
            raise self._provider_error(
                exc,
                operation="assume-role",
                resource_ref=_opaque_ref(request.role_arn),
                remediation=(
                    "allow sts:AssumeRole, sts:SetSourceIdentity and sts:TagSession "
                    "on the exact target role"
                ),
            ) from exc
        credentials = response["Credentials"]
        assumed = response["AssumedRoleUser"]
        return AssumedRoleSession(
            access_key_id=credentials["AccessKeyId"],
            secret_access_key=credentials["SecretAccessKey"],
            session_token=credentials["SessionToken"],
            expiration=credentials["Expiration"],
            assumed_role_arn=assumed["Arn"],
            source_identity=request.source_identity,
        )


def _detail_allowed(detail: Any, key: str) -> bool | None:
    if not isinstance(detail, dict) or key not in detail:
        return None
    return bool(detail[key])


def _simulation_evidence(page: dict[str, Any]) -> list[PolicySimulationEvidence]:
    evidence: list[PolicySimulationEvidence] = []
    for result in page.get("EvaluationResults", []):
        resource_results = result.get("ResourceSpecificResults", ())
        if resource_results:
            evidence.extend(
                _simulation_result_evidence(result, resource_result=item)
                for item in resource_results
            )
        else:
            evidence.append(_simulation_result_evidence(result))
    return evidence


def _simulation_result_evidence(
    result: Mapping[str, Any],
    *,
    resource_result: Mapping[str, Any] | None = None,
) -> PolicySimulationEvidence:
    detail = resource_result or result
    raw_decision = (
        detail.get("EvalResourceDecision")
        if resource_result is not None
        else detail.get("EvalDecision")
    )
    decision = {
        "allowed": PolicySimulationDecision.ALLOWED,
        "implicitDeny": PolicySimulationDecision.IMPLICIT_DENY,
        "explicitDeny": PolicySimulationDecision.EXPLICIT_DENY,
    }.get(raw_decision, PolicySimulationDecision.ERROR)
    return PolicySimulationEvidence(
        action_ref=str(result.get("EvalActionName", "")),
        resource_ref=_opaque_ref(str(detail.get("EvalResourceName", ""))),
        decision=decision,
        missing_context_keys=tuple(sorted(detail.get("MissingContextValues", []))),
        boundary_allowed=_detail_allowed(
            detail.get("PermissionsBoundaryDecisionDetail"),
            "AllowedByPermissionsBoundary",
        ),
        organizations_allowed=_detail_allowed(
            result.get("OrganizationsDecisionDetail"),
            "AllowedByOrganizations",
        ),
    )


def _pascal(name: str) -> str:
    return "".join(part.capitalize() for part in name.split("_"))


def _opaque_ref(value: str) -> str:
    if not value:
        return ""
    return f"sha256:{sha256(value.encode('utf-8')).hexdigest()[:16]}"


def _aws_error_code(exc: Exception) -> str:
    response = getattr(exc, "response", None)
    if not isinstance(response, dict):
        return type(exc).__name__
    return str(response.get("Error", {}).get("Code", type(exc).__name__))


def _format_location(location: dict[str, Any]) -> str:
    path = location.get("path", [])
    path_text = ".".join(str(item.get("value", "")) for item in path if isinstance(item, dict))
    span = location.get("span", {})
    start = span.get("start", {}) if isinstance(span, dict) else {}
    return f"{path_text}@{start.get('line', 0)}:{start.get('column', 0)}"


def _manual_validate_policy_pages(client: Any, params: dict[str, Any]):
    request = dict(params)
    while True:
        page = client.validate_policy(**request)
        yield page
        token = page.get("nextToken")
        if not token:
            return
        request["nextToken"] = token
