"""Adopter-owned CloudFront hosting flow: bootstrap, plan, deploy, configure, web.

This application tool owns fresh-stack bootstrap. SDK reviewed execution
remains limited to supported existing stacks; the reference worker uses that path.
Every infrastructure deploy consumes an exact, account/commit/asset-bound change set.
"""
from __future__ import annotations

import argparse
import base64
import copy
import fnmatch
import functools
import hashlib
import importlib.util
import io
import json
import mimetypes
import os
import re
import subprocess
import sys
import threading
import tomllib
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

import boto3
import yaml
from botocore.exceptions import ClientError, WaiterError

from agentic_harness.core.control_bundle import model_request_shape
from agentic_harness_delivery.deployment.provisioning.cloudformation_review import (
    describe_complete_change_set,
)

ROOT = Path(__file__).resolve().parents[4]
IDENTITY_PARAMETERS = {
    "CreateCognito",
    "UseExternalIdentity", "ExternalUserPoolId", "ExternalIdentityRegion",
    "ExternalLoginOrigin", "IssuerTenantId", "GroupScopeMappingsJson",
    "ExternalGroupPrefix", "JwtIssuer", "JwtAudience", "IdentityProviderKind",
    "ProviderTenantMappingsJson", "RoleActionMappingsJson", "ReviewerPoolsJson", "DemoUseCase", "OidcConnectSources",
    "RequiredOAuthScope", "ScopeClaim", "EnableIdentityDirectory", "EnableAdminIdentity", "EnableSpokeGroups", "TenantId",
    "SecurityDomain",
}
PLATFORM_PARAMETERS = {
    "OnboardingPoliciesJson", "OnboardingFactory", "TemporalFactory", "FinOpsFactory",
    "TelemetryFactory",
    *("OnboardingConfiguration" + field for field in ("Bucket", "Key", "Version", "Sha256")),
    *("TemporalConfiguration" + field for field in ("Bucket", "Key", "Version", "Sha256")),
    "TemporalCredentialArns",
    "RuntimeObservationLambdaArns",
    "AdoptionLayerArn",
    "NativeReadVerifierFunctionArn", "NativeReadInventoryDigest",
    # AIGP agents (X-6b, X-12) and native registry approval (CTL-4); console.yaml checks each pattern.
    "AigpAgentsGatewayUrl", "AigpAgentsGuardrailId", "AigpAgentsGuardrailVersion",
    "AigpSecurityAgentSpaceId", "AigpDevOpsAgentSpaceId", "AigpDevOpsAgentRegion", "StageRegistryArns",
    "StageRegistryKeyArn",
    "TryAgentGatewayUrl", "TryAgentTargetsJson",  # BLD-3; console.yaml puts them in AigpAgentsSettings
    "ConversationLogPrefixes",  # DR16 conversation view, in AigpAgentsSettings
    # The AIGP demo Gateway's policy engine (CTL-5) and its AppConfig control documents (EXE-2, CON-5),
    # from the Gateway foundation outputs (np.toml [platform_from_outputs]) on the second Console pass.
    "GatewayPolicyEngineArn", "GatewayPolicyEngineKeyArn", "GatewayPolicyGatewayArn", "GatewayAppConfigApplicationId",
    "GatewayHeadEnvironmentId", "GatewayHeadProfileId", "GatewayOverridesEnvironmentId", "GatewayOverridesProfileId",
    # DR24 A1: the approved configuration pin profile the outbox reads at run time.
    "GatewayApprovedConfigurationEnvironmentId", "GatewayApprovedConfigurationProfileId",
    # DR24 A5: v2 once every interceptor accepts a pinned Gateway head (np.toml [platform]).
    "GatewayHeadSchema",
    # v2 once every interceptor reads budget caps in the Gateway overrides (np.toml [platform]).
    "GatewayOverridesSchema",
    # EXE-1 hook-up routes, from the hook-up flow outputs once it exists; console.yaml puts them in AigpAgentsSettings.
    "HookupStateMachineArn", "HookupApprovalTableName", "HookupTableKeyArn", "ProvisioningStateMachineArn",
    "ProvisioningTaskFunctionArn", "HookupTaskFunctionArn",  # T10.12 model routes, in AigpAgentsSettings
    "GatewayOperatorStateMachineArn",  # T10.13 gateway_operator_routes, in AigpAgentsSettings
    "BuildSourceBucketName",  # #830 Build package view (build_package.py), in AigpAgentsSettings
    # CTL-1: the hub scope the outbox caches and copies to the Gateway head; np.toml reads it from the hub file.
    "ControlHubScopeRef",
}
AUTHORIZATION_PARAMETERS = (
    "AuthorizationArtifactBucket", "AuthorizationArtifactKey",
    "AuthorizationArtifactVersion", "AuthorizationArtifactSha256",
)
HARDENING_FILE = ROOT / "production/hardening.toml"
# Console hook values in hardening.toml, by the console.yaml parameter that carries them.
# OnboardingFactory is absent: the demo factory runs only locally; environments map it as data ([platform]).
DEMO_ONBOARDING_FACTORY = "aigp_console_api.onboarding.demo:install"
HARDENING_CONSOLE_PARAMETERS = {"AIGP_CONSOLE_APPROVAL_ISSUER": "ApprovalIssuer"}
# The one persona table (plan WP CON-1): console.yaml, shared_identity.py and np read it.
ROLES = ROOT / "apps/console/infra/config/roles.json"
# Plane values each hardening profile must set (plan 5.8); code reads them by name, never the mode.
PLATFORM_CHOICES = {
    "policy_engine_mode": {"ENFORCE", "LOG_ONLY"},
    "guardrails_default": {"on", "off"},
    "iam_analysis": {"block", "report"},
    "evaluations_default": {"on", "off"},
    "key_mode": {"per_purpose", "per_use_case"},  # BLD-1: seeded into ControlBundle.edition.key_mode
    "sdk_release": {"published", "signed-candidate"},  # build_bundle.py SDK input (gap 27)
    "model_fault_injection": {"on", "off"},  # Try the agent forced primary failure (E5)
    # DR35: on a deploy, a wiring stage whose every family only reports skips its live reads ("skip"); the stage
    # run alone (host.py agentcore-wiring) and use_case_kit's ENFORCE readiness always read.
    "report_live_reads": {"run", "skip"},
}
# Platform values that are console.yaml parameters, by parameter name.
HARDENING_PLATFORM_PARAMETERS = {"evaluations_default": "AigpAgentsEvaluations", "policy_engine_mode": "PolicyEngineMode",
                                 "guardrails_default": "GuardrailsDefault", "onboarding_window_hours": "OnboardingWindowHours",
                                 "iam_analysis": "IamAnalysis"}
# The edition switches the Control bundle carries (ControlBundle.edition.parameters): hardening.toml seeds them at hub
# publish (edition_seed); stack steps and use_case_kit.py read them from the verified bundle head, never from the file.
EDITION_PARAMETERS = frozenset({"DataDeletionPolicy", "NamedDataDeletionPolicy", "PointInTimeRecovery", "BucketVersioning",
                                "LogRetentionDays", "TableDeletionProtection", "HardeningMode",
                                *HARDENING_CONSOLE_PARAMETERS.values(), *HARDENING_PLATFORM_PARAMETERS.values()})
# The Console Lambda's edition switches (console.yaml): only the verified bundle head sets them (Hosting.console_edition),
# never hardening.toml; before the first hub publish the stack keeps its previous value or the fail-closed default.
# PolicyEngineMode: the same owner as the Gateway (the edition), so the Console never disagrees with the engine (14 Nov).
# GuardrailsDefault is not one (T10.4): it seeds the hub head's switch once; the Console button owns it from then on.
# IamAnalysis, OnboardingWindowHours and AigpAgentsEvaluations are not either (T10.4): the Console API reads them from
# the verified hub head (control_bundles.hub_edition_value), so no Console up carries them.
CONSOLE_EDITION_PARAMETERS = frozenset({"PolicyEngineMode"})
AGENT_MODEL_PROFILES = ROOT / "apps/console/api/src/aigp_console_api/aigp_agents/model_profiles.toml"
INLINE_TEMPLATE_BYTES = 51_200
# The IAM types whose name property needs CAPABILITY_NAMED_IAM (CloudFormation's acknowledgement).
NAMED_IAM = {"AWS::IAM::Role": "RoleName", "AWS::IAM::ManagedPolicy": "ManagedPolicyName",
             "AWS::IAM::User": "UserName", "AWS::IAM::Group": "GroupName", "AWS::IAM::InstanceProfile": "InstanceProfileName"}
S3_TEMPLATE_BYTES = 1_048_576
SSE_S3 = "AES256"  # sentinel: bootstrap artifacts bucket uses SSE-S3, not a KMS key


class CfnLoader(yaml.SafeLoader):
    """A YAML loader that reads CloudFormation short-form intrinsics (!Ref, !Sub, ...)."""
    pass


def intrinsic(loader, tag, node):
    """Turn a CloudFormation short-form tag into its long form (Ref, Condition or Fn::<tag>)."""
    value = loader.construct_scalar(node) if isinstance(node, yaml.ScalarNode) else loader.construct_sequence(node) if isinstance(node, yaml.SequenceNode) else loader.construct_mapping(node)
    key = tag if tag in {'Ref', 'Condition'} else f'Fn::{tag}'
    if tag == 'GetAtt' and isinstance(value, str):
        value = value.split('.', 1)
    return {key: value}


CfnLoader.add_multi_constructor('!', intrinsic)


def encryption_fields(key):
    """Return the S3 encryption fields for a KMS key ARN or SSE-S3."""
    return {"encryption_key_arn": None, "server_side_encryption": "AES256"} if key == SSE_S3 else {"encryption_key_arn": key}


def sha(path):
    """Return the SHA-256 hex digest of a file."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def canonical(value):
    """Return a value's canonical JSON bytes (sorted keys, compact)."""
    return json.dumps(value, sort_keys=True, separators=(',', ':')).encode()


def validate_native_read_verifier(values, *, account, region):
    """Refuse a native read verifier unless its ARN is an exact numeric version here and it has a digest."""
    arn = values.get("NativeReadVerifierFunctionArn", "")
    digest = values.get("NativeReadInventoryDigest", "")
    if not arn and not digest:
        return
    if (re.fullmatch(
            rf"arn:aws:lambda:{re.escape(region)}:{re.escape(account)}:function:[A-Za-z0-9_-]{{1,64}}:[1-9][0-9]{{0,18}}",
            arn) is None or re.fullmatch(r"sha256:[a-f0-9]{64}", digest) is None):
        raise ValueError("Native read verifier requires a paired immutable digest and exact account/Region numeric version")


def save(path, value):
    """Write a value as JSON through a temporary file, then replace the target."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    with temporary.open('w') as stream:
        stream.write(json.dumps(value, indent=2, default=str) + '\n')
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)
    if os.name == 'posix':
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)


def hardening_parameters(template, path=None):
    """Return the selected hardening profile's values for the parameters this template declares.

    Only the Console stack (it hosts the Control publisher, so no bundle exists before it) and the edition seed
    read the file; a missing file passes nothing, so the production template defaults apply. The Console's own
    edition switches (CONSOLE_EDITION_PARAMETERS) never come from here, only from the bundle head.
    """
    path = HARDENING_FILE if path is None else path
    if not path.is_file():
        return {}
    values = hardening_values(path)
    declared = template.get("Parameters", {})
    return {name: value for name, value in values.items() if name in declared and name not in CONSOLE_EDITION_PARAMETERS}


def hardening_values(path=None):
    """Every parameter value of the selected hardening profile (infra, Console hooks, mapped plane values)."""
    path = HARDENING_FILE if path is None else path
    config = tomllib.loads(path.read_text(encoding="utf-8"))
    profile = config.get("profiles", {}).get(config.get("mode"))
    if not isinstance(profile, dict) or not all(isinstance(profile.get(table), dict) for table in ("infra", "console")):
        raise ValueError(f"production/hardening.toml has no complete profile for mode {config.get('mode')!r}")
    values = {**profile["infra"], **{HARDENING_CONSOLE_PARAMETERS[name]: value for name, value in profile["console"].items()
                                     if name in HARDENING_CONSOLE_PARAMETERS}}
    values.update({HARDENING_PLATFORM_PARAMETERS[name]: value for name, value in profile.get("platform", {}).items()
                   if name in HARDENING_PLATFORM_PARAMETERS})
    return {name: str(value) for name, value in values.items()}


class StaleBundle(ValueError):
    """The hosting bundle is missing or was not built from this clean checkout; host.py up stops with the rebuild."""


class EditionMissing(ValueError):
    """The verified Control bundle head carries no edition (published before editions existed)."""


def edition_seed(path=None):
    """The ControlBundle.edition the hub publish signs: the selected hardening profile, every edition switch set."""
    path = HARDENING_FILE if path is None else path
    mode = tomllib.loads(path.read_text(encoding="utf-8")).get("mode")
    values = hardening_values(path)
    if set(values) != EDITION_PARAMETERS:
        raise ValueError(f"production/hardening.toml mode {mode!r} must set exactly the edition switches "
                         f"{sorted(EDITION_PARAMETERS)}; it sets {sorted(values)}")
    return {"mode": mode, "key_mode": platform_profile(path, mode)["key_mode"], "parameters": values}


def agent_model_parameters(template, path=None):
    """The agents' model profile ids, read from model_profiles.toml, for the IAM grant on them."""
    profile = tomllib.loads((AGENT_MODEL_PROFILES if path is None else path).read_text(encoding="utf-8"))
    assistive = profile["profiles"]["assistive"]
    values = {"AigpAgentsPrimaryModelId": assistive["primary"], "AigpAgentsFallbackModelId": assistive.get("fallback", "")}
    declared = template.get("Parameters", {})
    return {name: value for name, value in values.items() if name in declared}


def observer_parameters(template):
    """ObserverConfig's deep-link values (#846, #849) for the console.yaml parameters that carry them; it owns them."""
    from aigp_console_api.observability_plane import ObserverConfig

    config = ObserverConfig(region=None)
    values = {"ObserverConsoleUrlTemplate": config.console_url_template,
              "ObserverAgentCoreSessionFragment": config.agentcore_session_fragment,
              "ObserverRuntimeEndpoint": config.runtime_endpoint}
    declared = template.get("Parameters", {})
    return {name: value for name, value in values.items() if name in declared}


def platform_profile(path=None, mode=None):
    """Return one hardening profile's plane values; a missing or unknown value fails closed."""
    config = tomllib.loads((HARDENING_FILE if path is None else path).read_text(encoding="utf-8"))
    mode = config.get("mode") if mode is None else mode
    values = config.get("profiles", {}).get(mode, {}).get("platform")
    if not isinstance(values, dict):
        raise ValueError(f"production/hardening.toml has no platform table for mode {mode!r}")
    missing = sorted({*PLATFORM_CHOICES, "onboarding_window_hours"} - set(values))
    if missing:
        raise ValueError(f"Hardening profile {mode!r} lacks platform values: {', '.join(missing)}")
    for name, allowed in PLATFORM_CHOICES.items():
        if values[name] not in allowed:
            raise ValueError(f"Hardening profile {mode!r} sets {name} outside {sorted(allowed)}")
    hours = values["onboarding_window_hours"]
    if type(hours) is not int or not 1 <= hours <= 8:
        raise ValueError("onboarding_window_hours must be a whole number of hours from 1 to 8")
    if "cognito_pool_id" in values:  # owner rule: the live-state register owns the pool ID (shared_identity.pool)
        raise ValueError("hardening.toml must not name the Cognito pool; the live-state register owns its ID")
    return dict(values)


def environment_config(environment, path=None):
    """Load one environment's data file (environments.py: names derived from the environment name); an unknown
    environment fails closed."""
    config = environments().load(environment, path)
    use_cases().derive(config)  # the per-use-case values, from [[use_cases]] (DR29 A)
    identity = config.get("identity", {})
    if identity.get("CreateCognito") != "false" or identity.get("UseExternalIdentity") != "true":
        raise ValueError(f"Environment {environment!r} must use the existing pool: CreateCognito=false, UseExternalIdentity=true")
    if (set(identity) | set(config.get("identity_from_ssm", {}))) - IDENTITY_PARAMETERS:
        raise ValueError("Environment identity can only set declared identity parameters")
    if (set(config.get("platform", {})) | set(config.get("platform_from_outputs", {}))) - PLATFORM_PARAMETERS:
        raise ValueError("Environment platform values can only set declared platform parameters")
    if set(config.get("platform", {})) & set(config.get("platform_from_outputs", {})):
        raise ValueError("A platform parameter comes from the data file or from a stack output, never both")
    return config



def kit_value(config, reference, use_case=None, root=ROOT):
    """A name the kit (Build) owns, read from its manifest before any kit stack exists (the default kit, or the
    kit of ``use_case`` in np.toml [[use_cases]]; use_cases.kit_dir).

    ``reference`` is "<stage>/<Resource>.<Property>": that property of the kit template resource, with the stage's
    manifest parameters substituted into its ``Fn::Sub``. Anything missing, ambiguous or unresolved fails closed.
    """
    directory = use_cases().kit_dir(config, use_case)
    kit = root / directory
    if not (kit / "manifest.yaml").is_file():
        raise ValueError(f"kit:{reference} needs the kit at {directory}; check out the repository its [[use_cases]] "
                         "record names (live_runner.py doctor)")
    stage, _, path = reference.partition("/")
    resource, _, prop = path.partition(".")
    manifest = yaml.safe_load((kit / "manifest.yaml").read_text(encoding="utf-8"))
    parameters = [item.get("parameters", {}) for item in manifest["stages"] if item["name"] == stage]
    bodies = [yaml.load((kit / name).read_text(encoding="utf-8"), Loader=CfnLoader) for name in manifest["templates"]]
    found = [body["Resources"][resource].get("Properties", {}).get(prop) for body in bodies
             if resource in (body.get("Resources") or {})]
    if len(parameters) != 1 or len(found) != 1:
        raise ValueError(f"kit:{reference}: the kit has {len(parameters)} stage {stage!r} and {len(found)} {resource}")
    value = found[0]["Fn::Sub"] if isinstance(found[0], dict) and set(found[0]) == {"Fn::Sub"} else found[0]
    if not isinstance(value, str):
        raise ValueError(f"kit:{reference} is not a name: {found[0]!r}")
    value = re.sub(r"\$\{(\w+)\}", lambda match: str(parameters[0].get(match.group(1), match.group(0))), value)
    if "${" in value:
        raise ValueError(f"kit:{reference}: {value} names a value the stage parameters do not hold")
    return value


def kit_stage_values(config, reference):
    """``kit_value`` of "<Resource>.<Property>" for every kit stage, in the kit's stage order (stage -> value)."""
    path = ROOT / config["kit"]["dir"] / "manifest.yaml"
    if not path.is_file():
        raise ValueError(f"kit:*/{reference} needs the kit at {config['kit']['dir']}; check out the repository its "
                         "[[use_cases]] record names (live_runner.py doctor)")
    stages = yaml.safe_load(path.read_text(encoding="utf-8"))["stages"]
    return {stage["name"]: kit_value(config, f"{stage['name']}/{reference}") for stage in stages}


def platform_values(config):
    """[platform] values; a table is a JSON object, its "kit:" and "kit[<use case>]:" values come from that kit
    (kit_value) and its "hub:" values from the hub file (hub_value)."""
    def value(source):
        if source.startswith("hub:"):
            return hub_value(config, source.removeprefix("hub:"))
        kit = use_cases().kit_source(source)
        return source if kit is None else kit_value(config, kit[1], kit[0])
    return {name: json.dumps({key: value(item) for key, item in source.items()}, separators=(",", ":"))
            if isinstance(source, dict) else value(source) for name, source in config.get("platform", {}).items()}


# T10.12: outputs of artifact-coded stacks that roll only after Console up publishes their artifact. An existing stack
# without one yields "" (console.yaml's condition drops the grant; the model routes answer 503); the next Console up
# after the roll picks the ARN up. Every other missing output still fails closed.
OUTPUTS_AFTER_CONSOLE = {"ProvisioningTaskFunctionArn", "HookupTaskFunctionArn", "GatewayOperatorStateMachineArn"}


def platform_from_outputs(config, stack_state):
    """Platform parameters read from deployed stack outputs ("<stack>/<OutputKey>").

    A list of sources is one comma-joined value (a CommaDelimitedList parameter). A stack that does not exist yet
    (the first Console pass) adds nothing, so the stack keeps its previous value; an existing stack without the output fails closed. DR24 C2: a copy of another stack's parameter
    ("<stack>/parameter:<Key>") is refused; read the value from its single owner instead.
    """
    values = {}
    for name, sources in config.get("platform_from_outputs", {}).items():
        found_all = []
        for source in sources if isinstance(sources, list) else [sources]:  # a list: comma-joined, in order
            stack_name, field = source.split("/", 1)
            if ":" in field:
                raise ValueError(f"{name}: {source} is not a stack output; copy no other stack's parameter (DR24 C2)")
            stack = stack_state(stack_name)
            if not stack:
                break
            found = {item["OutputKey"]: item["OutputValue"] for item in stack.get("Outputs", [])}
            if not found.get(field):
                if name in OUTPUTS_AFTER_CONSOLE:
                    found_all.append("")
                    continue
                raise ValueError(f"{name}: stack {stack_name} has no output {field}")
            found_all.append(found[field])
        else:
            values[name] = ",".join(found_all)
    return values


# The security domain the shared pool's tenant maps to (shared_identity.py uses the same mapping).
SECURITY_DOMAIN = "security-domain:aigp-console"


def pool_identity(pool_id):
    """The Console identity parameters that name the shared pool, all from its one ID (the live-state register's)."""
    return {"ExternalUserPoolId": pool_id, "IssuerTenantId": pool_id,
            "ProviderTenantMappingsJson": json.dumps({f"cognito:{pool_id}": SECURITY_DOMAIN}, separators=(",", ":"))}


def environment_identity(config, ssm, pool_id):
    """Resolve the environment's identity parameters; issuer and audience come from SSM, the pool from the
    live-state register (``pool_id``), never by hand."""
    identity = {**config["identity"], **pool_identity(pool_id),
                **from_ssm(config, ssm, config.get("identity_from_ssm", {}))}
    identity.setdefault("RoleActionMappingsJson", role_table())
    identity.setdefault("ReviewerPoolsJson", json.dumps(json.loads(ROLES.read_text())["reviewer_pools"], separators=(",", ":")))
    # The demo use case no Control delete may remove ([approved_configuration] use_case; empty turns deletion off).
    identity.setdefault("DemoUseCase", config.get("approved_configuration", {}).get("use_case", ""))
    return identity


def role_table():
    """roles.json role_actions, the one persona table, as the RoleActionMappingsJson parameter (gap 18)."""
    return json.dumps(json.loads(ROLES.read_text())["role_actions"], separators=(",", ":"))


def from_ssm(config, ssm, names):
    """Read published stack outputs (read-only); a missing one fails closed."""
    prefix, values = config["ssm_prefix"], {}
    for name, suffixes in names.items():
        found = []
        for suffix in [suffixes] if isinstance(suffixes, str) else suffixes:  # a list joins a CommaDelimitedList
            try:
                found.append(ssm.get_parameter(Name=prefix + suffix)["Parameter"]["Value"])
            except ClientError as error:
                if error.response["Error"]["Code"] == "ParameterNotFound":
                    raise ValueError(f"{name} is not published yet at {prefix + suffix}; deploy the identity stack first") from error
                raise
        values[name] = ",".join(found)
    return values


def platform_scope(config, name):
    """The environment's OAuth scope ``<ResourceServerIdentifier>/<name>``: np.toml owns the resource server, the token
    catalog's platform_scopes own the name (T4.2); a name the catalog does not list refuses (iam_render.RenderError)."""
    entry = sibling_tool("iam_render").render_scopes({"Aigp::ScopeEntry": name}, source="np.toml")
    return f"{config['identity_stack']['ResourceServerIdentifier']}/{entry['ScopeName']}"


def gateway_parameters(config, boundary_arn, pool_id):
    """Per-stack parameters of the AIGP demo Gateway (plan 8.5); the engine mode is an edition switch (the bundle), the
    pool comes from the live-state register (``pool_id``)."""
    gateway, stacks = config["gateway"], config["stacks"]
    if gateway["name"].startswith("aigp-shared-gateway"):
        raise ValueError("The AIGP demo Gateway name must not start with aigp-shared-gateway")
    if {gateway[part]["GatewayName"] for part in ("key", "foundation", "execution_role")} != {gateway["name"]}:
        raise ValueError("Every AIGP demo Gateway stack must name the same Gateway")
    return {
        stacks["gateway_key"]: dict(gateway["key"]),
        stacks["gateway_foundation"]: {"UserPoolId": pool_id, **gateway["foundation"],
                                       "GatewayScope": platform_scope(config, "invoke"),
                                       "ConsoleScope": platform_scope(config, "console")},
        stacks["gateway_execution_role"]: {**gateway["execution_role"], "PermissionsBoundaryArn": boundary_arn},
        stacks["gateway_interceptors"]: {**gateway.get("interceptors", {}), "PermissionsBoundaryArn": boundary_arn},
    }


def use_case_rate_limit(config, template, ssm_values):
    """The final Gateway's one [client_id, targetName] rate limit (DimensionKeys are unique per Gateway; the hook-up
    flow's per-client limits own [client_id]): one entry per [[use_cases]] record that sets gateway_requests_per_minute,
    its client on each target ("*"). No record sets one: the template is returned unchanged, no AIGP rate limit.
    Throttling only; it fails open and authorizes nothing."""
    items = [item for item in use_cases().records(config) if item.gateway_requests_per_minute]
    if not items:
        return template
    clients = ssm_values({item.id: item.gateway_client_from_ssm for item in items})
    if len(set(clients.values())) != len(clients):
        raise ValueError(f"[[use_cases]] rate limits name one client twice: {clients}")
    entries = [{"Dimensions": {"$.context.jwt.client_id": clients[item.id], "targetName": "*"},
                "Requests": [{"Rate": item.gateway_requests_per_minute, "Period": "minute"}]} for item in items]
    # T10.7 phase 1: Retain, so removing it from the template leaves the limit to host.py use-case-rate-limit.
    limit = {"Type": "AWS::BedrockAgentCore::GatewayRateLimit", "Condition": "GatewayFinal",
             "DeletionPolicy": "Retain", "UpdateReplacePolicy": "Retain", "Properties": {
        "GatewayIdentifier": {"Fn::GetAtt": ["Gateway", "GatewayIdentifier"]},
        "RateLimitId": {"Fn::Sub": "${GatewayName}-use-cases"},
        "Description": "AIGP per-use-case throttle per client and target (throttling only; fails open).",
        "DimensionKeys": ["$.context.jwt.client_id", "targetName"], "Entries": entries}}
    return {**template, "Resources": {**template["Resources"], "UseCaseRateLimit": limit}}


def source_commit():
    """Return the HEAD commit of this checkout."""
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()


def rebuild_round(bundle, environment, *, run=subprocess.run, builder=None):
    """T1.1 without the hand rebuild: a deploying command on a stale round pin rebuilds the signed SDK candidate and
    the bundle at HEAD (build_bundle.rebuild, what .local-secrets/bundle.sh runs), so a new round starts there. A
    checkout with changes or a failed rebuild refuses: a round still deploys exactly one pinned release."""
    git = functools.partial(run, cwd=ROOT, capture_output=True, text=True, check=True)
    head = git(["git", "rev-parse", "HEAD"]).stdout.strip()
    if git(["git", "status", "--porcelain"]).stdout.strip():
        print(f"STOP: the round pin is stale and the checkout has changes, so no rebuild at HEAD {head[:12]}; "
              "commit or stash them and re-run")
        raise SystemExit(1)
    print(f"ROUND: the pin is stale; rebuilding the SDK candidate and bundle at HEAD {head[:12]} for a new round",
          flush=True)
    try:
        (builder or sibling_tool("build_bundle")).rebuild(Path(bundle), environment=environment)
    except Exception as error:  # noqa: BLE001 - any failure refuses the round, with its cause
        print(f"STOP: the rebuild at HEAD {head[:12]} failed, nothing deployed: {type(error).__name__}: {error}")
        raise SystemExit(1) from None


def doctor(runner, config, session, identity, environment, deploys=True):
    """live_runner preflight, or the passed one an earlier step of this chain recorded under the same fingerprint
    within np.toml preflight_reuse_minutes (printed with its receipt digest). Static credentials always run it: their
    expiry is checked against the slot each time. ``deploys`` False (READ_ONLY): the round check only reports, so a
    read-only command also reuses a deploying pass (it passed the stricter round check); never the other way."""
    clock, method, fingerprint, fingerprints = runner.SystemClock(), runner.credential_method(session), None, ()
    if method in runner.RENEWING_METHODS and runner.reuse_window(config):
        try:
            state = sibling_tool("live_state").Register(
                ROOT / config["live_runner"]["receipts_dir"] / environment / "live-state.json", environment).load()
            git = functools.partial(subprocess.run, cwd=ROOT, capture_output=True, text=True, check=True)
            base = {
                "kind": "live_runner", "account": identity.get("Account"), "region": session.region_name,
                "caller": identity.get("Arn"), "inputs_tree": runner.inputs_tree(), "credentials": method,
                "worktree": git(["git", "status", "--porcelain"]).stdout, "lock": (ROOT / ".git/index.lock").exists(),
                "live_runner": config["live_runner"],
                "register": sibling_tool("live_state").content_digest(
                    state, include={"kms_keys", "tags", "shared_identity", "artifacts"})}
            # A report-only round pass never serves a deploy: "deploys" is part of the fingerprint.
            fingerprint = runner.digest({**base, "deploys": deploys})
            fingerprints = (fingerprint,) if deploys else (fingerprint, runner.digest({**base, "deploys": True}))
        except Exception:  # noqa: BLE001 - no fingerprint, no reuse: the preflight runs
            fingerprint, fingerprints = None, ()
    for candidate in fingerprints:
        path = runner.reuse_path(config, candidate)
        found = runner.reusable(path, candidate, now=clock.now(), max_age=runner.reuse_window(config))
        if found:
            age = (clock.now() - datetime.fromisoformat(found["at"])).total_seconds()
            print(json.dumps({"preflight": "live_runner", "preflight_reused": [item["name"] for item in found["preflight"]],
                              "preflight_digest": found["preflight_digest"], "receipt": str(path),
                              "receipt_digest": found["receipt_digest"], "preflight_age_seconds": round(age)}))
            return [runner.Check(**item) for item in found["preflight"]]
    checks = runner.preflight(config, identity=identity, region=session.region_name,
                              credential_expiry=runner.credential_expiry(session), credential_method=method,
                              clock=clock, environment=environment, deploys=deploys)
    if fingerprint and all(check.ok for check in checks):
        runner.store_reusable(runner.reuse_path(config, fingerprint), fingerprint,
                              [{"name": check.name, "ok": check.ok, "detail": check.detail} for check in checks],
                              now=clock.now())
    return checks


def timed(phase):
    """live_runner.timed: one TIMING line for ``phase`` when --timings (or AIGP_TIMINGS=1) is on."""
    return sibling_tool("live_runner").timed(phase)


def register_reuse_window(config):
    """np.toml register_reuse_minutes, never past preflight_reuse_minutes (a reused register never outlives the
    preflight reuse it feeds); absent or 0: always refresh."""
    minutes = min(config["live_runner"].get("register_reuse_minutes", 0),
                  config["live_runner"].get("preflight_reuse_minutes", 0))
    return timedelta(minutes=max(minutes, 0))


def refresh_before_preflight(config, environment, session, clock=None, reuse=False):
    """live_state.refresh (read-only, as the caller's own role, never Admin) right before a step's preflight, so the
    register it reads is current (14 Nov: permit activations moved the hub head between steps). At most np.toml
    register_refresh_seconds; any failure stops the step. Returns the refresh time and post-refresh content digest.
    ``reuse`` (read-only commands, a round's planning pass): a refresh at most register_reuse_window old is kept, and
    the returned record says so with its age; an unreadable, unstamped or future-dated register refreshes."""
    live_state, budget = sibling_tool("live_state"), config["live_runner"]["register_refresh_seconds"]
    clock = clock or (lambda: datetime.now(UTC))
    start = clock()
    register = live_state.Register(ROOT / config["live_runner"]["receipts_dir"] / environment / "live-state.json",
                                   environment)
    window = register_reuse_window(config) if reuse else timedelta(0)
    if window > timedelta(0):
        try:
            state = register.load()
            age = start - state.refreshed_at if state.refreshed_at else None
        except Exception:  # noqa: BLE001 - an unreadable register is never reused: refresh it
            age = None
        if age is not None and timedelta(0) <= age <= window:
            reused = {"register_refreshed_at": state.refreshed_at.isoformat(),
                      "register_digest": live_state.content_digest(state), "register_reused": True,
                      "register_age_seconds": round(age.total_seconds())}
            print(json.dumps(reused))
            return reused

    def deadline(**_):
        if (clock() - start).total_seconds() > budget:
            raise live_state.LiveStateError(f"the refresh exceeded register_refresh_seconds ({budget} s)")
    session.events.register("before-call", deadline)
    try:
        state = live_state.refresh_as_caller(register, session, config)
    except Exception as error:  # noqa: BLE001 - fail closed: no preflight on a register that could not be refreshed
        print(f"STOP: the live-state register could not be refreshed before the preflight: {error}")
        raise SystemExit(1) from None
    refreshed = {"register_refreshed_at": state.refreshed_at.isoformat(),
                 "register_digest": live_state.content_digest(state)}
    print(json.dumps(refreshed))
    return refreshed


