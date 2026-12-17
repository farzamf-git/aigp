"""Generic CloudFormation deploy engine (create/update via change set).

``CloudFormationDeployer`` creates or updates a stack from a template body or
local file, waits for completion, extracts outputs, and — on failure — pages the
stack events to print the resource-level ``CREATE_FAILED`` / ``UPDATE_FAILED``
reasons. It knows nothing about which stacks an application deploys; the caller
supplies the stack name, template, parameters, capabilities, and tags.

Why a change set for creates
----------------------------
The create path deploys via a change set (create + execute) rather than
``create_stack`` because only the change-set API honors ``DisableValidation``,
which skips CloudFormation's EarlyValidation ``ResourceExistenceCheck`` hook.
That hook can false-positive on legitimate cross-stack references. ``DisableValidation``
is passed best-effort: a botocore too old to know the parameter falls back to a
plain change set.

boto3/botocore are imported lazily so importing this module never touches AWS.
The caller may inject a ``client_factory`` (``region -> cloudformation client``)
for testing; by default a real ``boto3.client("cloudformation", ...)`` is built.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

from agentic_harness.shared.config import AwsEnvironment, as_region, client_kwargs
from agentic_harness_delivery.deployment.console import data, fail, ok, step, warn

_MAX_INLINE_TEMPLATE_BYTES = 51_200


@dataclass(frozen=True)
class StackDeployResult:
    """Outcome of a stack create/update."""

    stack_name: str
    outputs: dict[str, str] = field(default_factory=dict)
    created: bool = False
    updated: bool = False
    no_changes: bool = False


class CloudFormationDeployer:
    """Create/update CloudFormation stacks with a change-set create path.

    Parameters
    ----------
    region:
        AWS region for the CloudFormation client.
    client_factory:
        Optional ``region -> client`` factory (for tests). Defaults to
        ``boto3.client("cloudformation", region_name=region)``.
    default_capabilities:
        Capabilities applied to every deploy unless overridden per call.
    default_tags:
        Tags (``{"Key": ..., "Value": ...}`` list, or a plain mapping) applied to
        every deploy unless overridden per call.
    disable_validation:
        Whether to attempt ``DisableValidation`` on the create change set.
    role_arn:
        Optional least-privilege CloudFormation service role used for every
        create/update operation. The caller still needs ``iam:PassRole`` for
        this exact role.
    template_artifact_bucket:
        Optional private S3 bucket used automatically when a local template
        exceeds CloudFormation's 51,200-byte inline limit.
    template_artifact_kms_key_arn:
        Optional customer-managed KMS key for staged template objects.
    """

    def __init__(
        self,
        region: str | AwsEnvironment,
        *,
        client_factory: Callable[[str], Any] | None = None,
        default_capabilities: Sequence[str] = ("CAPABILITY_NAMED_IAM",),
        default_tags: Mapping[str, str] | Sequence[Mapping[str, str]] | None = None,
        disable_validation: bool = True,
        role_arn: str | None = None,
        template_artifact_bucket: str | None = None,
        template_artifact_prefix: str = "cloudformation/templates",
        template_artifact_kms_key_arn: str | None = None,
        s3_client_factory: Callable[[str], Any] | None = None,
    ) -> None:
        # Accept a region string or an AwsEnvironment; keep the plain region for
        # the client_factory seam + as the public ``_region`` other code reads,
        # and remember the full boto3 kwargs (honoring an endpoint_url if set).
        self._region = as_region(region)
        self._client_kwargs = client_kwargs(region)
        self._client_factory = client_factory
        self._default_capabilities = list(default_capabilities)
        self._default_tags = _normalize_tags(default_tags)
        self._disable_validation = disable_validation
        if role_arn is not None and not role_arn.startswith("arn:"):
            raise ValueError("CloudFormation execution role ARN must be an ARN")
        if template_artifact_bucket is not None and not template_artifact_bucket.strip():
            raise ValueError("template artifact bucket must not be blank")
        if not template_artifact_prefix.strip("/"):
            raise ValueError("template artifact prefix must not be blank")
        if template_artifact_kms_key_arn is not None and not (
            template_artifact_kms_key_arn.startswith("arn:")
        ):
            raise ValueError("template artifact KMS key ARN must be an ARN")
        self._role_arn = role_arn
        self._template_artifact_bucket = template_artifact_bucket
        self._template_artifact_prefix = template_artifact_prefix.strip("/")
        self._template_artifact_kms_key_arn = template_artifact_kms_key_arn
        self._s3_client_factory = s3_client_factory
        self._client: Any | None = None
        self._s3_client: Any | None = None

    @property
    def client(self) -> Any:
        """Lazily built CloudFormation client (boto3 imported on first use)."""
        if self._client is None:
            if self._client_factory is not None:
                self._client = self._client_factory(self._region)
            else:
                import boto3

                self._client = boto3.client("cloudformation", **self._client_kwargs)
        return self._client

    @property
    def s3_client(self) -> Any:
        """Lazily build the S3 client used only for oversized templates."""

        if self._s3_client is None:
            if self._s3_client_factory is not None:
                self._s3_client = self._s3_client_factory(self._region)
            else:
                import boto3

                self._s3_client = boto3.client("s3", **self._client_kwargs)
        return self._s3_client

    # -- public API ---------------------------------------------------------

    def deploy(
        self,
        stack_name: str,
        *,
        template_body: str | None = None,
        template_path: str | None = None,
        template_url: str | None = None,
        parameters: Mapping[str, str] | None = None,
        capabilities: Sequence[str] | None = None,
        tags: Mapping[str, str] | Sequence[Mapping[str, str]] | None = None,
    ) -> StackDeployResult:
        """Create or update ``stack_name``; wait; return outputs.

        Provide exactly one of ``template_body``, ``template_path``, or an S3
        ``template_url``. Parameters are a plain ``{key: value}`` mapping. On
        create failure the resource-level failure reasons are printed before the
        error propagates.
        """
        template = self._materialize_template(
            self._resolve_template(template_body, template_path, template_url)
        )
        param_list = [
            {"ParameterKey": k, "ParameterValue": v} for k, v in (parameters or {}).items()
        ]
        common = {
            "StackName": stack_name,
            **template,
            "Parameters": param_list,
            "Capabilities": list(capabilities)
            if capabilities is not None
            else self._default_capabilities,
            "Tags": _normalize_tags(tags) if tags is not None else self._default_tags,
        }
        if self._role_arn is not None:
            common["RoleARN"] = self._role_arn

        step(f"Deploy stack {stack_name}", template_path or template_url or "inline template")
        cfn = self.client
        created = updated = no_changes = False

        exists = self._stack_exists(stack_name)
        try:
            if exists:
                cfn.update_stack(**common)
                cfn.get_waiter("stack_update_complete").wait(StackName=stack_name)
                updated = True
            else:
                self._create_via_change_set(stack_name, common)
                try:
                    cfn.get_waiter("stack_create_complete").wait(
                        StackName=stack_name, WaiterConfig={"Delay": 20, "MaxAttempts": 120}
                    )
                except Exception:
                    self.print_stack_failures(stack_name)
                    raise
                created = True
        except Exception as e:  # noqa: BLE001 - narrowed below
            if "No updates are to be performed" in str(e):
                ok(f"{stack_name}: no changes")
                no_changes = True
            else:
                raise

        outputs = self.stack_outputs(stack_name)
        ok(f"{stack_name} ready ({len(outputs)} output(s))")
        if outputs:
            data("stack outputs", outputs)
        return StackDeployResult(
            stack_name=stack_name,
            outputs=outputs,
            created=created,
            updated=updated,
            no_changes=no_changes,
        )

    def stack_outputs(
        self,
        stack_name: str,
        *,
        missing_ok: bool = False,
    ) -> dict[str, str]:
        """Return stack outputs, optionally treating an absent stack as empty.

        ``missing_ok`` is intended for idempotent lifecycle recovery after a
        prior approved operation already removed the stack. The default remains
        strict so deployment and wiring callers cannot silently accept a stale
        or misspelled stack name.
        """
        from botocore.exceptions import ClientError

        try:
            stacks = self.client.describe_stacks(StackName=stack_name)["Stacks"]
        except ClientError as error:
            details = error.response.get("Error", {})
            if (
                missing_ok
                and details.get("Code") == "ValidationError"
                and "does not exist" in str(details.get("Message", "")).lower()
            ):
                warn(f"CloudFormation stack '{stack_name}' not present")
                return {}
            raise
        if not stacks:
            return {}
        return {o["OutputKey"]: o["OutputValue"] for o in stacks[0].get("Outputs", [])}

    def print_stack_failures(self, stack_name: str) -> None:
        """Print each distinct failed resource + reason for a stack (diagnosis).

        Pages through ALL events because the failing-resource event may not be on
        the first page. Skips the cascade "resource(s) failed" summary and the
        stack's own event.
        """
        from botocore.exceptions import BotoCoreError, ClientError

        seen: set[str] = set()
        printed_any = False
        try:
            paginator = self.client.get_paginator("describe_stack_events")
            for page in paginator.paginate(StackName=stack_name):
                for ev in page.get("StackEvents", []):
                    if ev.get("ResourceStatus") in ("CREATE_FAILED", "UPDATE_FAILED"):
                        lid = ev.get("LogicalResourceId")
                        reason = ev.get("ResourceStatusReason", "") or ""
                        if lid == stack_name or "resource(s)" in reason:
                            continue
                        if lid in seen:
                            continue
                        seen.add(lid)
                        fail(f"{lid} ({ev.get('ResourceType', '')}): {reason}")
                        printed_any = True
        except (ClientError, BotoCoreError) as e:
            warn(f"could not read {stack_name} events: {e}")
        if not printed_any:
            warn(f"{stack_name}: no resource-level CREATE_FAILED reason found in events")

    # -- internals ----------------------------------------------------------

    def _create_via_change_set(self, stack_name: str, common: dict) -> None:
        """Create a stack via a change set, attempting ``DisableValidation``."""
        import time

        from botocore.exceptions import ClientError, ParamValidationError

        cfn = self.client
        cs_name = f"{stack_name}-cs-{int(time.time())}"
        cs_kw = dict(
            StackName=stack_name,
            ChangeSetName=cs_name,
            ChangeSetType="CREATE",
            Parameters=common["Parameters"],
            Capabilities=common["Capabilities"],
            Tags=common["Tags"],
        )
        if "TemplateURL" in common:
            cs_kw["TemplateURL"] = common["TemplateURL"]
        else:
            cs_kw["TemplateBody"] = common["TemplateBody"]
        if common.get("RoleARN"):
            cs_kw["RoleARN"] = common["RoleARN"]
        if self._disable_validation:
            cs_kw["DisableValidation"] = True
        try:
            cfn.create_change_set(**cs_kw)
        except (ClientError, ParamValidationError) as e:
            if "DisableValidation" in str(e):
                cs_kw.pop("DisableValidation", None)
                cfn.create_change_set(**cs_kw)
            else:
                raise
        cfn.get_waiter("change_set_create_complete").wait(
            StackName=stack_name,
            ChangeSetName=cs_name,
            WaiterConfig={"Delay": 5, "MaxAttempts": 60},
        )
        cfn.execute_change_set(StackName=stack_name, ChangeSetName=cs_name)

    def _stack_exists(self, stack_name: str) -> bool:
        from botocore.exceptions import ClientError

        try:
            self.client.describe_stacks(StackName=stack_name)
            return True
        except ClientError as error:
            details = error.response.get("Error", {})
            if (
                details.get("Code") == "ValidationError"
                and "does not exist" in str(details.get("Message", "")).lower()
            ):
                return False
            raise

    def _materialize_template(self, template: dict[str, str]) -> dict[str, str]:
        """Stage oversized inline templates as private content-addressed S3 objects."""

        body = template.get("TemplateBody")
        if body is None or len(body.encode("utf-8")) <= _MAX_INLINE_TEMPLATE_BYTES:
            return template
        if self._template_artifact_bucket is None:
            raise ValueError(
                "CloudFormation template exceeds the 51,200-byte inline limit; "
                "configure template_artifact_bucket to deploy it through TemplateURL"
            )
        encoded = body.encode("utf-8")
        digest = hashlib.sha256(encoded).hexdigest()
        key = f"{self._template_artifact_prefix}/{digest}.yaml"
        request: dict[str, Any] = {
            "Bucket": self._template_artifact_bucket,
            "Key": key,
            "Body": encoded,
            "ContentType": "application/x-yaml",
            "ServerSideEncryption": (
                "aws:kms" if self._template_artifact_kms_key_arn else "AES256"
            ),
        }
        if self._template_artifact_kms_key_arn:
            request["SSEKMSKeyId"] = self._template_artifact_kms_key_arn
        self.s3_client.put_object(**request)
        return {
            "TemplateURL": (
                f"https://{self._template_artifact_bucket}.s3.{self._region}."
                f"amazonaws.com/{quote(key, safe='/')}"
            )
        }

    @staticmethod
    def _resolve_template(
        template_body: str | None,
        template_path: str | None,
        template_url: str | None,
    ) -> dict[str, str]:
        if sum(value is not None for value in (template_body, template_path, template_url)) != 1:
            raise ValueError("provide exactly one of template_body, template_path, or template_url")
        if template_url is not None:
            if not template_url.startswith("https://") or ".s3" not in template_url:
                raise ValueError("template_url must be an HTTPS Amazon S3 URL")
            return {"TemplateURL": template_url}
        if template_body is not None:
            return {"TemplateBody": template_body}
        with open(template_path) as f:  # type: ignore[arg-type]
            return {"TemplateBody": f.read()}


def _normalize_tags(
    tags: Mapping[str, str] | Sequence[Mapping[str, str]] | None,
) -> list[dict[str, str]]:
    """Accept a plain ``{key: value}`` mapping or a CFN tag list; return a tag list."""
    if not tags:
        return []
    if isinstance(tags, Mapping):
        return [{"Key": k, "Value": v} for k, v in tags.items()]
    return [dict(t) for t in tags]
