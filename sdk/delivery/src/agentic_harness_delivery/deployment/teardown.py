"""Compatibility sweeper mechanics for exact AWS resources.

``ResourceSweeper`` deletes project-owned AWS resources by exact name/id. Normal
sweeps are best-effort (a missing resource is a warning, not an error); hard
stack teardown is fail-closed before retained-resource or KMS cleanup. Every
data-store sweep is fronted by a **guard token**: the resource name must contain
the configured token (e.g. ``"application"``) or the sweep refuses to run before
any boto3 client is built. This makes it impossible to accidentally delete an
unrelated resource by passing a broad or empty name.

The sweeper knows no application's resource names — the caller passes them (or
calls :meth:`full_teardown` with the set it wants swept). boto3 is imported
lazily inside each method so importing this module never touches AWS.

New orchestration belongs in :mod:`agentic_harness_delivery.deployment.lifecycle` over a
``ResourceInventory``. ``ResourceSweeper`` remains as the stable service
mechanism behind compatibility imports and AWS cleanup adapters.

Covered resources: ECR repositories, Signer profiles, SQS queues, CodeBuild
projects, S3 buckets, DynamoDB tables, AgentCore Memory/Gateway/Registry,
Lambda functions, CloudWatch alarms/dashboards/log groups, IAM roles, Secrets
Manager secrets, and CloudFormation stacks.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterator, Mapping, MutableMapping

from agentic_harness.shared.config import AwsEnvironment, as_region
from agentic_harness_delivery.deployment.console import StepError, warn
from agentic_harness_delivery.deployment.contracts.plans import TeardownMode as TeardownMode

_TRANSIENT_NETWORK_DEPENDENCY_TIMEOUT_SECONDS = 10 * 60
_AGENTCORE_ENI_RELEASE_TIMEOUT_SECONDS = 8 * 60 * 60
_AGENTCORE_ENI_POLL_CEILING_SECONDS = 60.0
_CLOUDFORMATION_ENDPOINT_RECOVERY_DELAYS_SECONDS = (2.0, 5.0, 10.0)


def _normalized_json(value):
    """Normalize recursively frozen JSON for exact provider-proof comparison."""
    if isinstance(value, Mapping):
        return {
            str(key): _normalized_json(item)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
        }
    if isinstance(value, (list, tuple)):
        return [_normalized_json(item) for item in value]
    return value


class _ProtectedComplianceRetention(StepError):
    """An immutable S3 retention obligation that must remain decryptable."""

    def __init__(
        self,
        *,
        bucket: str,
        kms_key: str,
        version_count: int,
        sample: str,
    ) -> None:
        super().__init__(
            f"S3 bucket '{bucket}' contains Object Lock COMPLIANCE data",
            f"{version_count} retained version(s) remain ({sample}); preserve KMS key "
            f"'{kms_key}' until retention expires",
        )
        self.bucket = bucket
        self.kms_key = kms_key
        self.version_count = version_count


class ResourceSweeper:
    """Best-effort, guard-protected teardown of project-owned AWS resources.

    Parameters
    ----------
    token:
        The guard token every data-store name must contain (e.g. ``"application"``).
        Guarded sweeps raise :class:`StepError` (or warn + skip, for Lambda) when
        a name does not contain it.
    """

    def __init__(self, token: str) -> None:
        if not token:
            raise ValueError("ResourceSweeper requires a non-empty guard token")
        self._token = token

    # -- guards -------------------------------------------------------------

    def _guard(self, kind: str, name: str) -> None:
        """Refuse to delete a resource whose name is not clearly project-owned.

        Runs before any boto3 client is built or call is made, so a non-project
        name never reaches AWS.
        """
        if self._token not in (name or ""):
            raise StepError(
                f"refusing to delete {kind} '{name}': name does not contain '{self._token}'",
                f"this guard only allows project-owned {kind}s; pass the configured "
                f"project {kind} name (it must contain '{self._token}')",
            )

    def guard_resource_name(self, kind: str, name: str) -> None:
        """Public ownership guard for host adapters.

        Compatibility code may still call ``_guard`` internally, but consuming
        applications must use this method rather than an implementation detail.
        """
        self._guard(kind, name)

    def _require_owned_tags(
        self,
        kind: str,
        resource_id: str,
        tags: dict[str, str] | list[dict],
    ) -> None:
        """Require service metadata to prove ownership of an exact resource."""
        normalized = (
            tags
            if isinstance(tags, dict)
            else {
                str(tag.get("Key", "")): str(tag.get("Value", "")) for tag in tags if tag.get("Key")
            }
        )
        ownership_keys = {
            "application",
            "project",
            "workload",
            "aws:cloudformation:stack-name",
        }
        if not any(
            key.lower() in ownership_keys and self._token in str(value)
            for key, value in normalized.items()
        ):
            raise StepError(
                f"refusing to delete {kind} '{resource_id}': ownership is not verified",
                f"the exact resource must have an application, project, workload, "
                f"or CloudFormation stack tag containing '{self._token}'",
            )

    @staticmethod
    def _agentcore_control_client(region: str | AwsEnvironment):
        """Build a bedrock-agentcore-control client (boto3 imported lazily)."""
        import boto3

        return boto3.client("bedrock-agentcore-control", region_name=as_region(region))

    @staticmethod
    def _agent_registry_control_client(region: str | AwsEnvironment):
        """Build the GA Agent Registry control-plane client."""
        import boto3

        return boto3.client("agent-registry-control", region_name=as_region(region))

    @staticmethod
    def _has_operation(client, op_name: str) -> bool:
        """Return True if the client's service model exposes ``op_name``."""
        try:
            return op_name in client.meta.service_model.operation_names
        except Exception:  # noqa: BLE001 - a missing/odd model just means "skip"
            return False

    @staticmethod
    def _sdk_method_name(operation: str) -> str:
        return re.sub(r"(?<!^)(?=[A-Z])", "_", operation).lower()

    @staticmethod
    def _operation_pages(
        client,
        operation: str,
        *,
        result_key: str,
        request: Mapping[str, object],
        evidence: MutableMapping[str, object] | None = None,
    ) -> Iterator[dict]:
        """Yield every service page, using a paginator when the model provides one."""
        api_name = ResourceSweeper._sdk_method_name(operation)
        if getattr(client, "can_paginate", lambda _name: False)(api_name):
            for page in client.get_paginator(api_name).paginate(**dict(request)):
                ResourceSweeper._record_response(evidence, page)
                yield page
            return
        call = getattr(client, api_name)
        next_token: str | None = None
        while True:
            params = dict(request)
            if next_token:
                params["nextToken"] = next_token
            page = call(**params)
            ResourceSweeper._record_response(evidence, page)
            if not isinstance(page.get(result_key, ()), list):
                raise StepError(
                    f"{operation} returned an invalid {result_key} collection",
                    "upgrade botocore and retry without mutating the resource",
                )
            yield page
            next_token = page.get("nextToken")
            if not next_token:
                return

    @staticmethod
    def _record_response(
        evidence: MutableMapping[str, object] | None,
        response: object,
    ) -> None:
        """Collect content-free provider request IDs for lifecycle evidence."""
        if evidence is None or not isinstance(response, Mapping):
            return
        request_id = (response.get("ResponseMetadata") or {}).get("RequestId")
        if request_id:
            request_ids = evidence.setdefault("request_ids", [])
            if isinstance(request_ids, list):
                request_ids.append(str(request_id))

    @staticmethod
    def _record_poll(evidence: MutableMapping[str, object] | None) -> None:
        if evidence is not None:
            evidence["poll_attempts"] = int(evidence.get("poll_attempts", 0)) + 1

    @staticmethod
    def _next_delay(delay: float, *, ceiling: float = 20.0) -> float:
        """Service-safe adaptive polling delay; zero remains zero in local tests."""
        return 0.0 if delay <= 0 else min(delay * 1.6, ceiling)

    def _capture_agentcore_ownership(
        self,
        *,
        client,
        kind: str,
        identifier: str,
        get_operation: str,
        request_key: str,
        arn_key: str,
    ) -> dict[str, object]:
        """Capture immutable name/ARN/account/region/tag facts before planning."""
        if not self._has_operation(client, get_operation):
            raise StepError(
                f"{kind} ownership inspection is unavailable",
                f"upgrade botocore to a model that includes {get_operation}",
            )
        response = getattr(client, self._sdk_method_name(get_operation))(
            **{request_key: identifier}
        )
        name = str(response.get("name", ""))
        arn = str(response.get(arn_key, ""))
        self._guard(kind, name)
        arn_parts = arn.split(":", 5)
        if len(arn_parts) != 6 or not arn_parts[3] or not arn_parts[4]:
            raise StepError(
                f"{kind} '{identifier}' returned an invalid ARN",
                "do not approve teardown until Get metadata contains region and account",
            )
        tags: dict[str, str] = {}
        if self._has_operation(client, "ListTagsForResource"):
            tags = {
                str(key): str(value)
                for key, value in client.list_tags_for_resource(resourceArn=arn)
                .get("tags", {})
                .items()
            }
        self._require_exact_agentcore_tags(kind, identifier, tags)
        return {
            "expected_identifier": identifier,
            "expected_name": name,
            "expected_arn": arn,
            "expected_region": arn_parts[3],
            "expected_account_id": arn_parts[4],
            "expected_tags": tags,
        }

    def _require_exact_agentcore_tags(
        self,
        kind: str,
        identifier: str,
        tags: Mapping[str, object],
    ) -> None:
        """Require the exact project/workload tags used as mutation proof."""
        normalized = {str(key).lower(): str(value) for key, value in tags.items()}
        expected = {"project", "workload", "application"}
        if not expected.issubset(normalized) or any(
            self._token not in normalized[key] for key in expected
        ):
            raise StepError(
                f"{kind} '{identifier}' lacks exact project ownership tags",
                "tag the resource with all three project/workload/application keys using "
                f"project-owned values containing '{self._token}' before rebuilding the plan",
            )

    def capture_gateway_ownership(self, gateway_id: str, region: str) -> dict[str, object]:
        """Return exact current Gateway ownership facts for an immutable plan."""
        client = self._agentcore_control_client(region)
        proof = self._capture_agentcore_ownership(
            client=client,
            kind="AgentCore Gateway",
            identifier=gateway_id,
            get_operation="GetGateway",
            request_key="gatewayIdentifier",
            arn_key="gatewayArn",
        )
        proof["rule_ids"] = sorted(
            str(item.get("ruleId", ""))
            for item in self._gateway_rules(client, gateway_id)
            if item.get("ruleId")
        )
        proof["target_ids"] = sorted(
            str(item.get("targetId", ""))
            for item in self._gateway_targets(client, gateway_id)
            if item.get("targetId")
        )
        return proof

    def capture_registry_ownership(self, registry_id: str, region: str) -> dict[str, object]:
        """Return exact current Registry ownership facts for an immutable plan."""
        client = self._agent_registry_control_client(region)
        proof = self._capture_agentcore_ownership(
            client=client,
            kind="AgentCore Registry",
            identifier=registry_id,
            get_operation="GetRegistry",
            request_key="registryId",
            arn_key="registryArn",
        )
        proof["record_ids"] = sorted(
            str(item.get("recordId", ""))
            for item in self._registry_records(client, registry_id)
            if item.get("recordId")
        )
        return proof

    def _verify_agentcore_ownership(
        self,
        *,
        client,
        kind: str,
        identifier: str,
        ownership: Mapping[str, object] | None,
        get_operation: str,
        request_key: str,
        arn_key: str,
        evidence: MutableMapping[str, object] | None = None,
    ) -> dict:
        """Fail closed unless current provider facts match the approved snapshot."""
        if not ownership:
            raise StepError(
                f"{kind} '{identifier}' has no approved ownership proof",
                "capture immutable Get metadata before building the teardown plan",
            )
        expected_identifier = str(ownership.get("expected_identifier", ""))
        expected_name = str(ownership.get("expected_name", ""))
        expected_arn = str(ownership.get("expected_arn", ""))
        if not expected_identifier or not expected_name or not expected_arn:
            raise StepError(
                f"{kind} '{identifier}' ownership proof is incomplete",
                "the plan must bind identifier, name, ARN, account, region, and tags",
            )
        if expected_identifier != identifier:
            raise StepError(
                f"{kind} identifier differs from the approved plan",
                "regenerate and reapprove the teardown plan",
            )
        response = getattr(client, self._sdk_method_name(get_operation))(
            **{request_key: identifier}
        )
        self._record_response(evidence, response)
        actual_name = str(response.get("name", ""))
        actual_arn = str(response.get(arn_key, ""))
        self._guard(kind, actual_name)
        arn_parts = actual_arn.split(":", 5)
        expected_account = str(ownership.get("expected_account_id", ""))
        expected_region = str(ownership.get("expected_region", ""))
        if (
            actual_name != expected_name
            or actual_arn != expected_arn
            or len(arn_parts) != 6
            or arn_parts[3] != expected_region
            or arn_parts[4] != expected_account
        ):
            raise StepError(
                f"{kind} '{identifier}' ownership changed after approval",
                "stop teardown, recapture provider metadata, and approve a new plan",
            )
        expected_tags = ownership.get("expected_tags", {})
        if not isinstance(expected_tags, Mapping):
            raise StepError(
                f"{kind} '{identifier}' ownership tags are invalid",
                "store tags as a JSON object in the immutable resource metadata",
            )
        if not expected_tags:
            raise StepError(
                f"{kind} '{identifier}' approved ownership tags are empty",
                "capture exact project ownership tags before approval",
            )
        if not self._has_operation(client, "ListTagsForResource"):
            raise StepError(
                f"{kind} '{identifier}' tags cannot be reverified",
                "upgrade botocore before destructive execution",
            )
        tag_response = client.list_tags_for_resource(resourceArn=actual_arn)
        self._record_response(evidence, tag_response)
        actual_tags = {str(key): str(value) for key, value in tag_response.get("tags", {}).items()}
        expected_normalized = {str(key): str(value) for key, value in expected_tags.items()}
        self._require_exact_agentcore_tags(kind, identifier, actual_tags)
        if actual_tags != expected_normalized:
            raise StepError(
                f"{kind} '{identifier}' ownership tags changed after approval",
                "stop teardown and regenerate the approved plan",
            )
        return response

    # -- container / compute ------------------------------------------------

    def sweep_ecr_repository(
        self,
        repo_name: str,
        region: str,
        *,
        verify_ownership: bool = False,
        strict: bool = False,
    ) -> list[str]:
        """Delete one exact ECR repository without registry-wide enumeration."""
        import boto3
        from botocore.exceptions import BotoCoreError, ClientError

        removed: list[str] = []
        client = boto3.client("ecr", region_name=region)
        try:
            if verify_ownership:
                self._guard("ECR repository", repo_name)
                repositories = client.describe_repositories(repositoryNames=[repo_name]).get(
                    "repositories", []
                )
                if len(repositories) != 1:
                    raise StepError(
                        f"refusing to delete ECR repository '{repo_name}': "
                        "exact repository metadata was not returned",
                        "verify the retained CloudFormation physical ID and rerun teardown",
                    )
                repository_arn = repositories[0]["repositoryArn"]
                tags = client.list_tags_for_resource(resourceArn=repository_arn).get("tags", [])
                self._require_owned_tags("ECR repository", repo_name, tags)
            client.delete_repository(repositoryName=repo_name, force=True)
            removed.append(f"ECR repository '{repo_name}'")
        except client.exceptions.RepositoryNotFoundException:
            warn(f"ECR repository '{repo_name}' not present")
        except StepError:
            raise
        except (ClientError, BotoCoreError) as e:
            if strict:
                raise StepError(
                    f"ECR repository '{repo_name}' deletion failed",
                    "the retained repository was not removed; KMS cleanup will not run",
                ) from e
            warn(f"ECR repository '{repo_name}' sweep skipped: {e}")
        return removed

    def sweep_signing_profile(
        self,
        profile_id: str,
        region: str,
        *,
        strict: bool = False,
    ) -> list[str]:
        """Cancel one exact, owned Signer profile without revoking signatures."""
        import boto3
        from botocore.exceptions import BotoCoreError, ClientError

        profile_name = self._signing_profile_name(profile_id)
        removed: list[str] = []
        client = boto3.client("signer", region_name=region)
        try:
            metadata = client.get_signing_profile(profileName=profile_name)
            tags = metadata.get("tags")
            if tags is None:
                resource_arn = metadata.get("arn") or metadata.get("profileVersionArn")
                if not resource_arn:
                    raise StepError(
                        f"refusing to cancel Signer profile '{profile_name}': "
                        "profile ARN is unavailable",
                        "verify the retained CloudFormation physical ID and rerun teardown",
                    )
                tags = client.list_tags_for_resource(resourceArn=resource_arn).get("tags", {})
            self._require_owned_tags("Signer profile", profile_name, tags)
            status = metadata.get("status")
            if status == "Active":
                client.cancel_signing_profile(profileName=profile_name)
                removed.append(f"Signer profile '{profile_name}' canceled")
            elif status in {"Canceled", "Revoked"}:
                warn(f"Signer profile '{profile_name}' already {status.lower()}")
            else:
                raise StepError(
                    f"Signer profile '{profile_name}' has unexpected status '{status}'",
                    "the profile was not changed; inspect it before rerunning hard teardown",
                )
        except client.exceptions.ResourceNotFoundException:
            warn(f"Signer profile '{profile_name}' not present")
        except StepError:
            raise
        except (ClientError, BotoCoreError) as e:
            if strict:
                raise StepError(
                    f"Signer profile '{profile_name}' cancellation failed",
                    "the retained profile was not canceled; KMS cleanup will not run",
                ) from e
            warn(f"Signer profile '{profile_name}' sweep skipped: {e}")
        return removed

    @staticmethod
    def _signing_profile_name(profile_id: str) -> str:
        """Normalize a CloudFormation physical ID or Signer ARN to a name."""
        marker = "/signing-profiles/"
        if marker in profile_id:
            return profile_id.split(marker, 1)[1].split("/", 1)[0]
        return profile_id.rsplit("/", 1)[-1]

    def sweep_codebuild_project(
        self,
        project_name: str,
        region: str,
        *,
        strict: bool = False,
    ) -> list[str]:
        """Delete the CodeBuild project, failing closed for hard teardown."""
        import boto3
        from botocore.exceptions import BotoCoreError, ClientError

        removed: list[str] = []
        client = boto3.client("codebuild", region_name=region)
        try:
            existing = client.batch_get_projects(names=[project_name]).get("projects", [])
            if not existing:
                warn(f"CodeBuild project '{project_name}' not present")
                return removed
            client.delete_project(name=project_name)
            removed.append(f"CodeBuild project '{project_name}'")
        except (ClientError, BotoCoreError) as e:
            if strict:
                raise StepError(
                    f"CodeBuild project '{project_name}' deletion failed",
                    "the governed hard teardown plan stopped before dependent resources",
                ) from e
            warn(f"CodeBuild project '{project_name}' sweep skipped: {e}")
        return removed

    def sweep_codebuild_report_group(
        self,
        report_group_arn: str,
        region: str,
        *,
        strict: bool = False,
    ) -> list[str]:
        """Delete a CodeBuild report group and its reports (best-effort)."""
        self._guard("CodeBuild report group", report_group_arn)

        import boto3
        from botocore.exceptions import BotoCoreError, ClientError

        removed: list[str] = []
        client = boto3.client("codebuild", region_name=region)
        try:
            client.delete_report_group(arn=report_group_arn, deleteReports=True)
            removed.append(f"CodeBuild report group '{report_group_arn}'")
        except (ClientError, BotoCoreError) as e:
            if "ResourceNotFoundException" not in str(e):
                if strict:
                    raise StepError(
                        f"CodeBuild report group '{report_group_arn}' deletion failed",
                        "the retained report group was not removed; KMS cleanup will not run",
                    ) from e
                warn(f"CodeBuild report group '{report_group_arn}' sweep skipped: {e}")
        return removed

    def sweep_lambda_function(
        self,
        function_name: str,
        region: str,
        *,
        strict: bool = False,
    ) -> list[str]:
        """Delete a Lambda function (best-effort; degrades gracefully when absent).

        Follows a light guard: a name that does not contain the token is skipped
        with a warning rather than deleted (warn-and-skip, not raise, to match the
        original behavior for compute functions).
        """
        import boto3
        from botocore.exceptions import BotoCoreError, ClientError

        removed: list[str] = []
        if self._token not in (function_name or ""):
            if strict:
                raise StepError(
                    f"refusing to delete Lambda function '{function_name}'",
                    f"the exact function name must contain ownership token '{self._token}'",
                )
            warn(
                f"Lambda function '{function_name}' sweep skipped: "
                f"name does not contain '{self._token}'"
            )
            return removed

        client = boto3.client("lambda", region_name=region)
        try:
            client.delete_function(FunctionName=function_name)
            removed.append(f"Lambda function '{function_name}'")
        except client.exceptions.ResourceNotFoundException:
            warn(f"Lambda function '{function_name}' not present")
        except (ClientError, BotoCoreError) as e:
            if strict:
                raise StepError(
                    f"Lambda function '{function_name}' deletion failed",
                    "the governed hard teardown plan stopped before dependent resources",
                ) from e
            warn(f"Lambda function '{function_name}' sweep skipped: {e}")
        return removed

    # -- data stores (guarded) ----------------------------------------------

    def sweep_s3_bucket(
        self,
        bucket: str,
        region: str,
        *,
        strict: bool = False,
    ) -> list[str]:
        """Empty the bucket (all versions + delete markers), then delete it.

        GUARD: only runs for a project-owned bucket name; otherwise raises
        :class:`StepError` before any AWS call. In strict retained-resource
        mode, partial deletes and Object Lock data are terminal so dependent
        KMS keys cannot be scheduled for deletion.
        """
        self._guard("S3 bucket", bucket)

        import boto3
        from botocore.exceptions import BotoCoreError, ClientError

        removed: list[str] = []
        client = boto3.client("s3", region_name=region)
        try:
            client.head_bucket(Bucket=bucket)
        except ClientError as e:
            code = e.response.get("Error", {}).get("Code", "")
            if code in ("404", "NoSuchBucket"):
                warn(f"S3 bucket '{bucket}' not present")
            else:
                if strict:
                    raise StepError(
                        f"S3 bucket '{bucket}' is not accessible",
                        "retained data could not be inventoried; KMS cleanup will not run",
                    ) from e
                warn(f"S3 bucket '{bucket}' not accessible; sweep skipped: {e}")
            return removed
        except BotoCoreError as e:
            if strict:
                raise StepError(
                    f"S3 bucket '{bucket}' is not accessible",
                    "retained data could not be inventoried; KMS cleanup will not run",
                ) from e
            warn(f"S3 bucket '{bucket}' sweep skipped: {e}")
            return removed

        try:
            objects = self._list_s3_versions(client, bucket)
            deleted = 0
            delete_errors: list[dict] = []
            for i in range(0, len(objects), 1000):
                batch = objects[i : i + 1000]
                response = client.delete_objects(
                    Bucket=bucket,
                    Delete={"Objects": batch, "Quiet": True},
                )
                errors = response.get("Errors", [])
                delete_errors.extend(errors)
                deleted += len(batch) - len(errors)
            if deleted:
                removed.append(f"S3 objects in '{bucket}' ({deleted})")
            if strict:
                remaining = self._list_s3_versions(client, bucket)
                if delete_errors or remaining:
                    self._raise_retained_s3_error(
                        client,
                        bucket,
                        remaining=remaining,
                        delete_errors=delete_errors,
                    )
            client.delete_bucket(Bucket=bucket)
            removed.append(f"S3 bucket '{bucket}'")
        except StepError:
            raise
        except (ClientError, BotoCoreError) as e:
            if strict:
                raise StepError(
                    f"S3 bucket '{bucket}' deletion did not complete",
                    "retained data may remain; KMS cleanup will not run",
                ) from e
            warn(f"S3 bucket '{bucket}' sweep incomplete: {e}")
        return removed

    @staticmethod
    def _list_s3_versions(client, bucket: str) -> list[dict]:
        """List exact object versions and delete markers for one bucket."""
        objects: list[dict] = []
        paginator = client.get_paginator("list_object_versions")
        for page in paginator.paginate(Bucket=bucket):
            objects.extend(
                {"Key": item["Key"], "VersionId": item["VersionId"]}
                for item in page.get("Versions", []) + page.get("DeleteMarkers", [])
            )
        return objects

    def _raise_retained_s3_error(
        self,
        client,
        bucket: str,
        *,
        remaining: list[dict],
        delete_errors: list[dict],
    ) -> None:
        """Describe undeletable Object Lock data and fail closed."""
        from botocore.exceptions import BotoCoreError, ClientError

        kms_key = "unknown"
        try:
            rules = (
                client.get_bucket_encryption(Bucket=bucket)
                .get("ServerSideEncryptionConfiguration", {})
                .get("Rules", [])
            )
            for rule in rules:
                default = rule.get("ApplyServerSideEncryptionByDefault", {})
                if default.get("SSEAlgorithm") == "aws:kms":
                    kms_key = default.get("KMSMasterKeyID", "unknown")
                    break
        except (ClientError, BotoCoreError):
            pass

        object_lock_enabled = False
        try:
            configuration = client.get_object_lock_configuration(Bucket=bucket)
            object_lock_enabled = (
                configuration.get("ObjectLockConfiguration", {}).get("ObjectLockEnabled")
                == "Enabled"
            )
        except ClientError as e:
            code = e.response.get("Error", {}).get("Code", "")
            if code not in {
                "ObjectLockConfigurationNotFoundError",
                "NoSuchObjectLockConfiguration",
            }:
                raise StepError(
                    f"S3 bucket '{bucket}' retained-data inspection failed",
                    "Object Lock state is unknown; KMS cleanup will not run",
                ) from e
        except BotoCoreError as e:
            raise StepError(
                f"S3 bucket '{bucket}' retained-data inspection failed",
                "Object Lock state is unknown; KMS cleanup will not run",
            ) from e

        compliance_versions: list[str] = []
        if object_lock_enabled:
            for item in remaining:
                try:
                    retention = client.get_object_retention(
                        Bucket=bucket,
                        Key=item["Key"],
                        VersionId=item["VersionId"],
                    ).get("Retention", {})
                except (ClientError, BotoCoreError) as e:
                    raise StepError(
                        f"S3 bucket '{bucket}' retained-data inspection failed",
                        "an object version's retention is unknown; KMS cleanup will not run",
                    ) from e
                if retention.get("Mode") == "COMPLIANCE":
                    compliance_versions.append(f"{item['Key']}@{item['VersionId']}")

        if compliance_versions:
            sample = ", ".join(compliance_versions[:3])
            raise _ProtectedComplianceRetention(
                bucket=bucket,
                kms_key=kms_key,
                version_count=len(compliance_versions),
                sample=sample,
            )

        error_summary = ", ".join(
            f"{item.get('Key', '?')}:{item.get('Code', 'Unknown')}" for item in delete_errors[:3]
        )
        reason = (
            f"delete_objects returned {len(delete_errors)} error(s): {error_summary}"
            if delete_errors
            else f"{len(remaining)} object version(s) remain"
        )
        raise StepError(
            f"S3 bucket '{bucket}' retained deletion is incomplete",
            f"{reason}; preserve KMS key '{kms_key}' and resolve the retained data",
        )

    def sweep_sqs_queue(
        self,
        queue_url: str,
        region: str,
        *,
        strict: bool = False,
    ) -> list[str]:
        """Delete one exact, owned SQS queue without listing account queues."""
        self._guard("SQS queue", queue_url)

        import boto3
        from botocore.exceptions import BotoCoreError, ClientError

        removed: list[str] = []
        client = boto3.client("sqs", region_name=region)
        try:
            attributes = client.get_queue_attributes(
                QueueUrl=queue_url,
                AttributeNames=["QueueArn"],
            ).get("Attributes", {})
            if not attributes.get("QueueArn"):
                raise StepError(
                    f"refusing to delete SQS queue '{queue_url}': QueueArn is unavailable",
                    "verify the retained CloudFormation physical ID and rerun teardown",
                )
            tags = client.list_queue_tags(QueueUrl=queue_url).get("Tags", {})
            self._require_owned_tags("SQS queue", queue_url, tags)
            client.delete_queue(QueueUrl=queue_url)
            removed.append(f"SQS queue '{queue_url}'")
        except client.exceptions.QueueDoesNotExist:
            warn(f"SQS queue '{queue_url}' not present")
        except StepError:
            raise
        except (ClientError, BotoCoreError) as e:
            if strict:
                raise StepError(
                    f"SQS queue '{queue_url}' deletion failed",
                    "the retained queue was not removed; KMS cleanup will not run",
                ) from e
            warn(f"SQS queue '{queue_url}' sweep skipped: {e}")
        return removed

    def sweep_dynamodb_table(
        self,
        table_name: str,
        region: str,
        *,
        strict: bool = False,
        allow_disable_deletion_protection: bool = False,
    ) -> list[str]:
        """Delete the DynamoDB table and wait. GUARD: project-owned name only.

        Waiting is a correctness boundary for hard teardown: a customer-managed
        KMS key must not be disabled or scheduled for deletion while DynamoDB is
        still asynchronously deleting a table encrypted by that key.
        """
        self._guard("DynamoDB table", table_name)

        import boto3
        from botocore.exceptions import BotoCoreError, ClientError, WaiterError

        removed: list[str] = []
        client = boto3.client("dynamodb", region_name=region)
        try:
            describe_table = getattr(client, "describe_table", None)
            current = (
                describe_table(TableName=table_name).get("Table", {})
                if callable(describe_table)
                else {}
            )
            if current.get("DeletionProtectionEnabled"):
                if not allow_disable_deletion_protection:
                    raise StepError(
                        f"DynamoDB table '{table_name}' has deletion protection enabled",
                        "authorize the disable_protection action in the immutable plan",
                    )
                client.update_table(
                    TableName=table_name,
                    DeletionProtectionEnabled=False,
                )
                client.get_waiter("table_exists").wait(
                    TableName=table_name,
                    WaiterConfig={"Delay": 2, "MaxAttempts": 150},
                )
            client.delete_table(TableName=table_name)
            client.get_waiter("table_not_exists").wait(
                TableName=table_name,
                WaiterConfig={"Delay": 5, "MaxAttempts": 120},
            )
            removed.append(f"DynamoDB table '{table_name}'")
        except client.exceptions.ResourceNotFoundException:
            warn(f"DynamoDB table '{table_name}' not present")
        except WaiterError as e:
            raise StepError(
                f"DynamoDB table '{table_name}' deletion did not complete",
                "do not delete or disable its KMS key; resolve the table deletion "
                "failure and rerun hard teardown",
            ) from e
        except (ClientError, BotoCoreError) as e:
            if strict:
                raise StepError(
                    f"DynamoDB table '{table_name}' deletion failed",
                    "the retained table was not removed; KMS cleanup will not run",
                ) from e
            warn(f"DynamoDB table '{table_name}' sweep skipped: {e}")
        return removed

    def sweep_secrets_manager_secret(
        self,
        secret_id: str,
        region: str,
        *,
        strict: bool = False,
        verify_ownership: bool = False,
    ) -> list[str]:
        """Force-delete one exact Secrets Manager secret.

        Application-owned imperative secrets use the name guard. A generated
        CloudFormation physical name may not contain the application token, so
        retained-stack reconciliation may instead require exact service tags
        before deletion. The two ownership modes are intentionally exclusive:
        callers cannot bypass both the name guard and provider ownership proof.
        """
        if not verify_ownership:
            self._guard("secret", secret_id)

        import boto3
        from botocore.exceptions import BotoCoreError, ClientError

        removed: list[str] = []
        client = boto3.client("secretsmanager", region_name=region)
        try:
            if verify_ownership:
                metadata = client.describe_secret(SecretId=secret_id)
                arn = str(metadata.get("ARN", ""))
                if not arn:
                    raise StepError(
                        f"refusing to delete secret '{secret_id}': ARN is unavailable",
                        "verify the retained CloudFormation physical ID and rerun teardown",
                    )
                tags = metadata.get("Tags", [])
                self._require_owned_tags("secret", secret_id, tags)
            client.delete_secret(SecretId=secret_id, ForceDeleteWithoutRecovery=True)
            removed.append(f"Secrets Manager secret '{secret_id}'")
        except client.exceptions.ResourceNotFoundException:
            warn(f"Secrets Manager secret '{secret_id}' not present")
        except StepError:
            raise
        except (ClientError, BotoCoreError) as e:
            if strict:
                raise StepError(
                    f"Secrets Manager secret '{secret_id}' deletion failed",
                    "the retained secret was not removed; KMS cleanup will not run",
                ) from e
            warn(f"Secrets Manager secret '{secret_id}' sweep skipped: {e}")
        return removed

    def capture_elasticache_ownership(
        self,
        replication_group_id: str,
        region: str,
        *,
        missing_ok: bool = False,
    ) -> dict[str, object] | None:
        """Capture exact replication-group tags and every current snapshot."""
        import boto3

        self._guard("ElastiCache replication group", replication_group_id)
        client = boto3.client("elasticache", region_name=region)
        try:
            groups = client.describe_replication_groups(
                ReplicationGroupId=replication_group_id
            ).get("ReplicationGroups", [])
        except client.exceptions.ReplicationGroupNotFoundFault as error:
            if missing_ok:
                warn(f"ElastiCache replication group '{replication_group_id}' not present")
                return None
            raise StepError(
                f"ElastiCache replication group '{replication_group_id}' is not present",
                "refresh the approved inventory or use missing_ok only for an idempotent resume",
            ) from error
        if len(groups) != 1:
            raise StepError(
                f"ElastiCache replication group '{replication_group_id}' is ambiguous",
                "do not approve teardown until exact inventory succeeds",
            )
        group = groups[0]
        arn = str(group.get("ARN", ""))
        tags = {
            str(item.get("Key", "")): str(item.get("Value", ""))
            for item in client.list_tags_for_resource(ResourceName=arn).get("TagList", ())
            if item.get("Key")
        }
        self._require_owned_tags(
            "ElastiCache replication group",
            replication_group_id,
            tags,
        )
        snapshots: list[dict] = []
        marker = None
        while True:
            request = {"ReplicationGroupId": replication_group_id}
            if marker:
                request["Marker"] = marker
            response = client.describe_snapshots(**request)
            snapshots.extend(response.get("Snapshots", ()))
            marker = response.get("Marker")
            if not marker:
                break
        return {
            "replication_group_arn": arn,
            "expected_tags": tags,
            "kms_key_id": str(group.get("KmsKeyId", "")),
            "snapshot_retention_limit": int(group.get("SnapshotRetentionLimit", 0)),
            "snapshots": sorted(
                (
                    {
                        "name": str(snapshot.get("SnapshotName", "")),
                        "source": str(snapshot.get("SnapshotSource", "")),
                        "kms_key_id": str(snapshot.get("KmsKeyId", "")),
                    }
                    for snapshot in snapshots
                    if snapshot.get("SnapshotName")
                ),
                key=lambda item: item["name"],
            ),
        }

    def sweep_memory(
        self,
        memory_id: str,
        region: str,
        *,
        strict: bool = False,
    ) -> list[str]:
        """Delete an AgentCore Memory resource by ID or CloudFormation ARN."""
        from botocore.exceptions import BotoCoreError, ClientError

        removed: list[str] = []
        # CloudFormation exposes the retained resource's physical identifier as
        # an ARN, while DeleteMemory accepts only the short memory ID.
        resolved_memory_id = (
            memory_id.rsplit("/", 1)[-1] if memory_id.startswith("arn:") else memory_id
        )
        self._guard("AgentCore Memory", resolved_memory_id)
        try:
            client = self._agentcore_control_client(region)
        except (ClientError, BotoCoreError, Exception) as e:  # noqa: BLE001
            if strict:
                raise StepError(
                    f"AgentCore Memory '{memory_id}' client initialization failed",
                    "the retained memory was not removed; KMS cleanup will not run",
                ) from e
            warn(f"AgentCore Memory '{memory_id}' sweep skipped (no control client): {e}")
            return removed

        if not self._has_operation(client, "DeleteMemory"):
            if strict:
                raise StepError(
                    f"AgentCore Memory '{memory_id}' cannot be deleted by this SDK",
                    "upgrade the AWS SDK before hard teardown; KMS cleanup will not run",
                )
            warn(f"AgentCore Memory '{memory_id}' sweep skipped: DeleteMemory not in SDK")
            return removed

        try:
            client.delete_memory(memoryId=resolved_memory_id)
            if self._has_operation(client, "GetMemory"):
                for _attempt in range(120):
                    try:
                        response = client.get_memory(memoryId=resolved_memory_id)
                    except client.exceptions.ResourceNotFoundException:
                        break
                    status = str((response.get("memory") or {}).get("status", "")).upper()
                    if status == "FAILED":
                        if strict:
                            raise StepError(
                                f"AgentCore Memory '{memory_id}' deletion failed",
                                "the memory entered FAILED; KMS cleanup will not run",
                            )
                        warn(f"AgentCore Memory '{memory_id}' deletion entered FAILED")
                        return removed
                    time.sleep(5)
                else:
                    if strict:
                        raise StepError(
                            f"AgentCore Memory '{memory_id}' deletion did not complete",
                            "the memory still exists after ten minutes; KMS cleanup will not run",
                        )
                    warn(f"AgentCore Memory '{memory_id}' deletion did not complete")
                    return removed
            removed.append(f"AgentCore Memory '{memory_id}'")
        except client.exceptions.ResourceNotFoundException:
            warn(f"AgentCore Memory '{memory_id}' not present")
        except StepError:
            raise
        except (ClientError, BotoCoreError) as e:
            if strict:
                raise StepError(
                    f"AgentCore Memory '{memory_id}' deletion failed",
                    "the retained memory was not removed; KMS cleanup will not run",
                ) from e
            warn(f"AgentCore Memory '{memory_id}' sweep skipped: {e}")
        return removed

    def sweep_memories_by_prefix(
        self,
        prefix: str,
        region: str,
        *,
        strict: bool = False,
    ) -> list[str]:
        """Discover exact AgentCore Memory IDs by owned prefix, then delete them."""
        memory_ids = self.discover_memories_by_prefix(prefix, region, strict=strict)
        removed: list[str] = []
        for memory_id in memory_ids:
            removed += self.sweep_memory(memory_id, region, strict=strict)
        return removed

    def discover_memories_by_prefix(
        self,
        prefix: str,
        region: str,
        *,
        strict: bool = False,
    ) -> tuple[str, ...]:
        """Return exact owned Memory IDs without mutating them."""
        from botocore.exceptions import BotoCoreError, ClientError

        self._guard("AgentCore Memory prefix", prefix)
        try:
            client = self._agentcore_control_client(region)
            if not self._has_operation(client, "ListMemories"):
                raise StepError(
                    "AgentCore Memory discovery is unavailable",
                    "upgrade the AWS SDK before hard teardown; KMS cleanup will not run",
                )
            memories: list[dict] = []
            next_token = None
            while True:
                request = {"nextToken": next_token} if next_token else {}
                response = client.list_memories(**request)
                memories.extend(response.get("memories", []))
                next_token = response.get("nextToken")
                if not next_token:
                    break
        except StepError:
            raise
        except (ClientError, BotoCoreError, Exception) as e:  # noqa: BLE001
            if strict:
                raise StepError(
                    f"AgentCore Memory prefix '{prefix}' discovery failed",
                    "retained memories may remain; KMS cleanup will not run",
                ) from e
            warn(f"AgentCore Memory prefix '{prefix}' discovery skipped: {e}")
            return ()

        return tuple(
            candidate
            for memory in memories
            if (candidate := str(memory.get("id", ""))).startswith(prefix)
        )

    def sweep_gateway(
        self,
        gateway_id: str,
        region: str,
        *,
        ownership: Mapping[str, object] | None = None,
        evidence: MutableMapping[str, object] | None = None,
        strict: bool = False,
        timeout: float = 300.0,
        interval: float = 5.0,
    ) -> list[str]:
        """Delete an ownership-proven Gateway after all paginated targets are absent."""
        from botocore.exceptions import BotoCoreError, ClientError

        removed: list[str] = []
        try:
            client = self._agentcore_control_client(region)
        except (ClientError, BotoCoreError, Exception) as e:  # noqa: BLE001
            if strict:
                raise StepError(
                    f"AgentCore Gateway '{gateway_id}' client initialization failed",
                    "the Gateway remains present; dependent cleanup is blocked",
                ) from e
            warn(f"AgentCore Gateway '{gateway_id}' sweep skipped (no control client): {e}")
            return []

        required = {
            "GetGateway",
            "ListGatewayRules",
            "DeleteGatewayRule",
            "ListGatewayTargets",
            "DeleteGatewayTarget",
            "DeleteGateway",
        }
        missing = sorted(
            operation for operation in required if not self._has_operation(client, operation)
        )
        if missing:
            error = StepError(
                f"AgentCore Gateway cleanup operations are unavailable: {', '.join(missing)}",
                "upgrade botocore before destructive execution",
            )
            if strict:
                raise error
            warn(str(error))
            return []
        try:
            current = self._verify_agentcore_ownership(
                client=client,
                kind="AgentCore Gateway",
                identifier=gateway_id,
                ownership=ownership,
                get_operation="GetGateway",
                request_key="gatewayIdentifier",
                arn_key="gatewayArn",
                evidence=evidence,
            )
            deadline = time.monotonic() + timeout
            rules = self._gateway_rules(client, gateway_id, evidence=evidence)
            actual_rule_ids = {str(rule.get("ruleId", "")) for rule in rules if rule.get("ruleId")}
            if actual_rule_ids != set(ownership.get("rule_ids", ())):
                raise StepError(
                    f"AgentCore Gateway '{gateway_id}' rules changed after approval",
                    "capture and approve a new exact child-resource scope",
                )
            for rule in rules:
                rule_id = str(rule.get("ruleId", ""))
                if not rule_id:
                    raise StepError(
                        f"AgentCore Gateway '{gateway_id}' returned a rule without ruleId",
                        "inspect the current SDK response before hard teardown",
                    )
                try:
                    response = client.delete_gateway_rule(
                        gatewayIdentifier=gateway_id,
                        ruleId=rule_id,
                    )
                    self._record_response(evidence, response)
                except client.exceptions.ResourceNotFoundException:
                    continue
                removed.append(f"gateway rule/rate-limit '{rule_id}'")
            self._wait_gateway_rules_gone(
                client,
                gateway_id,
                deadline=deadline,
                interval=interval,
                evidence=evidence,
            )
            targets = self._gateway_targets(client, gateway_id, evidence=evidence)
            actual_target_ids = {
                str(target.get("targetId", "")) for target in targets if target.get("targetId")
            }
            if actual_target_ids != set(ownership.get("target_ids", ())):
                raise StepError(
                    f"AgentCore Gateway '{gateway_id}' targets changed after approval",
                    "capture and approve a new exact child-resource scope",
                )
            for target in targets:
                target_id = str(target.get("targetId", ""))
                if not target_id:
                    raise StepError(
                        f"AgentCore Gateway '{gateway_id}' returned a target without targetId",
                        "upgrade botocore and inspect the control-plane response",
                    )
                self._delete_gateway_target(
                    client,
                    gateway_id,
                    target_id,
                    deadline=deadline,
                    interval=interval,
                    evidence=evidence,
                )
                removed.append(f"gateway target '{target_id}'")
            self._wait_gateway_targets_gone(
                client,
                gateway_id,
                deadline=deadline,
                interval=interval,
                evidence=evidence,
            )
            if str(current.get("status", "")).upper() != "DELETING":
                response = client.delete_gateway(gatewayIdentifier=gateway_id)
                self._record_response(evidence, response)
            self._wait_agentcore_absent(
                client,
                get_method="get_gateway",
                request={"gatewayIdentifier": gateway_id},
                deadline=deadline,
                interval=interval,
                label=f"AgentCore Gateway '{gateway_id}'",
                evidence=evidence,
            )
            removed.append(f"AgentCore Gateway '{gateway_id}'")
            return removed
        except client.exceptions.ResourceNotFoundException:
            warn(f"AgentCore Gateway '{gateway_id}' not present")
            return removed
        except StepError:
            raise
        except (ClientError, BotoCoreError) as e:
            if strict:
                raise StepError(
                    f"AgentCore Gateway '{gateway_id}' deletion failed",
                    "the hard teardown plan stopped before dependent resources",
                ) from e
            warn(f"AgentCore Gateway '{gateway_id}' sweep skipped: {e}")
            return removed

    def _gateway_targets(
        self,
        client,
        gateway_id: str,
        *,
        evidence: MutableMapping[str, object] | None = None,
    ) -> list[dict]:
        return [
            item
            for page in self._operation_pages(
                client,
                "ListGatewayTargets",
                result_key="items",
                request={"gatewayIdentifier": gateway_id},
                evidence=evidence,
            )
            for item in page.get("items", ())
        ]

    def _gateway_rules(
        self,
        client,
        gateway_id: str,
        *,
        evidence: MutableMapping[str, object] | None = None,
    ) -> list[dict]:
        return [
            item
            for page in self._operation_pages(
                client,
                "ListGatewayRules",
                result_key="gatewayRules",
                request={"gatewayIdentifier": gateway_id},
                evidence=evidence,
            )
            for item in page.get("gatewayRules", ())
        ]

    def _wait_gateway_rules_gone(
        self,
        client,
        gateway_id: str,
        *,
        deadline: float,
        interval: float,
        evidence: MutableMapping[str, object] | None = None,
    ) -> None:
        delay = interval
        while time.monotonic() < deadline:
            self._record_poll(evidence)
            if not self._gateway_rules(client, gateway_id, evidence=evidence):
                return
            time.sleep(delay)
            delay = self._next_delay(delay)
        raise StepError(
            f"AgentCore Gateway '{gateway_id}' rules/rate limits remain",
            "do not delete the Gateway until every governed rule is absent",
        )

    def _delete_gateway_target(
        self,
        client,
        gateway_id: str,
        target_id: str,
        *,
        deadline: float,
        interval: float,
        evidence: MutableMapping[str, object] | None = None,
    ) -> None:
        pending_auth = {
            "CREATE_PENDING_AUTH",
            "UPDATE_PENDING_AUTH",
            "SYNCHRONIZE_PENDING_AUTH",
        }
        delay = interval
        while self._has_operation(client, "GetGatewayTarget"):
            try:
                response = client.get_gateway_target(
                    gatewayIdentifier=gateway_id,
                    targetId=target_id,
                )
                self._record_response(evidence, response)
            except client.exceptions.ResourceNotFoundException:
                return
            status = str(response.get("status", "")).upper()
            if status == "DELETING":
                return
            if status not in pending_auth:
                break
            if time.monotonic() >= deadline:
                raise StepError(
                    f"gateway target '{target_id}' remained pending authorization",
                    "complete or reject the pending authorization before hard teardown",
                )
            self._record_poll(evidence)
            time.sleep(delay)
            delay = self._next_delay(delay)
        try:
            response = client.delete_gateway_target(
                gatewayIdentifier=gateway_id,
                targetId=target_id,
            )
            self._record_response(evidence, response)
        except client.exceptions.ResourceNotFoundException:
            return

    def _wait_gateway_targets_gone(
        self,
        client,
        gateway_id: str,
        *,
        deadline: float,
        interval: float,
        evidence: MutableMapping[str, object] | None = None,
    ) -> None:
        delay = interval
        while time.monotonic() < deadline:
            self._record_poll(evidence)
            if not self._gateway_targets(client, gateway_id, evidence=evidence):
                return
            time.sleep(delay)
            delay = self._next_delay(delay)
        raise StepError(
            f"AgentCore Gateway '{gateway_id}' targets were not fully deleted",
            "do not delete the Gateway or dependent resources until every target is absent",
        )

    @staticmethod
    def _wait_agentcore_absent(
        client,
        *,
        get_method: str,
        request: Mapping[str, str],
        deadline: float,
        interval: float,
        label: str,
        evidence: MutableMapping[str, object] | None = None,
    ) -> None:
        operation = getattr(client, get_method)
        delay = interval
        while time.monotonic() < deadline:
            ResourceSweeper._record_poll(evidence)
            try:
                response = operation(**dict(request))
                ResourceSweeper._record_response(evidence, response)
            except client.exceptions.ResourceNotFoundException:
                return
            status = str(response.get("status", "")).upper()
            if status in {
                "CREATE_FAILED",
                "DELETE_FAILED",
                "FAILED",
                "UPDATE_FAILED",
                "UPDATE_UNSUCCESSFUL",
            }:
                raise StepError(
                    f"{label} entered {status}",
                    "inspect status reasons before retrying teardown",
                )
            time.sleep(delay)
            delay = ResourceSweeper._next_delay(delay)
        raise StepError(
            f"{label} deletion did not complete",
            "the hard teardown plan stopped before dependent resources",
        )

    def sweep_registry(
        self,
        registry_id: str,
        region: str,
        *,
        ownership: Mapping[str, object] | None = None,
        evidence: MutableMapping[str, object] | None = None,
        strict: bool = False,
        timeout: float = 300.0,
        interval: float = 5.0,
    ) -> list[str]:
        """Delete all paginated records, then delete and confirm the Registry absent."""
        from botocore.exceptions import BotoCoreError, ClientError

        removed: list[str] = []
        try:
            client = self._agent_registry_control_client(region)
        except (ClientError, BotoCoreError, Exception) as e:  # noqa: BLE001
            if strict:
                raise StepError(
                    f"AgentCore Registry '{registry_id}' client initialization failed",
                    "the Registry remains present; dependent cleanup is blocked",
                ) from e
            warn(f"AgentCore Registry '{registry_id}' sweep skipped (no control client): {e}")
            return []
        required = {
            "GetRegistry",
            "ListRegistryRecords",
            "DeleteRegistryRecord",
            "DeleteRegistry",
        }
        missing = sorted(
            operation for operation in required if not self._has_operation(client, operation)
        )
        if missing:
            error = StepError(
                f"AgentCore Registry cleanup operations are unavailable: {', '.join(missing)}",
                "upgrade botocore before destructive execution",
            )
            if strict:
                raise error
            warn(str(error))
            return []
        try:
            current = self._verify_agentcore_ownership(
                client=client,
                kind="AgentCore Registry",
                identifier=registry_id,
                ownership=ownership,
                get_operation="GetRegistry",
                request_key="registryId",
                arn_key="registryArn",
                evidence=evidence,
            )
            deadline = time.monotonic() + timeout
            records = self._registry_records(client, registry_id, evidence=evidence)
            actual_record_ids = {
                str(record.get("recordId", "")) for record in records if record.get("recordId")
            }
            if actual_record_ids != set(ownership.get("record_ids", ())):
                raise StepError(
                    f"AgentCore Registry '{registry_id}' records changed after approval",
                    "capture and approve a new exact child-resource scope",
                )
            for record in records:
                record_id = str(record.get("recordId", ""))
                if not record_id:
                    raise StepError(
                        f"AgentCore Registry '{registry_id}' returned a record without recordId",
                        "upgrade botocore and inspect the control-plane response",
                    )
                try:
                    response = client.delete_registry_record(
                        registryId=registry_id,
                        recordId=record_id,
                    )
                    self._record_response(evidence, response)
                except client.exceptions.ResourceNotFoundException:
                    continue
                removed.append(f"registry record '{record_id}'")
            self._wait_registry_records_gone(
                client,
                registry_id,
                deadline=deadline,
                interval=interval,
                evidence=evidence,
            )
            if str(current.get("status", "")).upper() != "DELETING":
                response = client.delete_registry(registryId=registry_id)
                self._record_response(evidence, response)
            self._wait_agentcore_absent(
                client,
                get_method="get_registry",
                request={"registryId": registry_id},
                deadline=deadline,
                interval=interval,
                label=f"AgentCore Registry '{registry_id}'",
                evidence=evidence,
            )
            removed.append(f"AWS Agent Registry '{registry_id}'")
            return removed
        except client.exceptions.ResourceNotFoundException:
            warn(f"AWS Agent Registry '{registry_id}' not present")
            return removed
        except StepError:
            raise
        except (ClientError, BotoCoreError) as e:
            if strict:
                raise StepError(
                    f"AgentCore Registry '{registry_id}' deletion failed",
                    "the hard teardown plan stopped before dependent resources",
                ) from e
            warn(f"AWS Agent Registry '{registry_id}' sweep skipped: {e}")
            return removed

    def _registry_records(
        self,
        client,
        registry_id: str,
        *,
        evidence: MutableMapping[str, object] | None = None,
    ) -> list[dict]:
        return [
            item
            for page in self._operation_pages(
                client,
                "ListRegistryRecords",
                result_key="registryRecords",
                request={"registryId": registry_id},
                evidence=evidence,
            )
            for item in page.get("registryRecords", ())
        ]

    def _wait_registry_records_gone(
        self,
        client,
        registry_id: str,
        *,
        deadline: float,
        interval: float,
        evidence: MutableMapping[str, object] | None = None,
    ) -> None:
        delay = interval
        while time.monotonic() < deadline:
            self._record_poll(evidence)
            if not self._registry_records(client, registry_id, evidence=evidence):
                return
            time.sleep(delay)
            delay = self._next_delay(delay)
        raise StepError(
            f"AgentCore Registry '{registry_id}' records were not fully deleted",
            "do not delete the Registry or dependent resources until every record is absent",
        )

    # -- observability (guarded) --------------------------------------------

    def sweep_cloudwatch_alarms(self, name_prefix: str, region: str) -> list[str]:
        """Delete every CloudWatch metric alarm whose name starts with the prefix.

        GUARD: refuses a prefix that does not contain the token so a broad/empty
        prefix can never sweep unrelated alarms.
        """
        self._guard("CloudWatch alarm prefix", name_prefix)

        import boto3
        from botocore.exceptions import BotoCoreError, ClientError

        removed: list[str] = []
        client = boto3.client("cloudwatch", region_name=region)
        try:
            names = [
                a["AlarmName"]
                for page in client.get_paginator("describe_alarms").paginate(
                    AlarmNamePrefix=name_prefix
                )
                for a in page.get("MetricAlarms", [])
            ]
            if not names:
                warn(f"no CloudWatch alarms with prefix '{name_prefix}'")
                return removed
            client.delete_alarms(AlarmNames=names)
            for n in names:
                removed.append(f"CloudWatch alarm '{n}'")
        except (ClientError, BotoCoreError) as e:
            warn(f"CloudWatch alarms '{name_prefix}*' sweep skipped: {e}")
        return removed

    def sweep_dashboard(self, dashboard_name: str, region: str) -> list[str]:
        """Delete a CloudWatch dashboard by exact name. GUARD: project-owned only."""
        self._guard("CloudWatch dashboard", dashboard_name)

        import boto3
        from botocore.exceptions import BotoCoreError, ClientError

        removed: list[str] = []
        client = boto3.client("cloudwatch", region_name=region)
        try:
            client.delete_dashboards(DashboardNames=[dashboard_name])
            removed.append(f"CloudWatch dashboard '{dashboard_name}'")
        except (ClientError, BotoCoreError) as e:
            warn(f"CloudWatch dashboard '{dashboard_name}' sweep skipped: {e}")
        return removed

    def sweep_log_group(
        self,
        log_group: str,
        region: str,
        *,
        strict: bool = False,
    ) -> list[str]:
        """Delete a CloudWatch Logs log group by exact name. GUARD: project-owned."""
        self._guard("CloudWatch log group", log_group)

        import boto3
        from botocore.exceptions import BotoCoreError, ClientError

        removed: list[str] = []
        client = boto3.client("logs", region_name=region)
        try:
            client.delete_log_group(logGroupName=log_group)
            removed.append(f"CloudWatch log group '{log_group}'")
        except client.exceptions.ResourceNotFoundException:
            warn(f"CloudWatch log group '{log_group}' not present")
        except (ClientError, BotoCoreError) as e:
            if strict:
                raise StepError(
                    f"CloudWatch log group '{log_group}' deletion failed",
                    "the retained log group was not removed; KMS cleanup will not run",
                ) from e
            warn(f"CloudWatch log group '{log_group}' sweep skipped: {e}")
        return removed

    def sweep_log_groups_by_prefix(
        self,
        log_group_prefix: str,
        region: str,
        *,
        ownership_marker: str,
        strict: bool = False,
    ) -> list[str]:
        """Delete AWS-generated log groups under an ownership-proven prefix.

        Managed services append identifiers to log-group names after the stable
        resource name. The caller must therefore supply a project-specific
        marker embedded in an ``/aws/`` prefix. Broad markers and prefixes fail
        closed before CloudWatch Logs is queried.
        """

        if (
            not log_group_prefix.startswith("/aws/")
            or len(ownership_marker) < 8
            or ownership_marker not in log_group_prefix
        ):
            raise StepError(
                f"refusing broad CloudWatch log-group prefix {log_group_prefix!r}",
                "use an /aws/ prefix containing a stable ownership marker of at least 8 characters",
            )

        import boto3
        from botocore.exceptions import BotoCoreError, ClientError

        removed: list[str] = []
        client = boto3.client("logs", region_name=region)
        try:
            groups = [
                str(group["logGroupName"])
                for page in client.get_paginator("describe_log_groups").paginate(
                    logGroupNamePrefix=log_group_prefix
                )
                for group in page.get("logGroups", [])
                if str(group.get("logGroupName", "")).startswith(log_group_prefix)
            ]
            for group in groups:
                client.delete_log_group(logGroupName=group)
                removed.append(f"CloudWatch log group '{group}'")
            if not groups:
                warn(f"no CloudWatch log groups with owned prefix '{log_group_prefix}'")
        except (ClientError, BotoCoreError) as e:
            if strict:
                raise StepError(
                    f"CloudWatch log-group prefix '{log_group_prefix}' deletion failed",
                    "the owned generated logs were not fully removed",
                ) from e
            warn(f"CloudWatch log-group prefix '{log_group_prefix}' sweep skipped: {e}")
        return removed

    # -- IAM & CloudFormation -----------------------------------------------

    def sweep_iam_role(self, role_name: str, region: str) -> list[str]:
        """Detach managed policies, delete inline policies, then the role.

        IAM is global; ``region`` is accepted for signature parity and used to
        build the client.
        """
        import boto3
        from botocore.exceptions import BotoCoreError, ClientError

        removed: list[str] = []
        client = boto3.client("iam", region_name=region)
        try:
            for page in client.get_paginator("list_instance_profiles_for_role").paginate(
                RoleName=role_name
            ):
                for profile in page.get("InstanceProfiles", []):
                    profile_name = profile["InstanceProfileName"]
                    client.remove_role_from_instance_profile(
                        InstanceProfileName=profile_name,
                        RoleName=role_name,
                    )
                    client.delete_instance_profile(InstanceProfileName=profile_name)
                    removed.append(f"IAM instance profile '{profile_name}'")
            for page in client.get_paginator("list_attached_role_policies").paginate(
                RoleName=role_name
            ):
                for pol in page.get("AttachedPolicies", []):
                    client.detach_role_policy(RoleName=role_name, PolicyArn=pol["PolicyArn"])
            for page in client.get_paginator("list_role_policies").paginate(RoleName=role_name):
                for pol_name in page.get("PolicyNames", []):
                    client.delete_role_policy(RoleName=role_name, PolicyName=pol_name)
            client.delete_role(RoleName=role_name)
            removed.append(f"IAM role '{role_name}'")
        except client.exceptions.NoSuchEntityException:
            warn(f"IAM role '{role_name}' not present")
        except (ClientError, BotoCoreError) as e:
            warn(f"IAM role '{role_name}' sweep skipped: {e}")
        return removed

    def _sweep_stack_kms_key(self, key_id: str, region: str, *, strict: bool = False) -> list[str]:
        """Delete project aliases and schedule a stack-discovered KMS key deletion."""
        import boto3
        from botocore.exceptions import BotoCoreError, ClientError

        removed: list[str] = []
        client = boto3.client("kms", region_name=region)
        try:
            metadata = client.describe_key(KeyId=key_id).get("KeyMetadata", {})
            state = str(metadata.get("KeyState", ""))
            if state == "PendingDeletion":
                deletion_date = metadata.get("DeletionDate")
                suffix = f" for {deletion_date}" if deletion_date else ""
                return [f"KMS key '{key_id}' already scheduled for deletion{suffix}"]
            if state not in {"Enabled", "Disabled"}:
                raise StepError(
                    f"KMS key '{key_id}' is in unsupported state '{state or 'unknown'}'",
                    "hard teardown will not mutate aliases or key state until the key stabilizes",
                )
            aliases = client.list_aliases(KeyId=key_id).get("Aliases", [])
            for alias in aliases:
                alias_name = alias.get("AliasName", "")
                if alias_name.startswith("alias/aws/"):
                    continue
                self._guard("KMS alias", alias_name)
                client.delete_alias(AliasName=alias_name)
                removed.append(f"KMS alias '{alias_name}'")
            response = client.schedule_key_deletion(KeyId=key_id, PendingWindowInDays=7)
            deletion_date = response.get("DeletionDate")
            suffix = f" for {deletion_date}" if deletion_date else ""
            removed.append(f"KMS key '{key_id}' scheduled for deletion{suffix}")
        except client.exceptions.NotFoundException:
            warn(f"KMS key '{key_id}' not present")
        except StepError:
            raise
        except (ClientError, BotoCoreError) as e:
            if strict:
                raise StepError(
                    f"KMS key '{key_id}' could not be scheduled for deletion",
                    "hard teardown stops at the final KMS boundary",
                ) from e
            warn(f"KMS key '{key_id}' sweep skipped: {e}")
        return removed

    def ensure_retained_kms_key_available(
        self,
        key_id: str,
        region: str,
        *,
        strict: bool = False,
    ) -> list[str]:
        """Keep a CMK usable while immutable retained data depends on it.

        Canceling KMS deletion leaves the key disabled. This adapter therefore
        cancels a pending deletion and explicitly enables the key before
        reporting protected retention. It is idempotent for enabled keys.
        """
        import boto3
        from botocore.exceptions import BotoCoreError, ClientError

        client = boto3.client("kms", region_name=region)
        changed: list[str] = []
        try:
            metadata = client.describe_key(KeyId=key_id).get("KeyMetadata", {})
            state = str(metadata.get("KeyState", ""))
            if state == "PendingDeletion":
                client.cancel_key_deletion(KeyId=key_id)
                changed.append(f"KMS key '{key_id}' deletion canceled")
                state = "Disabled"
            if state == "Disabled":
                client.enable_key(KeyId=key_id)
                changed.append(f"KMS key '{key_id}' enabled for protected retention")
            elif state != "Enabled":
                raise StepError(
                    f"protected KMS key '{key_id}' is in unsupported state '{state or 'unknown'}'",
                    "restore the key before relying on immutable retained evidence",
                )
            if not changed:
                changed.append(f"protected retention preserved for KMS key '{key_id}'")
        except client.exceptions.NotFoundException as e:
            if strict:
                raise StepError(
                    f"protected KMS key '{key_id}' is absent",
                    "immutable retained data must keep an accessible encryption key",
                ) from e
            warn(f"protected KMS key '{key_id}' not present")
        except StepError:
            raise
        except (ClientError, BotoCoreError) as e:
            if strict:
                raise StepError(
                    f"protected KMS key '{key_id}' could not be restored",
                    "do not complete teardown while immutable retained data is inaccessible",
                ) from e
            warn(f"protected KMS key '{key_id}' availability check skipped: {e}")
        return changed

    def sweep_retained_kms_key(
        self, key_id: str, region: str, *, strict: bool = False
    ) -> list[str]:
        """Public hard-teardown adapter for one exact retained KMS key."""
        return self._sweep_stack_kms_key(key_id, region, strict=strict)

    def kms_key_is_protected(
        self, key_id: str, protected_kms_keys: set[str] | frozenset[str]
    ) -> bool:
        """Compare ARN, key-id, and alias representations exactly."""
        selected = self._kms_key_identifiers(key_id)
        protected: set[str] = set()
        for value in protected_kms_keys:
            protected.update(self._kms_key_identifiers(value))
        return bool(selected & protected)

    @staticmethod
    def _missing_stack(error: Exception) -> bool:
        """Return whether a CloudFormation error says the stack is absent."""
        try:
            response = error.response  # type: ignore[attr-defined]
            code = response.get("Error", {}).get("Code", "")
            message = response.get("Error", {}).get("Message", "")
            return code == "ValidationError" and "does not exist" in message
        except AttributeError:
            return False

    def _stack_resources(
        self,
        client,
        stack_name: str,
        *,
        strict: bool = False,
    ) -> list[dict] | None:
        """Capture a guarded stack's exact physical resources before deletion."""
        from botocore.exceptions import BotoCoreError, ClientError

        resources: list[dict] = []
        try:
            paginator = client.get_paginator("list_stack_resources")
            for page in paginator.paginate(StackName=stack_name):
                resources.extend(page.get("StackResourceSummaries", []))
        except ClientError as e:
            if self._missing_stack(e):
                warn(f"CloudFormation stack '{stack_name}' not present")
                return None
            if strict:
                raise StepError(
                    f"CloudFormation stack '{stack_name}' inventory failed",
                    "the stack was not deleted and retained-resource purge will not run",
                ) from e
            warn(f"CloudFormation stack '{stack_name}' resources unavailable: {e}")
        except BotoCoreError as e:
            if strict:
                raise StepError(
                    f"CloudFormation stack '{stack_name}' inventory failed",
                    "the stack was not deleted and retained-resource purge will not run",
                ) from e
            warn(f"CloudFormation stack '{stack_name}' resources unavailable: {e}")
        except Exception as e:  # noqa: BLE001 - fake clients and SDK model failures
            if strict:
                raise StepError(
                    f"CloudFormation stack '{stack_name}' inventory failed",
                    "the stack was not deleted and retained-resource purge will not run",
                ) from e
            warn(f"CloudFormation stack '{stack_name}' resources unavailable: {e}")
        return resources

    def capture_stack_resources(self, stack_name: str, region: str) -> list[dict]:
        """Capture exact stack children for approval without mutating AWS."""
        import boto3

        self._guard("CloudFormation stack", stack_name)
        resources = self._stack_resources(
            boto3.client("cloudformation", region_name=region),
            stack_name,
            strict=True,
        )
        return list(resources or ())

    def _purge_stack_resources(
        self,
        resources: list[dict],
        region: str,
        *,
        protected_kms_keys: set[str] | None = None,
        purge_kms: bool = True,
    ) -> list[str]:
        """Purge exact retained resources, scheduling KMS only after data succeeds."""
        removed: list[str] = []
        kms_resources: list[dict] = []
        normalized_protected_keys: set[str] = set()
        for key in protected_kms_keys or set():
            normalized_protected_keys.update(self._kms_key_identifiers(key))
        for resource in resources:
            if resource.get("ResourceType") == "AWS::KMS::Key":
                kms_resources.append(resource)
                continue
            physical_id = resource.get("PhysicalResourceId")
            resource_type = resource.get("ResourceType")
            if not physical_id:
                continue
            if resource_type == "AWS::S3::Bucket":
                try:
                    removed += self.sweep_s3_bucket(physical_id, region, strict=True)
                except _ProtectedComplianceRetention as retention:
                    normalized_protected_keys.update(self._kms_key_identifiers(retention.kms_key))
                    warn(
                        f"preserving compliance-locked S3 bucket '{retention.bucket}' "
                        f"and KMS key '{retention.kms_key}'"
                    )
                    removed.append(
                        f"protected retention preserved for S3 bucket '{retention.bucket}'"
                    )
            elif resource_type == "AWS::DynamoDB::Table":
                removed += self.sweep_dynamodb_table(
                    physical_id,
                    region,
                    strict=True,
                )
            elif resource_type == "AWS::SecretsManager::Secret":
                removed += self.sweep_secrets_manager_secret(
                    physical_id,
                    region,
                    strict=True,
                    verify_ownership=True,
                )
            elif resource_type == "AWS::Logs::LogGroup":
                removed += self.sweep_log_group(
                    physical_id,
                    region,
                    strict=True,
                )
            elif resource_type == "AWS::CodeBuild::ReportGroup":
                removed += self.sweep_codebuild_report_group(
                    physical_id,
                    region,
                    strict=True,
                )
            elif resource_type == "AWS::BedrockAgentCore::Memory":
                removed += self.sweep_memory(
                    physical_id,
                    region,
                    strict=True,
                )
            elif resource_type == "AWS::SQS::Queue":
                removed += self.sweep_sqs_queue(physical_id, region, strict=True)
            elif resource_type == "AWS::ECR::Repository":
                removed += self.sweep_ecr_repository(
                    physical_id,
                    region,
                    verify_ownership=True,
                    strict=True,
                )
            elif resource_type == "AWS::Signer::SigningProfile":
                removed += self.sweep_signing_profile(
                    physical_id,
                    region,
                    strict=True,
                )

        for resource in kms_resources if purge_kms else ():
            physical_id = resource.get("PhysicalResourceId")
            if physical_id:
                if self._kms_key_identifiers(physical_id) & normalized_protected_keys:
                    warn(
                        f"preserving KMS key '{physical_id}' because compliance-locked "
                        "S3 data still depends on it"
                    )
                    removed += self.ensure_retained_kms_key_available(
                        physical_id,
                        region,
                        strict=True,
                    )
                    continue
                removed += self._sweep_stack_kms_key(physical_id, region)
        return removed

    def _wait_for_retryable_network_stack_dependencies(
        self,
        cloudformation_client,
        stack_name: str,
        region: str,
        *,
        timeout_seconds: float | None = None,
        interval_seconds: float = 15.0,
        _ec2_client=None,
        _clock=time.monotonic,
        _sleeper=time.sleep,
    ) -> list[str]:
        """Wait until transient EC2 dependencies on failed stack children release.

        AgentCore and Lambda can retain requester-managed ENIs after their
        owning resources disappear. CloudFormation then leaves exact subnets
        and security groups in ``DELETE_FAILED``. Only these two known resource
        types are retried, and only after EC2 proves that their dependent ENIs
        and security-group references are absent.

        AgentCore documents that its shared VPC ENIs can remain for up to eight
        hours after the last agent using a subnet/security-group tuple is
        deleted. That provider window is enabled only when EC2 identifies a
        blocking interface as AgentCore-managed. Other transient dependencies
        retain the shorter generic timeout. An explicit ``timeout_seconds``
        overrides both defaults.
        """
        import boto3

        failed = [
            resource
            for resource in (self._stack_resources(cloudformation_client, stack_name) or [])
            if resource.get("ResourceStatus") == "DELETE_FAILED"
        ]
        supported = {"AWS::EC2::Subnet", "AWS::EC2::SecurityGroup"}
        if not failed or any(resource.get("ResourceType") not in supported for resource in failed):
            return []

        ec2 = _ec2_client or boto3.client("ec2", region_name=region)
        started_at = _clock()
        effective_timeout = (
            _TRANSIENT_NETWORK_DEPENDENCY_TIMEOUT_SECONDS
            if timeout_seconds is None
            else timeout_seconds
        )
        deadline = started_at + effective_timeout
        agentcore_wait_enabled = False
        delay = interval_seconds
        while True:
            blocked: list[str] = []
            agentcore_interfaces: set[str] = set()
            for resource in failed:
                physical_id = str(resource.get("PhysicalResourceId", ""))
                if not physical_id:
                    return []
                if resource.get("ResourceType") == "AWS::EC2::Subnet":
                    interfaces = ec2.describe_network_interfaces(
                        Filters=[{"Name": "subnet-id", "Values": [physical_id]}]
                    ).get("NetworkInterfaces", [])
                    if interfaces:
                        blocked.append(physical_id)
                        agentcore_interfaces.update(
                            str(interface.get("NetworkInterfaceId", ""))
                            for interface in interfaces
                            if self._is_agentcore_managed_eni(interface)
                            and interface.get("NetworkInterfaceId")
                        )
                else:
                    interfaces = ec2.describe_network_interfaces(
                        Filters=[{"Name": "group-id", "Values": [physical_id]}]
                    ).get("NetworkInterfaces", [])
                    ingress_refs = ec2.describe_security_groups(
                        Filters=[{"Name": "ip-permission.group-id", "Values": [physical_id]}]
                    ).get("SecurityGroups", [])
                    egress_refs = ec2.describe_security_groups(
                        Filters=[{"Name": "egress.ip-permission.group-id", "Values": [physical_id]}]
                    ).get("SecurityGroups", [])
                    if interfaces or ingress_refs or egress_refs:
                        blocked.append(physical_id)
                        agentcore_interfaces.update(
                            str(interface.get("NetworkInterfaceId", ""))
                            for interface in interfaces
                            if self._is_agentcore_managed_eni(interface)
                            and interface.get("NetworkInterfaceId")
                        )
            if not blocked:
                return [
                    str(resource["PhysicalResourceId"])
                    for resource in failed
                    if resource.get("PhysicalResourceId")
                ]
            if (
                agentcore_interfaces
                and timeout_seconds is None
                and not agentcore_wait_enabled
            ):
                agentcore_wait_enabled = True
                deadline = max(
                    deadline,
                    started_at + _AGENTCORE_ENI_RELEASE_TIMEOUT_SECONDS,
                )
                warn(
                    "waiting for Amazon Bedrock AgentCore-managed ENI release "
                    f"({', '.join(sorted(agentcore_interfaces))}); AWS documents "
                    "that shared VPC ENIs can persist for up to eight hours"
                )
            if _clock() >= deadline:
                return []
            _sleeper(delay)
            delay = self._next_delay(
                delay,
                ceiling=(
                    _AGENTCORE_ENI_POLL_CEILING_SECONDS
                    if agentcore_wait_enabled
                    else 20.0
                ),
            )

    @staticmethod
    def _is_agentcore_managed_eni(interface: Mapping[str, object]) -> bool:
        """Return whether EC2 identifies an ENI as AgentCore-managed."""
        tags = {
            str(tag.get("Key", "")): str(tag.get("Value", ""))
            for tag in interface.get("TagSet", [])
            if isinstance(tag, Mapping)
        }
        return (
            str(interface.get("InterfaceType", "")) == "agentic_ai"
            or tags.get("AmazonBedrockAgentCoreManaged", "").lower() == "true"
        )

    def purge_retained_stack_resources(
        self,
        resources: list[dict],
        region: str,
        *,
        protected_kms_keys: set[str] | None = None,
        purge_kms: bool = True,
    ) -> list[str]:
        """Public retained-resource reconciliation boundary.

        Non-KMS retained resources are removed first. KMS keys are processed
        only after those operations succeed, and keys protecting immutable
        compliance data are preserved.
        """
        return self._purge_stack_resources(
            resources,
            region,
            protected_kms_keys=protected_kms_keys,
            purge_kms=purge_kms,
        )

    @staticmethod
    def _retryable_nonempty_stack_buckets(client, stack_name: str) -> list[str]:
        """Return failed S3 buckets only when every failed resource is non-empty."""
        try:
            resources: list[dict] = []
            paginator = client.get_paginator("list_stack_resources")
            for page in paginator.paginate(StackName=stack_name):
                resources.extend(page.get("StackResourceSummaries", []))
        except Exception:  # noqa: BLE001 - failure remains terminal below
            return []

        failed = [
            resource for resource in resources if resource.get("ResourceStatus") == "DELETE_FAILED"
        ]
        if not failed:
            return []
        buckets: list[str] = []
        for resource in failed:
            reason = str(resource.get("ResourceStatusReason", "")).lower()
            physical_id = str(resource.get("PhysicalResourceId", ""))
            if (
                resource.get("ResourceType") != "AWS::S3::Bucket"
                or "not empty" not in reason
                or not physical_id
            ):
                return []
            buckets.append(physical_id)
        return buckets

    @staticmethod
    def _kms_key_identifiers(value: str) -> set[str]:
        """Return equivalent exact identifiers for one KMS key reference."""
        identifiers = {value}
        if ":key/" in value:
            identifiers.add(value.rsplit("/", 1)[-1])
        if value.startswith("alias/"):
            identifiers.add(value.removeprefix("alias/"))
        return identifiers

    def sweep_cloudformation_stack(
        self,
        stack_name: str,
        region: str,
        *,
        purge_retained: bool = False,
        protected_kms_keys: set[str] | None = None,
        expected_resources: tuple[Mapping[str, object], ...] | None = None,
        purge_retained_kms: bool = True,
    ) -> list[str]:
        """Delete a CloudFormation stack and wait for completion. GUARD: project-owned.

        ``purge_retained`` captures exact physical resources before stack deletion,
        then removes supported resources left behind by ``DeletionPolicy: Retain``.
        It is intended only for an application's explicit hard-teardown plan.
        """
        import boto3
        from botocore.exceptions import BotoCoreError, ClientError, WaiterError

        self._guard("CloudFormation stack", stack_name)

        removed: list[str] = []
        client = boto3.client("cloudformation", region_name=region)
        # Exact-child approval remains mandatory even when retained-resource
        # purge is deferred (for example, while an RDS final snapshot is
        # created and reconciled after stack deletion). Previously the deferred
        # path compared the approved children with an empty list and could
        # never execute a valid Temporal hard teardown.
        resources = (
            self._stack_resources(client, stack_name, strict=True)
            if purge_retained or expected_resources is not None
            else []
        )
        if resources is None:
            return removed
        if expected_resources is not None:
            approved = sorted(
                (
                    str(item.get("LogicalResourceId", "")),
                    str(item.get("PhysicalResourceId", "")),
                    str(item.get("ResourceType", "")),
                )
                for item in expected_resources
            )
            current = sorted(
                (
                    str(item.get("LogicalResourceId", "")),
                    str(item.get("PhysicalResourceId", "")),
                    str(item.get("ResourceType", "")),
                )
                for item in resources
            )
            if current != approved:
                raise StepError(
                    f"CloudFormation stack '{stack_name}' children changed after approval",
                    "recapture the stack inventory and approve a new plan",
                )
        try:
            self._retry_transient_cloudformation_endpoint(
                lambda: client.delete_stack(StackName=stack_name),
                operation=f"delete CloudFormation stack '{stack_name}'",
            )
        except (ClientError, BotoCoreError) as e:
            if isinstance(e, ClientError) and self._missing_stack(e):
                warn(f"CloudFormation stack '{stack_name}' not present")
                return removed
            raise StepError(
                f"CloudFormation stack '{stack_name}' deletion failed",
                "retained-resource purge did not run; inspect the stack and retry",
            ) from e
        try:
            self._retry_transient_cloudformation_endpoint(
                lambda: client.get_waiter("stack_delete_complete").wait(
                    StackName=stack_name
                ),
                operation=f"wait for CloudFormation stack '{stack_name}' deletion",
            )
        except (WaiterError, ClientError, BotoCoreError) as e:
            retry_buckets = (
                self._retryable_nonempty_stack_buckets(client, stack_name) if purge_retained else []
            )
            retry_network = (
                []
                if retry_buckets
                else self._wait_for_retryable_network_stack_dependencies(
                    client,
                    stack_name,
                    region,
                )
            )
            if not retry_buckets and not retry_network:
                raise StepError(
                    f"CloudFormation stack '{stack_name}' deletion did not complete",
                    "inspect DELETE_FAILED resources; retained resources and KMS keys were not purged",
                ) from e
            for bucket in retry_buckets:
                removed += self.sweep_s3_bucket(bucket, region, strict=True)
            try:
                self._retry_transient_cloudformation_endpoint(
                    lambda: client.delete_stack(StackName=stack_name),
                    operation=f"retry CloudFormation stack '{stack_name}' deletion",
                )
                self._retry_transient_cloudformation_endpoint(
                    lambda: client.get_waiter("stack_delete_complete").wait(
                        StackName=stack_name
                    ),
                    operation=(
                        f"wait for retried CloudFormation stack '{stack_name}' deletion"
                    ),
                )
            except (WaiterError, ClientError, BotoCoreError) as retry_error:
                raise StepError(
                    f"CloudFormation stack '{stack_name}' deletion did not complete",
                    "known retained or transient network dependencies were cleared but "
                    "the single retry failed; inspect DELETE_FAILED resources",
                ) from retry_error
        removed.append(f"CloudFormation stack '{stack_name}'")
        if purge_retained:
            removed += self._purge_stack_resources(
                resources,
                region,
                protected_kms_keys=protected_kms_keys,
                purge_kms=purge_retained_kms,
            )
        return removed

    @staticmethod
    def _retry_transient_cloudformation_endpoint(
        operation_call: Callable[[], object],
        *,
        operation: str,
    ) -> object:
        """Retry only bounded AWS transport failures without changing the plan."""

        from botocore.exceptions import (
            ConnectionClosedError,
            ConnectTimeoutError,
            EndpointConnectionError,
            ReadTimeoutError,
        )

        transient_errors = (
            ConnectTimeoutError,
            ConnectionClosedError,
            EndpointConnectionError,
            ReadTimeoutError,
        )
        for attempt, delay in enumerate(
            (*_CLOUDFORMATION_ENDPOINT_RECOVERY_DELAYS_SECONDS, None),
            start=1,
        ):
            try:
                return operation_call()
            except transient_errors:
                if delay is None:
                    raise
                warn(
                    f"{operation} hit a transient AWS endpoint failure; "
                    f"retrying in {delay:g}s "
                    f"({attempt}/{len(_CLOUDFORMATION_ENDPOINT_RECOVERY_DELAYS_SECONDS)})"
                )
                time.sleep(delay)
        raise AssertionError("unreachable CloudFormation endpoint retry state")

    # -- orchestration ------------------------------------------------------

    def full_teardown(
        self,
        region: str | AwsEnvironment,
        *,
        dynamodb_table: str | None = None,
        run_metrics_table: str | None = None,
        s3_bucket: str | None = None,
        memory_ids: list[str] | None = None,
        gateway_ids: list[str] | None = None,
        registry_ids: list[str] | None = None,
        lambda_functions: list[str] | None = None,
        iam_roles: list[str] | None = None,
        ecr_repo: str | None = None,
        codebuild_project: str | None = None,
        secrets: list[str] | None = None,
        cloudformation_stacks: list[str] | None = None,
        purge_retained_stack_resources: bool = False,
        cloudwatch_alarm_prefix: str | None = None,
        dashboards: list[str] | None = None,
        log_groups: list[str] | None = None,
    ) -> list[str]:
        """Reject the legacy ungoverned multi-resource mutation path."""
        del (
            region,
            dynamodb_table,
            run_metrics_table,
            s3_bucket,
            memory_ids,
            gateway_ids,
            registry_ids,
            lambda_functions,
            iam_roles,
            ecr_repo,
            codebuild_project,
            secrets,
            cloudformation_stacks,
            purge_retained_stack_resources,
            cloudwatch_alarm_prefix,
            dashboards,
            log_groups,
        )
        raise StepError(
            "ResourceSweeper.full_teardown is disabled",
            "build an immutable inventory and execute it through TeardownEngine",
        )