@functools.cache
def environments():
    """environments.py (the environment data files, plan X-2), loaded once; never through sibling_tool."""
    spec = importlib.util.spec_from_file_location("aigp_console_environments", Path(__file__).with_name("environments.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@functools.cache
def use_cases():
    """use_cases.py ([[use_cases]] derivation), loaded once; never through sibling_tool, which tests replace."""
    spec = importlib.util.spec_from_file_location("aigp_console_use_cases", Path(__file__).with_name("use_cases.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # pydantic resolves annotations through sys.modules
    spec.loader.exec_module(module)
    return module


_SIBLING_LOCK = threading.Lock()  # round workers load tools too; sys.modules[spec.name] is one shared slot


def sibling_tool(name):
    """Load a fixed sibling tool (repository code, never adopter input) by file name."""
    with _SIBLING_LOCK:
        return _load_sibling(name)


def record_execution(config, kind, step, key):
    """T5.5: live_runner's execution ledger, under this module's ROOT (aigp status counts it per round)."""
    sibling_tool("live_runner").record_execution(config, kind, step, key, root=ROOT)


def _load_sibling(name):
    spec = importlib.util.spec_from_file_location(f"aigp_console_{name}", Path(__file__).with_name(f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses resolve annotations through sys.modules
    spec.loader.exec_module(module)
    return module


# Gateway bootstrap receipt fields a stack step may take (shared-gateway-bootstrap.md), by parameter name.
RECEIPT_PARAMETERS = {
    "BootstrapReceiptDigest": lambda receipt: sibling_tool("shared_gateway_bootstrap").digest(receipt),
    "BootstrapExpiresAt": lambda receipt: receipt["expires_at"],
    "BootstrapClientId": lambda receipt: receipt["bootstrap_client_id"],
}


def stack_step_parameters(config, name, template, *, outputs, ssm_values, inputs, receipt, source_revision, edition,
                          pool_id=None):
    """Resolve one np.toml [stack_steps.<name>] to template parameters; anything missing or extra fails closed.

    Order: the environment's Gateway data (gateway_parameters), the step's literals, deployed stack outputs
    ("<stack>/<OutputKey>"), published SSM values, the bootstrap receipt, the owner's inputs file, then the edition
    switches the template declares, from ``edition()`` (the verified Control bundle's edition.parameters). Only the
    bundle sets those: a different value from anywhere else is refused, and none is left to a template default.
    ``pool_id`` returns the shared pool ID (the live-state register's) for the environment's Gateway stacks.
    """
    step = config["stack_steps"][name]
    stack, declared = step["stack"], template.get("Parameters", {})
    if stack.startswith("aigp-shared"):
        raise ValueError(f"{name}: np stack steps never touch {stack}")
    values = {}
    if stack in config["stacks"].values():
        boundary = outputs(config["stacks"]["bootstrap"])["BoundaryArn"]
        if pool_id is None:
            raise ValueError(f"{name}: the Gateway stacks need the shared pool ID from the live-state register")
        values.update(gateway_parameters(config, boundary, pool_id()).get(stack, {}))
    if stack == config["stacks"]["bootstrap"]:  # T4.1: the owner bootstrap's values are the [bootstrap] table's
        values.update(config["bootstrap"], SharedUserPoolId=pool_id())
    if step["template"].endswith("/provisioning-flow.yaml"):  # T8.13: the binding's pool and resource server
        values.update(UserPoolId=pool_id(), ResourceServerIdentifier=config["identity_stack"]["ResourceServerIdentifier"])
    values.update(step.get("parameters", {}))
    live_state = sibling_tool("live_state")
    # Control policy the hub file owns (dotted path), never a template default or a copy here.
    values.update({key: live_state.hub_value(config, path) for key, path in step.get("from_hub", {}).items()})
    if "StageStackPrefix" in declared:  # the prefix of every stage stack name (hookup_lambda.stack_name)
        from aigp_console_api.onboarding.hookup_lambda import STACK_PREFIX
        values["StageStackPrefix"] = STACK_PREFIX
    for key, source in step.get("from_outputs", {}).items():
        stack_name, output = source.split("/", 1)
        found = outputs(stack_name)
        if output not in found:
            raise ValueError(f"{name}: {key} needs output {output} of {stack_name}, which it does not have")
        values[key] = found[output]
    values.update(ssm_values(step.get("from_ssm", {})))
    if step.get("receipt"):
        if receipt is None:
            raise ValueError(f"{name}: needs --bootstrap-receipt (the reviewed Gateway bootstrap receipt)")
        values.update({key: RECEIPT_PARAMETERS[key](receipt) for key in step["receipt"]})
    wanted, given = set(step.get("inputs", [])), set(inputs or {})
    optional = set(step.get("optional_inputs", ()))
    if optional - wanted:
        raise ValueError(f"{name}: optional_inputs {sorted(optional - wanted)} are not inputs")
    if not wanted - optional <= given <= wanted:
        raise ValueError(f"{name}: --inputs must give exactly {sorted(wanted)}; missing {sorted(wanted - optional - given)}, "
                         f"extra {sorted(given - wanted)}")
    values.update(inputs or {})
    if "SourceRevision" in declared:
        values.setdefault("SourceRevision", source_revision)
    covered = sorted(EDITION_PARAMETERS & set(declared))
    if covered:
        switches = edition()
        missing = [key for key in covered if key not in switches]
        clash = [key for key in covered if key in values and str(values[key]) != switches.get(key)]
        if missing or clash:
            raise ValueError(f"{name}: the Control bundle's edition owns {covered}; it lacks {missing}, and np.toml "
                             f"or the inputs file sets {clash} otherwise")
        values.update({key: switches[key] for key in covered})
    unknown = set(values) - set(declared)
    if unknown:
        raise ValueError(f"{name}: {sorted(unknown)} are not parameters of {step['template']}")
    if "GatewayName" in declared and values.get("GatewayName", declared["GatewayName"].get("Default")) != config["gateway"]["name"]:
        raise ValueError(f"{name}: GatewayName must be {config['gateway']['name']}, never the template default")
    # The bootstrap's [bootstrap] values name the shared resources its boundary denies; no other value may name them.
    denied = set(config["bootstrap"]) if stack == config["stacks"]["bootstrap"] else set()
    if any(str(value).startswith("aigp-shared-gateway") for key, value in values.items() if key not in denied):
        raise ValueError(f"{name}: a parameter names aigp-shared-gateway; np steps never touch it")
    values = {key: str(value) for key, value in values.items()}
    if "VersionInputsSha256" in declared:  # DR24 C4: a Lambda version republishes on its inputs, not each commit
        values["VersionInputsSha256"] = hashlib.sha256(canonical({"template": template, "parameters": values})).hexdigest()
    return values


# Where a stack step's owner input can be read instead (np.toml inputs_from): "<kind>:<stack>/<Key>", a
# "value:<text>" default, a "kit:<stage>/<Resource>.<Property>" name the kit owns (kit_value), a
# "per_stage:<source with {stage}>" (one per hub CD stage), a "role_name:<stack>/<role ARN output>" (that role's
# name), a "live:<path>" (or "live_base64:<path>", a hex SHA-256 as Lambda CodeSha256) value of the
# live-state register (live_state.py), a "config:<key>" top-level value of the environment file, a "hub:<dotted.key>" value of the hub catalog file (np_acceptance.hub_file:
# Control owns every budget amount, owner decision 2026-11-11), or a list (comma-joined) or table (JSON object) of those.
INPUT_SOURCES = {
    "parameter": lambda stack: {item["ParameterKey"]: item["ParameterValue"] for item in stack.get("Parameters", [])},
    "output": lambda stack: {item["OutputKey"]: item["OutputValue"] for item in stack.get("Outputs", [])},
    # The foundation models an inference profile ARN output routes to (GetInferenceProfile), comma-joined.
    "profile_models": lambda stack: INPUT_SOURCES["output"](stack),
    # The role name a role ARN output names (its last path segment): a stack that outputs only the ARN.
    "role_name": lambda stack: {key: value.rsplit("/", 1)[-1] for key, value in INPUT_SOURCES["output"](stack).items()
                                if ":role/" in value},
}


CONSOLE_ARTIFACT = "console-lambda"  # live_state.CONSOLE_ARTIFACT: the register record host.py deploy writes
ARTIFACT_CODE_KEYS = {"LambdaArtifactKey", "CodeKey"}  # the template parameters that carry the artifact's key


@functools.cache
def code_artifacts():
    """Every Lambda code artifact Console `up` uploads and records: the Console zip and, DR24 A6, one zip per
    component (build_bundle.COMPONENT_ARTIFACTS owns the names)."""
    return (CONSOLE_ARTIFACT, *sibling_tool("build_bundle").COMPONENT_ARTIFACTS)


def artifact_coded(step):
    """The code artifact an np.toml stack step takes its Lambda code pin from (live:artifacts.<artifact>.*), or None."""
    named = {str(source).split(":", 1)[-1].split(".")[1] for source in step.get("inputs_from", {}).values()
             if isinstance(source, str) and str(source).split(":", 1)[-1].startswith("artifacts.")}
    coded = sorted(named & set(code_artifacts()))
    if len(coded) > 1:
        raise ValueError(f"A stack step takes its code from one artifact, not {coded}")
    return coded[0] if coded else None


def artifact_functions(template):
    """Logical IDs of the Lambda functions whose code is the artifact (Code or CodeUri refers to its key)."""
    def refers(value):
        if isinstance(value, dict):
            return value.get("Ref") in ARTIFACT_CODE_KEYS or any(refers(item) for item in value.values())
        return isinstance(value, list) and any(refers(item) for item in value)
    return {logical for logical, resource in template.get("Resources", {}).items()
            if resource.get("Type") in {"AWS::Lambda::Function", "AWS::Serverless::Function"}
            and refers({key: resource.get("Properties", {}).get(key) for key in ("Code", "CodeUri")})}


def version_outputs(template):
    """Output keys that name a Lambda version (Ref or GetAtt of an AWS::Lambda::Version): the outputs a code roll
    changes. T1.4: an alias output (the interceptors' RequestInterceptorArn) stays the same, so its readers do not."""
    versions = {logical for logical, resource in template.get("Resources", {}).items()
                if resource.get("Type") == "AWS::Lambda::Version"}
    def names(value):
        if isinstance(value, dict):
            att = value.get("Fn::GetAtt")
            target = value.get("Ref") or (att.split(".")[0] if isinstance(att, str) else att[0] if att else None)
            return target in versions or any(names(item) for item in value.values())
        return isinstance(value, list) and any(names(item) for item in value)
    return {key for key, output in template.get("Outputs", {}).items() if names(output.get("Value"))}


LIVE_ALIAS = "live"  # S25 / T1.4: the alias every caller of an artifact-coded Lambda names
CODE_ROLL_STEP = "np-console-code"  # S25: the approvals key of a Console code roll (no stack update)
RELEASE_DIGEST = "LambdaReleaseDigest"


def alias_functions(template):
    """The artifact-coded functions of ``template`` that publish a ``live`` alias (SAM AutoPublishAlias)."""
    return {logical for logical in artifact_functions(template)
            if template["Resources"][logical].get("Properties", {}).get("AutoPublishAlias") == LIVE_ALIAS}


def with_release_digest(template, stack, parameters):
    """``parameters`` with LambdaReleaseDigest set from the template and every other effective value: SAM publishes
    new alias versions exactly when an `up` changes something (a configuration change included), never otherwise."""
    if RELEASE_DIGEST not in template.get("Parameters", {}):
        return parameters
    declared = set(template["Parameters"]) - {RELEASE_DIGEST}  # a parameter the stack held before is no input
    values = {name: value for name, value in effective_parameter_values(template, stack, parameters).items()
              if name in declared}
    digest = hashlib.sha256(canonical({"template": hashlib.sha256(canonical(template)).hexdigest(),
                                       "parameters": values})).hexdigest()
    return [*(item for item in parameters if item["ParameterKey"] != RELEASE_DIGEST),
            {"ParameterKey": RELEASE_DIGEST, "ParameterValue": digest}]


def retained_version(change):
    """A change set Remove of a Lambda version whose DeletionPolicy keeps it (SAM's superseded alias versions)."""
    return change.get("ResourceType") == "AWS::Lambda::Version" and change.get("PolicyAction") == "Retain"


def deployed_functions(template, values):
    """The artifact-coded functions the stack holds under its parameter ``values``: a function whose Condition is false
    there is absent (np: ConsoleClaimsFunction under HasBuiltInCognito, CreateCognito=false). A condition the
    parameters cannot decide counts as present, so a mismatch still stops."""
    condition = sibling_tool("deploy_preflight").condition
    return {logical for logical in artifact_functions(template)
            if "Condition" not in template["Resources"][logical]
            or condition(template["Resources"][logical]["Condition"], values, template) is not False}


def code_only(template, deployed_template, functions, values):
    """S25: why a Console code change needs `host.py up`, or None when it is code-only: the deployed template is the
    one this checkout plans, it names a ``live`` alias, and the stack holds every artifact-coded function its
    parameter ``values`` select (deployed_functions)."""
    if hashlib.sha256(canonical(deployed_template)).hexdigest() != hashlib.sha256(canonical(template)).hexdigest():
        return "the Console template changed since its last up"
    if not alias_functions(template):
        return "the Console template names no live alias"
    expected = deployed_functions(template, values)
    if set(functions) != expected:
        return f"the stack's artifact-coded functions {sorted(functions)} are not {sorted(expected)}"
    return None


def code_roll_plan(template, *, functions, artifact, source_revision):
    """S25: the Console code roll the owner approves (its digest): every artifact-coded function gets the new code
    (and the SourceRevision its environment names), every aliased one a new version its ``live`` alias moves to.
    ``functions``: logical id -> (function name, deployed CodeSha256)."""
    aliased = alias_functions(template)

    def revision_variables(logical):
        variables = (template["Resources"][logical]["Properties"].get("Environment") or {}).get("Variables") or {}
        return sorted(key for key, value in variables.items() if value == {"Ref": "SourceRevision"})

    plan = {"step": CODE_ROLL_STEP, "artifact": artifact, "source_revision": source_revision, "functions": [
        {"logical_id": logical, "function": name, "from_code_sha256": code,
         "alias": LIVE_ALIAS if logical in aliased else None, "source_revision_variables": revision_variables(logical)}
        for logical, (name, code) in sorted(functions.items())]}
    return {**plan, "digest": hashlib.sha256(canonical(plan)).hexdigest()}


LIVE_KINDS = {"live": str, "live_base64": lambda value: sibling_tool("live_state").hex_to_code_sha256(value)}


def hub_catalog(config):
    """The hub catalog file np.toml names (np_acceptance.hub_file), the one owner of every budget amount."""
    return json.loads((ROOT / config["np_acceptance"]["hub_file"]).read_text(encoding="utf-8"))


def hub_value(config, reference):
    """A "hub:<dotted.key>" value of the hub file; a missing key raises: no value is ever defaulted."""
    value = hub_catalog(config)
    for part in reference.split("."):
        value = value[part]
    return str(value)


def live_inputs(config, name, live, *, missing_ok=False):
    """The inputs of one step the live-state register holds (np.toml "live:" sources); a stale value fails closed,
    a missing one too unless ``missing_ok`` (stack-inputs then lists it as still missing)."""
    values = {}
    for key, source in config["stack_steps"][name].get("inputs_from", {}).items():
        kind, _, reference = source.partition(":") if isinstance(source, str) else ("", "", "")
        if kind in LIVE_KINDS:
            if live is None:
                raise ValueError(f"{name}: {key} comes from the live-state register; none was given")
            try:
                values[key] = LIVE_KINDS[kind](live.require(reference))
            except LookupError:  # live_state.Missing
                if not missing_ok:
                    raise
    return values


def output_backed(source):
    """True when every part of an inputs_from source is a deployed stack's output (output:, role_name:,
    profile_models:, per_stage:output:): that stack is the value's live owner, so stack-inputs refreshes it."""
    if isinstance(source, (list, dict)):
        return all(map(output_backed, source.values() if isinstance(source, dict) else source))
    kind, _, reference = source.partition(":")
    return output_backed(reference) if kind == "per_stage" else kind in {"output", "role_name", "profile_models"}


def derive_stack_inputs(config, stack_state, existing, steps=None, inference_profile=None, live=None, refreshed=None):
    """The stack-step inputs file, with every value a deployed stack already holds filled in (read-only).

    Returns (inputs, owner_provided): owner values in ``existing`` are kept; a derived value that differs from
    one there fails closed. ``owner_provided`` lists, per step, the inputs still missing. An empty deployed
    value (for example a Console parameter not set yet) counts as missing. With ``steps``, only those steps are
    derived; every other step keeps its entry as it is (a step already applied keeps the inputs it ran with).
    ``inference_profile`` maps a profile ARN to its destination model ARNs (Bedrock GetInferenceProfile).
    ``live`` is the live-state register: a "live:" value always replaces the one in ``existing`` (never stale).
    ``refreshed`` (stack-inputs): a file value a stack output owns (output_backed) that differs is replaced and
    recorded here as step -> key -> [old, new]; one whose output cannot be read now fails closed. Without it, any
    differing deployed value fails closed (stack-step checks the file it is given; it never rewrites it).
    """
    inputs, owner_provided = {}, {}
    # A step whose inputs a command supplies (supplied_by) never needs owner values in this file.
    owned = {name for name, step in config["stack_steps"].items() if step.get("inputs") and not step.get("supplied_by")}
    unknown = sorted(set(steps or ()) - owned)
    if unknown:
        raise ValueError(f"{unknown} are not stack steps with inputs")
    for name, step in config["stack_steps"].items():
        if name not in owned:
            continue
        if steps and name not in steps:
            if name in existing:
                inputs[name] = existing[name]
            continue
        sources = step.get("inputs_from", {})
        if set(sources) - set(step["inputs"]):
            raise ValueError(f"{name}: inputs_from names {sorted(set(sources) - set(step['inputs']))}, not inputs")
        def resolve(key, source):
            # A list joins its values with commas (a CommaDelimitedList); a table is a JSON object. Either is
            # empty until every part is known.
            if isinstance(source, list):
                parts = [resolve(key, item) for item in source]
                return ",".join(dict.fromkeys(",".join(parts).split(","))) if all(parts) else ""
            if isinstance(source, dict):
                parts = {field: resolve(key, item) for field, item in source.items()}
                return json.dumps(parts, sort_keys=True, separators=(",", ":")) if all(parts.values()) else ""
            kind, reference = source.split(":", 1)
            if kind == "per_stage":  # one source per hub CD stage, in CD order
                return resolve(key, [reference.format(stage=stage)
                                     for stage in sibling_tool("live_state").cd_stages(config)])
            if kind == "value":
                return reference
            if kind == "config":  # a top-level value this environment file owns (ssm_prefix)
                return str(config[reference])
            if kind == "hub":
                return hub_value(config, reference)
            if kind == "kit":  # a name the kit owns, before its stack exists
                return kit_value(config, reference)
            if kind in LIVE_KINDS:
                return live_inputs({"stack_steps": {name: {"inputs_from": {key: source}}}}, name, live,
                                   missing_ok=True).get(key, "")
            stack_name, field = reference.split("/", 1)
            value = INPUT_SOURCES[kind](stack_state(stack_name) or {}).get(field, "")
            if value and kind == "profile_models":
                if inference_profile is None:
                    raise ValueError(f"{name}: {key} needs GetInferenceProfile for {value}")
                models = list(inference_profile(value))
                if not models:
                    raise ValueError(f"{name}: {key}: {value} routes to no foundation model")
                value = ",".join(models)
            return value

        derived = {key: value for key, value in ((key, resolve(key, source)) for key, source in sources.items()) if value}
        given = existing.get(name, {})
        # A np.toml "value:" default yields to the owner's value; a deployed value never does.
        defaults = {key for key, source in sources.items() if isinstance(source, str) and source.startswith("value:")}
        registered = {key for key, source in sources.items() if isinstance(source, str)
                      and source.split(":", 1)[0] in LIVE_KINDS}
        conflict = sorted(key for key in derived if key in given and given[key] != derived[key]
                          and key not in defaults | registered)
        moved = []
        if refreshed is not None:
            unreadable = sorted(key for key in given if key in sources and key not in derived
                                and output_backed(sources[key]))
            if unreadable:
                raise ValueError(f"{name}: {unreadable} come from stack outputs that cannot be read now ("
                                 + "; ".join(f"{key}: {sources[key]}" for key in unreadable)
                                 + "); nothing was written")
            moved = [key for key in conflict if output_backed(sources[key])]
            if moved:
                refreshed[name] = {key: [given[key], derived[key]] for key in moved}
            conflict = [key for key in conflict if key not in moved]
        if conflict:
            now = "; ".join(f"{key}: the file has {given[key]}, {sources[key]} now holds {derived[key]}" for key in conflict)
            owned = [key for key in conflict if not output_backed(sources[key])]
            fix = (f"remove {owned} from the inputs file (no stack output owns them), then run host.py stack-inputs "
                   f"--for-step {name}" if owned else
                   f"run host.py stack-inputs --for-step {name} (it refreshes values a stack output owns)")
            raise ValueError(f"{name}: {conflict} in the inputs file differ from the deployed values ({now}); {fix}")
        # Equal where both hold a key, except an owner-overridden default; the register's value always wins.
        inputs[name] = {**derived, **given, **{key: derived[key] for key in [*registered, *moved] if key in derived}}
        # optional_inputs: empty until their source stack exists (a later re-run of the step binds them).
        missing = [key for key in step["inputs"] if not inputs[name].get(key) and key not in step.get("optional_inputs", ())]
        if missing:
            owner_provided[name] = missing
    return inputs, owner_provided


def _closed(properties):
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def model_token_maxima(limits):
    """The held tokens of one call: at most one input token per character (shortcut: a tokenizer can exceed that on
    non-Latin text; price from the response usage when a receipt exists), and max_tokens output tokens."""
    return {"input_tokens": limits.input_chars, "output_tokens": limits.max_tokens}


def approved_model_routes(route, kit, *, limits, catalog, fault_injection):
    """Every kit stage's approved model routes, from their single owners: the alias the stage's agent sends (the
    active catalog's model_alias_pattern), its own primary target (the stage ResourcePrefix; the kit template names
    it ``<prefix>-model-primary``), a drill route where the catalog has a fallback drill for the stage's primary
    model and the hardening profile allows one, the closed request shape (no limits: the interceptor reads those
    from the signed head, T10.3), the receipt token maxima from Control's model_request ``limits`` (the price
    ceiling of each hold), and the prices of the one approved route template (the data file)."""
    use_case = kit["use_case_ref"].rsplit(":", 1)[-1]
    drilled = {item["model_id"] for item in catalog.get("fallback_drills", ())} if fault_injection else set()
    maxima = model_token_maxima(limits)
    receipt = _closed({**{name: {"type": "integer", "minimum": 1, "maximum": value} for name, value in maxima.items()},
                       "amount": {"type": "string", "maxLength": 64},
                       "basis": {"type": "string", "maxLength": 64, "const": "reviewed-api-price"},
                       "provider_billing_final": {"type": "boolean", "const": False}})
    tools = []
    for stage in kit["stages"]:
        parameters = stage["parameters"]
        if parameters["SecondaryModelId"] != route["priced_model"]:
            raise ValueError(f"stage {stage['name']} falls back to {parameters['SecondaryModelId']}; the approved model "
                             f"route is priced at {route['priced_model']}")
        model = parameters["PrimaryModelId"]
        for kind in ("primary", "drill") if model in drilled else ("primary",):
            ref = f"{use_case}-{stage['name']}-{kind}"
            tools.append({
                "name": catalog["model_alias_pattern"].format(use_case=use_case, stage=stage["name"], kind=kind,
                                                              model_id=model),
                "target_id": f"{parameters['ResourcePrefix']}-model-primary", "route_kind": "model",
                "argument_schema": model_request_shape(),
                "components": [{**{key: value for key, value in item.items() if key != "counts"},
                                "component_ref": item["component_ref"].format(route=ref),
                                "receipt_schema": receipt,
                                "factors": [{"pointer": f"/usage/{item['counts']}", "maximum": maxima[item["counts"]]}]}
                               for item in route["components"]]})
    return tools


def approved_tool_routes(route, kit, template):
    """Every kit stage's search_docs route, from its owners: the Gateway tool name and target (the kit's
    SearchDocsTarget name under the stage ResourcePrefix, ``<target name>___<tool name>``), the argument types (the
    kit's ToolSchema) bounded by ``route["argument_bounds"]``, the duration and memory maxima (the function's Timeout
    and MemorySize), and the prices (the data file). A kit whose arguments or embedding model differ is refused."""
    resources = template["Resources"]
    target, function = resources["SearchDocsTarget"]["Properties"], resources["SearchDocsFunction"]["Properties"]
    (tool,) = target["TargetConfiguration"]["Mcp"]["Lambda"]["ToolSchema"]["InlinePayload"]
    # `_aigp` is the request envelope (DR21 lambda_tool_aigp_missing), set by the interceptor, not a priced argument.
    kinds = {name: kind for name, kind in tool["InputSchema"]["Properties"].items() if name != "_aigp"}
    bounds = route["argument_bounds"]
    if set(kinds) != set(bounds):
        raise ValueError(f"the kit's {tool['Name']} arguments {sorted(kinds)} differ from the approved {sorted(bounds)}")
    arguments = _closed({name: {"type": kinds[name]["Type"], **bounds[name]} for name in kinds})
    maxima = {"duration_ms": function["Timeout"] * 1000, "memory_mb": function["MemorySize"],
              "query_tokens": bounds["query"]["maxLength"]}
    counters = {name: (maxima[name] if maximum == "kit" else maximum)
                for item in route["components"] for name, maximum in item["counts"].items()}
    receipt = _closed({**{name: {"type": "integer", "minimum": 1, "maximum": value} for name, value in counters.items()},
                       "amount": {"type": "string", "maxLength": 64},
                       "basis": {"type": "string", "maxLength": 64, "const": "reviewed-api-price"},
                       "provider_billing_final": {"type": "boolean", "const": False}})
    use_case = kit["use_case_ref"].rsplit(":", 1)[-1]
    tools = []
    for stage in kit["stages"]:
        parameters = stage["parameters"]
        if parameters["EmbeddingModelId"] != route["embedding_model"]:
            raise ValueError(f"stage {stage['name']} embeds with {parameters['EmbeddingModelId']}; the approved tool "
                             f"route is priced at {route['embedding_model']}")
        name = target["Name"]["Fn::Sub"].replace("${ResourcePrefix}", parameters["ResourcePrefix"])
        tools.append({
            "name": f"{name}___{tool['Name']}", "target_id": name, "route_kind": "tool", "argument_schema": arguments,
            "components": [{**{key: value for key, value in item.items() if key != "counts"},
                            "component_ref": item["component_ref"].format(route=f"{use_case}-{stage['name']}-search"),
                            "receipt_schema": receipt,
                            "factors": [{"pointer": f"/usage/{counter}", "maximum": counters[counter]}
                                        for counter in item["counts"]]}
                           for item in route["components"]]})
    return tools


# T8.4b: the values a use-case record owns in its approved client, by section of the platform's approved data (the
# [approved_configuration] data file: profile, prices, route templates). Each is set from the record, its id or its kit.
RECORD_REFS = {"profile.allocation_policy": ("application_ref", "scope_ref", "policy_ref", "permitted_owner_refs",
                                             "permitted_repository_refs", "permitted_data_classification_refs"),
               "client": ("application_ref", "scope_ref", "spoke_ref", "agent_ref", "owner_ref", "release_ref",
                          "billing_class"),
               "client.allocation": ("application", "use_case", "agent_ref", "policy_ref"),
               "client.projection": ("application_ref", "scope_ref", "partition_value", "binding_ref")}
# The binding stack's client-state tables (use-case-binding.yaml Client: np-gw-client-state.yaml, logical IDs prefixed).
BINDING_TABLES = {"BudgetLedgerArn": "ClientBudgetLedger", "GatewayCorrelationArn": "ClientGatewayCorrelation",
                  "ObservationProjectionArn": "ClientObservationProjection"}


def record_approved(data, record):
    """A non-probe record's approved data: the platform's approved data (``data``) with every value the record owns
    (RECORD_REFS) set from the record, so no per-use-case file exists. A record without its owner or data
    classification is refused, never guessed."""
    case = record.use_case
    if not (case.owner_ref and case.data_classification_ref):
        raise ValueError(f"record {case.id}@{record.version} has no owner_ref or data_classification_ref")
    environment = data["client"]["environment"].removeprefix("environment:")
    scope, name = case.environment_scope_ref(environment), f"aigp-{environment}-{case.id}"
    # shortcut: a record without spoke_ref keeps the per-use-case spoke it had before s92; set it in a new version.
    spoke = case.spoke_ref or f"spoke:{case.id}"
    values = {
        "profile.allocation_policy": {"application_ref": case.application_ref, "scope_ref": scope,
                                      "policy_ref": f"policy:{name}-registration",
                                      "permitted_owner_refs": [case.owner_ref],
                                      "permitted_repository_refs": [f"repository:{case.kit.label}"],
                                      "permitted_data_classification_refs": [case.data_classification_ref]},
        "client": {"application_ref": case.application_ref, "scope_ref": scope, "spoke_ref": spoke,
                   "agent_ref": f"agent:{case.id}", "owner_ref": case.owner_ref,
                   "release_ref": f"release:{case.id}-{record.version}", "billing_class": "application-usage"},
        "client.allocation": {"application": case.application_ref, "use_case": case.use_case_ref,
                              "agent_ref": f"agent:{case.id}", "policy_ref": f"policy:{name}"},
        "client.projection": {"application_ref": case.application_ref, "scope_ref": scope, "partition_value": scope,
                              "binding_ref": f"projection:{name}"}}
    approved = copy.deepcopy(data)
    for path, keys in RECORD_REFS.items():
        functools.reduce(lambda item, key: item[key], path.split("."), approved).update(
            {key: values[path][key] for key in keys})
    for tool in approved["client"]["tools"]:
        if tool["route_kind"] == "a2a":
            # The record id names the route's component and price; the unit price stays the platform's (the data file).
            tool["components"] = [{**item, "component_ref": f"component:{case.id}-invoke",
                                   "price_version": f"price:{case.id}-invoke:1"} for item in tool["components"]]
    return approved


def binding_receipt_values(receipt, *, account, region):
    """A PROVISIONED binding receipt's deployed values: the client-state table ARNs (its read-back resources) and the
    agent machine client (its outputs). Anything else, or a missing value, fails closed."""
    if receipt.status != "PROVISIONED":
        raise ValueError(f"binding {receipt.use_case_id}@{receipt.version} is {receipt.status}")
    found = {item["LogicalResourceId"]: item["PhysicalResourceId"] for item in receipt.resources}
    missing = sorted({*BINDING_TABLES.values()} - set(found)) + ([] if receipt.outputs.get("AgentClientId")
                                                                  else ["AgentClientId"])
    if missing:
        raise ValueError(f"binding {receipt.use_case_id}@{receipt.version} receipt has no {missing}")
    return ({name: f"arn:aws:dynamodb:{region}:{account}:table/{found[logical]}"
             for name, logical in BINDING_TABLES.items()}, receipt.outputs["AgentClientId"])


def build_approved_configuration(approved, *, account, region, gateway_arn, issuer, client_id, required_scope,
                                 routing_table_arn, shared_ledger_table_arn, tables, source_revision, model_routes,
                                 agent_client_id, agent_scope, runtime_targets, bindings=()):
    """The approved onboarding configuration of the Gateway clients: the owner's data plus the deployed values.

    ``approved`` is the data file (profile and client binding); every live identifier comes from a deployed
    stack or SSM, never from the file. ``bindings`` (T8.4) are the other use cases' clients, each a dict of the same
    per-client arguments (``approved``, ``tables``, ``model_routes``, ``agent_client_id``, ``runtime_targets``), after
    the first (probe's, on its own stacks). The closed schema (platform_onboarding.validate_configuration) refuses
    anything inconsistent, so nothing is published that the interceptors would reject.
    """
    from aigp_console_api.providers.aws.platform_onboarding import AwsPlatformConfiguration

    first = {"approved": approved, "tables": tables, "model_routes": model_routes, "agent_client_id": agent_client_id,
             "runtime_targets": runtime_targets}
    built = [_approved_binding(**item, gateway_arn=gateway_arn, client_id=client_id, required_scope=required_scope,
                               source_revision=source_revision, agent_scope=agent_scope)
             for item in (first, *bindings)]
    return AwsPlatformConfiguration.model_validate({
        "schema_version": "aigp.platform-registration.v1", "profiles": [profile for profile, _ in built],
        "shared_gateway": {"account_id": account, "region": region, "gateway_arn": gateway_arn, "issuer": issuer,
                           "routing_table_arn": routing_table_arn, "shared_ledger_table_arn": shared_ledger_table_arn,
                           "clients": [client for _, client in built]},
        "consumer_projection_bindings": [client["projection"] for _, client in built]})


BINDINGS_FORMAT = "approved-configuration-bindings"


def require_binding_readers(live, *, run=subprocess.run):
    """Reader before writer (T8.4): a configuration with two bindings is published only while every reader of that
    format (format-readers.yaml, the T8.3 interceptors and outbox) runs code that holds its last change; a reader that
    predates it, or an unknown revision, refuses."""
    states = sibling_tool("live_state")
    bad = [f"{row['name']}: {row['detail'] or 'predates the format'}" for row in states.format_rows(
        live.load(), BINDINGS_FORMAT, states.format_readers()[BINDINGS_FORMAT], root=ROOT, run=run, head="HEAD")
        if row["drift"] != "no"]
    if bad:
        raise ValueError(f"two bindings need the T8.3 readers running: {'; '.join(bad)}; roll the interceptors and the "
                         "Console (host.py roll-artifact), refresh the register (live_state.py refresh), then re-run")


def _approved_binding(*, approved, tables, model_routes, agent_client_id, runtime_targets, gateway_arn, client_id,
                      required_scope, source_revision, agent_scope):
    """(profile, client) of one Gateway client binding."""
    from agentic_harness.shared.config.canonical import content_digest

    # One a2a route per kit stage Runtime target (kit:<stage>/RuntimeTarget.Name): the data file's one a2a route
    # gives the prompt schema and prices, never the stage list, so promotion to test and prod is not refused.
    routes = [tool for tool in approved["client"]["tools"] if tool["route_kind"] == "a2a"]
    if len(routes) != 1 or not runtime_targets:
        raise ValueError(f"the approved data holds {len(routes)} a2a routes and the kit {len(runtime_targets)} Runtime "
                         "targets; one route template and at least one target are needed")
    tools = [tool for tool in approved["client"]["tools"] if tool["route_kind"] != "a2a"]
    runtimes = [{**routes[0], "name": name, "target_id": name} for name in runtime_targets]
    client = {**approved["client"], "tools": [*runtimes, *tools, *model_routes]}
    # The registration baseline is the exact approved client binding (data file content), not a hand-typed hash.
    baseline = content_digest(client)
    projection = {**client["projection"], "table_arn": tables["ObservationProjectionArn"], "resource_refs": [gateway_arn]}
    # Try the agent forwards the user's own Console token (#234), so the interceptor's exact-scope check must
    # name every scope that token carries, not only the Gateway's Console scope.
    # The Runtime agent calls back with its own Token Vault M2M token (the Gateway is CUSTOM_JWT only): it alone holds
    # the routes the user does not call directly (every route but the Runtime target, i.e. the model and tool routes).
    # No such route yet (no active model routes): no agent identity is admitted.
    agent_tools = [tool["name"] for tool in client["tools"] if tool["route_kind"] != "a2a"]
    agent = {"client_id": agent_client_id, "required_scopes": [agent_scope], "tools": agent_tools} if agent_tools else None
    client = {**client, "client_id": client_id, "required_scopes": list(console_token_scopes(required_scope)),
              "agent_client": agent, "resource_ref": gateway_arn,
              "ledger_table_arn": tables["BudgetLedgerArn"], "correlation_table_arn": tables["GatewayCorrelationArn"],
              "projection": projection}
    profile = {**approved["profile"], "source_revision": source_revision,
               "allocation_policy": {**approved["profile"]["allocation_policy"], "platform_baseline_digest": baseline},
               "services": [{**service, "configuration_digest": baseline} for service in approved["profile"]["services"]]}
    return profile, client


def load_planned_template(path=ROOT / "apps/console/infra/templates/console.yaml", environment=None, **sources):
    """A template (console.yaml by default) as host.py plans it: its catalog-rendered role policies filled
    (iam_render, T3.1) and its Environment parameter filled with ``environment`` (iam_render.fold_environment);
    ``sources`` replace iam_render.SOURCES paths (the catalogs of another revision)."""
    return sibling_tool("iam_render").rendered(Path(path), load=lambda item: yaml.load(item.read_text(), Loader=CfnLoader),
                                               environment=environment, **sources)


def load_step_template(step, environment):
    """A step template by path from the repository root (a kit template: its [[use_cases]] checkout must exist), its
    catalog-rendered role policies filled (iam_render, T3.5: the hook-up roles), planned for ``environment``."""
    path = (ROOT / step["template"]).resolve()
    if not path.is_file():
        raise ValueError(f"Template {step['template']} is missing; check out the repository its [[use_cases]] record names")
    return load_planned_template(path, environment)


def window_modes(family_modes):
    """DR13: a step in the bootstrap window (np.toml window = true) keeps its opt-out. The Gateway it builds is not
    complete yet, so the wiring stages (wiring_preflight.STAGES) only report there, in the preflight and the verify."""
    return {**family_modes, **dict.fromkeys(sibling_tool("wiring_preflight").STAGES.values(), "report")}


def bootstrap_window(step, receipt, now):
    """Steps inside the 15-minute Gateway bootstrap window refuse to start once the receipt deadline passed."""
    if not step.get("window"):
        return
    deadline = datetime.fromisoformat(receipt["expires_at"].replace("Z", "+00:00"))
    if now >= deadline:
        raise ValueError(f"The bootstrap window closed at {receipt['expires_at']}; remove the prefix trust, "
                         "write the receipt and stop (runbook section 5). A new bootstrap needs a new approval")


def permit_policy_count(policies):
    """Cedar policies that are not a plain ``forbid``; an unreadable definition counts as a permit (fail closed)."""
    def statement(policy):
        return ((policy.get("definition") or {}).get("cedar") or {}).get("statement", "")
    return sum(1 for policy in policies if not re.match(r'\s*(@\w+\("[^"]*"\)\s*)*forbid\b', statement(policy)))


def step_fingerprint(template, values, artifact_sha256=None):
    """DR24 A4/C3: what one stack step deploys: its template, its resolved parameters and, for an artifact-coded step,
    the Console Lambda artifact digest the register records. The step receipt binds it (``step_fingerprint``)."""
    return fingerprint_of(hashlib.sha256(canonical(template)).hexdigest(), values, artifact_sha256)


def fingerprint_of(template_sha256, values, artifact_sha256=None):
    """Return the digest of a template, its parameter values and artifact, which a plan binds."""
    return "sha256:" + hashlib.sha256(canonical({
        "template_sha256": template_sha256, "parameters": values, "artifact_sha256": artifact_sha256})).hexdigest()


def receipt_fingerprint(receipt):
    """The fingerprint a receipt binds. A receipt written before T1.3 has none: its own template_sha256 and parameters
    stand in, with no artifact digest, so an artifact-coded step on such a receipt never matches (it runs)."""
    return receipt.get("step_fingerprint") or fingerprint_of(receipt.get("template_sha256"), receipt.get("parameters"))


def budget_kit_roles(config, step):
    """The target role names a step takes from the kit per stage (inputs_from "per_stage:kit:{stage}/..."): roles a
    stage kit stack creates, so a missing one is a stage not deployed yet. A kit that cannot be read names none."""
    sources = [source for value in (step.get("inputs_from") or {}).values()
               for source in (value if isinstance(value, list) else [value])
               if isinstance(source, str) and source.startswith("per_stage:kit:")]
    try:
        stages = sibling_tool("live_state").cd_stages(config)
        return tuple(sorted({kit_value(config, source.removeprefix("per_stage:kit:").format(stage=stage))
                             for source in sources for stage in stages}))
    except ValueError:
        return ()


def deploy_plan_path(config):
    """plan-deploy's receipt: the ordered steps of the deploy chain it planned (receipts_dir/deploy-plan.json)."""
    return ROOT / config["live_runner"]["receipts_dir"] / "deploy-plan.json"


def last_step_receipt(config, name):
    """The step's last applied receipt (stack-step writes it under receipts_dir/stack-steps), or None when it is
    missing, unreadable or fails its own receipt_digest: an unknown receipt is never a reason to skip."""
    path = ROOT / config["live_runner"]["receipts_dir"] / "stack-steps" / f"{name}.json"
    try:
        body = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    runner = sibling_tool("live_runner")
    if not isinstance(body, dict) or body.get("receipt_digest") != runner.digest(
            {key: value for key, value in body.items() if key != "receipt_digest"}):
        return None
    return body


def unchanged_since_receipt(receipt, fingerprint, stack):
    """True only when the last receipt binds this fingerprint and the stack is still what that receipt applied: the
    same stack ID, a settled non-rollback status and no update after the receipt. Anything else means run the step."""
    if not receipt or not stack or receipt_fingerprint(receipt) != fingerprint:
        return False
    status = stack.get("StackStatus", "")
    if stack.get("StackId") != receipt.get("stack_id") or not status.endswith("_COMPLETE") or "ROLLBACK" in status:
        return False
    updated = stack.get("LastUpdatedTime") or stack.get("CreationTime")
    try:
        return updated <= datetime.fromisoformat(receipt["at"])
    except (KeyError, TypeError, ValueError):
        return False


def configuration_content_digest(configuration):
    """The approved configuration's SHA-256 without each profile's source_revision (DR24 C3): a new commit with the
    same approved values is the same content, so it publishes nothing."""
    content = {**configuration, "profiles": [{key: value for key, value in profile.items() if key != "source_revision"}
                                             for profile in configuration.get("profiles", [])]}
    return hashlib.sha256(canonical(content)).hexdigest()


def output_stacks(step):
    """The stack names (fnmatch patterns: a per-stage "{stage}" is "*") whose outputs a step reads (from_outputs and
    the inputs_from "output:", "role_name:" and "per_stage:" sources): a planned update of one of them changes this
    step's parameters after it runs, so the planner runs this step too."""
    def strings(value):
        items = value.values() if isinstance(value, dict) else value if isinstance(value, list) else [value]
        return [text for item in items for text in (strings(item) if isinstance(item, (dict, list)) else [item])]
    found = set()
    for source in strings([step.get("from_outputs", {}), step.get("inputs_from", {})]):
        while source.split(":", 1)[0] in {"output", "role_name", "per_stage"}:
            source = source.split(":", 1)[1]
        if ":" not in source and "/" in source:
            found.add(source.split("/", 1)[0].replace("{stage}", "*"))
    return found


def change_set_digest(plan):
    """The approved form of the CloudFormation Changes digest that create_plan computes."""
    return "sha256:" + plan["effects_sha256"]


def approval_digest(plan, preflight_digest):
    """What the owner approves for a stack step: the Changes digest bound to the deploy preflight that passed on it."""
    if not preflight_digest:
        raise ValueError("a change set without a deploy preflight cannot be approved")
    return "sha256:" + hashlib.sha256(canonical({"changes": change_set_digest(plan),
                                                 "preflight": preflight_digest})).hexdigest()


def plan_tags(stack, name, capability, environment):
    """The tags create_plan puts on a stack (and CloudFormation propagates to its resources): the tag policy's
    required tags (live_state.required_tags, apps/console/infra/guard/tag-policy.json) and the descriptive ones."""
    tags = {item["Key"]: item["Value"] for item in (stack or {}).get("Tags", ())}
    purpose = "reference" if name.endswith("-reference") else "operational"
    tags.update({"aigp:layer": "application" if purpose == "reference" else "platform", "aigp:purpose": purpose})
    if stack and stack.get("StackId"):
        tags["aigp:source-stack"] = stack["StackId"]
    # Teardown discovers np stacks by aigp:environment (F11.1); a stack outside any environment (host.py deploy)
    # carries every required tag but that one.
    tags.update(sibling_tool("live_state").required_tags(environment or None, capability))
    return tags


class AwaitingApproval(Exception):
    """A change set whose Changes digest the owner has not approved; nothing was executed."""


def require_approval(plan, approvals, command):
    """Print the Changes of a planned stack and refuse it unless approvals[its step name] is exactly its digest.
    ``command(step, digest)`` is the host.py approve command the STOP prints."""
    live_state = sibling_tool("live_state")
    stack, digest = plan["stack_name"], change_set_digest(plan)
    step = live_state.approval_key(stack)
    print(json.dumps({"stack": stack, "step": step, "change_set_arn": plan["change_set_arn"],
                      "changes": change_set_summary(plan), "changes_digest": digest}, indent=2))
    if approvals.get(step) != digest:
        raise AwaitingApproval(f"STOP: {stack} is not approved. Review the changes above; once the owner approves, "
                               f"run this and re-run:\n  {command(step, digest)}")


def approvals_file(config):
    """The approvals file the np commands read: <receipts_dir>/batch-1/approved-digests.json (live_state)."""
    return ROOT / config["live_runner"]["receipts_dir"] / "batch-1" / sibling_tool("live_state").APPROVED_DIGESTS


def up_stacks(config):
    """The stacks `host.py up` plans (bundle/up-plans/<stack>.json), by their approval key (step name)."""
    console = config["stacks"]["console"]
    return {sibling_tool("live_state").approval_key(stack): stack for stack in (
        config["stacks"]["identity"], f"{console}-artifacts", console, config["stacks"]["console_reference"])}


def planned_approval(config, bundle, step):
    """The digest the owner approves for ``step``'s latest planned change set: a stack step's plan
    (bundle/np-steps/<step>.plan.json, bound to its passing preflight) or one `up` planned (bundle/up-plans).
    Refuses an unknown step, a step with no saved plan and a plan whose preflight failed."""
    up = up_stacks(config)
    if step == CODE_ROLL_STEP:  # S25: roll-artifact's Console code roll (bundle/np-steps/np-console-code.plan.json)
        try:
            return json.loads((bundle / "np-steps" / f"{step}.plan.json").read_text())["digest"]
        except (OSError, ValueError, KeyError):
            raise ValueError(f"{step} has no planned code roll; plan it first (host.py roll-artifact)") from None
    if step not in config["stack_steps"] and step not in up:
        raise ValueError(f"unknown step {step!r}; known: {sorted({*config['stack_steps'], *up, CODE_ROLL_STEP})}")
    path = bundle / "np-steps" / f"{step}.plan.json" if step in config["stack_steps"] \
        else bundle / "up-plans" / f"{up[step]}.json"
    try:
        plan = json.loads(path.read_text())
    except (OSError, ValueError):
        raise ValueError(f"{step} has no planned change set ({path}); plan it first (host.py round)") from None
    if step not in config["stack_steps"]:
        return change_set_digest(plan)
    if not plan.get("preflight_digest") or plan.get("no_changes"):
        raise ValueError(f"{step}: its latest plan has no approvable digest (failed preflight or no changes)")
    return approval_digest(plan, plan["preflight_digest"])


def approval_applied(config, step, digest, environment):
    """True when ``digest`` for ``step`` already ran: its stack-step receipt names it, or the register records it as
    the Changes digest that made the stack's state (the Console). Unknown means not applied (fail closed)."""
    receipt = last_step_receipt(config, step)
    if receipt and receipt.get("approved_digest") == digest:
        return True
    live_state = sibling_tool("live_state")
    register = live_state.Register(ROOT / config["live_runner"]["receipts_dir"] / environment / "live-state.json",
                                   environment)
    if step == CODE_ROLL_STEP:  # applied: the register's Console artifact is the zip that roll planned
        try:
            plan = json.loads((ROOT / config["live_runner"]["doctor"]["bundle"] / "np-steps" / f"{step}.plan.json")
                              .read_text())
            return plan["digest"] == digest and register.require(
                f"artifacts.{CONSOLE_ARTIFACT}.sha256", max_age=None) == plan["artifact"]["sha256"]
        except (LookupError, ValueError, OSError):
            return False
    stack = config["stack_steps"].get(step, {}).get("stack") or up_stacks(config).get(step)
    try:
        return register.require(f"stacks.{stack}.change_set_digest", max_age=None) == digest
    except (LookupError, ValueError, OSError):
        return False


def approve(config, step, digest, *, bundle, approvals, environment, replace=False):
    """Write approvals[step] = digest (the approvals file key is the step name, #595), local files only.

    Refuses a digest other than the one of the step's latest plan, an unknown step, and replacing a different
    approval that has not been applied yet unless ``replace``."""
    expected = planned_approval(config, bundle, step)
    if digest != expected:
        raise ValueError(f"{digest} is not the digest of {step}'s latest plan ({expected}); nothing written")
    current = json.loads(approvals.read_text()) if approvals.is_file() else {}
    held = current.get(step)
    if held and held != digest and not replace and not approval_applied(config, step, held, environment):
        raise ValueError(f"{approvals} already approves {held} for {step} and no receipt shows it applied; pass "
                         f"--replace to approve {digest} instead; nothing written")
    save(approvals, {**current, step: digest})
    print(f"APPROVED {step}: {digest} ({approvals})")


def change_set_summary(plan):
    """Return the logical ID, type, action and replacement of each change in a plan."""
    return [{"logical_id": change["LogicalResourceId"], "type": change.get("ResourceType", ""),
             "action": change["Action"], "replacement": change.get("Replacement", "False")}
            for change in (effect["ResourceChange"] for effect in plan["effects"])]


# The only Cognito resources an np identity change set may add or modify (plan 8.5, additive only): the agent's
# machine client is the probe Runtime's own Gateway identity (Token Vault M2M); the Gateway's runtime client is the
# Gateway's own identity on its Runtime targets (OAUTH CLIENT_CREDENTIALS).
NP_IDENTITY_RESOURCES = {"ResourceServer", "BrowserClient", "AgentMachineClient", "GatewayRuntimeMachineClient"}


def check_identity_effects(effects):
    """Refuse any np identity change set that touches the pool itself or anything it does not own."""
    for effect in effects:
        change = effect["ResourceChange"]
        kind, logical = change.get("ResourceType", ""), change.get("LogicalResourceId")
        if kind in {"AWS::Cognito::UserPool", "AWS::Cognito::UserPoolDomain"}:
            raise ValueError(f"An np change set may never contain {kind}")
        if kind.startswith("AWS::Cognito::") and (change["Action"] not in {"Add", "Modify"}
                                                  or logical not in NP_IDENTITY_RESOURCES):
            raise ValueError(f"np identity may only add or modify its own client and resource server, not {logical}")


DO_NOT_DELETE = ROOT / "apps/console/infra/config/shared-identity-do-not-delete.json"


def protected_stack(config, name, path=DO_NOT_DELETE):
    """True if the one do-not-delete list (X-11's file; np.toml keeps no copy) protects stack ``name`` in this
    environment's account and Region. Stack items never name the pool, so no register is needed here."""
    import fnmatch

    arn = f"arn:aws:cloudformation:{config['region']}:{config['account']}:stack/{name}/"
    return any(item["kind"] == "cloudformation-stack" and fnmatch.fnmatchcase(arn, item["match"])
               for item in json.loads(path.read_text(encoding="utf-8"))["items"])


def use_case_teardown(config, use_case):
    """The use case's stage stacks and its one key stack (deleted last); the key stack is never stateless or protected."""
    live_state = sibling_tool("live_state")
    stages = list(live_state.stage_stacks(config, use_case).values())
    key = live_state.use_case_key_step(config, use_case)[1]["stack"]
    if key in {*config["teardown"]["stateless"], *stages} or protected_stack(config, key):
        raise ValueError(f"The use-case key stack {key} is listed as stateless, protected or a stage; fix the environment data")
    return stages, key


def teardown_plan(config, discovered, environment=None, use_case=None):
    """Stateless np stacks found by tag, consumers first; nothing on the do-not-delete list, ever. With ``use_case``:
    that use case's stage stacks, then its one key stack (every stage depends on it, so the key goes last)."""
    environment = environment or config["environment"]
    from agentic_harness_delivery.deployment import (
        ResourceInventory,
        ResourceKind,
        ResourceRef,
        build_teardown_plan,
    )

    teardown = config["teardown"]
    if any(protected_stack(config, name) for name in teardown["stateless"]):
        raise ValueError("A do-not-delete stack is listed as stateless; fix the environment data")
    depends_on = teardown.get("depends_on", {})
    if use_case is None:
        selected = [name for name in teardown["stateless"] if name in discovered]
    else:
        stages, key = use_case_teardown(config, use_case)
        selected = [name for name in (*stages, key) if name in discovered]
        depends_on = {stage: [key] for stage in stages}
    if any(protected_stack(config, name) for name in selected):
        raise ValueError("A do-not-delete stack is in the teardown plan; fix the environment data")
    inventory = ResourceInventory(application_id=f"aigp-{environment}", resources=tuple(
        ResourceRef(resource_id=name, kind=ResourceKind.CLOUDFORMATION_STACK, name=name, region=config["region"],
                    depends_on=tuple(item for item in depends_on.get(name, []) if item in selected))
        for name in selected))
    return build_teardown_plan(inventory, "hard", account_id=config["account"], environment=environment,
                               metadata={"skipped_untracked": sorted(set(discovered) - set(selected))})


def foreign_stacks(config, names, stack_tags, environment):
    """Stacks of a teardown plan that are not AIGP's in this environment: neither tagged aigp:project=AIGP and
    aigp:environment=<environment> (tag policy) nor a stage stack the hook-up flow names (live_state.stage_stack_names)."""
    stages = set(sibling_tool("live_state").stage_stack_names(config))
    return sorted(name for name in names if name not in stages and not (
        stack_tags.get(name, {}).get("aigp:project") == "AIGP"
        and stack_tags.get(name, {}).get("aigp:environment") == environment))


def outside_stack_plan(state, now):
    """The register's teardown inventory (live_state outside_stacks) as plan items. Refuses a stale inventory and an
    item whose owner the tag policy does not allow (foreign); an item the do-not-delete list holds is marked blocked,
    never removed."""
    import fnmatch

    live_state = sibling_tool("live_state")
    if state.tag_inventory_at is None or now - state.tag_inventory_at > live_state.DEFAULT_MAX_AGE:
        raise ValueError(f"The teardown inventory of {state.environment} is missing or stale; run live_state.py "
                         f"refresh --environment {state.environment} first")
    policy = live_state.tag_policy()
    classes = {item["id"]: item for item in policy["outside_stacks"]}
    owners = policy["required_tags"]["aigp:owner"]["allowed"]
    pool = state.shared_identity.get("pool")
    protected = pool.do_not_delete if pool else ()
    items = []
    for record in sorted(state.outside_stacks.values(), key=lambda item: (item.item_class, item.ref)):
        if record.item_class not in classes or record.owner not in owners:
            raise ValueError(f"Refusing a teardown plan with {record.ref}: class {record.item_class} or owner "
                             f"{record.owner} is not the tag policy's")
        kinds = classes[record.item_class]["do_not_delete_kinds"]
        blocked = [item["ref"] for item in protected if item["kind"] in kinds
                   and fnmatch.fnmatchcase(record.ref, item["match"])
                   and not any(fnmatch.fnmatchcase(record.ref, other) for other in item.get("except", ()))]
        items.append({"class": record.item_class, "ref": record.ref, "owner": record.owner,
                      "teardown": "blocked" if blocked and record.teardown == "remove" else record.teardown,
                      "how": record.how, "created_by": record.created_by, "detail": record.detail,
                      **({"do_not_delete": blocked} if blocked else {})})
    return items


# Owner decision 2026-12-09: the binding stack's shared-pool client is the owner's to delete (aigp-np-boundary denies
# cognito-idp:DeleteUserPoolClient to every AIGP role), so the stack delete retains it.
BINDING_CLIENT = "AgentAgentMachineClient"
# What the owner does with each resource type the binding template keeps on stack delete (DeletionPolicy Retain*).
RETAINED_OWNER_ACTION = {
    "AWS::Budgets::BudgetsAction": "delete the budget action first (it attaches the deny policy)",
    "AWS::Budgets::Budget": "delete the budget after its action",
    "AWS::IAM::Role": "delete the budget action role after the action",
    "AWS::IAM::ManagedPolicy": "detach the deny policy from any role, then delete it",
    "AWS::DynamoDB::Table": "client state: export if needed, turn off deletion protection, delete the table",
    "AWS::ECR::Repository": "delete the repository and its images",
}


def binding_teardown_plan(config, use_case_id, template, physical, pool_id):
    """Plan only: the binding stack aigp-np-uc-<id> deletes with --retain-resources AgentAgentMachineClient; the owner
    then deletes the client (``physical`` maps the stack's logical to physical IDs, ``pool_id`` is the register's)."""
    stack, region = sibling_tool("use_case_binding").stack_name(use_case_id), config["region"]
    left_behind = [{"logical_id": name, "type": item["Type"], "physical_id": physical.get(name),
                    "owner_action": RETAINED_OWNER_ACTION.get(item["Type"], "owner decides")}
                   for name, item in template["Resources"].items() if item.get("DeletionPolicy", "").startswith("Retain")]
    return {"stack": stack, "action": "delete", "retain_resources": [BINDING_CLIENT],
            "command": f"aws cloudformation delete-stack --region {region} --stack-name {stack} "
                       f"--retain-resources {BINDING_CLIENT}",
            "note": f"CloudFormation takes --retain-resources only after a first DELETE_FAILED on {BINDING_CLIENT}",
            "owner_step": f"env -u AWS_PROFILE -u AWS_CONFIG_FILE aws cognito-idp delete-user-pool-client "
                          f"--region {region} --user-pool-id {pool_id} --client-id {physical[BINDING_CLIENT]}",
            "left_behind": left_behind}


# The OIDC scopes the Console web requests beside its resource scope (shared-identity.yaml BrowserClient).
CONSOLE_SIGN_IN_SCOPES = ("openid", "email", "profile")


def console_token_scopes(scope):
    """The exact scopes a Console user's access token carries: the one source for sign-in and the Gateway."""
    return (*CONSOLE_SIGN_IN_SCOPES, scope)


def runtime_config(outputs, scope, version):
    """The web runtime configuration, every endpoint taken from the deployed stack outputs (F4.4)."""
    return {'mode': 'oidc', 'provider': 'cognito', 'version': version, 'authority': outputs['ConsoleAuthority'],
            'clientId': outputs['ConsoleClientId'], 'scope': ' '.join(console_token_scopes(scope)),
            'authorizationEndpoint': outputs['ConsoleLoginOrigin'] + '/oauth2/authorize',
            'tokenEndpoint': outputs['ConsoleLoginOrigin'] + '/oauth2/token',
            'logoutEndpoint': outputs['ConsoleLoginOrigin'] + '/logout',
            'redirectUri': outputs['ConsoleUrl'] + '/authenticate/', 'logoutUri': outputs['ConsoleUrl'] + '/'}


def select_callback_origin(stack, requested):
    """A fresh stack may start on localhost; an existing stack keeps its CloudFront ConsoleUrl (F4.2)."""
    if not stack:
        return requested or "https://localhost"
    origin = requested or {item["OutputKey"]: item["OutputValue"] for item in stack.get("Outputs", [])}.get("ConsoleUrl")
    if not origin or re.fullmatch(r"https://localhost(:\d+)?", origin):
        raise ValueError("Refusing a missing or localhost CallbackOrigin on an existing stack; "
                         "pass --callback-origin or deploy so the stack has a ConsoleUrl output")
    return origin


# Values a profile may never lower on a stack that already runs with the protected value.
PROTECTED_HARDENING = {"DataDeletionPolicy": "Retain", "NamedDataDeletionPolicy": "RetainExceptOnCreate",
                       "PointInTimeRecovery": "true",
                       "TableDeletionProtection": "true"}


def lowered_protection(stack, hardening):
    """The protected values these parameters would lower on the running stack."""
    previous = {item["ParameterKey"]: item.get("ParameterValue") for item in (stack or {}).get("Parameters", [])}
    return sorted(name for name, protected in PROTECTED_HARDENING.items()
                  if previous.get(name) == protected and hardening.get(name, protected) != protected)


def refuse_protection_downgrade(stack, hardening):
    """A stack deployed with production data protection keeps it; lowering needs a new stack."""
    lowered = lowered_protection(stack, hardening)
    if lowered:
        raise ValueError(f"Refusing to lower data protection on an existing stack: {', '.join(lowered)}; "
                         "deploy the demo profile to a new stack instead")


def effective_parameter_values(template, stack, parameters):
    """Return the parameter values a change set will use: defaults, then the stack's, then the new ones."""
    values = {name: item.get("Default", "") for name, item in template.get("Parameters", {}).items()}
    values.update({item["ParameterKey"]: item["ParameterValue"] for item in (stack or {}).get("Parameters", [])})
    for item in parameters:
        if not item.get("UsePreviousValue"):
            values[item["ParameterKey"]] = item["ParameterValue"]
    return values


def validate_native_platform_bindings(values, *, client, account, region, manifest_bucket):
    """Read approved immutable configurations before publishing deploy assets.

    Configuration references and IAM allowlists must describe the same exact
    native ports. An enabled factory cannot rely on mutable or missing inputs.
    """
    env = {"AWS_REGION": region, "AIGP_CONSOLE_MANIFEST_BUCKET": manifest_bucket}
    factories = {
        "Onboarding": "aigp_console_api.providers.aws.platform_onboarding:configure",
        "Temporal": "aigp_console_api.providers.aws.platform_temporal:configure",
    }
    configurations = {}
    for capability, native_factory in factories.items():
        references = [values.get(capability + "Configuration" + field, "")
                      for field in ("Bucket", "Key", "Version", "Sha256")]
        factory = values.get(capability + "Factory", "")
        if factory == native_factory and not all(references):
            raise ValueError("A native platform factory requires a complete approved configuration reference")
        if any(references):
            if factory != native_factory or not all(references):
                raise ValueError("Pinned native platform configuration must match its approved factory")
            for field, value in zip(("BUCKET", "KEY", "VERSION", "SHA256"), references, strict=True):
                env["AIGP_CONSOLE_" + capability.upper() + "_CONFIGURATION_" + field] = value
            if capability == "Onboarding":
                from aigp_console_api.providers.aws.platform_onboarding import load_configuration
            else:
                from aigp_console_api.providers.aws.platform_temporal import load_configuration
            configurations[capability] = load_configuration(environ=env, client=client)
    onboarding = configurations.get("Onboarding")
    expected_functions = set()
    if onboarding is not None:
        for binding in onboarding.lambda_runtime_bindings:
            arn = binding.qualified_function_arn
            if not arn.startswith(f"arn:aws:lambda:{region}:{account}:function:"):
                raise ValueError("Approved runtime binding belongs to a different account or Region")
            expected_functions.update((arn, arn.rsplit(":", 1)[0]))
        domain = values.get("SecurityDomain")
        if any(profile.allocation_policy.security_domain_ref != domain for profile in onboarding.profiles):
            raise ValueError("Approved allocation policy differs from the Console security domain")
    functions = {value for value in values.get("RuntimeObservationLambdaArns", "").split(",") if value}
    if functions != expected_functions:
        raise ValueError("Runtime observation IAM must match exact approved qualified functions and their tag resources")
    temporal = configurations.get("Temporal")
    expected_secrets = set()
    if temporal is not None:
        for profile in temporal.profiles:
            if profile.region != region:
                raise ValueError("Approved Temporal credentials belong to a different Region")
            for reference in (profile.server_ca, profile.client_certificate,
                              profile.client_private_key, profile.authorization_token):
                if reference is None:
                    continue
                if not reference.secret_arn.startswith(f"arn:aws:secretsmanager:{region}:{account}:secret:"):
                    raise ValueError("Approved Temporal credentials belong to a different account")
                expected_secrets.add(reference.secret_arn)
    secrets = {value for value in values.get("TemporalCredentialArns", "").split(",") if value}
    if secrets != expected_secrets:
        raise ValueError("Temporal credential IAM must match exact approved profile secrets")
    return onboarding


def synthesize_native_platform_permissions(template, configuration, *, account, region):
    """Derive exact native IAM from the independently pinned closed authority.

    The resulting template is part of the reviewed change set and its receipt.
    No browser or unvalidated consumer configuration supplies policy JSON.
    """
    if configuration is None:
        return
    statements = []
    for binding in configuration.consumer_projection_bindings:
        if not binding.table_arn.startswith(f"arn:aws:dynamodb:{region}:{account}:table/"):
            raise ValueError("Native consumer feeds must use approved local account tables")
        statements.append({
            "Effect": "Allow", "Action": ["dynamodb:Query"], "Resource": binding.table_arn,
            "Condition": {"ForAllValues:StringEquals": {
                "dynamodb:LeadingKeys": [binding.partition_value],
            }},
        })
    signer_keys = sorted({
        signer.key_arn for adapter in configuration.application_adapters
        for signer in adapter.source.signers
    } | {
        signer.key_arn for adapter in configuration.application_adapters
        for policy in (*getattr(adapter, "coordination_policies", ()),
                       *getattr(adapter, "maintenance_policies", ())) for signer in policy.owner_signers
    })
    if signer_keys:
        if any(not arn.startswith(f"arn:aws:kms:{region}:{account}:key/") for arn in signer_keys):
            raise ValueError("Native source verification requires reviewed local signer keys")
        statements.append({
            "Effect": "Allow", "Action": ["kms:DescribeKey", "kms:Verify"], "Resource": signer_keys,
        })
    worker_statements = []
    planner_statements = []
    for adapter in configuration.application_adapters:
        if (adapter.account_id, adapter.region) != (account, region):
            raise ValueError("Native application effects require their approved target account and Region")
        for permission in adapter.native_permissions:
            for arn in permission.resource_arns:
                parts = arn.split(":", 5)
                if parts[4] != account or (parts[2] != "iam" and parts[3] != region):
                    raise ValueError("Native effects must stay inside their reviewed target account and Region")
            statement = {
                "Effect": "Allow", "Action": list(permission.actions),
                "Resource": list(permission.resource_arns),
            }
            if permission.leading_keys:
                statement["Condition"] = {
                    "ForAllValues:StringEquals": {
                        "dynamodb:LeadingKeys": list(permission.leading_keys),
                    },
                    "Null": {"dynamodb:LeadingKeys": "false"},
                }
            elif permission.leading_key_prefixes:
                statement["Condition"] = {
                    "ForAllValues:StringLike": {
                        "dynamodb:LeadingKeys": [prefix + "*" for prefix in permission.leading_key_prefixes],
                    },
                    "Null": {"dynamodb:LeadingKeys": "false"},
                }
            worker_statements.append(statement)
            # The API plans effects and checks ownership before approval. Share
            # only these exact-resource metadata reads; credentials and effect
            # execution remain worker-only.
            planner_actions = [
                action for action in permission.actions
                if action in {"bedrock-agentcore:GetGateway",
                              "bedrock-agentcore:ListTagsForResource"}
            ]
            if planner_actions:
                planner_statements.append({**statement, "Action": planner_actions})
        # Independently approved owner verification needs these finite metadata
        # reads in the API as well as the worker. Never copy worker credentials
        # or business mutation permissions into the public command process.
        pin_actions = {
            "lambda": "lambda:GetFunctionConfiguration",
            "gateway": "bedrock-agentcore:GetGateway",
            "dynamodb-item": "dynamodb:GetItem",
        }
        verifier = getattr(adapter, "coordination_read_verifier", None)
        if verifier is not None:
            if verifier.function_arn.split(":")[3:5] != [region, account]:
                raise ValueError("Native identity verifier must stay inside its approved account and Region")
            planner_statements.append({
                "Effect": "Allow", "Action": ["lambda:InvokeFunction"],
                "Resource": [verifier.function_arn],
            })
        for policy in (*getattr(adapter, "coordination_policies", ()),
                       *getattr(adapter, "maintenance_policies", ())):
            for pin in policy.read_pins:
                parts = pin.resource_arn.split(":", 5)
                if len(parts) != 6 or (parts[3], parts[4]) != (region, account):
                    raise ValueError("Native owner evidence must stay inside its approved account and Region")
                # DescribeUserPoolClient returns ClientSecret. The API may
                # invoke the fixed digest-only verifier but never receives this
                # credential-bearing IAM permission.
                if pin.kind == "cognito-client":
                    if verifier is None:
                        raise ValueError("Native identity verification requires an exact qualified verifier")
                    continue
                statement = {
                    "Effect": "Allow", "Action": [pin_actions[pin.kind]],
                    "Resource": [pin.resource_arn],
                }
                if pin.kind == "dynamodb-item":
                    statement["Condition"] = {
                        "ForAllValues:StringEquals": {
                            "dynamodb:LeadingKeys": [pin.item_key[pin.partition_key_name]],
                        },
                        "Null": {"dynamodb:LeadingKeys": "false"},
                    }
                planner_statements.append(statement)
    # Stable deduplication preserves exact table-to-partition pairing. Joining
    # all tables and keys in one statement would grant their cross product.
    def unique(values):
        return [json.loads(value) for value in sorted({canonical(value).decode() for value in values})]

    selected_roles = (
        ("ConsoleApiRole", statements + planner_statements),
        ("ConsoleWorkerRole", statements + worker_statements),
    )

    def has_authority_policy(policy):
        if not isinstance(policy, dict):
            raise ValueError("Native application IAM requires valid inline policy declarations")
        if "Fn::If" in policy:
            branches = policy["Fn::If"]
            if (len(policy) != 1 or not isinstance(branches, list) or len(branches) != 3
                    or not isinstance(branches[0], str) or not branches[0]):
                raise ValueError("Native application IAM requires a valid conditional inline policy")
            # Inspect both branches, including inactive ones, before mutating
            # either role. Keep the original CloudFormation condition intact.
            selected = [has_authority_policy(branch) for branch in branches[1:]]
            return any(selected)
        if policy == {"Ref": "AWS::NoValue"}:
            return False
        if (not isinstance(policy.get("PolicyName"), str)
                or not isinstance(policy.get("PolicyDocument"), dict)):
            raise ValueError("Native application IAM requires a named inline policy document")
        return policy["PolicyName"] == "ApprovedNativeApplicationPorts"

    for role, _values in selected_roles:
        policies = template["Resources"][role]["Properties"]["Policies"]
        if not isinstance(policies, list):
            raise ValueError("Native application IAM requires an inline policy list")
        existing = [has_authority_policy(policy) for policy in policies]
        if any(existing):
            raise ValueError("Native application IAM synthesis cannot overwrite existing authority")
    for role, values in selected_roles:
        policies = template["Resources"][role]["Properties"]["Policies"]
        selected = unique(values)
        if selected:
            policies.append({
                "PolicyName": "ApprovedNativeApplicationPorts",
                "PolicyDocument": {"Version": "2012-10-17", "Statement": selected},
            })


def lambda_configuration_sizes(template, values, resources, *, account, region, stack):
    """Resolve the declared function configuration and enforce native byte bounds."""
    from botocore.serialize import create_serializer
    from botocore.session import Session

    service = Session().get_service_model("lambda")
    operation = service.operation_model("UpdateFunctionConfiguration")
    serializer = create_serializer(service.metadata["protocol"])
    no_value = object()
    refs = {
        **values, **resources, "AWS::AccountId": account, "AWS::Region": region,
        "AWS::StackName": stack, "AWS::Partition": "aws", "AWS::URLSuffix": "amazonaws.com",
        "AWS::NoValue": no_value,
    }
    conditions = {}

    def condition(name):
        if name not in conditions:
            conditions[name] = bool(resolve(template["Conditions"][name]))
        return conditions[name]

    def resolve(value):
        if isinstance(value, list):
            return [resolved for item in value if (resolved := resolve(item)) is not no_value]
        if not isinstance(value, dict):
            return value
        if set(value) == {"Ref"}:
            name = value["Ref"]
            if name not in refs:
                raise ValueError(f"Configuration size validation lacks resource binding: {name}")
            result = refs[name]
            if name in template["Parameters"] and template["Parameters"][name]["Type"] == "CommaDelimitedList" and isinstance(result, str):
                return result.split(",")
            return result
        if set(value) == {"Fn::GetAtt"}:
            key = ".".join(value["Fn::GetAtt"])
            if key not in refs:
                raise ValueError(f"Configuration size validation lacks resource binding: {key}")
            return refs[key]
        if set(value) == {"Condition"}:
            return condition(value["Condition"])
        if set(value) == {"Fn::If"}:
            name, accepted, rejected = value["Fn::If"]
            return resolve(accepted if condition(name) else rejected)
        if set(value) == {"Fn::Equals"}:
            left, right = value["Fn::Equals"]
            return resolve(left) == resolve(right)
        if set(value) == {"Fn::And"}:
            return all(resolve(item) for item in value["Fn::And"])
        if set(value) == {"Fn::Or"}:
            return any(resolve(item) for item in value["Fn::Or"])
        if set(value) == {"Fn::Not"}:
            return not resolve(value["Fn::Not"][0])
        if set(value) == {"Fn::Join"}:
            separator, items = value["Fn::Join"]
            return separator.join(str(item) for item in resolve(items))
        if set(value) == {"Fn::Sub"}:
            text = value["Fn::Sub"]
            if not isinstance(text, str):
                raise ValueError("Configuration size validation requires declared string substitutions")
            return re.sub(r"\$\{([^}]+)\}", lambda match: str(resolve({"Ref": match[1]})), text)
        return {key: resolved for key, item in value.items() if (resolved := resolve(item)) is not no_value}

    sizes = {}
    for name in ("ConsoleApiFunction", "ConsoleWorkerFunction"):
        properties = template["Resources"][name]["Properties"]
        variables = resolve(properties["Environment"]["Variables"])
        if not all(isinstance(value, str) for value in variables.values()):
            raise ValueError("Resolved Lambda environment values must be strings")
        environment_bytes = sum(len(key.encode()) + len(value.encode()) for key, value in variables.items())
        environment_json_bytes = len(canonical(variables))
        payload = {key: resolve(properties[key]) for key in (
            "FunctionName", "Runtime", "Handler", "Role", "MemorySize", "Timeout", "Architectures",
        ) if key in properties}
        payload["Environment"] = {"Variables": variables}
        payload["RevisionId"] = "x" * 36
        for key in ("Layers", "Description", "KmsKeyArn", "TracingConfig", "EphemeralStorage", "LoggingConfig"):
            if key in properties and (value := resolve(properties[key])) is not no_value:
                payload[key] = value
        if "DeadLetterQueue" in properties:
            payload["DeadLetterConfig"] = {"TargetArn": resolve(properties["DeadLetterQueue"]["TargetArn"])}
        # Native SDK serialization includes JSON spacing; measuring only our
        # canonical digest format would undercount a near-limit request.
        native_payload = {key: value for key, value in payload.items() if key in operation.input_shape.members}
        native_bytes = len(serializer.serialize_to_request(native_payload, operation)["body"])
        request_bytes = max(native_bytes, len(json.dumps(payload, sort_keys=True).encode()))
        if max(environment_bytes, environment_json_bytes) > 4096 or request_bytes >= 5120:
            raise ValueError(f"{name} exceeds the bounded Lambda environment or configuration request size")
        sizes[name] = {
            "environment_bytes": environment_bytes, "environment_json_bytes": environment_json_bytes,
            "update_configuration_bytes": request_bytes, "native_sdk_request_bytes": native_bytes,
        }
    return sizes


def published_release_configuration(manifest, bundle, *, account, region, environment=None):
    """Resolve exact committed release proof before any hosting configuration writes, under the release trust anchor
    of ``environment`` (default: the one the bundle was built for; a stand-alone stack such as aigp-console-shared
    has no --environment)."""
    from agentic_harness_delivery.cd.codeartifact import PackageRepositoryBinding

    public_key = bundle / 'release-public-key'
    if not public_key.is_file() or sha(public_key) != manifest.get('release_public_key_sha256'):
        raise ValueError('Hosting bundle does not bind the reviewed SDK public key')
    # Use the same Console-owned crypto and binding validation as bundle building.
    # This fixed sibling is repository code, never an adopter-controlled import.
    spec = importlib.util.spec_from_file_location(
        'aigp_console_release_validation', Path(__file__).with_name('build_bundle.py'),
    )
    verifier = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(verifier)
    environment = environment or manifest.get('release_environment')
    if not environment:
        raise ValueError('Hosting bundle names no release_environment; rebuild it with build_bundle.py --environment')
    anchor = verifier.release_anchor(environment)
    if verifier.sdk_release_source(ROOT) == 'signed-candidate':
        version, wheels, signed, envelope = verifier.verified_signed_candidate(ROOT, bundle, public_key, anchor=anchor)
        if manifest.get('sdk_version') != version or manifest.get('sdk_assets') != wheels:
            raise ValueError('Hosting SDK version or packages differ from the signed candidate')
        return {
            'version': version,
            'distributions': sorted(verifier.SDK_DISTRIBUTIONS),
            'source_revision': signed['evidence']['source_provenance']['revision'],
            'registry': 'signed-candidate',
            'signature_ref': f'public-key-spki-sha256:{anchor}',
            'evidence_refs': [f'signed-candidate-manifest-sha256:{envelope["payload_sha256"]}'],
        }
    receipt, attestation, wheels = verifier.verified_release(ROOT, public_key, anchor=anchor)
    if manifest.get('sdk_version') != receipt.release_version or manifest.get('sdk_assets') != wheels:
        raise ValueError('Hosting SDK version or packages differ from the signed published release')
    repository = PackageRepositoryBinding.load(ROOT / 'build/release/codeartifact-outputs.json')
    if (repository.account_id, repository.region) != (account, region):
        raise ValueError('Published SDK repository differs from the hosting account or Region')
    return {
        'version': receipt.release_version,
        'distributions': sorted(package.name for package in receipt.packages),
        'source_revision': receipt.supply_chain.source_revision,
        'registry': f'codeartifact:{repository.domain_name}/{repository.release_repository_name}@{repository.region}',
        'signature_ref': f'public-key-spki-sha256:{attestation.public_key_spki_sha256}',
        'evidence_refs': [f'release-receipt:{receipt.release_version}',
                          f'published-consumer-attestation:{receipt.release_version}'],
    }


def principal_of(arn):
    """The IAM principal an ARN names: an assumed-role session's role, without a role path; anything else as is."""
    session = re.fullmatch(r"arn:(aws[a-z-]*):sts::(\d{12}):assumed-role/([^/]+)/.+", arn)
    if session:
        return f"arn:{session[1]}:iam::{session[2]}:role/{session[3]}"
    return re.sub(r":role/(?:.+/)?([^/]+)$", r":role/\1", arn)


def owner_command(config, environment, name, inputs_path=None):
    """The one command the owner runs for an owner step, with their own credentials (T4.1)."""
    step = config["stack_steps"][name]
    inputs = f" --inputs {inputs_path or '<the stack-inputs file>'}" if step.get("inputs") else ""
    return (f"AWS_PROFILE=<owner profile> uv run --no-sync python apps/console/infra/tools/host.py stack-step --owner "
            f"--environment {environment} --account {config['account']} "
            f"--region {config['region']} --stack {config['stacks']['console']} --step {name}{inputs}")


ROUND_WORKERS = 4  # round plans and applies up to this many independent steps of one group at once
PLAN_WORKERS = 8  # plan-deploy reads up to this many steps' fingerprints at once (read-only)
ROUND_WORKER = threading.local()  # a round worker thread's gate and output buffers
ROUND_OK = {"applied", "awaiting_approval", "owner_required", "unchanged"}


class ApplyGate:
    """One round group: a step executes its change set only once every step of the group has planned (arrived here)
    or finished, and none failed. A failure anywhere in the group means nothing more applies."""

    def __init__(self, names):
        self.pending, self.failed, self.condition = set(names), [], threading.Condition()

    def arrive(self, name):
        """Mark a step as planned and wait until the whole group planned or one step failed."""
        with self.condition:
            self.pending.discard(name)
            self.condition.notify_all()
            self.condition.wait_for(lambda: not self.pending or self.failed)
            if self.failed:
                raise ValueError(f"not applied: {', '.join(self.failed)} failed in the same round group")

    def done(self, name, failed):
        """Mark a step as finished, failed or not, and wake the waiting steps."""
        with self.condition:
            self.pending.discard(name)
            self.failed += [name] if failed else []
            self.condition.notify_all()


class ThreadOutput(io.TextIOBase):
    """sys.stdout/stderr while a round group runs: a worker writes to its own buffer (printed as one block after the
    group), any other thread writes through."""

    def __init__(self, stream, kind):
        self.stream, self.kind = stream, kind

    def write(self, text):
        """Write to the current round worker's buffer, or through to the stream."""
        return (getattr(ROUND_WORKER, self.kind, None) or self.stream).write(text)

    def flush(self):
        """Flush the underlying stream."""
        self.stream.flush()


class Hosting:
    """The Console hosting operations for one account, Region, stack and bundle (plan, deploy, configure, web)."""
    def __init__(self, account: str, region: str, stack: str, bundle: Path):
        self.session = boto3.Session(region_name=region)
        self.account, self.region, self.stack, self.bundle = account, region, stack, bundle
        self.identity = self.session.client('sts').get_caller_identity()
        if self.identity['Account'] != account:
            raise ValueError('Authenticated AWS account differs from the declared hosting account')
        self.cfn = self.session.client('cloudformation')
        self.s3 = self.session.client('s3')

    def approve_command(self, step, digest):
        """The exact host.py approve command that approves ``digest`` for ``step`` in this run's approvals file."""
        path = getattr(self, "approvals_path", None) or approvals_file(environment_config(self.environment))
        shown = path.relative_to(ROOT) if path.is_absolute() and path.is_relative_to(ROOT) else path
        return (f"uv run --no-sync python apps/console/infra/tools/host.py approve --environment {self.environment} "
                f"--account {self.account} --region {self.region} --stack {self.stack} --step {step} "
                f"--digest {digest} --approvals {shown}")

    def stack_state(self, name):
        """Return a stack description, or None when the stack does not exist."""
        try:
            stack = self.cfn.describe_stacks(StackName=name)['Stacks'][0]
        except ClientError as error:
            if error.response['Error']['Code'] == 'ValidationError' and 'does not exist' in error.response['Error']['Message']:
                return None
            raise
        # An un-executed CREATE change set's REVIEW_IN_PROGRESS placeholder is a new stack, not a deployed one.
        return None if stack['StackStatus'] == 'REVIEW_IN_PROGRESS' else stack

    def outputs(self):
        """Return the Console stack outputs, with the group scope mappings from the authorization artifact."""
        outputs = {item['OutputKey']: item['OutputValue'] for item in self.stack_state(self.stack)['Outputs']}
        references = tuple(outputs.get("Console" + name) for name in AUTHORIZATION_PARAMETERS)
        if any(references):
            from aigp_console_api.authorization_configuration import load_authorization_artifact
            configuration = load_authorization_artifact(
                self.s3, *references, trusted_bucket=outputs.get("ConsoleManifestBucketName"),
            )
            # Local administrator compatibility projection; native CF outputs
            # carry only the exact references, never an unbounded mapping.
            outputs["ConsoleGroupScopeMappingsJson"] = canonical(configuration["group_scopes"]).decode()
        return outputs

    def authorization_parameters(self, template, stack, parameters, identity, *, publish=True):
        """Preserve effective grants in one exact private, immutable artifact."""
        from agentic_harness.shared.config.canonical import parse_finite_json
        from aigp_console_api.authorization_configuration import (
            MAX_BYTES,
            load_authorization_artifact,
            validate_authorization_config,
        )

        values = effective_parameter_values(template, stack, parameters)
        outputs = {item["OutputKey"]: item["OutputValue"] for item in (stack or {}).get("Outputs", [])}
        bucket = outputs.get("ConsoleManifestBucketName")
        if not bucket:
            # Fresh-stack bootstrap retains the direct, bounded compatibility
            # path until its private versioned manifest bucket exists.
            return parameters, None
        prior = tuple(values[name] for name in AUTHORIZATION_PARAMETERS)
        if any(prior) and not all(prior):
            raise ValueError("Existing authorization artifact references are incomplete")
        previous = load_authorization_artifact(
            self.s3, *prior, trusted_bucket=bucket,
        ) if all(prior) else None
        role_text = values["RoleActionMappingsJson"]
        built_in = values["CreateCognito"] == "true" and values["UseExternalIdentity"] == "false"
        role_actions = previous["role_actions"] if previous and "RoleActionMappingsJson" not in identity else parse_finite_json(role_text.encode())
        group_scopes = previous["group_scopes"] if previous and "GroupScopeMappingsJson" not in identity else parse_finite_json(values["GroupScopeMappingsJson"].encode())
        payload = validate_authorization_config({
            "schema_version": "aigp.console.authorization.v1",
            "role_actions": role_actions, "group_scopes": group_scopes,
        })
        if built_in and previous is None and not payload["group_scopes"]:
            # Existing built-in pools use administrator-issued signed scope
            # claims. Introducing an empty compact map would instead deny all;
            # preserve that legacy posture until explicit grants are approved.
            return parameters, None
        content = canonical(payload)
        if len(content) > MAX_BYTES:
            raise ValueError("Authorization mappings exceed the bounded artifact size")
        digest = hashlib.sha256(content).hexdigest()
        key = f"authorization-config/{digest}.json"
        if previous == payload and prior[1] == key and prior[3] == digest:
            version = prior[2]
        elif not publish:
            # Native S3 version IDs are not available before publishing.
            # Reserve the entire supported reference bound during preflight.
            version = "x" * 1024
        else:
            path = self.bundle / 'authorization-config.json'
            path.write_bytes(content)
            version = self.upload(bucket, key, path, 'application/json')
            # Conditional creation plus exact read-back closes the collision
            # path without relying on a later head of the latest S3 version.
            load_authorization_artifact(self.s3, bucket, key, version, digest, trusted_bucket=bucket)
        refs = dict(zip(AUTHORIZATION_PARAMETERS, (bucket, key, version, digest), strict=True))
        compact = [item for item in parameters if item["ParameterKey"] not in {
            *AUTHORIZATION_PARAMETERS, "RoleActionMappingsJson", "GroupScopeMappingsJson",
        }]
        compact.extend({"ParameterKey": name, "ParameterValue": value} for name, value in refs.items())
        compact.extend({"ParameterKey": name, "ParameterValue": "{}"} for name in ("RoleActionMappingsJson", "GroupScopeMappingsJson"))
        return compact, {"bucket": bucket, "key": key, "version": version, "sha256": digest}

    def configuration_resource_bindings(self, stack):
        """Use current physical resources and bounded names for pending resources."""
        outputs = {item["OutputKey"]: item["OutputValue"] for item in (stack or {}).get("Outputs", [])}
        prefix = f"arn:aws:kms:{self.region}:{self.account}:key/"
        resources = {
            "ConsoleStateTable": outputs.get("ConsoleStateTableName", f"{self.stack}-state-" + "x" * 12),
            "ConsoleManifestBucket": outputs.get("ConsoleManifestBucketName", "x" * 63),
            "ConsoleEventBus": outputs.get("ConsoleEventBusName", f"{self.stack}-events-" + "x" * 12),
            "ConsoleOnboardingCursorSecret": f"arn:aws:secretsmanager:{self.region}:{self.account}:secret:{self.stack}-ConsoleOnboardingCursorSecret-" + "x" * 19,
            "ConsoleUserPool": outputs.get("ConsoleUserPoolId", f"{self.region}_" + "x" * 9),
            "ConsoleUserPoolClient": outputs.get("ConsoleClientId", "x" * 26),
            "ConsoleApiRole.Arn": f"arn:aws:iam::{self.account}:role/" + "x" * 64,
            "ConsoleWorkerRole.Arn": f"arn:aws:iam::{self.account}:role/" + "x" * 64,
            "ConsoleReferenceRole.Arn": outputs.get("ConsoleReferenceRoleArn", f"arn:aws:iam::{self.account}:role/" + "x" * 64),
            "ConsoleApprovalKey.Arn": prefix + "x" * 36,
            "ConsoleCandidateKey.Arn": prefix + "x" * 36,
            "ConsoleDeadLetterQueue.Arn": f"arn:aws:sqs:{self.region}:{self.account}:{self.stack}-dead-letter-" + "x" * 12,
            "ControlBundleBucket": outputs.get("ControlBundleBucketName", "x" * 63),
            # AppConfig IDs are seven characters.
            **{name: "x" * 7 for name in ("ControlBundlePointerApplication", "ControlBundlePointerEnvironment",
                                          "ControlBundlePointerProfile", "ControlBundlePointerStrategy")},
        }
        if stack and callable(getattr(getattr(self, "cfn", None), "list_stack_resources", None)):
            request = {"StackName": self.stack}
            count = 0
            seen_tokens = set()
            while True:
                page = self.cfn.list_stack_resources(**request)
                for record in page.get("StackResourceSummaries", []):
                    count += 1
                    if count > 1000:
                        raise ValueError("Stack resource inventory exceeds configuration size validation bounds")
                    name, physical = record["LogicalResourceId"], record.get("PhysicalResourceId")
                    if not physical:
                        continue
                    resources[name] = physical
                    kind = record["ResourceType"]
                    if kind == "AWS::IAM::Role":
                        resources[name + ".Arn"] = f"arn:aws:iam::{self.account}:role/{physical}"
                    elif kind == "AWS::KMS::Key":
                        resources[name + ".Arn"] = physical if physical.startswith("arn:") else prefix + physical
                    elif kind == "AWS::SQS::Queue":
                        resources[name + ".Arn"] = f"arn:aws:sqs:{self.region}:{self.account}:" + physical.rsplit("/", 1)[-1]
                token = page.get("NextToken")
                if not token:
                    break
                if token in seen_tokens:
                    raise ValueError("Stack resource pagination failed to advance")
                seen_tokens.add(token)
                request["NextToken"] = token
        return resources

    def check_bundle(self):
        """Return the bundle manifest; refuse a missing bundle or one built from another or dirty commit."""
        if not (self.bundle / 'bundle.json').is_file():
            raise StaleBundle(f'No bundle at {self.bundle / "bundle.json"}')
        manifest = json.loads((self.bundle / 'bundle.json').read_text())
        revision = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
        dirty = subprocess.check_output(['git', 'status', '--porcelain'], cwd=ROOT, text=True).strip()
        verifier = sibling_tool('build_bundle')
        if verifier.sdk_release_source(ROOT) == 'signed-candidate':
            try:  # fail closed: a fresh bundle can still carry a candidate cut before later SDK merges
                verifier.require_fresh_sdk_candidate(self.bundle / verifier.SIGNED_MANIFEST, root=ROOT)
            except verifier.StaleSdkCandidate as stale:
                raise StaleBundle(str(stale)) from None
        # T1.2: stale only when a component's sources changed; a docs or config commit leaves the bundle as built.
        stale = {} if dirty else verifier.stale_components(manifest, root=ROOT)
        if dirty or stale:
            raise StaleBundle(f"Bundle built from {manifest['source_revision'][:12]} is stale at {revision[:12]}"
                              + (': the checkout has changes' if dirty else '')
                              + ''.join(f"; {name}: {why}" for name, why in stale.items()))
        if sha(self.bundle / 'console-lambda.zip') != manifest['lambda_sha256']:
            raise ValueError('Lambda bundle changed after preparation')
        if set(manifest.get('artifacts', {})) != set(code_artifacts()[1:]):
            raise StaleBundle('The bundle has no per-component Lambda artifacts (DR24 A6); rebuild it')
        for name, item in manifest['artifacts'].items():
            if sha(self.bundle / item['file']) != item['sha256']:
                raise ValueError(f'Lambda artifact {name} changed after preparation')
        if set(manifest.get('templates', {})) != set(sibling_tool("build_bundle").TEMPLATE_ARTIFACTS):
            raise StaleBundle('The bundle has no rendered flow templates (T8.13); rebuild it')
        for name, item in manifest['templates'].items():
            if sha(self.bundle / item['file']) != item['sha256']:
                raise ValueError(f'Template artifact {name} changed after preparation')
        observed = {str(path.relative_to(self.bundle / 'web')): sha(path) for path in (self.bundle / 'web').rglob('*') if path.is_file()}
        if observed != manifest['web_assets']:
            raise ValueError('Web assets changed after preparation')
        return manifest

    def verify_uploaded_artifact(self, response, *, expected, size, kms_key_arn):
        """Verify one bounded, exact-version S3 response before using its bytes."""
        version = response.get("VersionId")
        body = response.get("Body")
        try:
            if not isinstance(version, str) or not 0 < len(version) <= 1024 or version == "null":
                raise ValueError("Hosting artifact requires an immutable S3 version")
            if (type(response.get("ContentLength")) is not int
                    or response["ContentLength"] != size or not 0 < size <= S3_TEMPLATE_BYTES):
                raise ValueError("Hosting artifact readback size differs")
            if ((response.get("ServerSideEncryption"), response.get("SSEKMSKeyId"))
                    != (("AES256", None) if kms_key_arn == SSE_S3 else ("aws:kms", kms_key_arn))):
                raise ValueError("Hosting artifact must use the exact owned encryption key")
            if response.get("ChecksumSHA256") != base64.b64encode(bytes.fromhex(expected)).decode():
                raise ValueError("Hosting artifact readback checksum differs")
            if body is None or not callable(getattr(body, "read", None)):
                raise ValueError("Hosting artifact readback body is unavailable")
            content = body.read(size + 1)
            if (not isinstance(content, bytes) or len(content) != size
                    or hashlib.sha256(content).hexdigest() != expected):
                raise ValueError("Hosting artifact readback bytes differ")
            return version
        finally:
            if body is not None and callable(getattr(body, "close", None)):
                body.close()

    def upload(self, bucket, key, path, content_type=None, *, verify_encryption_key=None):
        """Upload a file to S3 and read it back to verify its digest (and, when asked, its KMS key)."""
        content = path.read_bytes()
        expected = hashlib.sha256(content).hexdigest()
        strict = verify_encryption_key is not None
        if strict and not 0 < len(content) <= S3_TEMPLATE_BYTES:
            raise ValueError("Hosting template exceeds the bounded S3 byte limit")
        fenced = {"ExpectedBucketOwner": self.account} if strict else {}
        try:
            uploaded = self.s3.put_object(Bucket=bucket, Key=key, Body=content, IfNoneMatch='*',
                ContentType=content_type or mimetypes.guess_type(path.name)[0] or 'application/octet-stream',
                ChecksumSHA256=base64.b64encode(bytes.fromhex(expected)).decode(), **fenced,
                **({} if not strict else {"ServerSideEncryption": "AES256"} if verify_encryption_key == SSE_S3
                   else {"ServerSideEncryption": "aws:kms", "SSEKMSKeyId": verify_encryption_key}))
            version = uploaded.get('VersionId')
        except ClientError as error:
            if error.response['Error']['Code'] not in {'PreconditionFailed', 'ConditionalRequestConflict'}:
                raise
            if not strict:
                existing = self.s3.get_object(Bucket=bucket, Key=key)['Body'].read()
                if hashlib.sha256(existing).hexdigest() != expected:
                    raise ValueError('An immutable hosting artifact was overwritten') from error
                return self.s3.head_object(Bucket=bucket, Key=key)['VersionId']
            selected = self.s3.get_object(Bucket=bucket, Key=key, **fenced)
            version = selected.get("VersionId")
            if callable(getattr(selected.get("Body"), "close", None)):
                selected["Body"].close()
        if not strict:
            return version
        if not isinstance(version, str) or not 0 < len(version) <= 1024 or version == "null":
            raise ValueError("Hosting artifact requires an immutable S3 version")
        exact = self.s3.get_object(Bucket=bucket, Key=key, VersionId=version, ChecksumMode="ENABLED", **fenced)
        if exact.get("VersionId") != version:
            if callable(getattr(exact.get("Body"), "close", None)):
                exact["Body"].close()
            raise ValueError("Hosting artifact readback version differs")
        return self.verify_uploaded_artifact(exact, expected=expected, size=len(content), kms_key_arn=verify_encryption_key)

    def bootstrap_template_binding(self):
        """First create only: the bootstrap artifacts bucket, bound to its declared SSE-S3 and versioning."""
        name = self.stack + "-artifacts"
        stack = self.stack_state(name)
        bucket = next((item["OutputValue"] for item in (stack or {}).get("Outputs", [])
                       if item["OutputKey"] == "ArtifactBucket"), None)
        if (not stack or stack.get("StackStatus") not in {"CREATE_COMPLETE", "UPDATE_COMPLETE"}
                or not isinstance(bucket, str) or not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", bucket)
                or self.cfn.describe_stack_resource(StackName=name, LogicalResourceId="Artifacts")[
                    "StackResourceDetail"].get("PhysicalResourceId") != bucket):
            raise ValueError("Large first-create hosting templates require the reconciled bootstrap artifacts bucket")
        if self.s3.get_bucket_versioning(Bucket=bucket, ExpectedBucketOwner=self.account).get("Status") != "Enabled":
            raise ValueError("Large first-create hosting templates require a versioned bootstrap artifacts bucket")
        rules = self.s3.get_bucket_encryption(Bucket=bucket, ExpectedBucketOwner=self.account)[
            "ServerSideEncryptionConfiguration"]["Rules"]
        if [rule.get("ApplyServerSideEncryptionByDefault") for rule in rules] != [{"SSEAlgorithm": "AES256"}]:
            raise ValueError("Large first-create hosting templates require the bootstrap bucket's SSE-S3 encryption")
        return bucket, SSE_S3

    def template_artifact_binding(self, stack=None):
        """Return the owned manifest bucket and KMS key a large template is uploaded to."""
        owner = stack if stack and stack.get("StackName") == self.stack else self.stack_state(self.stack)
        if owner is None:
            return self.bootstrap_template_binding()
        if (not owner or owner.get("StackName") != self.stack
                or owner.get("StackStatus") not in {"CREATE_COMPLETE", "UPDATE_COMPLETE", "UPDATE_ROLLBACK_COMPLETE"}):
            raise ValueError("Large hosting templates require a reconciled owned Console stack")
        outputs = {item["OutputKey"]: item["OutputValue"] for item in (owner or {}).get("Outputs", [])}
        bucket = outputs.get("ConsoleManifestBucketName")
        resources = self.configuration_resource_bindings(owner)
        key = resources.get("ConsoleKey.Arn")
        if (not isinstance(bucket, str) or not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", bucket)
                or resources.get("ConsoleManifestBucket") != bucket
                or not isinstance(key, str)
                or not re.fullmatch(rf"arn:aws(?:-cn|-us-gov)?:kms:{re.escape(self.region)}:{self.account}:key/[a-f0-9-]{{36}}", key)):
            raise ValueError("Large hosting templates require the existing owned manifest bucket and key")
        return bucket, key

    def template_artifact_url(self, bucket, key, version):
        """Return the versioned regional S3 URL of an uploaded template."""
        if not isinstance(version, str) or not 0 < len(version) <= 1024 or version == "null":
            raise ValueError("Hosting template URL requires an immutable S3 version")
        suffix = "amazonaws.com.cn" if self.region.startswith("cn-") else "amazonaws.com"
        # A regional path-style endpoint also handles legal dotted bucket names.
        url = f"https://s3.{self.region}.{suffix}/{bucket}/{key}?versionId={quote(version, safe='')}"
        if len(url) > 5120:
            raise ValueError("Hosting template URL exceeds the native URL limit")
        return url

    def template_transport(self, template, stack=None):
        """Upload a large template or keep it inline; return how CloudFormation receives it."""
        content = canonical(template)
        digest = hashlib.sha256(content).hexdigest()
        if not 0 < len(content) <= S3_TEMPLATE_BYTES:
            raise ValueError("Hosting template exceeds the bounded S3 byte limit")
        transport = {"sha256": digest, "bytes": len(content)}
        if len(content) <= INLINE_TEMPLATE_BYTES:
            return {"TemplateBody": content.decode("utf-8")}, {**transport, "method": "TemplateBody"}
        bucket, encryption_key = self.template_artifact_binding(stack)
        key = f"hosting-templates/{digest}.json"
        path = self.bundle / "hosting-templates" / f"{digest}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        version = self.upload(bucket, key, path, "application/json", verify_encryption_key=encryption_key)
        url = self.template_artifact_url(bucket, key, version)
        return {"TemplateURL": url}, {
            **transport, "method": "TemplateURL", "bucket": bucket, "key": key,
            "version": version, "url": url, **encryption_fields(encryption_key),
            "expected_bucket_owner": self.account, "exact_readback_verified": True,
        }

    def verify_template_transport(self, receipt):
        """Refuse a receipt whose template transport does not match its template digest."""
        transport = receipt.get("template_transport")
        if (not isinstance(transport, dict)
                or not isinstance(receipt.get("template_sha256"), str)
                or not re.fullmatch(r"[a-f0-9]{64}", receipt["template_sha256"])
                or transport.get("sha256") != receipt["template_sha256"]):
            raise ValueError("Hosting receipt does not bind its template transport")
        size = transport.get("bytes")
        if type(size) is not int or not 0 < size <= S3_TEMPLATE_BYTES:
            raise ValueError("Hosting receipt template byte bound differs")
        if transport.get("method") == "TemplateBody":
            if size > INLINE_TEMPLATE_BYTES:
                raise ValueError("Hosting receipt exceeds the native inline byte limit")
            return
        bucket, encryption_key = self.template_artifact_binding()
        key = f"hosting-templates/{receipt['template_sha256']}.json"
        version = transport.get("version")
        if (transport.get("method") != "TemplateURL" or size <= INLINE_TEMPLATE_BYTES
                or transport.get("bucket") != bucket or transport.get("key") != key
                or any(transport.get(name) != value for name, value in encryption_fields(encryption_key).items())
                or transport.get("expected_bucket_owner") != self.account
                or transport.get("exact_readback_verified") is not True
                or transport.get("url") != self.template_artifact_url(bucket, key, version)):
            raise ValueError("Hosting receipt template transport differs from owned authority")
        response = self.s3.get_object(Bucket=bucket, Key=key, VersionId=version,
            ExpectedBucketOwner=self.account, ChecksumMode="ENABLED")
        if response.get("VersionId") != version:
            if callable(getattr(response.get("Body"), "close", None)):
                response["Body"].close()
            raise ValueError("Hosting template execution readback version differs")
        self.verify_uploaded_artifact(response, expected=receipt["template_sha256"], size=size, kms_key_arn=encryption_key)

    def create_plan(self, template, name, parameters=(), role_arn=None, capability=None, allow_replacement=()):
        """Create and describe a change set for a template; return the plan receipt."""
        from agentic_harness_delivery.deployment.provisioning.cloudformation import (
            CloudFormationInput,
            validate_cloudformation_parameters,
        )

        stack = self.stack_state(name)
        if stack and stack['StackStatus'] not in {'CREATE_COMPLETE', 'UPDATE_COMPLETE', 'UPDATE_ROLLBACK_COMPLETE'}:
            raise ValueError('Stack requires reconciliation before a new hosting plan')
        definitions = template.get('Parameters', {})
        if any(item['ParameterKey'] not in definitions for item in parameters):
            raise ValueError('Hosting input is not declared in the template')
        resolved = effective_parameter_values(template, stack, parameters)
        validate_cloudformation_parameters(definitions, tuple(
            CloudFormationInput(key=key, value=str(resolved[key])) for key in definitions
        ))
        capability = capability or ("console" if name == self.stack else "artifacts" if name.endswith("-artifacts") else "console-reference")
        if getattr(self, 'preflights', None) is not None:
            # `up`: deploy readiness layer 2 (parameter groups, requirements coverage) before any change set.
            self.up_preflight(name, capability, template, parameters, role_arn)
        saved = self.bundle / 'up-plans' / f'{name}.json'
        if getattr(self, 'approvals', None) is not None and saved.is_file():
            # T1.5: the approved re-run executes the change set the owner reviewed; it never plans again.
            reviewed = json.loads(saved.read_text())
            if (self.approvals.get(sibling_tool('live_state').approval_key(name)) == change_set_digest(reviewed)
                    and reviewed['template_sha256'] == hashlib.sha256(canonical(template)).hexdigest()
                    and reviewed['parameters'] == list(parameters)
                    and datetime.fromisoformat(reviewed['expires_at']) > datetime.now(UTC)):
                changed = (stack or {}).get('LastUpdatedTime') or (stack or {}).get('CreationTime')
                if changed and changed > datetime.fromisoformat(reviewed['created_at']):
                    saved.unlink()
                    raise ValueError(f'STOP: {name} changed at {changed.isoformat()}, after its plan; re-run up '
                                     'without this approval to plan again')
                # Layer 3 still runs on the reviewed change set, right before execute (as stack-step does).
                self.up_preflight(name, capability, template, parameters, role_arn, reviewed['effects'])
                return reviewed
        changeset = f'aigp-console-{uuid4()}'
        template_request, transport = self.template_transport(template, stack)
        self.cfn.validate_template(**template_request)
        tags = plan_tags(stack, name, capability, getattr(self, "environment", None))
        named = any(NAMED_IAM.get(body.get('Type')) in (body.get('Properties') or {})
                    for body in (template.get('Resources') or {}).values())  # the bootstrap's named roles (T4.1)
        params = dict(StackName=name, ChangeSetName=changeset, ChangeSetType='UPDATE' if stack else 'CREATE',
                      **template_request, Parameters=list(parameters),
                      Capabilities=['CAPABILITY_NAMED_IAM' if named else 'CAPABILITY_IAM', 'CAPABILITY_AUTO_EXPAND'],
                      ClientToken=changeset, Tags=[{"Key": key, "Value": value} for key, value in sorted(tags.items())])
        if role_arn:
            params['RoleARN'] = role_arn
        journal = self.bundle / 'prepared-operations' / f'{changeset}.json'
        preparation = {
            'change_set_name': changeset, 'client_token': changeset,
            'stack_name': name, 'account': self.account, 'region': self.region,
            'principal_arn': self.identity['Arn'], 'template_transport': transport,
            'request_sha256': hashlib.sha256(canonical(params)).hexdigest(),
            'state': 'create_requested',
        }
        # Record ownership before the provider can accept a request whose
        # response is lost. A journal fault prevents CreateChangeSet entirely.
        save(journal, preparation)
        try:
            prepared = self.cfn.create_change_set(**params)
        except ClientError as error:
            # Preserve the actual provider code, status and request metadata.
            # An error response alone does not prove that an operation is absent.
            save(journal, {**preparation, 'state': 'create_error',
                           'provider_error_response': error.response})
            raise
        except Exception as error:
            save(journal, {**preparation, 'state': 'create_response_unavailable',
                           'exception_type': type(error).__name__})
            raise
        preparation.update(
            change_set_arn=prepared['Id'], stack_id=prepared['StackId'],
            create_response=prepared, state='preparing',
        )
        save(journal, preparation)
        try:
            self.cfn.get_waiter('change_set_create_complete').wait(ChangeSetName=prepared['Id'], WaiterConfig={'Delay': 3, 'MaxAttempts': 100})
        except WaiterError:
            failed = self.cfn.describe_change_set(ChangeSetName=prepared['Id'], IncludePropertyValues=True)
            reason = failed.get('StatusReason', '')
            if failed.get('Status') != 'FAILED' or not ("didn't contain changes" in reason
                                                         or 'No updates are to be performed' in reason):
                raise
            # A re-run over an already applied stack: an empty plan that execute_plan skips.
            save(journal, {**preparation, 'preview_response': failed, 'state': 'no_changes'})
            return {'change_set_arn': prepared['Id'], 'stack_id': prepared['StackId'], 'stack_name': name,
                    'account': self.account, 'region': self.region, 'principal_arn': self.identity['Arn'],
                    'effects': [], 'effects_sha256': hashlib.sha256(canonical([])).hexdigest(), 'no_changes': True,
                    'template_sha256': hashlib.sha256(canonical(template)).hexdigest(), 'template_transport': transport,
                    'parameters': list(parameters), 'created_at': datetime.now(UTC).isoformat(),
                    'expires_at': (datetime.now(UTC) + timedelta(minutes=45)).isoformat()}
        preview = describe_complete_change_set(self.cfn, ChangeSetName=prepared['Id'])
        effects = preview['Changes']
        preparation.update(preview_response=preview, state='preview_observed')
        save(journal, preparation)
        # A replacement passes only for a logical ID the step names (np.toml allow_replacement); removals never do.
        # S25: a SAM AutoPublishAlias version the next `up` supersedes is removed from the stack but retained.
        if any((effect['ResourceChange']['Action'] == 'Remove' and not retained_version(effect['ResourceChange']))
               or (effect['ResourceChange'].get('Replacement', 'False') != 'False'
                   and effect['ResourceChange'].get('LogicalResourceId') not in allow_replacement) for effect in effects):
            raise ValueError('Hosting deployment blocks removals and replacements')
        validation = self.cfn.describe_events(ChangeSetName=prepared['Id'])
        events = validation.get('OperationEvents', [])
        save(journal, {**preparation, 'effects': effects, 'validation': events,
                       'validation_response': validation, 'state': 'prepared'})
        if any(event.get('EventType') == 'VALIDATION_ERROR' and event.get('ValidationFailureMode') == 'FAIL' for event in events):
            raise ValueError('CloudFormation pre-deployment validation failed')
        receipt = {'change_set_arn': prepared['Id'], 'stack_id': prepared['StackId'], 'stack_name': name,
                   'account': self.account, 'region': self.region, 'principal_arn': self.identity['Arn'],
                   'effects': effects, 'effects_sha256': hashlib.sha256(canonical(effects)).hexdigest(),
                   'template_sha256': hashlib.sha256(canonical(template)).hexdigest(), 'template_transport': transport,
                   'parameters': list(parameters),
                   'created_at': datetime.now(UTC).isoformat(), 'expires_at': (datetime.now(UTC) + timedelta(minutes=45)).isoformat()}
        if getattr(self, 'preflights', None) is not None:
            # `up`: layer 3, the read-only live preflight on this change set (the deploying role and the template's
            # Lambda run-time roles), before the owner sees the digest; a failure leaves it un-executed.
            receipt['preflight'] = self.up_preflight(name, capability, template, parameters, role_arn, effects).as_json()
            save(saved, receipt)  # the plan the owner approves; the approved re-run executes it (T1.5)
        return receipt

    def up_preflight(self, name, capability, template, parameters, role_arn, effects=None):
        """Layers 2 (``effects`` None) and 3 of deploy readiness for a stack `up` plans, as stack-step runs them;
        raises PreflightRefused on any failure (fail closed: nothing is executed)."""
        # UsePreviousValue entries carry no value: the stack's current one is what CloudFormation applies.
        values = {key: str(value) for key, value in effective_parameter_values(template, self.stack_state(name),
                                                                                 parameters).items()}
        result = self.deploy_preflight(environment_config(self.environment), {'stack': name, 'capability': capability},
                                       template, values, effects, role_arn=role_arn)
        print(json.dumps({'stack': name, 'preflight': result.as_json()}, indent=2))
        self.preflights[name] = result.digest
        if not result.passed:
            raise sibling_tool("deploy_preflight").PreflightRefused(result)
        return result

    def execute_plan(self, receipt):
        """Execute a planned change set after its approval check and wait for the stack."""
        if receipt.get('no_changes'):
            print(json.dumps({'stack': receipt['stack_name'], 'changes': [], 'executed': False}))
            return
        self.__dict__.pop('wiring_caches', None)  # DR35: no fact read before this execute is reused after it
        if getattr(self, 'approvals', None) is not None:
            # `up` runs every stack through the owner-approved Changes digest, like stack-step (batch 1).
            require_approval(receipt, self.approvals, self.approve_command)
        if (receipt['account'], receipt['region'], receipt['principal_arn']) != (self.account, self.region, self.identity['Arn']):
            raise ValueError('Hosting receipt belongs to another account, region, or executor')
        if datetime.fromisoformat(receipt['expires_at']) <= datetime.now(UTC):
            raise ValueError('Hosting receipt expired')
        self.verify_template_transport(receipt)
        preview = describe_complete_change_set(self.cfn, ChangeSetName=receipt['change_set_arn'])
        if preview['ExecutionStatus'] != 'AVAILABLE' or preview['StackId'] != receipt['stack_id'] or hashlib.sha256(canonical(preview['Changes'])).hexdigest() != receipt['effects_sha256']:
            raise ValueError('Prepared CloudFormation operation changed or is unavailable')
        old = self.stack_state(receipt['stack_name'])
        self.cfn.execute_change_set(ChangeSetName=receipt['change_set_arn'])
        waiter = 'stack_create_complete' if old is None else 'stack_update_complete'
        self.cfn.get_waiter(waiter).wait(StackName=receipt['stack_id'], WaiterConfig={'Delay': 5, 'MaxAttempts': 240})
        (self.bundle / 'up-plans' / f"{receipt['stack_name']}.json").unlink(missing_ok=True)  # executed: never reused

    def bootstrap(self):
        """Create the private artifact bucket stack once; return its bucket name."""
        name = self.stack + '-artifacts'
        stack = self.stack_state(name)
        if stack:
            return next(item['OutputValue'] for item in stack['Outputs'] if item['OutputKey'] == 'ArtifactBucket')
        template = {'AWSTemplateFormatVersion': '2010-09-09', 'Description': 'Private retained AIGP Console deployment artifact bucket.',
            'Resources': {'Artifacts': {'Type': 'AWS::S3::Bucket', 'DeletionPolicy': 'Retain', 'UpdateReplacePolicy': 'Retain',
                'Properties': {'BucketEncryption': {'ServerSideEncryptionConfiguration': [{'ServerSideEncryptionByDefault': {'SSEAlgorithm': 'AES256'}}]},
                               'PublicAccessBlockConfiguration': {name: True for name in ['BlockPublicAcls', 'BlockPublicPolicy', 'IgnorePublicAcls', 'RestrictPublicBuckets']},
                               'VersioningConfiguration': {'Status': 'Enabled'}}}},
            'Outputs': {'ArtifactBucket': {'Value': {'Ref': 'Artifacts'}}}}
        receipt = self.create_plan(template, name)
        save(self.bundle / 'bootstrap-receipt.json', receipt)
        self.execute_plan(receipt)
        stack = self.stack_state(name)
        return next(item['OutputValue'] for item in stack['Outputs'] if item['OutputKey'] == 'ArtifactBucket')

    def plan(self, callback_origin=None, identity_config=None, assistant_region=None, platform_config=None,
             identity_values=None, boundary_arn=None, platform_values=None, edition_values=None):
        """Upload the bundle and plan the Console stack change set; save the hosting receipt."""
        manifest = self.check_bundle()
        artifacts = self.stack_state(self.stack + '-artifacts')
        if not artifacts:
            raise ValueError('Run the explicit bootstrap command once before planning the Console stack')
        bucket = next(item['OutputValue'] for item in artifacts['Outputs'] if item['OutputKey'] == 'ArtifactBucket')
        key = f"lambda/{manifest['lambda_sha256']}.zip"
        template = load_planned_template()
        parameters = [{'ParameterKey': name, 'ParameterValue': value} for name, value in {
            'StageName': 'live', 'LambdaArtifactBucket': bucket, 'LambdaArtifactKey': key,
            'LambdaArtifactVersion': 'pending-published-version', 'SourceRevision': manifest.get('backend_source_revision', manifest['source_revision']), 'ReferenceStackName': self.reference_stack(),
            'AigpEnvironment': getattr(self, 'environment', None) or '',
        }.items()]
        stack = self.stack_state(self.stack)
        parameters.append({'ParameterKey': 'CallbackOrigin', 'ParameterValue': select_callback_origin(stack, callback_origin)})
        if boundary_arn:
            parameters.append({'ParameterKey': 'PermissionsBoundaryArn', 'ParameterValue': boundary_arn})
        elif stack and any(item['ParameterKey'] == 'PermissionsBoundaryArn' for item in stack.get('Parameters', [])):
            # Dropping a boundary would be denied by the boundary itself; keep it.
            parameters.append({'ParameterKey': 'PermissionsBoundaryArn', 'UsePreviousValue': True})
        # Environment data (np.toml [platform]) maps OnboardingFactory and its peers; a file may add, never override.
        platform = dict(platform_values or {})
        if platform_config:
            loaded = json.loads(platform_config.read_text())
            if isinstance(loaded, dict) and set(loaded) & set(platform):
                raise ValueError(f"{sorted(set(loaded) & set(platform))} come from the environment data; remove them from --platform-config")
            platform = {**platform, **loaded} if isinstance(loaded, dict) else loaded
        if platform:
            if not isinstance(platform, dict) or not set(platform).issubset(PLATFORM_PARAMETERS) or any(not isinstance(value, str) for value in platform.values()):
                raise ValueError("Platform configuration can only set declared non-secret adapter and allocation parameters")
            if platform.get("OnboardingFactory") == DEMO_ONBOARDING_FACTORY:
                raise ValueError("The demo onboarding factory needs a local AIGP_CONSOLE_DEMO_SIGNING_KEY; "
                                 "a hosted stack cannot run it (docs/production-hardening.md)")
            layer = platform.get("AdoptionLayerArn", "")
            if layer and re.fullmatch(
                    rf"arn:aws:lambda:{self.region}:{self.account}:layer:[A-Za-z0-9_-]+:[1-9][0-9]*", layer) is None:
                raise ValueError("Application layer must be an immutable version in the approved account and Region")
            if "OnboardingPoliciesJson" in platform:
                from aigp_console_api.onboarding_contracts import AllocationPolicy
                policies = json.loads(platform["OnboardingPoliciesJson"])
                if not isinstance(policies, list):
                    raise ValueError("Onboarding policies must be a list")
                for policy in policies:
                    AllocationPolicy.model_validate(policy)
            for name in ("OnboardingFactory", "TemporalFactory", "FinOpsFactory", "TelemetryFactory"):
                value = platform.get(name, "")
                if value:
                    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]*:[A-Za-z_][A-Za-z0-9_]*", value):
                        raise ValueError("An approved factory must use module:function syntax")
            for capability in ("Onboarding", "Temporal"):
                references = [platform.get(capability + "Configuration" + field, "")
                              for field in ("Bucket", "Key", "Version", "Sha256")]
                if any(references):
                    if not all(references):
                        raise ValueError("Approved platform configuration references must be complete")
                    configured_bucket, configured_key, configured_version, configured_digest = references
                    owned_bucket = {item["OutputKey"]: item["OutputValue"] for item in (stack or {}).get("Outputs", [])}.get("ConsoleManifestBucketName")
                    if not owned_bucket or configured_bucket != owned_bucket:
                        raise ValueError("Approved platform configuration must use the retained Console manifest bucket")
                    if (not re.fullmatch(r"[a-f0-9]{64}", configured_digest)
                            or configured_key != f"approved-platform/{capability.lower()}/{configured_digest}.json"
                            or configured_version == "null"):
                        raise ValueError("Approved platform configuration must bind immutable content and version")
            if platform.get("TemporalCredentialArns"):
                arns = platform["TemporalCredentialArns"].split(",")
                if len(arns) > 128 or len(set(arns)) != len(arns) or any(
                    not re.fullmatch(rf"arn:aws:secretsmanager:{re.escape(self.region)}:{self.account}:secret:[A-Za-z0-9/_+=.@-]+", arn)
                    for arn in arns
                ):
                    raise ValueError("Temporal credentials must name exact secrets in the declared account and Region")
            if platform.get("RuntimeObservationLambdaArns"):
                arns = platform["RuntimeObservationLambdaArns"].split(",")
                if len(arns) > 128 or len(set(arns)) != len(arns) or any(
                    not re.fullmatch(rf"arn:aws:lambda:{re.escape(self.region)}:{self.account}:function:[A-Za-z0-9_-]+(?::[0-9]+)?", arn)
                    for arn in arns
                ):
                    raise ValueError("Runtime observations must name exact functions or immutable versions in the declared account and Region")
            parameters.extend({"ParameterKey": name, "ParameterValue": value} for name, value in platform.items())
            supplied = set(platform)
        else:
            supplied = set()
        # Explicit platform values win; hardening values replace previous stack values.
        hardening = {name: value for name, value in hardening_parameters(template).items() if name not in supplied}
        refuse_protection_downgrade(stack, hardening)
        parameters.extend({"ParameterKey": name, "ParameterValue": value} for name, value in hardening.items())
        supplied |= set(hardening)
        edition = dict(edition_values or {})
        if set(edition) - CONSOLE_EDITION_PARAMETERS:
            raise ValueError(f"Only {sorted(CONSOLE_EDITION_PARAMETERS)} come from the Control bundle's edition")
        parameters.extend({"ParameterKey": name, "ParameterValue": value} for name, value in edition.items())
        if stack:
            parameters.extend({"ParameterKey": item["ParameterKey"], "UsePreviousValue": True}
                              for item in stack.get("Parameters", [])
                              if item["ParameterKey"] in CONSOLE_EDITION_PARAMETERS - set(edition))
        parameters.extend({"ParameterKey": name, "ParameterValue": value}
                          for name, value in agent_model_parameters(template).items())
        parameters.extend({"ParameterKey": name, "ParameterValue": value}
                          for name, value in observer_parameters(template).items())
        if stack:
            parameters.extend({"ParameterKey": item["ParameterKey"], "UsePreviousValue": True}
                              for item in stack.get("Parameters", [])
                              if item["ParameterKey"] in PLATFORM_PARAMETERS - supplied)
        for name, selected in (("AssistantModelRegion", assistant_region),):
            if selected is not None:
                parameters.append({"ParameterKey": name, "ParameterValue": selected})
            elif stack and any(item["ParameterKey"] == name for item in stack.get("Parameters", [])):
                parameters.append({"ParameterKey": name, "UsePreviousValue": True})
        identity = dict(identity_values or {})
        if identity_config:
            identity = json.loads(identity_config.read_text())
        # Gap 18: a built-in pool without an authorization artifact reads its table from the parameter, so fill it
        # from roles.json also on a plan with no environment config (an artifact keeps its approved table).
        planned = {**effective_parameter_values(template, stack, parameters), **(identity if isinstance(identity, dict) else {})}
        if (planned.get("CreateCognito") == "true" and planned.get("UseExternalIdentity") == "false"
                and not any(planned.get(name) for name in AUTHORIZATION_PARAMETERS)
                and isinstance(identity, dict) and "RoleActionMappingsJson" not in identity):
            identity["RoleActionMappingsJson"] = role_table()
        if identity_config or identity:
            if (not isinstance(identity, dict) or not set(identity).issubset(IDENTITY_PARAMETERS)
                    or any(not isinstance(value, str) for value in identity.values())):
                raise ValueError('Identity configuration can only set declared identity parameters')
            effective_identity = effective_parameter_values(template, stack, parameters)
            effective_identity.update(identity)
            if effective_identity.get('UseExternalIdentity') == 'true':
                if not effective_identity.get('JwtIssuer') or not effective_identity.get('JwtAudience'):
                    raise ValueError('External identity requires its exact issuer and audience')
            elif (effective_identity.get('UseExternalIdentity') != 'false'
                  or effective_identity.get('CreateCognito') != 'true'):
                raise ValueError('Owned identity requires the declared Cognito pool to be enabled')
            parameters.extend({'ParameterKey': name, 'ParameterValue': str(value)} for name, value in identity.items())
        # Partial identity/grant updates retain every other selected issuer,
        # client, tenant and directory parameter.
        if stack:
            parameters.extend({'ParameterKey': item['ParameterKey'], 'UsePreviousValue': True}
                              for item in stack['Parameters'] if item['ParameterKey'] in IDENTITY_PARAMETERS - set(identity))
        preflight_parameters, _ = self.authorization_parameters(template, stack, parameters, identity, publish=False)
        validate_native_read_verifier(
            effective_parameter_values(template, stack, preflight_parameters),
            account=self.account, region=self.region)
        resources = self.configuration_resource_bindings(stack)
        lambda_configuration_sizes(
            template, effective_parameter_values(template, stack, preflight_parameters),
            resources, account=self.account, region=self.region, stack=self.stack,
        )
        native_values = effective_parameter_values(template, stack, preflight_parameters)
        manifest_bucket = {item["OutputKey"]: item["OutputValue"]
                           for item in (stack or {}).get("Outputs", [])}.get("ConsoleManifestBucketName")
        native_configuration = validate_native_platform_bindings(native_values, client=getattr(self, "s3", None),
            account=self.account, region=self.region, manifest_bucket=manifest_bucket)
        synthesize_native_platform_permissions(template, native_configuration,
            account=self.account, region=self.region)
        # All grant/schema/identity/native-size checks above are read-only.
        # Exact immutable artifact publication starts only after they pass.
        version = self.upload(bucket, key, self.bundle / 'console-lambda.zip')
        next(item for item in parameters if item["ParameterKey"] == "LambdaArtifactVersion")["ParameterValue"] = version
        # DR24 A6: content-addressed, so an unchanged component keeps its key and S3 version (no stack change).
        components = {name: {'bucket': bucket, 'key': f"lambda/{item['sha256']}.zip", 'version': self.upload(
            bucket, f"lambda/{item['sha256']}.zip", self.bundle / item['file'])}
            for name, item in manifest.get('artifacts', {}).items()}
        # T8.13: the rendered flow templates, content-addressed the same way (a Control flow deploys the pinned version).
        flow_templates = {name: {'bucket': bucket, 'key': f"templates/{item['sha256']}.json", 'version': self.upload(
            bucket, f"templates/{item['sha256']}.json", self.bundle / item['file'], 'application/json')}
            for name, item in manifest.get('templates', {}).items()}
        parameters, authorization_artifact = self.authorization_parameters(template, stack, parameters, identity)
        configuration_sizes = lambda_configuration_sizes(
            template, effective_parameter_values(template, stack, parameters),
            resources, account=self.account, region=self.region, stack=self.stack,
        )
        # Reviewed stateless replacements only (np.toml [console_hosting] allow_replacement); removals never pass.
        hosting = environment_config(self.environment).get('console_hosting', {}) if getattr(self, 'environment', None) else {}
        types = set(hosting.get('allow_replacement_types', ()))
        allowed = tuple(hosting.get('allow_replacement', ())) + tuple(
            logical for logical, body in (template.get('Resources') or {}).items() if body.get('Type') in types)
        parameters = with_release_digest(template, stack, parameters)
        receipt = self.create_plan(template, self.stack, parameters, **({'allow_replacement': allowed} if allowed else {}))
        receipt['bundle'] = manifest
        receipt['lambda_artifact'] = {'bucket': bucket, 'key': key, 'version': version}
        receipt['component_artifacts'] = components
        receipt['template_artifacts'] = flow_templates
        if authorization_artifact is not None:
            receipt['authorization_artifact'] = authorization_artifact
        receipt['lambda_configuration_sizes'] = configuration_sizes
        final_values = effective_parameter_values(template, stack, parameters)
        receipt["native_platform_parameters"] = {
            name: final_values.get(name, "") for name in PLATFORM_PARAMETERS | {"SecurityDomain"}
        }
        receipt.update(getattr(self, 'register_refresh', {}))  # up: when host.py refreshed the register it read
        save(self.bundle / 'hosting-receipt.json', receipt)
        print(json.dumps({'receipt': str(self.bundle / 'hosting-receipt.json'), 'effects': [effect['ResourceChange'] for effect in receipt['effects']]}, indent=2))

    def deploy(self):
        """Execute the hosting receipt's change set for the checked bundle."""
        manifest = self.check_bundle()
        receipt = json.loads((self.bundle / 'hosting-receipt.json').read_text())
        if getattr(self, 'approvals', None) is not None and not receipt.get('no_changes'):
            # `up` shows the owner the Console Changes digest and STOPs before any deploy-time read;
            # execute_plan checks the same approval again right before ExecuteChangeSet.
            require_approval(receipt, self.approvals, self.approve_command)
        if manifest != receipt['bundle']:
            raise ValueError('Hosting receipt does not bind this bundle')
        asset = receipt['lambda_artifact']
        head = self.s3.head_object(Bucket=asset['bucket'], Key=asset['key'], VersionId=asset['version'], ChecksumMode='ENABLED')
        if head.get('ChecksumSHA256') != base64.b64encode(bytes.fromhex(manifest['lambda_sha256'])).decode():
            raise ValueError('Prepared Lambda asset is missing or changed')
        components = receipt.get('component_artifacts', {})
        if set(components) != set(manifest.get('artifacts', {})):
            raise ValueError('Hosting receipt does not bind every component Lambda artifact')
        for name, item in components.items():
            head = self.s3.head_object(Bucket=item['bucket'], Key=item['key'], VersionId=item['version'],
                                       ChecksumMode='ENABLED')
            if head.get('ChecksumSHA256') != base64.b64encode(bytes.fromhex(manifest['artifacts'][name]['sha256'])).decode():
                raise ValueError(f'Prepared Lambda artifact {name} is missing or changed')
        flow_templates = receipt.get('template_artifacts', {})
        if set(flow_templates) != set(manifest.get('templates', {})):
            raise ValueError('Hosting receipt does not bind every flow template artifact')
        for name, item in flow_templates.items():
            head = self.s3.head_object(Bucket=item['bucket'], Key=item['key'], VersionId=item['version'],
                                       ChecksumMode='ENABLED')
            if head.get('ChecksumSHA256') != base64.b64encode(bytes.fromhex(manifest['templates'][name]['sha256'])).decode():
                raise ValueError(f'Prepared template artifact {name} is missing or changed')
        authorization = receipt.get('authorization_artifact')
        native_platform = receipt.get("native_platform_parameters")
        if self.stack_state(self.stack) is None:
            # First create: the Console manifest bucket does not exist yet, so nothing may reference it.
            # plan() already refused such references (authorization_parameters, approved platform
            # configuration); re-check the receipt, then validate the IAM allowlists with no bucket.
            if authorization is not None or any(
                    (native_platform or {}).get(capability + "Configuration" + field)
                    for capability in ("Onboarding", "Temporal") for field in ("Bucket", "Key", "Version", "Sha256")):
                raise ValueError("A first Console create cannot reference artifacts in its own manifest bucket")
            manifest_bucket = None
        else:
            manifest_bucket = self.outputs()["ConsoleManifestBucketName"]
        if authorization is not None:
            from aigp_console_api.authorization_configuration import load_authorization_artifact
            load_authorization_artifact(
                self.s3, authorization["bucket"], authorization["key"], authorization["version"], authorization["sha256"],
                trusted_bucket=manifest_bucket,
            )
        if native_platform is not None:
            validate_native_platform_bindings(native_platform, client=self.s3,
                account=self.account, region=self.region, manifest_bucket=manifest_bucket)
        self.execute_plan(receipt)
        save(self.bundle / 'outputs.json', self.outputs())
        if getattr(self, 'environment', None):
            # The Console Lambda artifact as deployed: every artifact-coded stack step reads its pin from here.
            live = self.live()
            live.set(f'artifacts.{CONSOLE_ARTIFACT}', {
                'observed_at': live.clock().isoformat(), 'bucket': asset['bucket'], 'key': asset['key'],
                'version_id': asset['version'], 'sha256': manifest['lambda_sha256'],
                'source_revision': manifest['source_revision']})
            # DR24 A6: each component artifact; roll-artifact re-points only the stacks whose digest changed. This
            # only records them: `up` rolls no component stack (#821); control-delivery 12-console-siblings names them.
            for name, item in components.items():
                live.set(f'artifacts.{name}', {
                    'observed_at': live.clock().isoformat(), 'bucket': item['bucket'], 'key': item['key'],
                    'version_id': item['version'], 'sha256': manifest['artifacts'][name]['sha256'],
                    'source_revision': manifest['source_revision']})
            for name, item in flow_templates.items():
                live.set(f'artifacts.{name}', {
                    'observed_at': live.clock().isoformat(), 'bucket': item['bucket'], 'key': item['key'],
                    'version_id': item['version'], 'sha256': manifest['templates'][name]['sha256'],
                    'source_revision': manifest['source_revision']})
            if not receipt.get('no_changes'):
                self.record_stack(live, self.stack, template_sha256=receipt['template_sha256'],
                                  change_set_digest=change_set_digest(receipt))
        print(json.dumps({'console_url': self.outputs()['ConsoleUrl']}))

    def configure(self, first_create=False):
        """After deploy: create the reference stack if missing, write runtime-config and the release record, publish the web."""
        manifest = self.check_bundle()
        release = published_release_configuration(
            manifest, self.bundle, account=self.account, region=self.region,
            environment=getattr(self, 'environment', None),
        )
        outputs = self.outputs()
        stack = self.stack_state(self.stack)
        values = {item['ParameterKey']: item.get('ParameterValue') for item in stack['Parameters']}
        callback = values.get('CallbackOrigin')
        owns_client = values.get('CreateCognito') == 'true' and values.get('UseExternalIdentity') == 'false'
        # The first create cannot know its CloudFront URL. With an external pool the Console stack's
        # CallbackOrigin feeds no client: `up` points the external client at ConsoleUrl right after
        # configure, and the next plan sets CallbackOrigin from ConsoleUrl (select_callback_origin).
        if callback != outputs['ConsoleUrl'] and (owns_client or not first_create):
            raise ValueError('Plan and deploy CallbackOrigin using the CloudFront ConsoleUrl before configuring the UI')
        name = self.reference_stack()
        if not self.stack_state(name):
            from aigp_console_api.providers.aws.reference import reference_template
            template = reference_template(name, 'baseline')
            receipt = self.create_plan(template, name, role_arn=outputs['ConsoleReferenceRoleArn'])
            save(self.bundle / 'reference-bootstrap-receipt.json', receipt)
            self.execute_plan(receipt)
        scope = next((item['ParameterValue'] for item in stack['Parameters'] if item['ParameterKey'] == 'RequiredOAuthScope'),
                     'aigp/console')
        config = runtime_config(outputs, scope, release['version'])
        save(self.bundle / 'runtime-config.json', config)
        self.session.resource('dynamodb').Table(outputs['ConsoleStateTableName']).put_item(Item={
            'pk': 'worker-documents', 'sk': 'published-release',
            'document': json.dumps({'document_ref': 'published-release', 'attributes': release})})
        self.web()
        save(self.bundle / 'outputs.json', outputs)

    def stack_outputs(self, name):
        """Return a stack's outputs; refuse when the stack does not exist."""
        stack = self.stack_state(name)
        if not stack:
            raise ValueError(f"Stack {name} does not exist; run the owner bootstrap first (apps/console/docs/np-owner-bootstrap.md)")
        return {item['OutputKey']: item['OutputValue'] for item in stack.get('Outputs', [])}

    def publish_outputs(self, ssm, config, name):
        """Stack outputs as data: /aigp/<env>/<stack>/<OutputKey>, so no value is ever copied by hand."""
        for key, value in self.stack_outputs(name).items():
            parameter = f"{config['ssm_prefix']}{name}/{key}"
            if value == '':
                # SSM refuses empty values; an empty output (a Gateway stage not built yet) publishes nothing.
                # shortcut: a value that later becomes empty keeps its old parameter; delete it when that case appears.
                continue
            ssm.put_parameter(Name=parameter, Value=value, Type='String', Overwrite=True)

    environment = None  # main sets the named environment (--environment)

    def clock(self):
        """The time the live-state register stamps and checks records with (tests inject a fixed one)."""
        return datetime.now(UTC)

    def edition(self, config):
        """The edition switches of the environment's verified Control bundle head (use_case_kit.published_bundle: head
        row, S3 pins and the KMS signature); no head, or a bundle without an edition, fails closed."""
        # The hub scope, from the environment's one hub file reference (np.toml [np_acceptance] hub_file).
        scope = json.loads((ROOT / config["np_acceptance"]["hub_file"]).read_text(encoding="utf-8"))["scope_ref"]
        _head, bundle, _catalog = sibling_tool("use_case_kit").published_bundle(
            self.session, console_stack=config["stacks"]["console"], scope_ref=scope)
        if bundle.edition is None:
            raise EditionMissing(f"{bundle.ref} has no edition; publish the next hub version (probe_kit.py hub-publish)")
        return dict(bundle.edition.parameters)

    def reference_stack(self):
        """The Console reference stack: the environment data names it (np.toml [stacks] console_reference); a
        stack hosted without an environment has no data file and keeps the ``<stack>-reference`` name."""
        if self.environment:
            return environment_config(self.environment)["stacks"]["console_reference"]
        return self.stack + "-reference"

    def console_edition(self, config):
        """The Console Lambda's edition switches (CONSOLE_EDITION_PARAMETERS) from the verified bundle head, as the
        stack steps take theirs. The Console hosts the Control publisher, so before it exists or before the first hub
        publish there is no head: nothing is passed. A head without these switches fails closed."""
        if not self.stack_state(config["stacks"]["console"]):
            return {}
        try:
            switches = self.edition(config)
        except Exception as error:
            # Before the first hub publish (no head), or on a head published before editions existed, the Console
            # (which hosts the publisher) deploys without these switches so the next hub version can be published.
            if type(error).__name__ not in {"NoControlHead", "EditionMissing"}:  # sibling_tool classes: match names
                raise
            return {}
        missing = sorted(CONSOLE_EDITION_PARAMETERS - set(switches))
        if missing:
            raise ValueError(f"the Control bundle's edition lacks {missing}; publish the next hub version")
        return {name: switches[name] for name in sorted(CONSOLE_EDITION_PARAMETERS)}

    def live(self, config=None):
        """The environment's live-state register, next to its receipts (np.toml [live_runner] receipts_dir)."""
        if not self.environment:
            raise ValueError("The live-state register needs --environment")
        config = config or environment_config(self.environment)
        register = sibling_tool("live_state").Register
        return register(ROOT / config["live_runner"]["receipts_dir"] / self.environment / "live-state.json",
                        self.environment, clock=self.clock)

    def deploy_preflight(self, config, step, template, values, effects=None, role_arn=None, iam_analysis=None):
        """Deploy readiness (deploy_preflight.py): the validators when ``effects`` is None (before any change set),
        else the read-only live preflight on the change set's resources, as the role CloudFormation acts as
        (``role_arn``, the step's ``role_from``, else the caller). ``iam_analysis``: the edition's IamAnalysis (how
        missing context routes, preflight-modes.yaml); else the stack's own IamAnalysis value; else block."""
        checks = sibling_tool("deploy_preflight")
        requirements = getattr(self, "requirements", None) or checks.default_requirements()
        if effects is None:
            env = checks.environment(template, values, account=self.account, region=self.region, stack=step["stack"])
            return checks.PreflightResult({"stack": step["stack"]}, ("rules", "requirements"),
                                          tuple(checks.validate(template, env, requirements)))
        live = self.live(config)
        if role_arn:
            role = role_arn
        elif step.get("role_from"):
            role_stack, output = step["role_from"].split("/", 1)
            role = live.require(f"stacks.{role_stack}.outputs.{output}")
        else:  # no service role: CloudFormation acts as the caller (aigp-np-live-check)
            role = self.identity["Arn"].split(":assumed-role/", 1)[-1].split("/", 1)[0]
        # A stale Lambda reference names the producer output that now holds the current value.
        sources = {**step.get("from_outputs", {}), **{key: source.split(":", 1)[1] for key, source in
                                                       step.get("inputs_from", {}).items()
                                                       if isinstance(source, str) and source.startswith("output:")}}
        producers = {}
        for key, source in sources.items():
            if ":lambda:" in str(values.get(key, "")):
                stack_name, output = source.split("/", 1)
                current = INPUT_SOURCES["output"](self.stack_state(stack_name) or {}).get(output)
                producers[key] = f"{source} now holds {current}" if current else f"{source} holds no value"
        profiles, kit_roles = (), ()
        if any(body.get("Type") == checks.BUDGETS_ACTION for body in (template.get("Resources") or {}).values()):
            # A Budgets deny is simulated on the model routes the Gateway execution role may invoke: each use case's
            # inference-profile stack outputs, their one owner (T8.11: the role grants them by tag, not by list).
            profiles = tuple(value for item in config.get("use_cases", ()) if item.get("inference_profiles_step")
                             for key, value in INPUT_SOURCES["output"](self.stack_state(
                                 config["stack_steps"][item["inference_profiles_step"]]["stack"]) or {}).items()
                             if key.endswith("ProfileArn"))
            kit_roles = budget_kit_roles(config, step)
        from agentic_harness.shared.aws import RetryMode, sdk_config
        window = sibling_tool("live_runner").reuse_window(config)
        # One round's steps share simulations and quota limits (deploy_preflight.RoundCache), within the reuse window.
        cache = checks.RoundCache(ROOT / config["live_runner"]["receipts_dir"] / "preflight-reuse" / "round-cache"
                                  / f"{self.account}-{self.region}", max_age=window, now=self.clock) if window else None
        reader = checks.Live(self.session, sdk_config(connect_timeout=5, read_timeout=20, mode=RetryMode.STANDARD,
                                                      total_max_attempts=3), cache=cache)
        inputs = dict(template=template, parameters=values, stack=step["stack"], role=role,
                      boundary_arn=live.require(f"stacks.{config['stacks']['bootstrap']}.outputs.BoundaryArn"),
                      requirements=requirements, account=self.account, region=self.region,
                      tags=plan_tags(self.stack_state(step["stack"]), step["stack"], step["capability"],
                                     self.environment),
                      changes={effect["ResourceChange"]["LogicalResourceId"]: effect["ResourceChange"]["Action"]
                               for effect in effects}, producers=producers, calibrate=getattr(self, "calibrate", False),
                      catalog_profiles=profiles, kit_roles=kit_roles,
                      family_modes=checks.modes(iam_analysis=iam_analysis or values.get("IamAnalysis") or "block"))
        if step.get("window"):
            inputs["family_modes"] = window_modes(inputs["family_modes"])
        if (not role_arn and not step.get("role_from") and step.get("executor") == "owner"
                and getattr(self, "owner", False)):
            # T4.1: the owner acts as themselves (stack_step's require_owner proved the caller is the bootstrap's
            # OperatorPrincipalArn), outside the AIGP role catalog; every template and stack check still blocks.
            inputs["family_modes"] = checks.owner_caller_modes(inputs["family_modes"])
        runner, window = sibling_tool("live_runner"), sibling_tool("live_runner").reuse_window(config)
        if window:
            # Preflight reuse in a deploy chain: the same caller, preflight input files (T1.2), step, template, parameters, change set,
            # register and (below) deployed role policies; anything else runs the preflight again.
            fingerprint = runner.digest({
                "kind": "deploy_preflight", "account": self.account, "region": self.region,
                "caller": self.identity["Arn"], "inputs_tree": runner.inputs_tree(), "step": step,
                "template": checks.digest(template), "register": sibling_tool("live_state").content_digest(live.load()),
                "wiring": bool(getattr(self, "wiring", None)),
                **{key: value for key, value in inputs.items() if key not in {"template", "requirements"}}})
            path = runner.reuse_path(config, fingerprint)
            found = runner.reusable(path, fingerprint, now=self.clock(), max_age=window)
            try:
                same_roles = bool(found) and all(checks.role_digest(reader("iam"), name) == value
                                                 for name, value in found["roles"].items())
            except Exception:  # noqa: BLE001 - a role that cannot be read is never assumed unchanged
                same_roles = False
            if same_roles:
                body = found["preflight"]
                result = checks.PreflightResult(body["subject"], tuple(body["checks"]), (), body["facts"],
                                                tuple(checks.Failure(**item) for item in body["reports"]))
                print(json.dumps({"stack": step["stack"], "preflight_reused": list(result.checks),
                                  "preflight_digest": result.digest, "receipt": str(path),
                                  "receipt_digest": found["receipt_digest"], "roles": sorted(found["roles"])}))
                return result
        record_execution(config, "preflight", step["stack"], checks.digest(  # T5.5: a reused preflight is not run
            {"template": checks.digest(template), "values": values, "effects": effects}))
        result = checks.run(reader, **inputs)
        wiring = getattr(self, "wiring", None)
        # DR35: the change set's resource types scope the hops (wiring_preflight.hops); no 7-day readiness scan.
        changed = frozenset(effect["ResourceChange"].get("ResourceType", "") for effect in effects)
        for stage in wiring.stages_for(config, step["stack"]) if wiring else ():
            # The wiring stage that reads this stack, on the planned values (preflight-modes.yaml: report or block).
            ctx = self.wiring_context(config, {step["stack"]: (template, values)}, changed=changed, readiness=False)
            # The stage's modes (edition block_when), with this preflight's missing-context rule and window opt-out.
            modes = {**wiring.family_modes(ctx),
                     checks.MISSING_CONTEXT: inputs["family_modes"][checks.MISSING_CONTEXT]}
            modes = window_modes(modes) if step.get("window") else modes
            if self.skips_report_reads(stage, modes):
                continue
            findings = wiring.run(stage, ctx)
            wiring.report(findings, modes)
            result = wiring.merge(result, findings, modes)
        if window and result.passed:
            try:
                roles = {name: checks.role_digest(reader("iam"), name) for name in sorted(reader.roles_read)}
            except Exception:  # noqa: BLE001 - unbound roles: leave no receipt, the next step runs its preflight
                roles = None
            if roles is not None:
                runner.store_reusable(path, fingerprint, result.as_json(), now=self.clock(), roles=roles)
        return result

    def wiring_context(self, config, planned=None, *, changed=None, readiness=True):
        """The read-only context wiring_preflight.py runs a stage in: IDs from the register, read-only clients.
        DR35: one fact cache per register digest for this process (a deploy records its stack, so the digest moves
        and nothing read before it is reused); ``changed`` and ``readiness`` as wiring_preflight.Context."""
        from agentic_harness.shared.aws import RetryMode, sdk_config
        checks = sibling_tool("deploy_preflight")
        live = self.live(config)
        caches = self.__dict__.setdefault("wiring_caches", {})
        cache = caches.setdefault(sibling_tool("live_state").content_digest(live.load()), {})
        return self.wiring.Context(
            checks.Live(self.session, sdk_config(connect_timeout=5, read_timeout=20, mode=RetryMode.STANDARD, total_max_attempts=3)),
            config, live, self.account, self.region,
            lambda path: yaml.load((ROOT / path).read_text(encoding="utf-8"), Loader=CfnLoader),
            planned=dict(planned or {}), pending=self.chain_pending(config), cache=cache, changed=changed,
            readiness=readiness)

    def skips_report_reads(self, stage, modes):
        """DR35: the profile's report_live_reads is "skip" and every family of ``stage`` only reports: a deploy
        skips the stage's live reads (it could block nothing); `host.py <stage>` still runs it."""
        if getattr(self, "report_live_reads", "run") != "skip" or not self.wiring.report_only(stage, modes):
            return False
        print(f"SKIPPED {stage}: every family reports ({self.environment} profile report_live_reads = skip); "
              f"host.py {stage} --environment {self.environment} runs it")
        return True

    def verify_wiring(self, config, stacks, window=False):
        """Post-deploy verify: every wiring stage that reads one of ``stacks``, on the deployed state. Returns the
        hops failing in a block-mode family (preflight-modes.yaml; a report-mode family prints REPORT lines only, so
        a batch step whose wiring the next step completes is not stopped before calibration). ``window``: a bootstrap
        window step (window_modes)."""
        stages = list(dict.fromkeys(stage for stack in stacks for stage in self.wiring.stages_for(config, stack)))
        if stages:  # the stages read the register: record the stacks as the deploy left them first
            self.refresh_register(config)
        failing = []
        for stage in stages:
            ctx = self.wiring_context(config, readiness=False)  # DR35: no 7-day readiness scan on a deploy
            modes = self.wiring.family_modes(ctx)
            modes = window_modes(modes) if window else modes
            if self.skips_report_reads(stage, modes):
                continue
            failing += self.wiring.report(self.wiring.run(stage, ctx), modes)
        return failing

    def refresh_register(self, config):
        """live_state.py refresh (read-only AWS calls; it refuses any write) on a session of its own, so its write
        guard never reaches this one; it holds this session's credentials (its guard refuses sts:AssumeRole too)."""
        credentials = self.session.get_credentials().get_frozen_credentials()
        session = boto3.Session(aws_access_key_id=credentials.access_key, aws_secret_access_key=credentials.secret_key,
                                aws_session_token=credentials.token, region_name=self.region)
        sibling_tool("live_state").refresh(self.live(config), session, config)

    def shared_pool_id(self, config):
        """The shared pool ID: only the live-state register names it (live_state.py refresh or discover-pool)."""
        return self.live(config).require(sibling_tool("live_state").SHARED_POOL_ID)

    def record_stack(self, live, name, *, template_sha256, change_set_digest=None):
        """Record the stack as CloudFormation now reports it, with the template and Changes digest just applied."""
        record = sibling_tool("live_state").stack_record(
            {"StackName": name, **self.stack_state(name)}, live.clock(), template_sha256=template_sha256,
            change_set_digest=change_set_digest)
        live.set(f"stacks.{name}", record.model_dump(mode="json"))

    def deploy_identity(self, config, cognito, role_arn, callback_origin):
        """Create or update aigp-np-identity through its service role, adding only np-owned identifiers."""
        name, values = config['stacks']['identity'], {'UserPoolId': self.shared_pool_id(config), **config['identity_stack']}
        if values.get('CreateGroups') != 'false':
            raise ValueError('np identity never creates console groups in the existing pool')
        if not self.stack_state(name):
            servers, request = set(), {'UserPoolId': values['UserPoolId'], 'MaxResults': 50}
            while True:
                page = cognito.list_resource_servers(**request)
                servers |= {item['Identifier'] for item in page.get('ResourceServers', [])}
                if not page.get('NextToken'):
                    break
                request['NextToken'] = page['NextToken']
            if values['ResourceServerIdentifier'] in servers:
                raise ValueError(f"Resource server {values['ResourceServerIdentifier']} already exists in the pool; np only adds new identifiers")
        template = load_planned_template(ROOT / 'apps/console/infra/templates/shared-identity.yaml')
        parameters = [{'ParameterKey': key, 'ParameterValue': value} for key, value in values.items()]
        parameters.append({'ParameterKey': 'CallbackOrigin', 'ParameterValue': callback_origin})
        receipt = self.create_plan(template, name, parameters, role_arn=role_arn)
        check_identity_effects(receipt['effects'])
        save(self.bundle / 'np-identity-receipt.json', receipt)
        self.execute_plan(receipt)

    def up(self, config, approvals=None):
        """Bring the np Console and its identity up in one command (plan X-2); the Gateway follows 8.5.

        Every stack (aigp-np-identity, the artifacts bucket, aigp-np-console, its reference stack and the
        second identity pass) executes only when ``approvals[stack]`` equals its Changes digest; otherwise
        AwaitingApproval leaves the change set un-executed. The approved re-run executes the change set it planned
        (bundle/up-plans/<stack>.json) and refuses it when the stack changed after the plan (T1.5).
        It records the component artifacts (hookup-task, gateway-interceptors) but does not roll the stacks that run
        them: run roll-artifact after it (#821; the post-deploy control-delivery hop 12-console-siblings names them).
        """
        self.approvals = approvals or {}
        self.preflights = {}  # every stack up plans runs deploy readiness layers 2 and 3 (create_plan), as stack-step
        ssm, cognito = self.session.client('ssm'), self.session.client('cognito-idp')
        bootstrap = self.stack_outputs(config['stacks']['bootstrap'])
        console = self.stack_state(self.stack)
        callback = select_callback_origin(console, None)
        pending = []
        try:
            self.deploy_identity(config, cognito, bootstrap['IdentityServiceRoleArn'], callback)
            self.publish_outputs(ssm, config, config['stacks']['identity'])
        except AwaitingApproval as stop:
            if console is None:
                raise  # a first create plans each stack on the outputs of the one before it
            pending.append(str(stop))  # T1.5: a roll plans the Console too, so the owner approves both at once
        self.bootstrap()
        self.plan(callback, identity_values=environment_identity(config, ssm, self.shared_pool_id(config)),
                  boundary_arn=bootstrap['BoundaryArn'],
                  platform_values={**platform_values(config), **platform_from_outputs(config, self.stack_state)},
                  edition_values=self.console_edition(config))
        if pending:
            # Nothing after an unapproved identity executes. A Console plan whose inputs the identity changes is
            # planned again (its parameters differ) and asks again: fail closed.
            receipt = json.loads((self.bundle / 'hosting-receipt.json').read_text())
            if not receipt.get('no_changes'):
                try:
                    require_approval(receipt, self.approvals, self.approve_command)
                except AwaitingApproval as stop:
                    pending.append(str(stop))
            raise AwaitingApproval('\n'.join(pending))
        self.deploy()
        self.configure(first_create=console is None)
        self.publish_outputs(ssm, config, self.stack)
        url = self.stack_outputs(self.stack)['ConsoleUrl']
        if url != callback:
            # The first up learns the CloudFront URL only now; point the np client at it.
            self.deploy_identity(config, cognito, bootstrap['IdentityServiceRoleArn'], url)
        print(json.dumps({'console_url': url, 'ssm_prefix': config['ssm_prefix']}))

    def teardown_discovered(self, config, use_case=None):
        """The stacks a teardown may consider: np stacks found by their aigp:environment tag or, with ``use_case``,
        its stage stacks (the hook-up flow names them; they need not carry the environment tag) and its key stack."""
        if use_case is None:
            tagging = self.session.client('resourcegroupstaggingapi')
            arns = [item['ResourceARN'] for page in tagging.get_paginator('get_resources').paginate(
                TagFilters=[{'Key': 'aigp:environment', 'Values': [self.environment]}],
                ResourceTypeFilters=['cloudformation:stack']) for item in page['ResourceTagMappingList']]
            return {arn.split(':', 5)[5].split('/')[1] for arn in arns}
        stages, key = use_case_teardown(config, use_case)
        return {name for name in (*stages, key) if self.stack_state(name)}

    def print_teardown_plan(self, config, discovered, use_case=None):
        """Print the whole teardown (the stack steps, then every AIGP-owned thing outside a stack from the live-state
        register, each with how teardown handles it) and return the stack plan. Refuses a foreign stack."""
        plan = teardown_plan(config, discovered, self.environment, use_case)
        names = [step.resource.name for step in plan.steps]
        tags = {name: {item['Key']: item['Value'] for item in (self.stack_state(name) or {}).get('Tags', ())}
                for name in names}
        foreign = foreign_stacks(config, names, tags, self.environment)
        if foreign:
            raise ValueError(f"Refusing to tear down {foreign}: not tagged as {self.environment}'s AIGP stacks "
                             "(tag policy) and not hook-up stage stacks")
        live = self.live(config)
        outside = outside_stack_plan(live.load(), live.clock())
        print(json.dumps({'environment': self.environment, 'use_case': use_case,
                          'stacks': [{'stack': name, 'action': 'delete'} for name in names],
                          'skipped_untracked': plan.metadata.get('skipped_untracked', []),
                          'outside_stacks': outside}, indent=2, default=str))
        return plan

    def show_teardown_plan(self, config, use_case=None):
        """Read-only: print what ``down`` would do, the outside-stack items included. A record id (no ``use-case:``
        prefix) prints its binding stack's plan instead: the retained client and the owner's delete command."""
        if use_case and not use_case.startswith("use-case:"):
            binding = sibling_tool("use_case_binding")
            physical = {item["LogicalResourceId"]: item.get("PhysicalResourceId") for item in
                        self.cfn.describe_stack_resources(StackName=binding.stack_name(use_case))["StackResources"]}
            plan = binding_teardown_plan(config, use_case, binding.template(), physical, self.shared_pool_id(config))
            print(json.dumps(plan, indent=2))
            return plan
        self.print_teardown_plan(config, self.teardown_discovered(config, use_case), use_case)

    def down(self, config, use_case=None):
        """Print the whole teardown plan, then delete the stateless np stacks found by tag, consumers first, and their
        SSM outputs. With ``use_case``: its stage stacks, then its one key stack, only once no stage stack is left (the
        key outlives a stage). Outside-stack items are the plan's: the owner runs their removal calls."""
        ssm = self.session.client('ssm')
        discovered = self.teardown_discovered(config, use_case)
        if use_case is not None:
            stages, key = use_case_teardown(config, use_case)
        plan = self.print_teardown_plan(config, discovered, use_case)
        role = self.stack_outputs(config['stacks']['bootstrap'])['IdentityServiceRoleArn']
        receipt = {'plan_id': plan.plan_id, 'account': self.account, 'region': self.region,
                   'principal_arn': self.identity['Arn'], 'metadata': json.loads(json.dumps(plan.metadata, default=dict)),
                   'deleted': []}
        for step in plan.steps:
            name = step.resource.name
            if use_case is not None and name == key and [stage for stage in stages if self.stack_state(stage)]:
                raise ValueError(f"{key}: a stage stack of {use_case} still exists; the key goes only after every stage")
            request = {'StackName': name, **({'RoleARN': role} if name == config['stacks']['identity'] else {})}
            self.cfn.delete_stack(**request)
            self.cfn.get_waiter('stack_delete_complete').wait(StackName=name, WaiterConfig={'Delay': 10, 'MaxAttempts': 180})
            names = [item['Name'] for page in ssm.get_paginator('get_parameters_by_path').paginate(
                Path=f"{config['ssm_prefix']}{name}/") for item in page['Parameters']]
            for start in range(0, len(names), 10):
                ssm.delete_parameters(Names=names[start:start + 10])
            receipt['deleted'].append({'stack': name, 'ssm_parameters': len(names), 'at': datetime.now(UTC).isoformat()})
            save(self.bundle / 'np-teardown-receipt.json', receipt)
        save(self.bundle / 'np-teardown-receipt.json', receipt)
        print(json.dumps(receipt, indent=2))

    def stack_step(self, config, name, *, approved_digest, inputs=None, receipt=None, now=None,
                   source_revision=None, plan_only=False):
        """Plan one np.toml stack step; execute it only when the owner-approved Changes digest matches.

        Without a matching ``approved_digest`` it prints the resource list and digest and returns
        ``"awaiting_approval"`` (no execute). With a match it executes, waits, reads back the stack
        (status and parameters), publishes the outputs to SSM and writes the step receipt.
        Before any change set (DR24 C3) it returns ``"unchanged"`` when the step fingerprint equals the last applied
        receipt's; ``plan_only`` (plan-deploy) stops there with ``"unchanged"`` or ``"changed"``.
        """
        if name not in config.get("stack_steps", {}):
            raise ValueError(f"Unknown stack step {name!r}; known: {sorted(config.get('stack_steps', {}))}")
        step, now = config["stack_steps"][name], now or datetime.now(UTC)
        if getattr(self, "owner", False):
            self.require_owner(config, name)  # before any read that could plan, upload or write
        ssm = self.session.client("ssm")
        template = load_step_template(step, config['environment'])
        revision = source_revision or subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                                                     text=True, check=True).stdout.strip()
        artifact_sha256, artifact = None, artifact_coded(step)
        if artifact:
            # The template (state machine ASL, handler contract) and the Lambda zip must come from one commit.
            record = self.live(config).require(f"artifacts.{artifact}", max_age=None)
            built, artifact_sha256 = record.source_revision, record.sha256
            # T1.2, the builder's one rule (stale_component). The local bundle's artifact, when its bytes are the
            # deployed ones, counts from the revision that bundle was built at: a rebuild that leaves a zip unchanged
            # moves it forward without a roll.
            bundle, path = sibling_tool("build_bundle"), self.bundle / "bundle.json"
            manifest = json.loads(path.read_text()) if path.is_file() else {}
            if (manifest.get("artifacts") or {}).get(artifact, {}).get("sha256") == artifact_sha256:
                built = manifest.get("backend_source_revision", manifest.get("source_revision"))
            why = bundle.stale_component(artifact, built, revision=revision)
            if why:
                raise ValueError(f"{name}: the {artifact} Lambda artifact was built from {built or 'an unrecorded revision'}"
                                 f", the template is from {revision} ({why}); build the bundle at {revision}, run "
                                 "Console up, then host.py roll-artifact (it deploys this step)")
        live = self.live(config) if any(str(source).split(":", 1)[0] in LIVE_KINDS
                                        for source in step.get("inputs_from", {}).values()) else None
        registered = live_inputs(config, name, live) if live else {}
        # An empty register value (an optional input whose source names nothing yet) equals an absent one.
        stale = sorted(key for key, value in registered.items()
                       if (inputs or {}).get(name, {}).get(key, "" if value == "" else None) != value)
        if stale:
            raise ValueError(f"{name}: {stale} in the inputs file differ from the live-state register (a newer "
                             f"deploy); run host.py stack-inputs --for-step {name}, or roll-artifact")
        if step.get("inputs") and not step.get("supplied_by"):
            # Single owner: a value the file holds from a producer stack must be that stack's current one (np
            # 2026-11-12: the file still pinned test call :2 after aigp-np-test-call replaced it with :3).
            derive_stack_inputs(config, self.stack_state, inputs or {}, [name],
                                inference_profile=self.inference_profile_models, live=live)
        edition = functools.cache(lambda: self.edition(config))
        values = stack_step_parameters(config, name, template, outputs=self.stack_outputs,
                                       ssm_values=lambda names: from_ssm(config, ssm, names),
                                       inputs=(inputs or {}).get(name), receipt=receipt, source_revision=revision,
                                       edition=edition, pool_id=lambda: self.shared_pool_id(config))
        # The edition may lower a running stack's data protection (a demo bundle on a stack deployed with the
        # production defaults); the plan names it beside the digest, so the owner approves it knowingly.
        current = self.stack_state(step["stack"])
        lowers = lowered_protection(current, values)
        parameters = [{"ParameterKey": key, "ParameterValue": value} for key, value in values.items()]
        # The approved re-run executes the change set the owner reviewed (same digest, same parameters), so an
        # approval wait never re-plans a window step past its 5-minute receipt freshness; the deadline still holds.
        saved = self.bundle / "np-steps" / f"{name}.plan.json"
        reviewed = json.loads(saved.read_text()) if saved.is_file() else None
        if not (reviewed and reviewed.get("preflight_digest") and not reviewed.get("no_changes")
                and approved_digest == approval_digest(reviewed, reviewed["preflight_digest"])
                and reviewed.get("parameters") == parameters and datetime.fromisoformat(reviewed["expires_at"]) > now):
            reviewed = None
        checked_at = datetime.fromisoformat(reviewed["created_at"]) if reviewed else now
        if step.get("receipt"):
            bootstrap_window(step, receipt, now)
        if step.get("pair"):
            # The paired role/foundation check of shared_gateway_bootstrap.validate, before any change set.
            pair = config["stack_steps"][step["pair"]]
            pair_template = load_step_template(pair, config['environment'])
            other = stack_step_parameters(config, step["pair"], pair_template, outputs=self.stack_outputs,
                                          ssm_values=lambda names: from_ssm(config, ssm, names),
                                          inputs=(inputs or {}).get(step["pair"]), receipt=receipt,
                                          source_revision=revision, edition=edition,
                                          pool_id=lambda: self.shared_pool_id(config))
            role, gateway = (values, other) if "Stage" in values else (other, values)
            sibling_tool("shared_gateway_bootstrap").validate(
                role, gateway, receipt, now=checked_at)
        if step.get("use_case_rate_limits"):
            template = use_case_rate_limit(config, template, lambda names: from_ssm(config, ssm, names))
        role_arn = self.stack_outputs(step["role_from"].split("/")[0])[step["role_from"].split("/", 1)[1]] \
            if step.get("role_from") else None
        # T1.3: an unchanged step (template, values, artifact) stops here, before any preflight or change set.
        fingerprint = step_fingerprint(template, values, artifact_sha256)
        unchanged = not reviewed and unchanged_since_receipt(last_step_receipt(config, name), fingerprint, current)
        if unchanged or plan_only:
            print(json.dumps({"step": name, "stack": step["stack"], "unchanged": unchanged,
                              "step_fingerprint": fingerprint}))
            return "unchanged" if unchanged else "changed"
        # Layer 2 (deploy readiness): parameter groups and requirements coverage, before any change set exists.
        refused = self.deploy_preflight(config, step, template, values)
        if not refused.passed:
            print(sibling_tool("deploy_preflight").PreflightRefused(refused))
            return "preflight_failed"
        if step.get("executor") == "owner" and not getattr(self, "owner", False):
            # T4.1: the owner's stack; this caller plans it read-only (no change set, no upload) and stops.
            print(f"STOP: {name} ({step['stack']}) is an owner step: {self.identity['Arn']} creates no change set "
                  f"on it. The owner runs, with their own credentials (the caller must be {self.owner_principal(config)}):"
                  f"\n  {owner_command(config, self.environment, name, getattr(self, 'inputs_path', None))}\nIt plans with the tag "
                  "policy's tags, the preflight and the digest, then stops for approval like every step.")
            return "owner_required"
        plan = reviewed or self.create_plan(template, step["stack"], parameters, role_arn=role_arn,
                                            capability=step["capability"],
                                            allow_replacement=tuple(step.get("allow_replacement", ())))
        if not reviewed:  # T5.5: a change set planned; the same fingerprint planned twice in a round is a repeat
            record_execution(config, "plan", name, fingerprint)
        if plan.get("no_changes"):
            # DR35: CloudFormation found nothing to change; nothing executes, so there is nothing to preflight or approve.
            # The receipt binds this fingerprint (CloudFormation confirmed the stack is on it), else the next
            # plan-deploy reports the step changed again (np 2026-11-18: role-final after T1.3 dropped a parameter).
            sibling_tool("live_runner").write_receipt(
                ROOT / config["live_runner"]["receipts_dir"] / "stack-steps" / f"{name}.json", {
                    "step": name, "stack": step["stack"], "stack_id": current["StackId"],
                    "status": current["StackStatus"], "no_changes": True, "change_set_arn": plan["change_set_arn"],
                    "principal_arn": self.identity["Arn"], "account": self.account, "region": self.region,
                    "template_sha256": plan["template_sha256"], "parameters": values, "step_fingerprint": fingerprint,
                    "source_revision": revision, **getattr(self, "register_refresh", {}),
                    "at": datetime.now(UTC).isoformat()})
            print(json.dumps({"step": name, "stack": step["stack"], "unchanged": True, "no_changes": True,
                              "step_fingerprint": fingerprint}))
            return "unchanged"
        # Layer 3, on every run (the approved one too): the live preflight on this change set, right before execute.
        try:
            iam_analysis = edition().get("IamAnalysis", "block")  # a head without the switch blocks (fail closed)
        except Exception as error:
            if type(error).__name__ not in {"NoControlHead", "EditionMissing"}:  # sibling_tool classes: match names
                raise
            iam_analysis = "block"  # before the first hub publish no edition exists: fail closed, as the Console does
        preflight = self.deploy_preflight(config, step, template, values, plan["effects"], iam_analysis=iam_analysis)
        digest_value, summary = change_set_digest(plan), change_set_summary(plan)
        plan["preflight_digest"] = preflight.digest if preflight.passed else None
        save(saved, plan)
        print(json.dumps({"step": name, "stack": step["stack"], "change_set_arn": plan["change_set_arn"],
                          "changes": summary, "changes_digest": digest_value, "preflight": preflight.as_json(),
                          "preflight_digest": preflight.digest, "lowers_data_protection": lowers}, indent=2))
        if not preflight.passed:
            # Layer 4: a failing preflight has no approvable digest; nothing executes, whatever was approved.
            print(sibling_tool("deploy_preflight").PreflightRefused(preflight))
            return "preflight_failed"
        approval = approval_digest(plan, preflight.digest)
        if approved_digest != approval:
            print(f"STOP: {name} is not approved. Review the changes and the preflight above; once the owner "
                  f"approves, run this, then re-run with --approvals:\n  {self.approve_command(name, approval)}")
            return "awaiting_approval"
        gate = getattr(ROUND_WORKER, "gate", None)
        if gate:  # a round group: execute only once every step in it planned and none failed (fail closed)
            gate.arrive(name)
        self.execute_plan(plan)
        saved.unlink()  # an executed change set is never reused by a later re-run of this step
        stack = self.stack_state(step["stack"])
        applied = {item["ParameterKey"]: item.get("ParameterValue") for item in stack.get("Parameters", [])}
        diff = {key: [value, applied.get(key)] for key, value in values.items() if applied.get(key) not in (value, "****")}
        if not stack["StackStatus"].endswith("_COMPLETE") or "ROLLBACK" in stack["StackStatus"] or diff:
            raise ValueError(f"{name}: read-back failed: status {stack['StackStatus']}, parameter diff {diff}")
        self.publish_outputs(ssm, config, step["stack"])
        self.record_stack(self.live(config), step["stack"], template_sha256=plan["template_sha256"],
                          change_set_digest=digest_value)
        runner = sibling_tool("live_runner")
        receipt_path = ROOT / config["live_runner"]["receipts_dir"] / "stack-steps" / f"{name}.json"
        runner.write_receipt(receipt_path, {
            "step": name, "stack": step["stack"], "stack_id": stack["StackId"], "status": stack["StackStatus"],
            "change_set_arn": plan["change_set_arn"], "changes": summary, "changes_digest": digest_value,
            "preflight_digest": preflight.digest, "preflight": preflight.as_json(),
            "approved_digest": approved_digest, "principal_arn": self.identity["Arn"], "account": self.account,
            "region": self.region, "template_sha256": plan["template_sha256"], "parameters": values,
            "step_fingerprint": fingerprint, "source_revision": revision,  # DR24 C4: provenance here, not in tags
            **getattr(self, "register_refresh", {}),  # when host.py refreshed the register this step read
            "outputs": self.stack_outputs(step["stack"]), "read_back": "parameters and status match",
            "at": datetime.now(UTC).isoformat()})
        record_execution(config, "deploy", name, fingerprint)
        print(json.dumps({"step": name, "status": stack["StackStatus"], "receipt": str(receipt_path)}))
        return "applied"

    def round(self, config, inputs_path, approvals, *, receipt=None):
        """One deploy round (replaces the owner's ad-hoc roll and step scripts), from the existing pieces.

        plan_deploy picks the steps to run (it writes the chain, so nothing defers past this round). #604: they run in
        groups, in order; a group's steps read none of each other's outputs (round_group runs up to ROUND_WORKERS
        at once, and a failure in a group applies nothing more and stops the round). Each step first refreshes its inputs file entry from the stacks that own them (stack-inputs, so a step an earlier one
        just moved reads the new outputs), then runs as stack_step (approved-configuration for its step): an approved
        digest applies, any other step plans its change set and prints one compact line with its digest. A step that
        reads the outputs of one not applied yet is listed "plan after step N". One STOP prints every host.py approve
        command. With nothing waiting, the round re-checks the rolled Lambdas' code and runs the verify and smoke
        once. Every step keeps its own deploy preflight; this one process runs the live-runner preflight once.
        """
        steps = config["stack_steps"]
        status = self.roll_console_code(config, approvals)
        if status not in ("applied", "unchanged"):
            return status  # S25: a Console code roll waits for its approval; a template change needs `up`
        try:
            run = self.plan_deploy(config, inputs_path, receipt=receipt)
            if run and getattr(self, "relive", None):
                # The plan read a reused register (register_reuse_minutes); steps run only on a fresh one, so refresh
                # it, preflight again (reused only as #609 allows) and plan again: the checks of a round without reuse.
                print(f"ROUND: {len(run)} step(s) to run on a reused register; refreshing it, preflighting and "
                      "planning again")
                self.register_refresh, self.relive = self.relive(), None
                run = self.plan_deploy(config, inputs_path, receipt=receipt)
        except ValueError as error:  # a refused plan is a STOP with its reason and fix, and nothing applies
            print(f"STOP: round could not plan: {error}; fix it and re-run host.py round")
            return "refused"
        order = {name: index for index, name in enumerate(run, 1)}
        applied, waiting, later, remaining = [], {}, {}, list(run)
        while remaining:
            # One group: steps, in order, that read no outputs of a step in it or held before it; the rest are held
            # for the next group (a reader runs after its producer), a reader of a waiting step plans after it.
            group, held = [], []
            for name in remaining:
                upstream = self.pending_upstream(steps, name, [*waiting, *later])
                if upstream:
                    later[name] = upstream
                elif len(group) < ROUND_WORKERS and not self.pending_upstream(steps, name, [*group, *held]):
                    group.append(name)
                else:
                    held.append(name)
            remaining = held
            try:
                for name in group:  # in order, one at a time: every step writes the one inputs file
                    if steps[name].get("inputs") and not steps[name].get("supplied_by"):
                        self.stack_inputs(config, inputs_path, [name])
            except ValueError as error:
                print(f"STOP: round stopped at step {order[name]}. {name}: {error}; fix it and re-run host.py round")
                return "refused"
            inputs = json.loads(inputs_path.read_text()) if inputs_path.is_file() else {}
            failed = None
            for name, status, error in self.round_group(config, group, approvals, inputs, receipt):
                if isinstance(error, ValueError):  # a step's refusal (its reason names the fix) stops the round
                    print(f"STOP: round stopped at step {order[name]}. {name}: {error}; fix it and re-run host.py round")
                    failed = failed or "refused"
                elif error:
                    raise error
                elif status == "applied":
                    applied.append(name)
                elif status == "awaiting_approval":
                    waiting[name] = planned_approval(config, self.bundle, name)
                    plan = json.loads((self.bundle / "np-steps" / f"{name}.plan.json").read_text())
                    changes = ", ".join(f"{change['action']} {change['logical_id']}"
                                        + (" (replacement)" if change["replacement"] != "False" else "")
                                        for change in change_set_summary(plan))
                    print(f"PLANNED {order[name]}. {name}: {changes or 'no resource changes'}; digest {waiting[name]}")
                elif status == "owner_required":  # T4.1: stack_step printed the owner's command; its readers wait
                    later[name] = []
                elif status != "unchanged":
                    print(f"STOP: round stopped at step {order[name]}. {name} ({status}); fix it and re-run host.py round")
                    failed = failed or status
            if failed:  # fail closed: no approve lines and no later group
                return failed
        if waiting or later:
            print(f"STOP: round planned {len(waiting)} step(s); once the owner approves them, run these, then re-run "
                  "host.py round:")
            for name, digest in waiting.items():
                print(f"  {self.approve_command(name, digest)}")
            for name, upstream in later.items():
                if not upstream:
                    print(f"  {order[name]}. {name}: the owner runs the owner command printed above")
                    continue
                print(f"  {order[name]}. {name}: plan after step {max(order[item] for item in upstream)} "
                      f"({', '.join(upstream)}) applies")
            return "awaiting_approval"
        if not applied:
            print("ROUND: nothing to apply")
            return "applied"
        coded = {steps[name]["stack"]: (steps[name], artifact_coded(steps[name])) for name in applied
                 if artifact_coded(steps[name])}
        if coded:
            self.verify_artifact_code(self.live(config), coded)
        verify_or_exit(self, config, [steps[name]["stack"] for name in applied])
        return "applied"

    def round_group(self, config, group, approvals, inputs, receipt):
        """Run one round group's steps: (name, status, error) each, in order. One step runs here; several run on
        their own threads, each on a copy of this host with its own boto3 session and clients (a Session is not
        thread-safe), its output buffered and printed as one block, its execute held by the group's ApplyGate."""
        def run(host, name):
            if config["stack_steps"][name].get("supplied_by") == "approved-configuration":
                return host.approved_configuration(config, name, approved_digest=approvals.get(name, ""))
            return host.stack_step(config, name, approved_digest=approvals.get(name, ""), receipt=receipt,
                                   inputs=inputs)

        if len(group) < 2:
            return [self.outcome(run, self, name) for name in group]
        with timed(f"round-group {','.join(group)}"):
            return self.threaded(group, run, gate=ApplyGate(group))

    @staticmethod
    def outcome(run, host, name):
        """Run one round step; return its name, result and any error instead of raising."""
        try:
            return name, run(host, name), None
        except Exception as error:  # noqa: BLE001 - reported per step by the caller; anything but a refusal re-raises
            return name, None, error

    def isolated(self):
        """A copy of this host with its own boto3 session and clients (a Session is not thread-safe), guarded as
        main guarded this one."""
        host = copy.copy(self)
        host.session = boto3.Session(region_name=self.region)
        if getattr(self, "guard_config", None):
            sibling_tool("live_runner").install_guards(host.session, self.guard_config)
        host.cfn, host.s3 = host.session.client("cloudformation"), host.session.client("s3")
        return host

    def threaded(self, names, run, *, gate=None, workers=None):
        """``run(host, name)`` for each name on its own thread and isolated host: (name, result, error) in ``names``
        order, each name's output buffered and printed as one block. ``gate`` (a round group's ApplyGate) learns when
        each finishes and whether it failed."""
        def worker(name):
            ROUND_WORKER.gate, ROUND_WORKER.stdout, ROUND_WORKER.stderr = gate, io.StringIO(), io.StringIO()
            result = name, None, None
            try:
                result = self.outcome(run, self.isolated(), name)
            except Exception as error:  # noqa: BLE001 - isolated() failed: reported like the step's own error
                result = name, None, error
            finally:
                if gate:
                    gate.done(name, failed=result[1] not in ROUND_OK)
            return (*result, ROUND_WORKER.stdout.getvalue(), ROUND_WORKER.stderr.getvalue())

        streams = sys.stdout, sys.stderr
        sys.stdout, sys.stderr = ThreadOutput(streams[0], "stdout"), ThreadOutput(streams[1], "stderr")
        try:
            with ThreadPoolExecutor(max_workers=min(len(names), workers or len(names)),
                                    thread_name_prefix="host") as pool:
                results = list(pool.map(worker, names))
        finally:
            sys.stdout, sys.stderr = streams
        for _name, _status, _error, out, err in results:
            sys.stdout.write(out)
            sys.stderr.write(err)
        return [result[:3] for result in results]

    def owner_principal(self, config):
        """The owner: the OperatorPrincipalArn of the deployed bootstrap stack (the principal the live-check role trusts)."""
        stack = self.stack_state(config["stacks"]["bootstrap"]) or {}
        found = INPUT_SOURCES["parameter"](stack).get("OperatorPrincipalArn")
        if not found:
            raise ValueError(f"{config['stacks']['bootstrap']} names no OperatorPrincipalArn: no owner to run owner steps")
        return found

    def require_owner(self, config, name):
        """T4.1: --owner runs only an executor = "owner" step, and only as the bootstrap's OperatorPrincipalArn."""
        if config["stack_steps"][name].get("executor") != "owner":
            raise ValueError(f"{name} is not an owner step; run it as {config['live_runner']['live_check_role']}, without --owner")
        caller, owner = principal_of(self.identity["Arn"]), principal_of(self.owner_principal(config))
        if caller != owner or f":role/{config['live_runner']['live_check_role']}" in caller:
            raise ValueError(f"{name}: --owner runs only as the owner {owner}, not {self.identity['Arn']}")

    def roll_artifact(self, config, inputs_path, approvals, *, receipt=None):
        """Re-point every artifact-coded stack step at the artifact the register records for it.

        Each coded step (np.toml inputs_from "live:artifacts.<artifact>.*", DR24 A6: gateway-interceptors or
        hookup-task) re-derives its code pin from the register and runs as a stack step (one change set, executed
        only on the owner-approved digest; a stack already on its artifact, an unchanged digest, is skipped). T1.5:
        every coded step is planned in one pass and one STOP prints all their approval lines; a step that reads the
        outputs of one still awaiting approval is named as a second approval, planned after that one applies. T1.4: only
        outputs that name a Lambda version change on a roll (version_outputs); the interceptors output their aliases,
        so an interceptor code roll names no second approval and no final step. Steps that read the rolled stacks'
        outputs must still match them (the one-time switch of foundation-final to the aliases), else this STOPs and
        names them. Finally every Lambda coded from an artifact, in the Console stack and the rolled stacks, must
        report that artifact's CodeSha256.
        """
        status = self.roll_console_code(config, approvals)
        if status not in ("applied", "unchanged"):
            return status  # S25: the Console code first (its approval, or `up` for a template change)
        live = self.live(config)
        steps = config["stack_steps"]
        coded = [name for name, step in steps.items() if artifact_coded(step)]
        # A stack never created is no roll target: its batch step creates it (a failed stack is not None and refuses).
        for name in [name for name in coded if self.stack_state(steps[name]["stack"]) is None]:
            print(f"SKIPPED: {name}: {steps[name]['stack']} is not deployed yet; its batch step creates it")
            coded.remove(name)
        existing = json.loads(inputs_path.read_text()) if inputs_path.is_file() else {}
        inputs, _ = derive_stack_inputs(config, self.stack_state, existing, coded, live=live)
        save(inputs_path, inputs)
        rolled = {steps[name]["stack"] for name in coded}
        latest = {}  # the last step per stack that reads a rolled stack's outputs
        for name, step in steps.items():
            if name not in coded and any(source.split("/", 1)[0] in rolled
                                         for source in step.get("from_outputs", {}).values()):
                latest[step["stack"]] = name
        # T1.5: every coded step is planned in this one pass, so the owner approves the roll as one set. A step that
        # reads the outputs of one still awaiting approval cannot be planned before that one applies.
        waiting, later = {}, {}
        for name in coded:
            stack = self.stack_state(steps[name]["stack"])
            deployed = {item["ParameterKey"]: item.get("ParameterValue") for item in stack.get("Parameters", [])}
            if all(deployed.get(key) == value for key, value in live_inputs(config, name, live).items()):
                continue  # DR24 A6: its artifact digest (so its key and S3 version) did not change
            # T1.4/T8.1: an upstream that outputs only an alias (np-test-call) changes nothing this step reads.
            upstream = [other for other in self.pending_upstream(steps, name, [*waiting, *later])
                        if version_outputs(load_step_template(steps[other], config['environment']))]
            if upstream:
                later[name] = upstream
                continue
            status = self.stack_step(config, name, approved_digest=approvals.get(name, ""), inputs=inputs,
                                     receipt=receipt)
            if status == "awaiting_approval":
                plan = json.loads((self.bundle / "np-steps" / f"{name}.plan.json").read_text())
                waiting[name] = approval_digest(plan, plan["preflight_digest"])
            elif status not in ("applied", "unchanged"):
                return status  # preflight_failed
        if waiting or later:
            moving = {f"{steps[name]['stack']}/{key}" for name in [*waiting, *later]
                      for key in version_outputs(load_step_template(steps[name], config['environment']))}
            downstream = {name: upstream for name in latest.values()
                          if set(steps[name]["from_outputs"].values()) & moving
                          and (upstream := self.pending_upstream(steps, name, [*waiting, *later]))}
            lines = "\n".join(f"  {self.approve_command(name, digest)}" for name, digest in waiting.items())
            print(f"STOP: roll-artifact planned {sorted(waiting)}; once the owner approves them, run these and "
                  f"re-run:\n{lines}")
            for name, upstream in {**later, **downstream}.items():
                how = "roll-artifact plans it" if name in later else "run it as a stack step (bootstrap receipt)"
                print(f"SECOND APPROVAL: {name} reads the outputs of {upstream}, so it cannot be planned before they "
                      f"apply; {how} after this approval, if its parameters change.")
            return "awaiting_approval"
        behind = []
        for stack_name, name in latest.items():
            deployed = {item["ParameterKey"]: item.get("ParameterValue")
                        for item in (self.stack_state(stack_name) or {}).get("Parameters", [])}
            if any(source.split("/", 1)[0] in rolled
                   and self.stack_outputs(source.split("/", 1)[0]).get(source.split("/", 1)[1]) != deployed.get(key)
                   for key, source in steps[name]["from_outputs"].items()):
                behind.append(name)
        # Recorded before a downstream STOP too: the rolled Lambdas already run their artifact (and its source_revision).
        self.verify_artifact_code(live, {
            self.stack: (ROOT / "apps/console/infra/templates/console.yaml", CONSOLE_ARTIFACT),
            **{steps[name]["stack"]: (steps[name], artifact_coded(steps[name])) for name in coded}})
        if behind:
            print(f"STOP: {behind} still name previous outputs of {sorted(rolled)}; run those batch steps "
                  "(they need the bootstrap receipt), then re-run roll-artifact to verify.")
            return "awaiting_downstream"
        return "applied"

    @staticmethod
    def pending_upstream(steps, name, pending):
        """The ``pending`` steps (not applied yet) whose stack outputs step ``name`` reads."""
        return [other for other in pending
                if any(fnmatch.fnmatch(steps[other]["stack"], pattern) for pattern in output_stacks(steps[name]))]

    def verify_artifact_code(self, live, stacks):
        """Every artifact-coded Lambda of ``stacks`` (stack -> (template, artifact)) reports its artifact's CodeSha256;
        record each in the register."""
        to_code, functions = sibling_tool("live_state").hex_to_code_sha256, self.session.client("lambda")
        wrong, now, checked = {}, live.clock().isoformat(), {}
        for stack_name, (source, name) in stacks.items():
            artifact = live.require(f"artifacts.{name}", max_age=None)
            expected = checked[name] = to_code(artifact.sha256)
            template = (yaml.load(source.read_text(), Loader=CfnLoader) if isinstance(source, Path)
                        else load_step_template(source, live.environment))
            coded, aliased = artifact_functions(template), alias_functions(template)
            for page in self.cfn.get_paginator("list_stack_resources").paginate(StackName=stack_name):
                for item in page["StackResourceSummaries"]:
                    if item["LogicalResourceId"] not in coded or not item.get("PhysicalResourceId"):
                        continue
                    found = functions.get_function_configuration(FunctionName=item["PhysicalResourceId"])
                    if found["CodeSha256"] != expected:
                        wrong[found["FunctionName"]] = found["CodeSha256"]
                    if item["LogicalResourceId"] in aliased:  # S25: the version every caller invokes
                        served = functions.get_function_configuration(FunctionName=item["PhysicalResourceId"],
                                                                      Qualifier=LIVE_ALIAS)
                        if served["CodeSha256"] != expected:
                            wrong[f"{found['FunctionName']}:{LIVE_ALIAS}"] = served["CodeSha256"]
                    live.set(f"lambdas.{found['FunctionName']}", {
                        "observed_at": now, "function_arn": found["FunctionArn"], "stack": stack_name,
                        "logical_id": item["LogicalResourceId"], "code_sha256": found["CodeSha256"],
                        "artifact": name if found["CodeSha256"] == expected else None})
        if wrong:
            raise ValueError(f"Lambdas not on their artifact ({checked}): {wrong}")
        print(json.dumps({"artifacts": checked, "stacks": sorted(stacks)}))

    def planned_console_template(self, stack):
        """The Console template as `up` would plan it on the deployed parameters (plan(): catalog-rendered roles and
        the native permissions their pinned configuration derives)."""
        template = load_planned_template()
        values = effective_parameter_values(template, stack, [])
        outputs = {item["OutputKey"]: item["OutputValue"] for item in stack.get("Outputs", [])}
        native = validate_native_platform_bindings(values, client=self.s3, account=self.account, region=self.region,
                                                   manifest_bucket=outputs.get("ConsoleManifestBucketName"))
        synthesize_native_platform_permissions(template, native, account=self.account, region=self.region)
        return template

    def roll_console_code(self, config, approvals):
        """S25: roll a Console code-only change with no stack update: upload the bundle's Console Lambda zip, then per
        artifact-coded function UpdateFunctionCode (and the SourceRevision its environment names), PublishVersion and
        move its ``live`` alias, only on the owner-approved plan digest (approvals[np-console-code]). A template change
        (or no alias yet: the one-time migration) STOPs and names `host.py up`. No local bundle, or the register
        already on its zip: "unchanged". The next `up` re-applies the same code through CloudFormation."""
        if not (self.bundle / "bundle.json").is_file():
            return "unchanged"
        manifest = self.check_bundle()
        live = self.live(config)
        known = live.load().artifacts.get(CONSOLE_ARTIFACT)
        if known is not None and known.sha256 == manifest["lambda_sha256"]:
            return "unchanged"
        stack = self.stack_state(self.stack)
        if stack is None:
            raise ValueError(f"{self.stack} is not deployed; run host.py up")
        functions, lambdas = {}, self.session.client("lambda")
        coded = artifact_functions(load_planned_template())
        for page in self.cfn.get_paginator("list_stack_resources").paginate(StackName=self.stack):
            for item in page["StackResourceSummaries"]:
                if item["LogicalResourceId"] in coded and item.get("PhysicalResourceId"):
                    found = lambdas.get_function_configuration(FunctionName=item["PhysicalResourceId"])
                    functions[item["LogicalResourceId"]] = (found["FunctionName"], found["CodeSha256"])
        template = self.planned_console_template(stack)
        deployed = self.cfn.get_template(StackName=self.stack, TemplateStage="Original")["TemplateBody"]
        why = code_only(template, json.loads(deployed) if isinstance(deployed, str) else deployed, functions,
                        {"AWS::Region": self.region, "AWS::AccountId": self.account, "AWS::StackName": self.stack,
                         **effective_parameter_values(template, stack, [])})
        if why:
            print(f"STOP: the Console Lambda changed and {why}; run host.py up (it plans the stack update)")
            return "template_changed"
        bucket = self.stack_outputs(self.stack + "-artifacts")["ArtifactBucket"]
        key = f"lambda/{manifest['lambda_sha256']}.zip"  # content-addressed, as plan() uploads it
        plan = code_roll_plan(template, functions=functions, source_revision=manifest.get(
            "backend_source_revision", manifest["source_revision"]), artifact={
            "bucket": bucket, "key": key, "sha256": manifest["lambda_sha256"],
            "version_id": self.upload(bucket, key, self.bundle / "console-lambda.zip")})
        save(self.bundle / "np-steps" / f"{CODE_ROLL_STEP}.plan.json", plan)
        print(json.dumps({"code_roll": [f"{item['function']}" + (f" -> :{item['alias']}" if item["alias"] else "")
                                        for item in plan["functions"]], "artifact": key, "digest": plan["digest"]}))
        if approvals.get(CODE_ROLL_STEP) != plan["digest"]:
            print(f"STOP: the Console code roll is not approved; once the owner approves it, run this and re-run:\n"
                  f"  {self.approve_command(CODE_ROLL_STEP, plan['digest'])}")
            return "awaiting_approval"
        artifact, expected = plan["artifact"], sibling_tool("live_state").hex_to_code_sha256(manifest["lambda_sha256"])
        with timed("console code roll"):
            for item in plan["functions"]:
                name = item["function"]
                lambdas.update_function_code(FunctionName=name, S3Bucket=artifact["bucket"], S3Key=artifact["key"],
                                             S3ObjectVersion=artifact["version_id"])
                lambdas.get_waiter("function_updated_v2").wait(FunctionName=name)
                if item["source_revision_variables"]:
                    variables = lambdas.get_function_configuration(FunctionName=name)["Environment"]["Variables"]
                    lambdas.update_function_configuration(FunctionName=name, Environment={"Variables": {
                        **variables, **dict.fromkeys(item["source_revision_variables"], plan["source_revision"])}})
                    lambdas.get_waiter("function_updated_v2").wait(FunctionName=name)
                if item["alias"]:
                    version = lambdas.publish_version(FunctionName=name, CodeSha256=expected)["Version"]
                    lambdas.update_alias(FunctionName=name, Name=item["alias"], FunctionVersion=version)
        live.set(f"artifacts.{CONSOLE_ARTIFACT}", {
            "observed_at": live.clock().isoformat(), "bucket": artifact["bucket"], "key": artifact["key"],
            "version_id": artifact["version_id"], "sha256": artifact["sha256"],
            "source_revision": plan["source_revision"]})
        self.verify_artifact_code(live, {self.stack: (ROOT / "apps/console/infra/templates/console.yaml",
                                                      CONSOLE_ARTIFACT)})
        return "applied"

    def pinned_configuration(self, config, bucket):
        """The approved configuration the live-state register's pin names, read through the interceptors' own loader
        (size, version, SHA-256, closed schema); no pin recorded fails closed."""
        from aigp_console_api.providers.aws.platform_onboarding import load_configuration

        pin = self.live(config).require(f"artifacts.{sibling_tool('live_state').APPROVED_CONFIGURATION}",
                                        max_age=None)
        prefix = "AIGP_CONSOLE_ONBOARDING_CONFIGURATION_"
        return load_configuration(client=self.s3, environ={
            "AWS_REGION": self.region, "AIGP_CONSOLE_MANIFEST_BUCKET": bucket, prefix + "BUCKET": pin.bucket,
            prefix + "KEY": pin.key, prefix + "VERSION": pin.version_id, prefix + "SHA256": pin.sha256})

    def active_model_routes(self, config, route, settings):
        """The model routes of the active Control bundle (its verified hub head): Control owns the request maxima,
        the alias pattern and the drills; the kit owns the stages. Before Control has published model_request (a
        first build publishes the hub after this step) there are none, so every model call is refused until this
        step runs again; any other bundle read failure refuses the step."""
        use_case_kit = sibling_tool("use_case_kit")
        hub = hub_catalog(config)
        try:
            _head, bundle, catalog = use_case_kit.published_bundle(
                self.session, console_stack=config["stacks"]["console"], scope_ref=hub["scope_ref"])
        except use_case_kit.NoControlHead as missing:
            print(json.dumps({"model_routes": [], "reason": str(missing)}))
            return []
        if bundle.model_request is None:
            print(json.dumps({"model_routes": [], "reason": f"{bundle.ref} holds no model_request limits"}))
            return []
        return approved_model_routes(
            route, use_case_kit.with_hub_models(yaml.safe_load((ROOT / settings["kit_manifest"]).read_text()),
                                             use_case_kit.ControlCatalog.model_validate_json(catalog)),
            limits=bundle.model_request,
            catalog=json.loads(catalog), fault_injection=use_case_kit.fault_injection_on())

    def kit_tool_routes(self, route, settings):
        """The kit's search_docs routes (Build owns the tool, its target and its schema; no Control input)."""
        manifest = ROOT / settings["kit_manifest"]
        return approved_tool_routes(route, yaml.safe_load(manifest.read_text()),
                                    yaml.load(manifest.with_name("search-docs.yaml").read_text(), Loader=CfnLoader))

    def approved_configuration(self, config, name, *, approved_digest, source_revision=None, replace=False):
        """EXE-3 for the np Console client: its tables (stack step ``name``), then the approved configuration.

        The tables deploy through ``stack_step`` (change set, STOP until the owner approves its digest). After
        that the configuration is built, uploaded create-only (IfNoneMatch, content-addressed key) and read back at
        its exact version through the interceptors' own loader (size, version, SHA-256, closed schema). DR24 A1: its
        pin (bucket, key, version, SHA-256) is then deployed to the foundation's approved-configuration AppConfig
        profile, the one place the interceptors and the outbox read it at run time, recorded in the live-state
        register (for the tools) and one outbox rebuild is started. A different pin already recorded fails closed;
        ``replace`` moves it on purpose (a configuration change, the np ledger re-publish) and prints the previous.
        The pin already registered and served with the same content (source revision aside) is a no-op: nothing is
        uploaded, served or recorded and it returns ``"unchanged"`` (DR24 C3).
        """
        from aigp_console_api.providers.aws.platform_onboarding import load_configuration

        if config["stack_steps"].get(name, {}).get("supplied_by") != "approved-configuration":
            raise ValueError(f"{name} is not the stack step that approved-configuration supplies")
        state = self.client_state_inputs(config)
        status = self.stack_step(config, name, approved_digest=approved_digest, source_revision=source_revision,
                                 inputs={name: state})
        if status not in ("applied", "unchanged"):
            return status
        configuration = self.approved_configuration_body(config, name, source_revision)
        clients = len((configuration.get("shared_gateway") or {}).get("clients") or ())
        if clients > 1:
            require_binding_readers(self.live(config))
            # A second binding moves probe's state key from its client ID to its scope_ref (binding_key, T8.3).
            print(json.dumps({"bindings": clients,
                              "note": "probe's state keys move to its scope_ref: publish while probe is idle"}))
        body, console_key = canonical(configuration), state["PlatformEncryptionKeyArn"]
        digest = hashlib.sha256(body).hexdigest()
        live_state = sibling_tool("live_state")
        live = self.live(config)
        try:
            current = live.require(f"artifacts.{live_state.APPROVED_CONFIGURATION}", max_age=None)
        except LookupError:  # live_state.Missing: the first pin
            current = None
        if self.pinned_content_unchanged(config, configuration):
            # DR24 C3: the served pin already names this content; publishing or serving it again changes nothing.
            print(json.dumps({"approved_configuration": "unchanged", "pinned_sha256": current.sha256}))
            return "unchanged"
        bucket, key = self.stack_outputs(config["stacks"]["console"])["ConsoleManifestBucketName"], \
            f"approved-platform/onboarding/{digest}.json"
        local = self.bundle / "approved-configuration.json"
        local.parent.mkdir(parents=True, exist_ok=True)
        local.write_bytes(body)
        # Strict upload: bucket-owner fence, the Console key (the bucket default), exact version and checksum read-back.
        version = self.upload(bucket, key, local, "application/json", verify_encryption_key=console_key)
        load_configuration(client=self.s3, environ={
            "AWS_REGION": self.region, "AIGP_CONSOLE_MANIFEST_BUCKET": bucket,
            "AIGP_CONSOLE_ONBOARDING_CONFIGURATION_BUCKET": bucket, "AIGP_CONSOLE_ONBOARDING_CONFIGURATION_KEY": key,
            "AIGP_CONSOLE_ONBOARDING_CONFIGURATION_VERSION": version,
            "AIGP_CONSOLE_ONBOARDING_CONFIGURATION_SHA256": digest})
        if current is not None and (current.key, current.version_id) != (key, version):
            if not replace:
                raise ValueError(f"the live-state register pins {current.key}@{current.version_id}, not the "
                                 f"configuration just published ({key}@{version}); re-run with "
                                 "--replace-approved-configuration to move the pin deliberately")
            print(json.dumps({"replaced_approved_configuration": {"key": current.key, "version": current.version_id,
                                                                  "sha256": current.sha256}}))
        published = {"bucket": bucket, "key": key, "version": version, "sha256": digest}
        # T8.11: the interceptors reach the tables by their tags, so a new client or table is served at once.
        self.deploy_pin(config, bucket=bucket, key=key, version=version, digest=digest)
        live.set(f"artifacts.{live_state.APPROVED_CONFIGURATION}", live_state.ArtifactRecord(
            observed_at=live.clock(), bucket=bucket, key=key, version_id=version, sha256=digest,
            source_revision=configuration["profiles"][0]["source_revision"] if configuration.get("profiles") else None))
        self.rebuild_gateway_head(config, digest)
        print(json.dumps({"approved_configuration": published, "pin": "served"}, indent=2))
        return "applied"

    def served_pin(self, config):
        """The pin the foundation's approved-configuration environment serves (its newest COMPLETE deployment), or
        None; every ID from the register (read-only)."""
        foundation, live = config["stacks"]["gateway_foundation"], self.live(config)
        application, environment, profile = (live.require(f"stacks.{foundation}.outputs.{name}", max_age=None) for name in (
            "GatewayControlApplicationId", "GatewayApprovedConfigurationEnvironmentId",
            "GatewayApprovedConfigurationProfileId"))
        appconfig = self.session.client("appconfig")
        items = appconfig.list_deployments(ApplicationId=application, EnvironmentId=environment).get("Items", ())
        for item in sorted(items, key=lambda found: found["DeploymentNumber"], reverse=True):
            if item["State"] == "COMPLETE":  # ROLLED_BACK or in progress: an older deployment is still served
                content = appconfig.get_hosted_configuration_version(
                    ApplicationId=application, ConfigurationProfileId=profile,
                    VersionNumber=int(item["ConfigurationVersion"]))["Content"]
                pin = json.loads(content.read() if hasattr(content, "read") else content)
                return {key: pin.get(key) for key in ("bucket", "key", "version", "sha256")}
        return None

    def client_state_inputs(self, config):
        """The np-approved-configuration step's inputs: the Console key and the approved client's refs."""
        client = json.loads((ROOT / config["approved_configuration"]["data"]).read_text())["client"]
        return {"PlatformEncryptionKeyArn": self.configuration_resource_bindings(
                    self.stack_state(config["stacks"]["console"]))["ConsoleKey.Arn"],
                "ApplicationRef": client["application_ref"], "EnvironmentRef": client["environment"],
                "AuthorityScopeRef": client["scope_ref"]}

    def approved_configuration_body(self, config, name, source_revision=None):
        """The approved configuration (JSON form) from the data file and the deployed values (read-only)."""
        step, settings = config["stack_steps"][name], config["approved_configuration"]
        approved = json.loads((ROOT / settings["data"]).read_text())
        foundation = self.stack_outputs(config["stacks"]["gateway_foundation"])
        published = config["stacks"]["identity"]  # the identity stack publishes these SSM parameters
        identity = from_ssm(config, self.session.client("ssm"), {"ClientId": f"{published}/ClientId",
                                                                  "Issuer": f"{published}/Issuer",
                                                                  "AgentClientId": f"{published}/AgentClientId",
                                                                  "AgentScope": f"{published}/AgentGatewayScope"})
        revision = source_revision or subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                                                     text=True, check=True).stdout.strip()
        configuration = build_approved_configuration(
            approved, account=self.account, region=self.region, gateway_arn=foundation["GatewayArn"],
            issuer=identity["Issuer"], client_id=identity["ClientId"],
            required_scope=platform_scope(config, "console"),
            routing_table_arn=foundation["RequestRoutingTableArn"],
            shared_ledger_table_arn=foundation["SharedBudgetLedgerTableArn"],
            tables=self.stack_outputs(step["stack"]), source_revision=revision,
            model_routes=[*self.active_model_routes(config, approved["model_route"], settings),
                          *self.kit_tool_routes(approved["tool_route"], settings)],
            agent_client_id=identity["AgentClientId"], agent_scope=identity["AgentScope"],
            runtime_targets=list(kit_stage_values(config, "RuntimeTarget.Name").values()),
            bindings=self.record_bindings(config, settings))
        return configuration.model_dump(mode="json")

    def record_bindings(self, config, settings):
        """T8.4: one client binding per approved registry record (ConsoleStateTable kind use_cases) but the probe's
        own (``settings["use_case"]``, which keeps its stacks). T8.4b: no per-use-case file: the record's values
        (record_approved) over the platform's approved data (``settings["data"]``), deployed IDs from its binding
        stack's PROVISIONED read-back receipt, routes from its kit. A record without one of these gets no client; the
        reason is printed, nothing is guessed."""
        from aigp_console_api.providers.aws.state import DynamoModelMap
        from aigp_console_api.use_case_registry import BindingReceipt, UseCaseRecord, version_key

        table = self.session.resource("dynamodb").Table(
            self.stack_outputs(config["stacks"]["console"])["ConsoleStateTableName"])
        receipts = DynamoModelMap(table, kind="binding_receipts", model=BindingReceipt)
        bindings = []
        for record in DynamoModelMap(table, kind="use_cases", model=UseCaseRecord).values():
            case = record.use_case
            if case.id == settings["use_case"] or record.status != "approved":
                continue
            receipt = receipts.get(version_key(case.id, record.version))
            manifest = ROOT / use_cases().UseCase.model_validate(case.model_dump()).checkout() / case.kit.path \
                / "manifest.yaml"
            reason = ("no binding receipt" if receipt is None else f"binding receipt {receipt.status}"
                      if receipt.status != "PROVISIONED" else "no owner_ref or data_classification_ref"
                      if not (case.owner_ref and case.data_classification_ref)
                      else f"no kit checkout at {manifest.parent}" if not manifest.is_file()
                      else "no try_agent_target_name" if not record.try_agent_target_name else None)
            if reason:
                print(json.dumps({"use_case": case.id, "version": record.version, "client": "skipped",
                                  "reason": reason}))
                continue
            approved = record_approved(json.loads((ROOT / settings["data"]).read_text()), record)
            tables, agent = binding_receipt_values(receipt, account=self.account, region=self.region)
            kit = {"kit_manifest": str(manifest.relative_to(ROOT))}
            bindings.append({
                "approved": approved, "tables": tables, "agent_client_id": agent,
                # shortcut: only the record's resolved Try-the-agent target; the later CD stages' targets need the
                # kit's per-stage RuntimeTarget names once the record holds them.
                "runtime_targets": [record.try_agent_target_name],
                "model_routes": [*self.active_model_routes(config, approved["model_route"], kit),
                                 *(self.kit_tool_routes(approved["tool_route"], kit)
                                   if manifest.with_name("search-docs.yaml").is_file() else [])]})
        return bindings

    def pinned_content_unchanged(self, config, configuration):
        """True only when the register's pin is the one AppConfig serves and its object (read back at its exact version
        and SHA-256 through the interceptors' own loader) has the same content as ``configuration``, source revision
        aside. No pin, a pin not served yet (pending interceptor IAM) or any read error: False."""
        try:
            pin = self.live(config).require(f"artifacts.{sibling_tool('live_state').APPROVED_CONFIGURATION}",
                                            max_age=None)
            if self.served_pin(config) != {"bucket": pin.bucket, "key": pin.key, "version": pin.version_id,
                                           "sha256": pin.sha256}:
                return False
            pinned = self.pinned_configuration(config, pin.bucket)
        except Exception:  # noqa: BLE001 - an unreadable pin is unknown: publish, never skip
            return False
        return configuration_content_digest(pinned.model_dump(mode="json")) == configuration_content_digest(configuration)

    def plan_deploy(self, config, inputs_path=None, *, receipt=None):
        """DR24 A4: the minimal ordered list of stack steps to run, read-only (no change set, no upload).

        Each stack's steady-state step (its last np.toml step, in file order, which is dependency order) is planned
        by ``stack_step(plan_only=True)``: its fingerprint against the last applied receipt. A step also runs when a
        step it reads outputs from runs, and the approved-configuration interceptor step runs when the content
        SHA-256 differs from the inputs file pin. Any error, or no receipt, means "run" (fail closed).
        """
        inputs = json.loads(inputs_path.read_text()) if inputs_path and inputs_path.is_file() else {}
        steps = config["stack_steps"]
        last = {step["stack"]: name for name, step in steps.items()}
        names = [name for name, step in steps.items() if last[step["stack"]] == name]

        def fingerprint(host, name):
            """(status, reason, forced step or None) of one step, from its own reads only (no other step's)."""
            step = steps[name]
            given = {**inputs, name: host.client_state_inputs(config)} \
                if step.get("supplied_by") == "approved-configuration" else inputs
            status = host.stack_step(config, name, approved_digest="", inputs=given, receipt=receipt, plan_only=True)
            body = host.approved_configuration_body(config, name) \
                if step.get("supplied_by") == "approved-configuration" else None
            if body is not None and not host.pinned_content_unchanged(config, body):
                # DR24 A1: the pin is read at run time; the interceptors reach its tables by tag (T8.11).
                return "changed", "approved configuration content differs from the served pin", None
            return status, None, None

        # The steps' AWS reads are independent: up to PLAN_WORKERS at once, each on its own session (as #617's
        # round groups); which steps run follows from them below, in file order.
        with timed(f"plan-deploy fingerprints ({len(names)} steps)"):
            found = self.threaded(names, fingerprint, workers=PLAN_WORKERS) if len(names) > 1 \
                else [self.outcome(fingerprint, self, name) for name in names]
        running, forced, plan = set(), set(), []
        for name, result, error in found:
            step = steps[name]
            if error is not None:  # an unplannable step is run, never skipped
                status, reason = "changed", f"{type(error).__name__}: {error}"
            else:
                status, reason, force = result
                forced |= {force} if force else set()
            if status == "unchanged" and (name in forced or any(fnmatch.fnmatch(stack, pattern) for stack in running
                                                                for pattern in output_stacks(step))):
                status, reason = "changed", "an earlier planned step changes its inputs"
            if status != "unchanged":
                running.add(step["stack"])
            plan.append({"step": name, "stack": step["stack"], "run": status != "unchanged", "status": status,
                         **({"reason": reason} if reason else {}),
                         "operation": "approved-configuration" if step.get("supplied_by")
                         else "stack-step --owner" if step.get("executor") == "owner" else "stack-step"})
        run = [item["step"] for item in plan if item["run"]]
        print(json.dumps({"run": run, "steps": plan}, indent=2))
        # The chain the next stack steps belong to (chain_pending): which of its steps are still to apply.
        sibling_tool("live_runner").write_receipt(deploy_plan_path(config), {
            "kind": "deploy_plan", "at": self.clock().isoformat(), "commit": source_commit(), "run": run,
            **getattr(self, "register_refresh", {})})
        record_execution(config, "round", "", source_commit())  # T5.5: a round starts
        return run

    def chain_pending(self, config):
        """The steps of the last plan-deploy chain not applied since it was planned (no stack-step receipt newer
        than the plan), on this commit. A missing, tampered or other-commit plan means no chain: nothing pending."""
        try:
            plan = json.loads(deploy_plan_path(config).read_text())
        except (OSError, ValueError):
            return ()
        runner = sibling_tool("live_runner")
        if not isinstance(plan, dict) or plan.get("receipt_digest") != runner.digest(
                {key: value for key, value in plan.items() if key != "receipt_digest"}) \
                or plan.get("commit") != source_commit():
            return ()
        at = datetime.fromisoformat(plan["at"])
        return tuple(name for name in plan.get("run") or () if not (applied := last_step_receipt(config, name))
                     or datetime.fromisoformat(applied["at"]) < at)

    def deploy_pin(self, config, *, bucket, key, version, digest):
        """DR24 A1: the pin as one hosted version of the foundation's approved-configuration profile, deployed with
        the Gateway control application's zero-bake strategy and waited for (COMPLETE); every ID from the register."""
        from aigp_console_api.providers.aws.override_reader import ApprovedConfigurationPin

        foundation = config["stacks"]["gateway_foundation"]
        ids = {name: self.live(config).require(f"stacks.{foundation}.outputs.{name}", max_age=None) for name in (
            "GatewayControlApplicationId", "GatewayApprovedConfigurationEnvironmentId",
            "GatewayApprovedConfigurationProfileId", "GatewayControlStrategyId")}
        content = ApprovedConfigurationPin(bucket=bucket, key=key, version=version, sha256=digest).model_dump_json()
        appconfig = self.session.client("appconfig")
        application, environment = ids["GatewayControlApplicationId"], ids["GatewayApprovedConfigurationEnvironmentId"]
        hosted = appconfig.create_hosted_configuration_version(
            ApplicationId=application, ConfigurationProfileId=ids["GatewayApprovedConfigurationProfileId"],
            Content=content.encode(), ContentType="application/json", Description=digest)
        deployment = appconfig.start_deployment(
            ApplicationId=application, EnvironmentId=environment,
            DeploymentStrategyId=ids["GatewayControlStrategyId"],
            ConfigurationProfileId=ids["GatewayApprovedConfigurationProfileId"],
            ConfigurationVersion=str(hosted["VersionNumber"]), Description=digest)
        # The documented waiter (bounded polls); a ROLLED_BACK deployment fails it, and the old pin stays served.
        appconfig.get_waiter("deployment_complete").wait(ApplicationId=application, EnvironmentId=environment,
                                                         DeploymentNumber=deployment["DeploymentNumber"])

    def rebuild_gateway_head(self, config, digest):
        """One asynchronous outbox rebuild for the new pin (control_bundle_outbox.PIN_SOURCE). The outbox raises until
        its reader polled ``digest`` (at most POLL_SECONDS), so Lambda's own async retries carry it through."""
        from aigp_console_api.providers.aws.control_bundle_outbox import PIN_SOURCE

        self.session.client("lambda").invoke(FunctionName=self.outbox_function(config), InvocationType="Event",
                                             Payload=json.dumps({"source": PIN_SOURCE, "detail": {"sha256": digest}}).encode())

    def outbox_function(self, config):
        """The outbox's ``live`` alias (S25: every caller names it)."""
        return self.cfn.describe_stack_resource(
            StackName=config["stacks"]["console"], LogicalResourceId="ControlBundleOutboxFunction",
        )["StackResourceDetail"]["PhysicalResourceId"] + f":{LIVE_ALIAS}"

    def rebuild_head(self, config):
        """DR25 operator path (runbook np-live-batch-1.md "Rebuild the Gateway head"): one synchronous outbox rebuild
        (control_bundle_outbox.OPERATOR_SOURCE) from the committed hub head item and the served pin. The outbox
        writes the head only when it changed, so a second run is a no-op. A function error fails this command."""
        from aigp_console_api.providers.aws.control_bundle_outbox import OPERATOR_SOURCE

        function = self.outbox_function(config)
        answer = self.session.client("lambda").invoke(FunctionName=function, InvocationType="RequestResponse",
                                                      Payload=json.dumps({"source": OPERATOR_SOURCE}).encode())
        body = json.loads(answer["Payload"].read() or b"null")
        if answer.get("FunctionError") or not isinstance(body, dict):
            raise RuntimeError(f"the outbox rebuild of {function} failed: {body}")
        result = "deployed" if body.get("deployed") else "unchanged"
        print(json.dumps({"gateway_head": result, "function": function}))
        return result

    def apply_use_case_rate_limit(self, config, use_case_id):
        """T10.7: apply one approved use-case record's requests per minute to the shared Gateway limit. The hook-up
        stack's RateLimitFunction runs it as the TaskRole, under a lease, and answers the evidence (before and after
        entries, ACTIVE, the record's approver). A function error fails this command; nothing here writes the Gateway."""
        function = self.cfn.describe_stack_resource(
            StackName=config["stack_steps"]["np-hookup"]["stack"], LogicalResourceId="RateLimitFunction",
        )["StackResourceDetail"]["PhysicalResourceId"]
        answer = self.session.client("lambda").invoke(FunctionName=function, InvocationType="RequestResponse",
                                                      Payload=json.dumps({"use_case_id": use_case_id}).encode())
        body = json.loads(answer["Payload"].read() or b"null")
        if answer.get("FunctionError") or not isinstance(body, dict):
            raise RuntimeError(f"the rate-limit run of {function} failed: {body}")
        print(json.dumps(body, default=str))
        return body

    def inference_profile_models(self, arn):
        """The foundation model ARNs an inference profile routes to (Bedrock GetInferenceProfile, read-only)."""
        return [model["modelArn"] for model in self.session.client("bedrock").get_inference_profile(
            inferenceProfileIdentifier=arn)["models"]]

    def stack_inputs(self, config, path, steps=None):
        """Write the stack-step inputs file from deployed stacks; print what the owner still provides."""
        existing = json.loads(path.read_text()) if path.is_file() else {}
        # Inputs a step no longer declares (DR24: ApprovedConfigurationKey/Version/Sha256) are dropped and named.
        retired = {name: sorted(set(values) - set(config["stack_steps"][name].get("inputs", ())))
                   for name, values in existing.items()
                   if name in config["stack_steps"] and (not steps or name in steps)}
        retired = {name: keys for name, keys in retired.items() if keys}
        existing = {name: {key: value for key, value in values.items() if key not in retired.get(name, ())}
                    for name, values in existing.items()}
        refreshed = {}
        inputs, owner_provided = derive_stack_inputs(config, self.stack_state, existing, steps,
                                                     inference_profile=self.inference_profile_models,
                                                     live=self.live(config), refreshed=refreshed)
        save(path, inputs)
        for name, values in refreshed.items():
            for key, (old, new) in values.items():
                print(f"REFRESHED {name} {key}: {old} -> {new}", file=sys.stderr)  # stdout stays one JSON object
        print(json.dumps({'inputs': str(path), 'owner_provided': owner_provided,
                          **({'refreshed': refreshed} if refreshed else {}),
                          **({'retired_inputs': retired} if retired else {})}, indent=2))

    def rotate_receipt_engine(self, config, path, *, now=None):
        """Point the bootstrap receipt at the Gateway's new policy engine after a reviewed engine switch (np 15 Nov).

        Read-only on AWS. Only when the live Gateway is attached to exactly the foundation stack's PolicyEngineArn,
        and that differs from the receipt's engine, is ``policy_engine_arn`` rewritten and the prior ARN recorded in
        ``policy_engine_rotations``; the stacks then rebind the new receipt digest on their next deploy."""
        receipt = json.loads(path.read_text())
        new = self.stack_outputs(config["stacks"]["gateway_foundation"])["PolicyEngineArn"]
        agentcore = self.session.client("bedrock-agentcore-control")
        gateways = [item for page in agentcore.get_paginator("list_gateways").paginate() for item in page["items"]
                    if item.get("name") == config["gateway"]["name"]]
        if len(gateways) != 1:
            raise ValueError(f"expected one Gateway named {config['gateway']['name']}, found {len(gateways)}")
        attached = (agentcore.get_gateway(gatewayIdentifier=gateways[0]["gatewayId"])
                    .get("policyEngineConfiguration") or {}).get("arn")
        if attached != new:
            raise ValueError(f"the Gateway is attached to {attached}, not the foundation output {new}; nothing rotated")
        if receipt["policy_engine_arn"] == new:
            raise ValueError(f"the receipt already names {new}; nothing to rotate")
        at = (now or datetime.now(UTC)).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")
        receipt["policy_engine_rotations"] = [*receipt.get("policy_engine_rotations", []),
                                              {"from": receipt["policy_engine_arn"], "to": new, "rotated_at": at}]
        receipt["policy_engine_arn"] = new
        path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n")
        print(json.dumps({"receipt": str(path), "policy_engine_arn": new,
                          "digest": sibling_tool("shared_gateway_bootstrap").digest(receipt)}))
        return receipt

    def gateway_bootstrap_receipt(self, config, path, *, now=None, source_revision=None):
        """Read the live bootstrap facts (read-only) and write the aigp.gateway-bootstrap.v1 receipt.

        Each read is saved under ``gateway-bootstrap-evidence/`` next to the receipt; the receipt names them
        (receipt-relative, with their SHA-256) and is checked with shared_gateway_bootstrap.validate before
        it is written. An existing receipt is never replaced: the Gateway stacks bind its digest.
        """
        if path.exists():
            raise ValueError(f"{path} exists and stacks may bind its digest; to issue a new bootstrap receipt, "
                             "move it away first (runbook section 5: a new bootstrap needs a new approval)")
        gateway, stacks, settings = config["gateway"], config["stacks"], config["gateway"]["bootstrap_receipt"]
        observed = (now or datetime.now(UTC)).replace(microsecond=0)
        revision = source_revision or subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True,
                                                     text=True, check=True).stdout.strip()
        cognito, agentcore = self.session.client("cognito-idp"), self.session.client("bedrock-agentcore-control")

        def every(client, operation, key, **arguments):
            return [item for page in client.get_paginator(operation).paginate(**arguments) for item in page[key]]
        pool = self.shared_pool_id(config)
        clients = [client["ClientId"] for client in every(cognito, "list_user_pool_clients", "UserPoolClients",
                                                          UserPoolId=pool, MaxResults=60)]
        foundation = self.stack_outputs(stacks["gateway_foundation"])
        policies = every(agentcore, "list_policies", "policies", policyEngineId=foundation["PolicyEngineId"])
        gateways = [item for item in every(agentcore, "list_gateways", "items") if item.get("name") == gateway["name"]]
        targets = [target for item in gateways
                   for target in every(agentcore, "list_gateway_targets", "items", gatewayIdentifier=item["gatewayId"])]
        # Approved configuration (shared-gateway-bootstrap.md): a published approved-platform object in the
        # Console manifest bucket, or an interceptor stack that pins one.
        bucket_stack, bucket_output = settings["approved_configuration_bucket"].split("/", 1)
        bucket, prefix = self.stack_outputs(bucket_stack)[bucket_output], settings["approved_configuration_prefix"]
        key_count = self.s3.list_objects_v2(Bucket=bucket, Prefix=prefix, MaxKeys=1).get("KeyCount", 0)
        interceptors = self.stack_state(stacks["gateway_interceptors"]) is not None
        evidence = {
            "user-pool-clients": {"user_pool_id": pool, "client_ids": clients},
            "gateway-targets": {"gateway_name": gateway["name"], "gateways": gateways, "targets": targets},
            "policies": {"policy_engine_arn": foundation["PolicyEngineArn"], "policies": policies},
            "approved-configuration": {"bucket": bucket, "prefix": prefix, "key_count": key_count,
                                       "interceptor_stack": stacks["gateway_interceptors"],
                                       "interceptor_stack_exists": interceptors},
        }
        refs = []
        for name, value in evidence.items():
            evidence_path = path.parent / "gateway-bootstrap-evidence" / f"{name}.json"
            save(evidence_path, {"observed_at": observed.isoformat(), "principal_arn": self.identity["Arn"], **value})
            refs.append(f"{evidence_path.relative_to(path.parent)}#sha256={sha(evidence_path)}")
        stamp = "%Y-%m-%dT%H:%M:%SZ"
        receipt = {
            "schema_version": "aigp.gateway-bootstrap.v1", "account_id": self.account, "region": self.region,
            "gateway_name": gateway["name"], "policy_engine_arn": foundation["PolicyEngineArn"],
            "source_revision": revision, "observed_at": observed.strftime(stamp),
            "expires_at": (observed + timedelta(minutes=15)).strftime(stamp),
            "target_count": len(targets), "permit_policy_count": permit_policy_count(policies),
            "approved_configuration_present": bool(key_count) or interceptors,
            "bootstrap_client_id": settings["bootstrap_client_id"], "existing_client_ids": clients,
            "evidence_refs": refs,
        }
        bootstrap = sibling_tool("shared_gateway_bootstrap")
        key = self.stack_outputs(stacks["gateway_key"])["GatewayKeyArn"]
        shared = {"GatewayName": gateway["name"], "PlatformEncryptionKeyArn": key,
                  "BootstrapReceiptDigest": bootstrap.digest(receipt)}
        role = {**shared, "Stage": "bootstrap", "PolicyEngineArn": receipt["policy_engine_arn"],
                "BootstrapExpiresAt": receipt["expires_at"]}
        # shortcut: the execution role exists only after step 6, so its ARN is a same-account placeholder here;
        # step 7 (np-gw-foundation-bootstrap) runs validate() again on the real role/foundation pair.
        foundation_bootstrap = {**shared, "EnableGateway": "true", "GatewayStage": "bootstrap",
                                "BootstrapClientId": receipt["bootstrap_client_id"],
                                "GatewayExecutionRoleArn": f"arn:aws:iam::{self.account}:role/pending-step-6"}
        bootstrap.validate(role, foundation_bootstrap, receipt, now=observed)
        save(path, receipt)
        print(json.dumps({"receipt": str(path), "digest": shared["BootstrapReceiptDigest"],
                          "expires_at": receipt["expires_at"]}, indent=2))
        return receipt

    def write_gateway_parameters(self, config):
        """Write the AIGP demo Gateway parameter files that the 8.5 bootstrap order deploys."""
        boundary = self.stack_outputs(config['stacks']['bootstrap'])['BoundaryArn']
        for name, values in gateway_parameters(config, boundary, self.shared_pool_id(config)).items():
            save(self.bundle / 'np-gateway' / f'{name}.json', values)
        print(json.dumps({'gateway_parameters': str(self.bundle / 'np-gateway')}))

    def web(self):
        """T1.7: publish the Console web assets as content, with no stack update. Refuses a bundle whose backend
        changed since it was deployed (check_bundle, build_bundle --web-only) and screens the API does not serve
        (build_bundle.web_contract_gaps). Assets first, a content-addressed copy of index.html under
        releases/<digest>/, index.html last, one invalidation, a receipt with the old and new digest."""
        manifest = self.check_bundle()
        gaps = sibling_tool('build_bundle').web_contract_gaps()
        if gaps:
            raise ValueError(f"The screens use what the deployed API does not serve: {'; '.join(gaps)}")
        outputs = self.outputs()
        config = self.bundle / 'runtime-config.json'
        if not config.exists():
            raise ValueError('Runtime configuration must be generated from deployed outputs first')
        web, bucket = self.bundle / 'web', outputs['ConsoleWebBucketName']
        release = web_release_digest(manifest['web_assets'])
        files = sorted(path for path in web.rglob('*') if path.is_file() and path.name != 'index.html')
        uploads = [(str(path.relative_to(web)), path) for path in files]
        uploads += [(f'releases/{release}/index.html', web / 'index.html'), ('runtime-config.json', config),
                    ('index.html', web / 'index.html')]
        for key, path in uploads:
            self.s3.put_object(Bucket=bucket, Key=key, Body=path.read_bytes(),
                              ContentType=mimetypes.guess_type(path.name)[0] or 'application/octet-stream',
                              CacheControl='public,max-age=31536000,immutable' if key.startswith('assets/') else 'no-store')
        invalidation = self.invalidate_index(outputs)
        previous = self.web_record()
        # Publishing the served build again keeps its rollback target; otherwise the served build becomes it.
        back = ((previous.previous_digest, previous.previous_index_sha256) if previous and previous.digest == release
                else (previous.digest, previous.index_sha256) if previous else (None, None))
        self.record_web(dict(digest=release, index_sha256=sha(web / 'index.html'), bucket=bucket,
                             source_revision=manifest['source_revision'], previous_digest=back[0],
                             previous_index_sha256=back[1]),
                        operation='web', invalidation=invalidation)
        print(json.dumps({'console_url': outputs['ConsoleUrl'], 'web_assets_uploaded': len(uploads),
                          'web_digest': release, 'previous_web_digest': back[0]}))

    def web_rollback(self):
        """T1.7: serve the previous published index.html again (its releases/<digest>/ copy, digest-checked), with
        one invalidation and a receipt; refuses when the register names no previous release."""
        current = self.web_record()
        if not current or not current.previous_digest:
            raise ValueError('The live-state register names no previous web release to roll back to')
        outputs = self.outputs()
        body = self.s3.get_object(Bucket=current.bucket,
                                  Key=f'releases/{current.previous_digest}/index.html')['Body'].read()
        if hashlib.sha256(body).hexdigest() != current.previous_index_sha256:
            raise ValueError(f'releases/{current.previous_digest}/index.html differs from the recorded digest')
        self.s3.put_object(Bucket=current.bucket, Key='index.html', Body=body, ContentType='text/html',
                           CacheControl='no-store')
        invalidation = self.invalidate_index(outputs)
        self.record_web(dict(digest=current.previous_digest, index_sha256=current.previous_index_sha256,
                             bucket=current.bucket, source_revision=None, previous_digest=current.digest,
                             previous_index_sha256=current.index_sha256),
                        operation='web-rollback', invalidation=invalidation)
        print(json.dumps({'console_url': outputs['ConsoleUrl'], 'web_digest': current.previous_digest,
                          'previous_web_digest': current.digest}))

    def invalidate_index(self, outputs):
        """Invalidate the CloudFront index and runtime config; refuse when no invalidation ID comes back."""
        response = self.session.client('cloudfront').create_invalidation(DistributionId=outputs['ConsoleDistributionId'],
            InvalidationBatch={'Paths': {'Quantity': 2, 'Items': ['/index.html', '/runtime-config.json']},
                               'CallerReference': str(uuid4())})
        invalidation = (response or {}).get('Invalidation') or {}
        if not isinstance(invalidation.get('Id'), str) or not invalidation['Id']:  # fail closed: no receipt without it
            raise ValueError(f'CloudFront CreateInvalidation answered without an invalidation Id: {response!r}')
        return invalidation['Id']

    def web_register(self):
        """The environment's live-state register; None without --environment (the web digest is then not kept)."""
        environment = getattr(self, 'environment', None)
        if not environment:
            return None
        config = environment_config(environment)
        return sibling_tool('live_state').Register(
            ROOT / config['live_runner']['receipts_dir'] / environment / 'live-state.json', environment)

    def web_record(self):
        """Return the register's web record, or None without a register."""
        register = self.web_register()
        return register.load().web.get(WEB_RECORD) if register else None

    def record_web(self, fields, *, operation, invalidation):
        """The receipt (old and new digest) in the bundle, and the web record in the register."""
        register = self.web_register()
        if register:
            register.record('web', WEB_RECORD, sibling_tool('live_state').WebRecord, **fields)
        save(self.bundle / 'web-publish-receipt.json',
             {'operation': operation, 'invalidation_id': invalidation, 'register_updated': bool(register), **fields})

WEB_RECORD = "console"  # live_state.LiveState.web key: the Console web assets


def web_release_digest(web_assets):
    """T1.7: the content address of one web build, from bundle.json web_assets (each file's sha256)."""
    return hashlib.sha256(canonical(web_assets)).hexdigest()


def smoke(hosting, config, stacks=None):
    """Post-deploy smoke (np_acceptance.smoke): one governed call, printed as PASS or the refusal code and the hop that
    likely broke. Report mode: it never fails the deploy. Runs only when ``stacks`` holds a Control or Execution
    stack (one a wiring stage reads); ``None`` runs it unconditionally (``host.py smoke``)."""
    wiring = getattr(hosting, "wiring", None)
    if stacks is not None and not (wiring and any(wiring.stages_for(config, stack) for stack in stacks)):
        return None
    with timed("smoke"):
        line = sibling_tool("np_acceptance").smoke(hosting.session, config)
    print(line)
    return line


def verify_or_exit(hosting, config, stacks, defer_smoke=False, window=False, defer_verify=False):
    """Post-deploy verify (wiring_preflight.py): exit 3 naming each failing hop; the change is applied either way.
    ``defer_smoke``: an intermediate step of a chain; the last step's smoke covers it. ``window``: a bootstrap window
    step, whose wiring stages only report (window_modes). ``defer_verify`` (DR35): an intermediate step of a chain;
    the last step's full verify covers it (each step still runs its preflight)."""
    if defer_verify:
        print("VERIFY DEFERRED: run the chain's last step without --defer-verify (or host.py agentcore-wiring and "
              "control-delivery)")
        failing = []
    else:
        record_execution(config, "verify", ",".join(sorted(stacks)), "")
        failing = hosting.verify_wiring(config, stacks, window)
    if defer_smoke:
        print("SMOKE DEFERRED: run the chain's last step without --defer-smoke (or host.py smoke)")
    else:
        smoke(hosting, config, stacks)
    if failing:
        print(f"POST-DEPLOY VERIFY FAILED (the change set is applied): {', '.join(failing)}")
        raise SystemExit(3)


# Live-check commands that deploy nothing: the round pin is reported, never refused (approve runs no preflight).
READ_ONLY = frozenset({'smoke', 'plan-deploy', 'control-delivery', 'agentcore-wiring'})
# Deploying commands that rebuild a stale round pin at HEAD instead of refusing (rebuild_round).
REBUILDS = frozenset({'up', 'round', 'stack-step'})
# Commands that may keep a young register refresh (register_reuse_minutes): the read-only ones, and round, which
# refreshes again (relive) before it runs any step.
REGISTER_REUSE = READ_ONLY | {'round'}


def deferred(hosting, config, args):
    """T1.1: (defer_verify, defer_smoke): the flags, or True for both while the planned chain (plan-deploy) still has
    steps to apply after this one, so verify and smoke run once, after the chain's last step."""
    rest = hosting.chain_pending(config)
    if rest:
        print(f"CHAIN: {', '.join(rest)} still to apply; verify and smoke run after the last of them")
    return args.defer_verify or bool(rest), args.defer_smoke or bool(rest)


def main(argv=None):
    """Parse the command line and run one hosting operation."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=['bootstrap', 'plan', 'deploy', 'configure', 'web', 'up', 'down',
                                              'teardown-plan', 'gateway-parameters', 'stack-step', 'stack-inputs',
                                              'gateway-bootstrap-receipt', 'rotate-receipt-engine', 'approved-configuration',
                                              'roll-artifact', 'plan-deploy', 'control-delivery', 'agentcore-wiring',
                                              'smoke', 'rebuild-head', 'approve', 'round', 'web-rollback',
                                              'use-case-rate-limit'])
    parser.add_argument('--account', required=True)
    parser.add_argument('--region', help="Default: the environment data file's region (its one owner)")
    # Required: re-running the old default stack name by accident must be impossible.
    parser.add_argument('--stack', required=True)
    parser.add_argument('--environment', choices=sorted(environments().known()),
                        help='Named environment whose stack, identity and Region come from its data file')
    parser.add_argument('--bundle', type=Path, default=ROOT / 'build/console')
    parser.add_argument('--callback-origin')
    parser.add_argument('--identity-config', type=Path)
    parser.add_argument('--platform-config', type=Path, help='Reviewed non-secret allocation policy and approved adapter configuration')
    parser.add_argument('--assistant-region')
    # stack-step (np live batch 1, runbook steps 6 to 14): one change set, executed only on the approved digest.
    parser.add_argument('--step', help='np.toml [stack_steps] name')
    approval = parser.add_mutually_exclusive_group()
    approval.add_argument('--approved-digest', default='', help='Owner-approved sha256: Changes digest of this step')
    approval.add_argument('--approvals', type=Path, help='JSON map of step name to its owner-approved digest (up: a stack\'s step name is its name without aigp-)')
    parser.add_argument('--digest', help='approve: the sha256: digest the STOP printed for --step')
    parser.add_argument('--replace', action='store_true',
                        help='approve: replace a different approval of --step that has not been applied')
    parser.add_argument('--owner', action='store_true',
                        help='stack-step: run an executor = "owner" step (np.toml) as the owner, with your own '
                             'credentials; host.py never picks a profile (T4.1)')
    parser.add_argument('--inputs', type=Path, help='JSON map of step name to its owner-supplied parameters (stack-inputs writes it)')
    parser.add_argument('--for-step', dest='step_inputs', action='append',
                        help='stack-inputs: derive only this step (repeatable); other steps keep their entries')
    parser.add_argument('--bootstrap-receipt', type=Path,
                        help='Reviewed Gateway bootstrap receipt (JSON); gateway-bootstrap-receipt writes it')
    parser.add_argument('--use-case', help='use-case-rate-limit: the record id to apply; down: tear down this use case (np.toml [teardown.use_cases]): its stage '
                        'stacks, then its one key stack; teardown-plan with a record id: its binding stack aigp-<environment>-uc-<id>')
    parser.add_argument('--replace-approved-configuration', action='store_true',
                        help='approved-configuration: replace the published values in --inputs on purpose (np ledger re-publish)')
    parser.add_argument('--calibrate', action='store_true',
                        help='deploy preflight: mark a simulated denial the role made successfully in CloudTrail (7 days) simulator_gap (read-only)')
    parser.add_argument('--defer-smoke', action='store_true',
                        help='up, stack-step, roll-artifact: an intermediate step of a chain skips the post-deploy smoke '
                             '(wiring verify still runs); the last step runs it')
    parser.add_argument('--timings', action='store_true',
                        help='print one "TIMING <phase> <seconds> s" line per phase on stderr (live_runner.TIMINGS=1 does too)')
    parser.add_argument('--defer-verify', action='store_true',
                        help='up, stack-step: an intermediate step of a chain skips the post-deploy wiring verify '
                             '(its preflight still runs); the last step runs the full verify (DR35)')
    args = parser.parse_args(argv)
    config = None
    if args.environment:
        config = environment_config(args.environment)
        args.region = args.region or config['region']
        expected = (config['account'], config['region'], config['stacks']['console'])
        if (args.account, args.region, args.stack) != expected:
            parser.error(f"--environment {args.environment} requires --account {expected[0]} --region {expected[1]} --stack {expected[2]}")
        if args.identity_config:
            parser.error('--environment takes its identity from the environment data file, not --identity-config')
    if not args.region:
        parser.error('--region is required without --environment')
    stages = {'control-delivery', 'agentcore-wiring'}  # wiring_preflight.py, read-only
    live_check = {'stack-step', 'gateway-bootstrap-receipt', 'rotate-receipt-engine', 'approved-configuration', 'roll-artifact', 'plan-deploy',
                  'smoke', 'rebuild-head', 'round', 'use-case-rate-limit', *stages}
    if args.operation in {'up', 'down', 'teardown-plan', 'gateway-parameters', 'stack-inputs', 'approve', *live_check} \
            and not config:
        parser.error(f'{args.operation} requires --environment')
    if args.operation == 'up' and args.approved_digest:
        parser.error('up plans several stacks; pass --approvals (a JSON map of step name to approved digest)')
    if args.operation in {'stack-step', 'approved-configuration', 'approve'} and not args.step:
        parser.error(f'{args.operation} requires --step')
    if args.operation == 'approve':
        # Local files only, before any AWS client: the saved plan, the receipts and the approvals file.
        if not args.digest:
            parser.error('approve requires --digest (the sha256: digest the STOP printed)')
        try:
            approve(config, args.step, args.digest, bundle=args.bundle.resolve(),
                    approvals=(args.approvals or approvals_file(config)).resolve(), environment=args.environment,
                    replace=args.replace)
        except ValueError as refused:
            print(f"REFUSED: {refused}")
            raise SystemExit(1) from None
        return
    if args.owner:
        if args.operation != 'stack-step' or config['stack_steps'].get(args.step, {}).get('executor') != 'owner':
            parser.error('--owner runs only stack-step on an np.toml step with executor = "owner"')
        # The live-check doctor, register refresh and caller check are that role's; require_owner checks the owner.
        live_check = live_check - {'stack-step'}
    if args.operation in {'roll-artifact', 'round'} and not args.inputs:
        parser.error(f'{args.operation} requires --inputs (the stack-step inputs file it writes)')
    if args.operation in {'gateway-bootstrap-receipt', 'rotate-receipt-engine'} and not args.bootstrap_receipt:
        parser.error(f'{args.operation} requires --bootstrap-receipt (the file it writes)')
    if args.timings:
        os.environ[sibling_tool('live_runner').TIMINGS] = "1"  # live_runner.timed reads it; child tools inherit it
    refreshed, relive = {}, None
    if args.operation in {'up', *live_check}:
        # T1.1, before any AWS call (the refresh below makes some): the AWS config file and the credential chain.
        runner, timeout = sibling_tool('live_runner'), config['live_runner']['credential_timeout_seconds']
        print(f"CHECK {args.operation}: AWS config and credential chain, profile "
              f"{config['live_runner']['live_check_role']}, up to {timeout} s", flush=True)
        with timed("credentials"):
            runner.report(runner.credential_checks(config, environ=dict(os.environ), credential_error=runner.credential_error(
                boto3.Session(region_name=args.region), timeout)))
    if args.operation in live_check - {'gateway-bootstrap-receipt', 'rotate-receipt-engine'}:
        # Before the live_runner preflight, which reads it too. Its own session: refresh refuses every write on it.
        # A read-only command and a round's planning pass may keep a young refresh (register_reuse_minutes).
        with timed("register"):
            refreshed = refresh_before_preflight(config, args.environment, boto3.Session(region_name=args.region),
                                                 reuse=args.operation in REGISTER_REUSE)
    if args.operation in live_check:
        # Only the np live-check role runs these; Admin and every other caller are refused (G16).
        runner = sibling_tool('live_runner')
        session = boto3.Session(region_name=args.region)
        runner.install_guards(session, config)
        identity = session.client('sts').get_caller_identity()
        with timed("preflight"):
            checks = doctor(runner, config, session, identity, args.environment, deploys=args.operation not in READ_ONLY)
        if args.operation in REBUILDS and [check.name for check in checks if not check.ok] == ["round"]:
            rebuild_round(ROOT / config['live_runner']['doctor']['bundle'], args.environment)  # only the pin is stale: a new round
            with timed("preflight"):
                checks = doctor(runner, config, session, identity, args.environment)
        runner.report(checks)
        if refreshed.get("register_reused") and args.operation not in READ_ONLY:
            def relive():
                """A round about to run a step on a reused register: refresh it and preflight again (#609 reuse)."""
                with timed("register"):
                    fresh = refresh_before_preflight(config, args.environment, boto3.Session(region_name=args.region))
                with timed("preflight"):
                    runner.report(doctor(runner, config, session, identity, args.environment, deploys=True))
                return fresh
    hosting = Hosting(args.account, args.region, args.stack, args.bundle.resolve())
    hosting.relive = relive
    hosting.environment = args.environment
    hosting.calibrate = args.calibrate
    hosting.register_refresh = refreshed
    hosting.approvals_path = args.approvals.resolve() if args.approvals else None
    if config:
        # The wiring stages run in the preflight of every step whose stack they read, and again after it executes.
        hosting.wiring = sibling_tool('wiring_preflight')
        hosting.report_live_reads = platform_profile()["report_live_reads"]
    if args.operation in live_check or args.owner:
        sibling_tool('live_runner').install_guards(hosting.session, config)
        hosting.guard_config = config  # isolated() guards each worker's own session the same way
    if args.operation == 'up':
        try:  # before up plans anything: a stale bundle is rebuilt (or stops) here, not after the identity pass
            try:
                hosting.check_bundle()
            except StaleBundle:
                rebuild_round(hosting.bundle, args.environment)
                hosting.check_bundle()
        except StaleBundle as stale:
            print(f"STOP: {stale}; rebuild the bundle: {sibling_tool('live_runner').rebuild_command(config)}")
            raise SystemExit(1) from None
        hosting.register_refresh = refresh_before_preflight(config, args.environment, boto3.Session(region_name=args.region))
        try:
            hosting.up(config, json.loads(args.approvals.read_text()) if args.approvals else {})
        except AwaitingApproval as stop:
            print(stop)
            raise SystemExit(2) from None  # the batch stops here until the owner approves this digest
        defer_verify, defer_smoke = deferred(hosting, config, args)
        verify_or_exit(hosting, config, [config['stacks']['identity'], args.stack], defer_smoke,
                       defer_verify=defer_verify)
    elif args.operation in stages:
        failing = hosting.wiring.report(hosting.wiring.run(args.operation, hosting.wiring_context(config)),
                                        {family: 'block' for family in hosting.wiring.STAGES.values()})
        if failing:
            print(f"FAILED: {', '.join(failing)}")
            raise SystemExit(3)
    elif args.operation == 'rebuild-head':
        hosting.rebuild_head(config)
    elif args.operation == 'use-case-rate-limit':
        if not args.use_case:
            parser.error('use-case-rate-limit requires --use-case <record id>')
        hosting.apply_use_case_rate_limit(config, args.use_case)
    elif args.operation == 'smoke':
        if not smoke(hosting, config).startswith('SMOKE PASS'):
            raise SystemExit(1)
    elif args.operation == 'down':
        hosting.down(config, args.use_case)
    elif args.operation == 'teardown-plan':
        hosting.show_teardown_plan(config, args.use_case)
    elif args.operation == 'gateway-parameters':
        hosting.write_gateway_parameters(config)
    elif args.operation == 'stack-inputs':
        if not args.inputs:
            parser.error('stack-inputs requires --inputs (the file stack-step reads)')
        hosting.stack_inputs(config, args.inputs, args.step_inputs)
    elif args.operation == 'gateway-bootstrap-receipt':
        hosting.gateway_bootstrap_receipt(config, args.bootstrap_receipt)
    elif args.operation == 'rotate-receipt-engine':
        hosting.rotate_receipt_engine(config, args.bootstrap_receipt)
    elif args.operation == 'stack-step':
        approved = json.loads(args.approvals.read_text()).get(args.step, '') if args.approvals else args.approved_digest
        hosting.owner, hosting.inputs_path = args.owner, args.inputs
        status = hosting.stack_step(
            config, args.step, approved_digest=approved,
            inputs=json.loads(args.inputs.read_text()) if args.inputs else None,
            receipt=json.loads(args.bootstrap_receipt.read_text()) if args.bootstrap_receipt else None)
        if status not in ('applied', 'unchanged'):
            raise SystemExit(2)  # the batch stops here until the owner approves this digest (or runs an owner step)
        if args.owner:  # the live-check role's next plan-deploy or step refreshes the register and verifies
            return
        step = config['stack_steps'][args.step]
        defer_verify, defer_smoke = deferred(hosting, config, args)
        verify_or_exit(hosting, config, [step['stack']], defer_smoke, window=bool(step.get('window')),
                       defer_verify=defer_verify)
    elif args.operation == 'approved-configuration':
        approved = json.loads(args.approvals.read_text()).get(args.step, '') if args.approvals else args.approved_digest
        if hosting.approved_configuration(config, args.step, approved_digest=approved,
                                          replace=args.replace_approved_configuration) not in ('applied', 'unchanged'):
            raise SystemExit(2)  # the batch stops here until the owner approves the tables' digest
    elif args.operation == 'roll-artifact':
        status = hosting.roll_artifact(
            config, args.inputs, json.loads(args.approvals.read_text()) if args.approvals else {},
            receipt=json.loads(args.bootstrap_receipt.read_text()) if args.bootstrap_receipt else None)
        if status != 'applied':
            raise SystemExit(2)  # the batch stops here until the owner approves or the named steps run
        if deferred(hosting, config, args)[1]:
            print("SMOKE DEFERRED: run the chain's last step without --defer-smoke (or host.py smoke)")
        else:
            smoke(hosting, config, [config['stacks']['console']])  # the rolled artifact runs the outbox and interceptors
    elif args.operation == 'round':
        path = args.approvals or approvals_file(config)
        hosting.approvals_path = path.resolve()
        if hosting.round(config, args.inputs, json.loads(path.read_text()) if path.is_file() else {},
                         receipt=json.loads(args.bootstrap_receipt.read_text()) if args.bootstrap_receipt else None) \
                != 'applied':
            raise SystemExit(2)  # the round stops here until the owner approves or the named step is fixed
    elif args.operation == 'plan-deploy':
        hosting.plan_deploy(config, args.inputs,
                            receipt=json.loads(args.bootstrap_receipt.read_text()) if args.bootstrap_receipt else None)
    elif args.operation == 'plan':
        identity = environment_identity(config, hosting.session.client('ssm'), hosting.shared_pool_id(config)) if config else None
        hosting.plan(args.callback_origin, args.identity_config, args.assistant_region,
                     args.platform_config, identity_values=identity)
    else:
        getattr(hosting, args.operation.replace('-', '_'))()


if __name__ == '__main__':
    main()
