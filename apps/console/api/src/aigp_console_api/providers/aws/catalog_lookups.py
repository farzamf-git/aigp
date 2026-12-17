"""Read-only AWS lookups behind ``CatalogLookupPort`` (Get, Describe and List calls only)."""
from __future__ import annotations

from botocore.exceptions import ClientError

from aigp_console_api.catalog_validation import ResourceFacts

# The GA Agent Registry (``agent-registry``, AIGP's client) and the AgentCore Registry operations
# (``bedrock-agentcore``) are separate services with separate ARN namespaces (plan risk 20).
REGISTRY_SERVICES = frozenset({"agent-registry", "bedrock-agentcore"})
_MISSING = {"ResourceNotFoundException", "NotFoundException", "TrailNotFoundException"}


def _default_client(service, region):
    import boto3
    return boto3.client(service, region_name=region)


class CatalogKeyNotKnown(LookupError):
    """The catalog names a KMS key that is not an AIGP catalog key; refused before any KMS call (KMS-4)."""


def catalog_key_arns(environ) -> frozenset[str]:
    """The keys a catalog may name (hosted setting AIGP_CONSOLE_CATALOG_KEY_ARNS, the platform key); empty names none."""
    return frozenset(item.strip() for item in environ.get("AIGP_CONSOLE_CATALOG_KEY_ARNS", "").split(",") if item.strip())


class AwsCatalogLookups:
    """Describe an ARN with the owning service's read API; ``None`` only when AWS says it is absent."""

    def __init__(self, *, client_factory=_default_client, registry=None, key_arns=frozenset()):
        self.client_factory = client_factory
        self.registry = registry  # AgentRegistryControlPlane (``get_record``) for Registry record ARNs
        # The only keys DescribeKey may name: a set, or a callable read per call (the platform key plus the registry
        # records' keys, T8.5b); IAM still allows no other.
        self.key_arns = key_arns if callable(key_arns) else (lambda frozen=frozenset(key_arns): frozen)

    def describe(self, arn):
        _, _, service, region, _, resource = arn.split(":", 5)
        try:
            return self._describe(arn, service, region, resource)
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") in _MISSING:
                return None
            raise

    def _describe(self, arn, service, region, resource):
        known = self.key_arns()
        if service == "kms" and arn not in known:
            raise CatalogKeyNotKnown(f"{arn} is not an AIGP catalog key; the catalog may name only {sorted(known)}")
        client = None if service in REGISTRY_SERVICES else self.client_factory(service, region)
        if service == "bedrock" and resource.startswith("foundation-model/"):
            client.get_foundation_model(modelIdentifier=arn)
            return ResourceFacts(arn=arn, region=region)
        if service == "bedrock" and "inference-profile/" in resource:
            profile = client.get_inference_profile(inferenceProfileIdentifier=arn)
            # System profiles (inference-profile/us.*) cannot carry tags; ListTagsForResource refuses their ARN.
            tags = (() if resource.startswith("inference-profile/")
                    else client.list_tags_for_resource(resourceARN=arn).get("tags", ()))
            return ResourceFacts(arn=arn, region=region,
                destination_arns=tuple(item["modelArn"] for item in profile.get("models", ())),
                tags={item["key"]: item["value"] for item in tags})
        if service == "lambda":
            name, _, version = resource.removeprefix("function:").partition(":")
            found = client.get_function_configuration(FunctionName=name, **({"Qualifier": version} if version else {}))
            # A version ARN is an interceptor: its reserved concurrency is checked too (I5).
            concurrency = client.get_function_concurrency(FunctionName=name).get(
                "ReservedConcurrentExecutions") if version else None
            return ResourceFacts(arn=arn, region=region, code_sha256=found["CodeSha256"],
                                 reserved_concurrency=concurrency)
        if service == "kms":
            client.describe_key(KeyId=arn)
            return ResourceFacts(arn=arn, region=region)
        if service == "logs":
            name = resource.removeprefix("log-group:").removesuffix(":*")
            groups = client.describe_log_groups(logGroupNamePrefix=name).get("logGroups", ())
            return ResourceFacts(arn=arn, region=region) if any(g["logGroupName"] == name for g in groups) else None
        if service == "cloudtrail":
            client.get_trail(Name=arn)
            return ResourceFacts(arn=arn, region=region)
        if service == "cognito-idp":
            client.describe_user_pool(UserPoolId=resource.removeprefix("userpool/"))
            return ResourceFacts(arn=arn, region=region)
        if service in REGISTRY_SERVICES and self.registry is not None:
            # registry/<registry id>/record/<record id>: the record's own status, read with GetRegistryRecord.
            # A missing record is a ClientError (ResourceNotFoundException -> None); any other error raises.
            kind, registry_id, sep, record_id = (resource.split("/") + ["", "", ""])[:4]
            if kind != "registry" or sep != "record" or not record_id:
                raise LookupError(f"{arn} is not a Registry record ARN")
            record = self.registry.get_record(registry_id, record_id)
            return ResourceFacts(arn=arn, region=region, registry_status=str(record.get("status") or ""))
        raise LookupError(f"no read-only lookup for {service} ARNs; the catalog cannot name {arn}")
