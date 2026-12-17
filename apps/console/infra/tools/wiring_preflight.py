"""Wiring preflight: two read-only stages that check every live hop a Control change or an agent call crosses.

Stage ``control-delivery`` (Control -> Execution; broke four times on 2026-11-12, #343 #345 #358 #359):
  1-publish        the DynamoDB head item (pk control-bundle-head, sk the hub scope) and the create-only, versioned S3
                   objects it pins (envelope, configuration, catalog, policies: one version each, SHA-256 equal), signed
                   with the Console's SIGN_VERIFY key; the register's bundle head agrees
  2-stream         the table stream -> ControlBundleOutboxFunction mapping: Enabled, on the table's stream, filtered to
                   the head, bounded retries with an on-failure destination (a poison record cannot hold the
                   shard), no stuck shard (IteratorAge)
  3-outbox-env     every name the outbox reaches (handler_environment, direct and indirect) is set, and each equals its
                   single owner (hub file, register outputs); the approved configuration pin (DR24 A1: the foundation's
                   approved-configuration profile) is deployed COMPLETE, equals the register's pin (freshness), and
                   the object it names exists at that version with that SHA-256; the outbox copies this pin into
                   the Gateway head (DR24 A5)
  4-pointer        the AppConfig pointer profile: draft-04 validators, latest deployment COMPLETE, content version and
                   digest == the head
  5-gateway-head   the Gateway head profile: deployment COMPLETE, enforced bundle digest == the head
  6-interceptors   every shared-interceptors.yaml function (Reconcile too) names the foundation's application,
                   profiles and environments (the pin profile too); each role holds the actions its IAM catalog role
                   grants on the head, overrides and pin configuration ARNs and the pinned approved configuration
                   object (a catalog role with no AppConfig read, Reconcile, is not required to); head-to-interceptor lag (deployment duration + poll) within the readers'
                   staleness bound
  7-overrides      the Console API (the Executor's Pause publisher) and the interceptors name one overrides profile;
                   the profile's validators are draft-04; the API role can CreateHostedConfigurationVersion and
                   StartDeployment on it
  8-binding        each hook-up binding document (use case x stage, the read-back's) and the deployed Gateway head
                   agree: the client it names (client ID or approved allocation use case) has the record's state
  9-versions       each approved client's version N, computed with the interceptors' own function
                   (shared_gateway.client_versions) from the approved configuration the interceptors load (DR24 A5:
                   the pin the deployed v2 head carries; a v1 head: the pin profile) and the deployed head's
                   enforced bundle, is one the deployed Gateway head holds (N or N-1); otherwise every call answers
                   409 client_version_mismatch (np 2026-11-12). A v2 head's pin equals the served pin profile
  10-scopes        the approved client's routing scope is a Console scope record in the Console's security domain and
                   every persona group that may pause it (execute:resilience) is granted it (np 2026-11-13 403)
  11-dead-letters  the outbox dead-letter queue (ControlBundleOutboxDeadLetterQueue, DR25) is empty; family
                   outbox_dead_letters reports and never blocks: a dead letter needs `host.py rebuild-head`
                   (runbook np-live-batch-1.md "Rebuild the Gateway head"), not a refused deploy

Stage ``agentcore-wiring`` (inbound and outbound of the np Gateway and each use-case stage):
  gateway-inbound    CUSTOM_JWT on the shared pool's issuer, admission by scope and token_use = access with no
                     allowedClients, every pool client holding an admitted scope registered (T10.9),
                     allowedScopes within the pool resource server, the persona groups and scopes the interceptors
                     and Console require exist
  runtime-inbound    each stage Runtime: READY, CUSTOM_JWT on the same issuer, allowedClients == the Gateway runtime
                     client and allowedScopes == its scope (the Gateway's OAUTH Runtime target, np 2026-11-12 401)
  gateway-targets    each target READY; Lambda function + qualifier exists and its resource policy (if any) names
                     this Gateway; Runtime + endpoint READY; inference profiles ACTIVE with model access; the Gateway
                     role simulated on every run-time ARN (deploy_preflight.gateway_role_failures) and on the
                     profiles' foundation models (context bedrock:InferenceProfileArn = the profile, as a call has)
  interceptor-versions  the versions the Gateway pins are the interceptor stack's outputs, exist, and the Gateway role
                     can invoke them
  runtime-outbound   per stage: Token Vault provider READY, its secret readable by the Runtime role, the workload
                     identity exists and the role can get its tokens; the M2M client has client_credentials and the
                     Gateway scope; Memory ACTIVE on the use-case key, KB ACTIVE, Guardrail READY on the key with its
                     key grant; Runtime and interceptor role grants on the exact ARNs, the key policy as resource policy
  policy-engine      the Gateway's engine ARN and mode equal the Console's AIGP_POLICY_ENGINE (its env, else its agents
                     settings parameter, hosted_settings.py); then enforce_readiness: a permit with status and
                     enforcementMode ACTIVE for each target and each principal x action observed in the window
                     (APPLICATION_LOGS decisions joined to aws/spans on request_id), and DenyDecisions{Mode=LOG_ONLY}
                     and LogOnlyDecisionFlips 0; family enforce_readiness blocks when the target edition is ENFORCE
  deployed-code      every artifact-coded Lambda (Console stack, interceptors and the versions the Gateway pins, hook-up
                     TaskFunction) runs its register artifacts.<name> CodeSha256; the deployed bundle's SDK candidate
                     has the SDK sources of the artifacts' revision (build_bundle.require_fresh_sdk_candidate, #427)
  client-permits     every approved client tool route has its generated permit (policy_routes.client_tool_permits)
                     ACTIVE and enforced on the engine, in either mode (np 2026-11-13 "denied by default")
                     and the Console role allowed the publish set (CreatePolicy, ManageResourceScopedPolicy,
                     InvokeGateway on the Gateway: np 403 2026-11-13)

Every ID comes from the live-state register (stack outputs and parameters, the shared pool), the environment data
file or the hub file; the physical IDs of a stack's resources from CloudFormation by logical ID. Every call is
read-only (deploy_preflight.Live refuses anything else). Each finding is a typed deploy_preflight.Failure in family
``control_delivery`` or ``agentcore_wiring`` (preflight-modes.yaml: report until calibrated). host.py runs a stage
inside the preflight of a step whose stack it reads, again after execute (post-deploy verify: non-zero exit naming the
hop), and alone (``host.py <stage> --environment np``).
"""
from __future__ import annotations

import fnmatch
import hashlib
import importlib.util
import inspect
import json
import re
import sys
import threading
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import jsonschema

from agentic_harness.shared.identity.propagation import ENVELOPE_HEADERS

ROOT = Path(__file__).resolve().parents[4]
STAGES = {"control-delivery": "control_delivery", "agentcore-wiring": "agentcore_wiring"}  # stage -> family
ENFORCE_READINESS = "enforce_readiness"  # always report: the LOG_ONLY Gateway's ENFORCE gap (policy-engine)
OUTBOX_DEAD_LETTERS = "outbox_dead_letters"  # report: an outbox dead letter waits for the owner (11-dead-letters)
# #821 incident: Console `up` records new component artifacts but does not roll the stacks that run them. Reports in
# demo, blocks in production (preflight-modes.yaml block_when HardeningMode, read by target_edition).
CONSOLE_SIBLINGS = "console_siblings"
HEAD_KIND = "control-bundle-head"  # control_bundles.HEAD_KIND (a test keeps them equal)
# IAM catalog role ids (apps/console/infra/iam-catalog/aigp-iam.yaml) whose actions the live roles must hold.
GATEWAY_ROLE_ID = "shared-gateway-execution-role.GatewayExecutionRole"
RUNTIME_ROLE_ID = "use-case-dedicated-services.RuntimeRole"
LIVE_CHECK_ROLE_ID = "np-live-check-role.LiveCheckRole"
# gateway-target-http-runtime.html: "For runtime agents that use the HTTP protocol, you must provide a schema" (MCP
# and A2A runtimes get a default one). Without it the policy engine refuses a Runtime-route permit ("The gateway has a
# dynamic target", np 2026-11-14).
RUNTIME_SCHEMA_DOC = "https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway-target-http-runtime.html"
DEFAULT_SCHEMA_PROTOCOLS = ("MCP", "A2A")


def runtime_target_schema_missing(agentcore_runtime: dict, protocol: str | None) -> bool:
    """A Runtime target (PascalCase AgentcoreRuntime) lacks the schema its protocol needs; an unknown protocol is HTTP."""
    return protocol not in DEFAULT_SCHEMA_PROTOCOLS and not (agentcore_runtime.get("Schema") or {}).get("Source")


_TOOL_LOCK = threading.RLock()  # hops run on threads: a module is loaded once, never seen half-executed


def _tool(name: str):
    key = f"aigp_console_{name}"
    with _TOOL_LOCK:
        if key not in sys.modules:
            spec = importlib.util.spec_from_file_location(key, Path(__file__).with_name(f"{name}.py"))
            module = importlib.util.module_from_spec(spec)
            sys.modules[key] = module
            spec.loader.exec_module(module)
        return sys.modules[key]


dp = _tool("deploy_preflight")
Failure = dp.Failure


class Unreadable(RuntimeError):
    """A register value or a live resource the hop needs is not there: the hop fails, naming it."""


# --- findings --------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Finding:
    """One check result of a hop: stage, hop, check, pass or fail, detail and the role, action and resource."""
    stage: str
    hop: str
    check: str
    ok: bool
    detail: str
    kind: str = ""
    role: str = ""
    action: str = ""
    resource: str = ""
    family: str = ""  # a family other than the stage's (enforce_readiness: always report)

    def failure(self) -> Failure:
        """Return this finding as a deploy_preflight Failure."""
        return Failure(self.kind or "mismatch", f"{self.stage} hop {self.hop} {self.check}: {self.detail}",
                       role=self.role, action=self.action, resource=self.resource,
                       catalog=f"apps/console/infra/tools/wiring_preflight.py {self.stage} {self.hop}",
                       family=self.family or STAGES[self.stage])

    def line(self, mode: str = "block") -> str:
        """Return the one-line PASS, FAIL or REPORT text for this finding."""
        status = "PASS" if self.ok else "FAIL" if mode == "block" else "REPORT"
        where = " ".join(f"{name} {value}" for name, value in (("role", self.role), ("action", self.action),
                                                               ("resource", self.resource)) if value)
        return f"{status} {self.stage} hop {self.hop} {self.check}: {self.detail}" + (f" ({where})" if where else "")


class Hop:
    """Collects the findings of one hop of a stage."""
    def __init__(self, stage: str, hop: str):
        self.stage, self.hop, self.found = stage, hop, []

    def ok(self, check: str, detail: str) -> None:
        """Record a passing check."""
        self.found.append(Finding(self.stage, self.hop, check, True, detail))

    def fail(self, check: str, detail: str, kind: str = "mismatch", **where) -> None:
        """Record a failing check with its kind and where it applies."""
        self.found.append(Finding(self.stage, self.hop, check, False, detail, kind, **where))

    def expect(self, check: str, condition: bool, good: str, bad: str, kind: str = "mismatch", **where) -> bool:
        """Record pass or fail from a condition; return the condition."""
        (self.ok(check, good) if condition else self.fail(check, bad, kind, **where))
        return bool(condition)


# --- context: IDs from the register, the data files and CloudFormation -------------------------------------------------

@dataclass
class Context:
    """Read-only live clients, environment data and register for one preflight run, with a per-run cache."""
    live: Any  # deploy_preflight.Live (read-only clients), or a fake
    config: dict  # the environment data file (np.toml)
    register: Any  # live_state.Register
    account: str
    region: str
    template: Callable[[str], dict]  # repo path -> parsed CloudFormation template (host.py's loader)
    now: datetime = field(default_factory=lambda: datetime.now(UTC))
    partition: str = "aws"
    planned: dict[str, tuple[dict, dict]] = field(default_factory=dict)  # stack -> (template, parameter values)
    pending: tuple[str, ...] = ()  # np.toml steps of the plan-deploy chain still to apply (host.chain_pending)
    cache: dict = field(default_factory=dict)  # read-only facts; host.py shares one per register digest (DR35)
    # DR35: the resource types of the step's change set; None (a verify, a stage run alone) runs every hop.
    changed: frozenset[str] | None = None
    # DR35: the full ENFORCE readiness (observed calls, shadow metrics, span errors: 7-day log scans). False on a
    # deploy: only the permit coverage, unless a planned stack switches PolicyEngineMode (hop_policy_engine).
    readiness: bool = True

    # register ------------------------------------------------------------------------------------------------------
    def stack(self, role: str) -> str:
        """An environment stack name by its [stacks] role (console, identity, gateway_foundation, ...)."""
        return self.config["stacks"][role]

    def output(self, stack: str, key: str) -> str:
        """Return a stack output from the live-state register."""
        return self._register(f"stacks.{stack}.outputs.{key}")

    def parameter(self, stack: str, key: str) -> str:
        """Return a stack parameter from the live-state register."""
        return self._register(f"stacks.{stack}.parameters.{key}")

    def deployed(self, stack: str) -> bool:
        """True when the register records the stack."""
        return stack in self.register.load().stacks

    def pool_id(self) -> str:
        """Return the shared Cognito user pool ID from the register."""
        return self._register(_tool("live_state").SHARED_POOL_ID)

    def hub_scope(self) -> str:
        """Return the hub's scope_ref from the hub file."""
        return str(_tool("live_state").hub_value(self.config, "scope_ref"))

    def _register(self, path: str) -> str:
        try:
            return self.register.require(path, max_age=None)  # stack IDs change only on a deploy, which records them
        except RuntimeError as error:  # live_state.LiveStateError, from whichever copy of live_state built it
            raise Unreadable(f"{error}") from None

    # live ----------------------------------------------------------------------------------------------------------
    def resources(self, stack: str) -> dict[str, str]:
        """Return a stack's logical to physical resource IDs (cached)."""
        key = ("resources", stack)
        if key not in self.cache:
            self.cache[key] = {item["LogicalResourceId"]: item.get("PhysicalResourceId", "") for item in dp._pages(
                self.live("cloudformation"), "list_stack_resources", "StackResourceSummaries", StackName=stack)}
        return self.cache[key]

    def physical(self, stack: str, logical: str) -> str:
        """Return one resource's physical ID; raise Unreadable when the stack has none."""
        found = self.resources(stack).get(logical)
        if not found:
            raise Unreadable(f"{stack} has no {logical}")
        return found

    def function(self, name: str) -> dict:
        """Return a Lambda function's configuration (cached)."""
        key = ("function", name)
        if key not in self.cache:
            self.cache[key] = self.live("lambda").get_function_configuration(FunctionName=name)
        return self.cache[key]

    def function_env(self, stack: str, logical: str) -> dict[str, str]:
        """The function's environment: as planned when this run deploys ``stack``, else as deployed."""
        if stack in self.planned:
            template, values = self.planned[stack]
            env = dp.environment(template, values, account=self.account, region=self.region, stack=stack,
                                 partition=self.partition)
            if self.deployed(stack):  # a Ref to a resource the stack already has resolves to it, not a name pattern
                env[dp.PHYSICAL] = self.resources(stack)
            variables = ((template["Resources"][logical]["Properties"].get("Environment") or {})
                         .get("Variables") or {})
            resolved = dp.evaluate(variables, env, template) or {}
            return {name: value for name, value in resolved.items() if isinstance(value, str)}
        return (self.function(self.physical(stack, logical)).get("Environment") or {}).get("Variables") or {}

    def settings(self, key: str) -> Any:
        """Return one np.toml [wiring_preflight] setting."""
        return self.config.get("wiring_preflight", {})[key]


# --- simulation (deploy_preflight's helpers: ARN guard, companions, key tags and aliases, boundary) ------------------------

def simulate(ctx: Context, hop: Hop, check: str, role_arn: str, grants: Mapping[str, Iterable[str]], *,
             key_policy: str | None = None, context: Iterable[dict] = (), logical: str | None = None) -> None:
    """``grants``: ARN -> actions the role must be allowed; each ARN's companion ARNs are simulated too. A KMS key's
    policy goes in as the resource policy (``key_policy``); ``context`` adds condition keys (kms:ViaService).
    ``logical``: the role's template logical id, for its boundary_by_design rows."""
    iam, failures, denied, count = ctx.live("iam"), [], [], 0
    cache = ctx.cache.setdefault("key_context", {})
    resource_types = _tool("resource_types")
    for arn, actions in grants.items():
        for target, names in resource_types.expand_targets(list(actions), arn).items():
            request = {"PolicySourceArn": role_arn, "ActionNames": sorted(set(names)), "ResourceArns": [target]}
            entries = [*context, *dp.key_context_entries(ctx.live, target, failures, cache)]
            if entries:
                request["ContextEntries"] = entries
            if key_policy and ":key/" in target:
                request.update(ResourcePolicy=dp._key_policy_for_simulation(key_policy, target),
                               ResourceOwner=f"arn:{ctx.partition}:iam::{ctx.account}:root")
            count += len(request["ActionNames"])
            key = ("simulate", json.dumps(request, sort_keys=True, default=str))  # once per register digest
            if key not in ctx.cache:
                found: list = []
                ctx.cache[key] = (dp._simulate(iam, request, found, role_arn=role_arn, catalog={}), found)
            results, found = ctx.cache[key]
            failures += found
            denied += [(result, target) for result in results]
    by_design = dp.boundary_by_design()
    logical = role_arn.rsplit("/", 1)[-1] if logical is None else logical
    failed = False
    for result, target in denied:
        reason = by_design.get((logical, result["EvalActionName"]))
        if reason and dp._decided(result, policy=bool(key_policy)) == "boundary":
            # Verified, not suppressed: only a denial the simulator attributes to the boundary, for a row the IAM
            # catalog lists (resource-type-exceptions.yaml boundary_by_design), as deploy_preflight's run-time roles.
            hop.ok(check, f"{logical} {result['EvalActionName']}: boundary by design ({reason})")
            continue
        failed = True
        hop.fail(check, f"{result['EvalActionName']} is {result.get('EvalDecision')} on "
                        f"{result.get('EvalResourceName', target)}"
                        + (f"; missing context {', '.join(result['MissingContextValues'])}"
                           if result.get("MissingContextValues") else ""),
                 kind=dp._decided(result, policy=bool(key_policy)), role=role_arn, action=result["EvalActionName"],
                 resource=result.get("EvalResourceName", target))
    for item in failures:
        hop.fail(check, item.message, kind=item.kind, role=role_arn, action=item.action, resource=item.resource)
    if not failed and not failures:
        hop.ok(check, f"{role_arn.rsplit('/', 1)[-1]} is allowed {count} action-resource pairs on "
                      f"{len(grants)} ARNs")


def appconfig_arn(ctx: Context, application: str, environment: str, profile: str) -> str:
    """Return the ARN of an AppConfig configuration profile in an environment."""
    return (f"arn:{ctx.partition}:appconfig:{ctx.region}:{ctx.account}:application/{application}/environment/"
            f"{environment}/configuration/{profile}")


def s3_object_arn(ctx: Context, bucket: str, key: str) -> str:
    """Return the ARN of an S3 object."""
    return f"arn:{ctx.partition}:s3:::{bucket}/{key}"


def catalog_actions(role_id: str) -> set[str]:
    """Every action the IAM catalog role ``role_id`` ("<template>.<Role>") grants: the IAM module owns the lists."""
    catalog = _yaml(dp.IAM_CATALOG)
    refs = {item["ref"]: set(item.get("actions") or ()) for item in
            [*(catalog.get("requirements") or ()), *(_yaml(dp.HARNESS_REQUIREMENTS).get("requirements") or ())]}
    entry = next((item for item in catalog.get("roles") or () if item["id"] == role_id), None)
    if entry is None:
        raise Unreadable(f"the IAM catalog has no role {role_id}")
    return set().union(*(refs.get(ref, set()) for ref in entry.get("requirements") or ()))


def needs(role_id: str, arns: Iterable[str]) -> dict[str, list[str]]:
    """ARN -> the catalog role's actions that act on it (same service, a resource type the ARN is): what the live
    role must be allowed there. The catalog equals the templates' grants (tests/unit/test_aigp_iam_catalog.py)."""
    resource_types, actions = _tool("resource_types"), catalog_actions(role_id)
    found = {}
    for arn in arns:
        service = arn.split(":", 3)[2]
        found[arn] = sorted(action for action in actions if action.split(":", 1)[0] == service
                            and resource_types.resource_types(action) and resource_types.applies(action, arn))
    return {arn: names for arn, names in found.items() if names}


def key_operations(principal: str, matrix: str = "use-case-key.UseCaseKey.yaml") -> list[str]:
    """The key actions the KMS access matrix row of ``principal`` names (the KMS module owns them)."""
    rows = _yaml(_tool("live_state").KMS_MATRIX / matrix).get("rows") or ()
    return sorted({operation for row in rows if row.get("principal") == principal
                   for operation in row.get("operations") or ()})


def _yaml(path: Path) -> dict:
    import yaml
    return yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}


def role_id(template_name: str, function: dict) -> str:
    """The IAM catalog id of a template function's role ("<template stem>.<Role logical id>")."""
    role = function["Properties"].get("Role")
    target = role.get("Fn::GetAtt") if isinstance(role, dict) else None
    logical = target[0] if isinstance(target, list) else str(target or "").split(".")[0]
    return f"{Path(template_name).stem}.{logical}"


def draft04(hop: Hop, check: str, appconfig, application: str, profile: str) -> None:
    """AppConfig builds a JSON_SCHEMA validator as draft-04: a schema invalid there refuses every deployment (#358)."""
    found = appconfig.get_configuration_profile(ApplicationId=application, ConfigurationProfileId=profile)
    bad = []
    for validator in found.get("Validators") or ():
        if validator.get("Type") == "JSON_SCHEMA":
            try:
                jsonschema.Draft4Validator.check_schema(json.loads(validator["Content"]))
            except (ValueError, jsonschema.SchemaError) as error:
                bad.append(str(error).splitlines()[0][:200])
    hop.expect(check, not bad, f"{len(found.get('Validators') or ())} validators valid as draft-04",
               f"profile {profile} has a validator invalid as draft-04: {'; '.join(bad)}", kind="invalid_validator",
               resource=profile)


def latest_deployment(appconfig, application: str, environment: str, profile: str) -> dict | None:
    """The newest deployment of ``profile`` to ``environment`` (GetDeployment), or None."""
    items = sorted(appconfig.list_deployments(ApplicationId=application, EnvironmentId=environment).get("Items", ()),
                   key=lambda item: item.get("DeploymentNumber", 0), reverse=True)
    for item in items[:20]:  # shortcut: the newest 20 deployments of the environment; enough for one profile's head
        found = appconfig.get_deployment(ApplicationId=application, EnvironmentId=environment,
                                         DeploymentNumber=item["DeploymentNumber"])
        if found.get("ConfigurationProfileId") == profile:
            return found
    return None


def deployed_content(hop: Hop, check: str, appconfig, application: str, environment: str, profile: str):
    """(deployment, parsed content) of the newest deployment, failing the hop when it is not COMPLETE."""
    deployment = latest_deployment(appconfig, application, environment, profile)
    if deployment is None:
        hop.fail(check, f"no deployment of profile {profile} to environment {environment}", kind="not_found",
                 resource=profile)
        return None, None
    if not hop.expect(check, deployment.get("State") == "COMPLETE",
                      f"deployment {deployment['DeploymentNumber']} COMPLETE",
                      f"deployment {deployment['DeploymentNumber']} is {deployment.get('State')}", kind="not_deployed",
                      resource=profile):
        return deployment, None
    body = appconfig.get_hosted_configuration_version(ApplicationId=application, ConfigurationProfileId=profile,
                                                      VersionNumber=int(deployment["ConfigurationVersion"]))["Content"]
    return deployment, json.loads(body.read() if hasattr(body, "read") else body)


def _object_sha256(s3, bucket: str, key: str, version: str) -> str:
    body = s3.get_object(Bucket=bucket, Key=key, VersionId=version)["Body"]
    return hashlib.sha256(body.read()).hexdigest()


# --- stage control-delivery ------------------------------------------------------------------------------------------

def head_item(ctx: Context) -> dict:
    """The hub scope's head (control_bundles.ControlBundleHead as JSON), read once per run."""
    if "head" not in ctx.cache:
        table = ctx.output(ctx.stack("console"), "ConsoleStateTableName")
        item = ctx.live("dynamodb").get_item(TableName=table, ConsistentRead=True, Key={
            "pk": {"S": HEAD_KIND}, "sk": {"S": ctx.hub_scope()}}).get("Item")
        if not item:
            raise Unreadable(f"{table} has no head item (pk {HEAD_KIND}, sk {ctx.hub_scope()}): nothing was published")
        ctx.cache["head"] = json.loads(item["document"]["S"])
    return ctx.cache["head"]


def hop_publish(ctx: Context, hop: Hop) -> None:
    """Hop 1-publish: the head item and the signed, versioned S3 objects it pins."""
    head, console = head_item(ctx), ctx.stack("console")
    hop.ok("head-item", f"{head['scope_ref']} v{head['version']} {head['bundle_digest']}")
    bucket, s3 = ctx.output(console, "ControlBundleBucketName"), ctx.live("s3")
    versioning = s3.get_bucket_versioning(Bucket=bucket).get("Status")
    hop.expect("bucket-versioning", versioning == "Enabled", f"{bucket} versioning Enabled",
               f"{bucket} versioning is {versioning or 'off'}: a pinned version id proves nothing", resource=bucket)
    for name in ("envelope", "configuration", "catalog", "policies"):
        pin = head.get(name)
        if not pin:
            continue
        found = _object_sha256(s3, bucket, pin["key"], pin["version_id"])
        hop.expect(f"object:{name}", found == pin["sha256"], f"{pin['key']}@{pin['version_id']} sha256 matches",
                   f"{pin['key']}@{pin['version_id']} has sha256 {found}, the head pins {pin['sha256']}",
                   kind="digest", resource=s3_object_arn(ctx, bucket, pin["key"]))
        versions = [item for item in s3.list_object_versions(Bucket=bucket, Prefix=pin["key"]).get("Versions", ())
                    if item["Key"] == pin["key"]]
        hop.expect(f"create-only:{name}", len(versions) == 1, f"{pin['key']} has one version",
                   f"{pin['key']} has {len(versions)} versions: bundle objects are create-only", kind="overwritten",
                   resource=s3_object_arn(ctx, bucket, pin["key"]))
    signing = ctx.output(console, "ControlBundleSigningKeyArn")
    hop.expect("signing-key-owner", head.get("signing_key_arn") == signing, f"signed with {signing}",
               f"the head names signing key {head.get('signing_key_arn')}, the Console's is {signing}",
               resource=head.get("signing_key_arn", ""))
    key = ctx.live("kms").describe_key(KeyId=signing)["KeyMetadata"]
    hop.expect("signing-key", key.get("KeyState") == "Enabled" and key.get("KeyUsage") == "SIGN_VERIFY",
               "the signing key is Enabled, SIGN_VERIFY",
               f"the signing key is {key.get('KeyState')}, {key.get('KeyUsage')}", resource=signing)
    recorded = ctx.register.load().bundle_heads.get(head["scope_ref"])
    hop.expect("register-head", recorded is not None and recorded.version == head["version"],
               f"the register records v{head['version']}",
               f"the register records {('v' + str(recorded.version)) if recorded else 'no head'} for "
               f"{head['scope_ref']}, the table holds v{head['version']}; run live_state.py refresh",
               kind="stale_register")


def outbox_function(ctx: Context) -> str:
    """Return the physical name of the control-bundle outbox function."""
    return ctx.physical(ctx.stack("console"), "ControlBundleOutboxFunction")


def hop_stream(ctx: Context, hop: Hop) -> None:
    """Hop 2-stream: the state table stream to outbox mapping, its retries, destination and lag."""
    table = ctx.output(ctx.stack("console"), "ConsoleStateTableName")
    described = ctx.live("dynamodb").describe_table(TableName=table)["Table"]
    stream, view = described.get("LatestStreamArn"), (described.get("StreamSpecification") or {})
    if not hop.expect("table-stream", bool(stream) and view.get("StreamEnabled", True) is not False,
                      f"{table} streams {view.get('StreamViewType')}", f"{table} has no enabled stream",
                      kind="not_found", resource=table):
        return
    function = outbox_function(ctx)
    # S25: the stream maps to the outbox's `live` alias (console.yaml AutoPublishAlias), as every caller names it.
    # Before the one-time migration `up` creates the alias (GetAlias NotFound), the mapping is the unqualified one.
    alias = _tool("host").LIVE_ALIAS
    try:
        ctx.live("lambda").get_alias(FunctionName=function, Name=alias)
        target = f"{function}:{alias}"
    except Exception as error:  # noqa: BLE001 - only a missing alias means pre-migration; anything else re-raises
        if dp.error_kind(error) != "not_found":
            raise
        target = function
        hop.ok("alias", f"pre-migration: {function} has no {alias} alias yet; the next Console up creates it")
    mappings = [item for item in dp._pages(ctx.live("lambda"), "list_event_source_mappings", "EventSourceMappings",
                                           FunctionName=target) if item.get("EventSourceArn") == stream]
    if not hop.expect("mapping", len(mappings) == 1, f"one mapping {stream} -> {target}",
                      f"{len(mappings)} mappings from {stream} to {target}", kind="not_found", resource=stream):
        return
    mapping = mappings[0]
    hop.expect("mapping-enabled", mapping.get("State") == "Enabled", "Enabled",
               f"the mapping is {mapping.get('State')} ({mapping.get('StateTransitionReason', '')})",
               kind="disabled", resource=mapping.get("UUID", ""))
    patterns = [item.get("Pattern", "") for item in (mapping.get("FilterCriteria") or {}).get("Filters", ())]
    hop.expect("mapping-filter", any(HEAD_KIND in item for item in patterns), f"filtered to {HEAD_KIND}",
               f"the mapping's FilterCriteria {patterns} do not select {HEAD_KIND}", resource=mapping.get("UUID", ""))
    on_failure = ((mapping.get("DestinationConfig") or {}).get("OnFailure") or {}).get("Destination")
    hop.expect("mapping-poison", mapping.get("MaximumRetryAttempts", -1) != -1 and bool(on_failure),
               f"{mapping.get('MaximumRetryAttempts')} retries, then {on_failure}",
               f"MaximumRetryAttempts {mapping.get('MaximumRetryAttempts', -1)}, on-failure {on_failure or 'none'}: a "
               "poison record holds the shard; deploy console.yaml (HeadStream)", resource=mapping.get("UUID", ""))
    window = timedelta(minutes=ctx.settings("metrics_window_minutes"))
    points = ctx.live("cloudwatch").get_metric_statistics(
        Namespace="AWS/Lambda", MetricName="IteratorAge", Dimensions=[{"Name": "FunctionName", "Value": function}],
        StartTime=ctx.now - window, EndTime=ctx.now, Period=60, Statistics=["Maximum"]).get("Datapoints", ())
    age = max((point["Maximum"] for point in points), default=0) / 1000
    limit = ctx.settings("stuck_iterator_age_seconds")
    forever = " and MaximumRetryAttempts is -1: a poison record blocks the head forever; read the outbox logs" \
        if mapping.get("MaximumRetryAttempts") == -1 else ""
    hop.expect("shard", age <= limit, f"IteratorAge max {age:.0f} s in {window} (limit {limit} s)",
               f"IteratorAge reached {age:.0f} s (limit {limit} s): the shard is stuck{forever}", kind="stuck",
               resource=mapping.get("UUID", ""))


def hop_dead_letters(ctx: Context, hop: Hop) -> None:
    """DR25: the outbox dead-letter queue holds no record. Every finding, a failed read too (a stack without the
    queue yet), is in the report family OUTBOX_DEAD_LETTERS."""
    try:
        queue = ctx.physical(ctx.stack("console"), "ControlBundleOutboxDeadLetterQueue")  # the queue URL
        attributes = ctx.live("sqs").get_queue_attributes(QueueUrl=queue, AttributeNames=[
            "ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"])["Attributes"]
    except Unreadable as error:
        hop.fail("read", str(error), kind="not_found", family=OUTBOX_DEAD_LETTERS)
        return
    except Exception as error:  # noqa: BLE001 - typed, never swallowed
        hop.fail("read", dp._code(error), kind=dp.error_kind(error), family=OUTBOX_DEAD_LETTERS)
        return
    count = sum(int(attributes.get(name, 0)) for name in ("ApproximateNumberOfMessages",
                                                          "ApproximateNumberOfMessagesNotVisible"))
    hop.expect("empty", count == 0, f"{queue} is empty",
               f"{count} outbox record(s) in {queue}: the Gateway head may be stale; read them, then run host.py "
               f"rebuild-head --environment {ctx.config['environment']} (runbook np-live-batch-1.md "
               '"Rebuild the Gateway head")', kind="dead_letters", resource=queue, family=OUTBOX_DEAD_LETTERS)


def outbox_owners(ctx: Context) -> dict[str, str]:
    """Each outbox setting's single owner: the hub file, the register's stack outputs and parameters."""
    console, foundation = ctx.stack("console"), ctx.stack("gateway_foundation")
    return {
        "AIGP_CONTROL_HUB_SCOPE_REF": ctx.hub_scope(),
        "AIGP_CONSOLE_STATE_TABLE": ctx.output(console, "ConsoleStateTableName"),
        "AIGP_GATEWAY_APPCONFIG_APPLICATION": ctx.output(foundation, "GatewayControlApplicationId"),
        "AIGP_GATEWAY_HEAD_ENVIRONMENT": ctx.output(foundation, "GatewayHeadEnvironmentId"),
        "AIGP_GATEWAY_HEAD_PROFILE": ctx.output(foundation, "GatewayHeadProfileId"),
        "AIGP_HOOKUP_STATE_TABLE": ctx.parameter(console, "HookupApprovalTableName"),
        "AIGP_CONSOLE_MANIFEST_BUCKET": ctx.output(console, "ConsoleManifestBucketName"),
        **pin_owners(ctx),
    }


def pin_owners(ctx: Context) -> dict[str, str]:
    """The pin profile's names (platform_onboarding PREFIX + PIN_FIELDS): the foundation outputs own them."""
    foundation = ctx.stack("gateway_foundation")
    return {"AIGP_CONSOLE_ONBOARDING_CONFIGURATION_APPLICATION": ctx.output(foundation, "GatewayControlApplicationId"),
            "AIGP_CONSOLE_ONBOARDING_CONFIGURATION_ENVIRONMENT": ctx.output(
                foundation, "GatewayApprovedConfigurationEnvironmentId"),
            "AIGP_CONSOLE_ONBOARDING_CONFIGURATION_PROFILE": ctx.output(foundation,
                                                                        "GatewayApprovedConfigurationProfileId")}


def approved_pin(ctx: Context, hop: Hop) -> None:
    """DR24 A1: the deployed pin (newest deployment COMPLETE) equals the register's, and its object's SHA-256 matches."""
    owners = pin_owners(ctx)
    application, environment, profile = owners.values()
    _, content = deployed_content(hop, "pin", ctx.live("appconfig"), application, environment, profile)
    if content is None:
        return
    ctx.cache["pin"] = content
    try:
        recorded = ctx.register.require(f"artifacts.{_tool('live_state').APPROVED_CONFIGURATION}", max_age=None)
    except RuntimeError:  # live_state.Missing
        recorded = None
    served = (content.get("key"), content.get("version"), content.get("sha256"))
    hop.expect("pin-register", recorded is not None and (recorded.key, recorded.version_id, recorded.sha256) == served,
               f"the register records the served pin {served[0]}@{served[1]}",
               f"AppConfig serves {served[0]}@{served[1]}, the register records "
               f"{f'{recorded.key}@{recorded.version_id}' if recorded else 'no pin'}: run host.py approved-configuration",
               kind="stale_register", resource=profile)
    found = _object_sha256(ctx.live("s3"), content["bucket"], content["key"], content["version"])
    hop.expect("approved-configuration", found == content["sha256"], f"{content['key']}@{content['version']} sha256 matches",
               f"{content['key']}@{content['version']} has sha256 {found}, the pin names {content['sha256']}",
               kind="digest", resource=s3_object_arn(ctx, content["bucket"], content["key"]))


def pinned_object(ctx: Context) -> tuple[str, str, str]:
    """(bucket, key, version) of the served pin (hop 3 reads and checks it; another stage reads it here); not served
    COMPLETE fails the hop naming hop 3."""
    if "pin" not in ctx.cache:
        application, environment, profile = pin_owners(ctx).values()
        ctx.cache["pin"] = deployed_content(Hop("", ""), "pin", ctx.live("appconfig"), application, environment,
                                            profile)[1]
    pin = ctx.cache["pin"]
    if pin is None:
        raise Unreadable("the approved configuration pin is not deployed COMPLETE (hop 3-outbox-env)")
    return pin["bucket"], pin["key"], pin["version"]


def compare_env(hop: Hop, check: str, env: Mapping[str, str], owners: Mapping[str, str], resource: str) -> None:
    """Check that each environment setting equals its single owner's value."""
    drift = {name: (env.get(name), value) for name, value in owners.items() if env.get(name) != value}
    hop.expect(check, not drift, f"{len(owners)} settings equal their owners",
               "drift from the owner: " + "; ".join(f"{name}={found!r}, owner {value!r}"
                                                    for name, (found, value) in sorted(drift.items())),
               kind="drift", resource=resource)


def hop_outbox_env(ctx: Context, hop: Hop) -> None:
    """Hop 3-outbox-env: the outbox environment against its owners and the approved configuration pin."""
    console = ctx.stack("console")
    env = ctx.function_env(console, "ControlBundleOutboxFunction")
    template = ctx.planned[console][0] if console in ctx.planned else ctx.template(
        "apps/console/infra/templates/console.yaml")
    handler = template["Resources"]["ControlBundleOutboxFunction"]["Properties"]["Handler"]
    reads = _tool("handler_environment").reads(handler)
    missing = sorted(name for name in reads.names if not env.get(name)) + sorted(
        prefix for prefix in reads.prefixes if not any(name.startswith(prefix) or name == prefix.rstrip("_")
                                                       for name, value in env.items() if value))
    hop.expect("reads-set", not missing, f"{len(reads.names)} names and {len(reads.prefixes)} prefixes it reads are set",
               f"the outbox reads {missing} (directly or through a helper) and its environment leaves them empty",
               kind="missing_setting", resource=console)
    compare_env(hop, "owners", env, outbox_owners(ctx), console)
    approved_pin(ctx, hop)


def hop_pointer(ctx: Context, hop: Hop) -> None:
    """Hop 4-pointer: the AppConfig pointer profile's validators, deployment and content against the head."""
    head = head_item(ctx)
    env = (ctx.function(outbox_function(ctx)).get("Environment") or {}).get("Variables") or {}
    application, environment, profile = (env.get(f"AIGP_CONTROL_POINTER_{part}") for part in
                                         ("APPLICATION", "ENVIRONMENT", "PROFILE"))
    if not hop.expect("coordinates", all((application, environment, profile)),
                      f"{application}/{environment}/{profile}", "the outbox names no complete pointer profile",
                      kind="missing_setting"):
        return
    appconfig = ctx.live("appconfig")
    draft04(hop, "validators", appconfig, application, profile)
    _, content = deployed_content(hop, "deployment", appconfig, application, environment, profile)
    if content is not None:
        hop.expect("version", (content.get("version"), content.get("bundle_digest")) ==
                   (head["version"], head["bundle_digest"]), f"the pointer holds v{head['version']}",
                   f"the pointer holds v{content.get('version')} {content.get('bundle_digest')}, the head is "
                   f"v{head['version']} {head['bundle_digest']}", kind="behind", resource=profile)


def hop_gateway_head(ctx: Context, hop: Hop) -> None:
    """Hop 5-gateway-head: the Gateway head deployment is COMPLETE and enforces the head's digest."""
    head, foundation = head_item(ctx), ctx.stack("gateway_foundation")
    application = ctx.output(foundation, "GatewayControlApplicationId")
    environment, profile = ctx.output(foundation, "GatewayHeadEnvironmentId"), ctx.output(foundation,
                                                                                         "GatewayHeadProfileId")
    appconfig = ctx.live("appconfig")
    draft04(hop, "validators", appconfig, application, profile)
    deployment, content = deployed_content(hop, "deployment", appconfig, application, environment, profile)
    ctx.cache["gateway_head_deployment"], ctx.cache["gateway_head"] = deployment, content
    if content is not None:
        enforced = (content.get("enforced") or {}).get("bundle_digest")
        hop.expect("version", enforced == head["bundle_digest"], f"the Gateway head enforces {enforced}",
                   f"the Gateway head enforces {enforced}, the head is v{head['version']} {head['bundle_digest']}",
                   kind="behind", resource=profile)


def approved_configuration(ctx: Context, pinned: tuple[str, str, str] | None = None) -> dict:
    """The approved configuration at ``pinned`` (bucket, key, version; default the served pin), once a run."""
    pinned = pinned or pinned_object(ctx)
    cache = ctx.cache.setdefault("approved_configuration", {})
    if pinned not in cache:
        bucket, key, version = pinned
        cache[pinned] = json.loads(ctx.live("s3").get_object(Bucket=bucket, Key=key, VersionId=version)["Body"].read())
    return cache[pinned]


def approved_binding_clients(ctx: Context) -> dict[str, str]:
    """Binding ``client_ref`` -> approved Gateway client ID (the client ID itself, or its allocation's use case)."""
    clients = (approved_configuration(ctx).get("shared_gateway") or {}).get("clients") or ()
    return {ref: client["client_id"] for client in clients
            for ref in (client["client_id"], (client.get("allocation") or {}).get("use_case")) if ref}


def hop_binding(ctx: Context, hop: Hop) -> None:
    """Hop 8-binding: each hook-up binding document agrees with the deployed Gateway head."""
    table = ctx.parameter(ctx.stack("console"), "HookupApprovalTableName")
    profile = ctx.output(ctx.stack("gateway_foundation"), "GatewayHeadProfileId")
    clients = None
    for use_case, stage, _stack in use_case_stages(ctx):
        ref = f"gateway-binding:{use_case}:{stage}"  # hookup_flow.binding_ref, in the worker-documents partition
        item = ctx.live("dynamodb").get_item(TableName=table, ConsistentRead=True, Key={
            "pk": {"S": "worker-documents"}, "sk": {"S": ref}}).get("Item")
        if not item:
            hop.ok(ref, f"{table} has no {ref}: not hooked up")
            continue
        if ctx.cache.get("gateway_head") is None:
            raise Unreadable(f"the Gateway head {profile} is not deployed COMPLETE (hop 5-gateway-head)")
        clients = approved_binding_clients(ctx) if clients is None else clients
        attributes = json.loads(item["document"]["S"])["attributes"]
        client = clients.get(attributes["client_ref"])
        if client is None:
            hop.fail(ref, f"{table} {ref} names {attributes['client_ref']}, which no approved Gateway client carries",
                     kind="not_found", resource=table)
            continue
        found = ((ctx.cache["gateway_head"].get("clients") or {}).get(client) or {}).get("binding", "absent")
        hop.expect(ref, found == attributes["state"], f"{attributes['state']} in {table} and the Gateway head",
                   f"{table} {ref} is {attributes['state']}, the Gateway head {profile} has {client} {found}",
                   kind="drift", resource=profile)


def interceptor_versions(ctx: Context, enforced: dict, pinned: tuple[str, str, str] | None = None) -> dict[str, str]:
    """Each approved client's version N as the interceptors compute it: the approved configuration at ``pinned``
    (closed schema) and ``enforced``; empty when that configuration approves no shared Gateway."""
    from aigp_console_api.providers.aws.override_reader import EnforcedBundle
    from aigp_console_api.providers.aws.platform_onboarding import validate_configuration
    from aigp_console_api.providers.aws.shared_gateway import client_versions

    body = approved_configuration(ctx, pinned)
    if not body.get("shared_gateway"):
        return {}
    return client_versions(validate_configuration(body).shared_gateway, EnforcedBundle.model_validate(enforced))


def hop_versions(ctx: Context, hop: Hop) -> None:
    """Hop 9-versions: each approved client's version is one the deployed Gateway head holds."""
    profile = ctx.output(ctx.stack("gateway_foundation"), "GatewayHeadProfileId")
    head = ctx.cache.get("gateway_head")
    if head is None:
        raise Unreadable(f"the Gateway head {profile} is not deployed COMPLETE (hop 5-gateway-head)")
    pinned, pin = None, head.get("approved_configuration")
    if pin is not None:  # DR24 A5: the interceptors load the configuration this head names
        bucket, key, version = pinned_object(ctx)
        served = (key, version, ctx.cache["pin"]["sha256"])
        hop.expect("head-pin", (pin.get("key"), pin.get("version"), pin.get("sha256")) == served,
                   f"the Gateway head carries the served pin {key}@{version}",
                   f"the Gateway head {profile} carries {pin.get('key')}@{pin.get('version')}, AppConfig serves the "
                   f"pin {key}@{version}: the outbox has not rebuilt the head for the new pin (host.py "
                   "approved-configuration starts one rebuild)", kind="behind", resource=profile)
        pinned = (ctx.output(ctx.stack("console"), "ConsoleManifestBucketName"), pin.get("key"), pin.get("version"))
    computed = interceptor_versions(ctx, head.get("enforced") or {}, pinned)
    if not computed:
        hop.ok("clients", "the interceptors' approved configuration approves no Gateway client")
    for client, version in sorted(computed.items()):
        held = list(((head.get("clients") or {}).get(client) or {}).get("versions") or ())
        hop.expect(client, version in held,
                   f"the Gateway head holds the interceptors' {version} as {'N' if held[:1] == [version] else 'N-1'}",
                   f"the interceptors compute {version}, the Gateway head {profile} holds {held or 'no entry'}: every "
                   "call answers 409 client_version_mismatch. The outbox computes from its "
                   "approved configuration pin (hop 3-outbox-env); host.py approved-configuration deploys the pin "
                   "and starts one outbox rebuild",
                   kind="behind", resource=profile)


def hop_scopes(ctx: Context, hop: Hop) -> None:
    """The approved client's routing scope (the [approved_configuration] data file) is a Console scope record in the
    Console's one security domain, and every persona group whose role may pause it (execute:resilience, roles.json)
    is granted it (the use case's registry record): otherwise Pause and Restore answer 403 (np 2026-11-13 scope_denied)."""
    scope = json.loads((ROOT / ctx.config["approved_configuration"]["data"]).read_text())["client"]["scope_ref"]
    roles = json.loads((ROOT / "apps/console/infra/config/roles.json").read_text())["role_actions"]
    console = ctx.stack("console")
    domains = set(json.loads(ctx.parameter(console, "ProviderTenantMappingsJson")).values())
    table = ctx.output(console, "ConsoleStateTableName")
    # T8.5b: the use case's record (the registry) grants its routing scope, not a Console parameter.
    use_case = json.loads((ROOT / ctx.config["approved_configuration"]["data"]).read_text())["client"]["allocation"]["use_case"]
    found = ctx.live("dynamodb").get_item(TableName=table, ConsistentRead=True, Key={
        "pk": {"S": "use_cases"}, "sk": {"S": use_case.removeprefix("use-case:")}}).get("Item")
    record = json.loads(found["document"]["S"]) if found else {}
    granted = record.get("grants", {}).get("environment", []) if record.get("status") == "approved" else []
    for group in sorted(name for name, actions in roles.items() if "execute:resilience" in actions):
        hop.expect(f"grant:{group}", group in granted, f"{group} is granted {scope}",
                   f"{group} may pause (execute:resilience) but the {use_case} record grants its environment scopes "
                   f"to {granted}, not {group}", kind="denied", resource=scope)
    item = ctx.live("dynamodb").get_item(TableName=table, ConsistentRead=True, Key={
        "pk": {"S": "scopes"}, "sk": {"S": scope}}).get("Item")
    domain = json.loads(item["document"]["S"]).get("security_domain_ref") if item else None
    hop.expect(f"record:{scope}", item is not None and {domain} == domains, f"{table} holds {scope} in {domain}",
               f"{table} holds {'no ' + scope if item is None else scope + ' in ' + str(domain)}; the Console maps "
               f"{sorted(domains)}. Run probe_kit.py scopes", kind="not_found" if item is None else "mismatch",
               resource=table)


def interceptor_functions(ctx: Context) -> tuple[dict[str, dict], str]:
    """Every Lambda function of the interceptor stack's template, by logical ID (Reconcile included)."""
    stack = ctx.stack("gateway_interceptors")
    step = next(step for step in ctx.config["stack_steps"].values() if step["stack"] == stack)
    template = ctx.planned[stack][0] if stack in ctx.planned else ctx.template(step["template"])
    return {logical: body for logical, body in template["Resources"].items()
            if body["Type"] in {"AWS::Lambda::Function", "AWS::Serverless::Function"}}, step["template"]


def reader_staleness_bound() -> tuple[int, int]:
    """(default poll seconds, staleness bound seconds) the interceptors' AppConfig readers use (override_reader)."""
    from aigp_console_api.providers.aws import override_reader
    default = inspect.signature(override_reader.AppConfigDocumentReader.__init__).parameters["poll_interval_seconds"]
    return default.default, override_reader.STALENESS_BOUND_SECONDS


def hop_interceptors(ctx: Context, hop: Hop) -> None:
    """Hop 6-interceptors: interceptor settings, role grants and head-to-interceptor lag."""
    foundation, stack = ctx.stack("gateway_foundation"), ctx.stack("gateway_interceptors")
    owners = {
        "AIGP_GATEWAY_APPCONFIG_APPLICATION": ctx.output(foundation, "GatewayControlApplicationId"),
        "AIGP_GATEWAY_HEAD_ENVIRONMENT": ctx.output(foundation, "GatewayHeadEnvironmentId"),
        "AIGP_GATEWAY_HEAD_PROFILE": ctx.output(foundation, "GatewayHeadProfileId"),
        "AIGP_GATEWAY_OVERRIDES_ENVIRONMENT": ctx.output(foundation, "GatewayOverridesEnvironmentId"),
        "AIGP_GATEWAY_OVERRIDES_PROFILE": ctx.output(foundation, "GatewayOverridesProfileId"),
        **pin_owners(ctx),
    }
    functions, template_name = interceptor_functions(ctx)
    default_poll, bound = reader_staleness_bound()
    application = owners["AIGP_GATEWAY_APPCONFIG_APPLICATION"]
    profiles = [appconfig_arn(ctx, application, owners[f"AIGP_{kind}_ENVIRONMENT"], owners[f"AIGP_{kind}_PROFILE"])
                for kind in ("GATEWAY_HEAD", "GATEWAY_OVERRIDES", "CONSOLE_ONBOARDING_CONFIGURATION")]
    bucket, key, _version = pinned_object(ctx)
    approved = s3_object_arn(ctx, bucket, key)
    for logical, body in sorted(functions.items()):
        env = ctx.function_env(stack, logical)
        compare_env(hop, f"{logical}:env", env, owners, logical)
        grants = needs(role_id(template_name, body), [*profiles, approved])
        if not any(arn in grants for arn in profiles):
            hop.ok(f"{logical}:appconfig", "its catalog role reads no AppConfig profile (it never polls the head)")
            continue
        simulate(ctx, hop, f"{logical}:role", ctx.function(ctx.physical(stack, logical))["Role"], grants)
        poll = int(env.get("AIGP_GATEWAY_APPCONFIG_POLL_SECONDS") or default_poll)
        deployment = ctx.cache.get("gateway_head_deployment") or {}
        lag = poll + 60 * int(deployment.get("DeploymentDurationInMinutes") or 0)
        hop.expect(f"{logical}:freshness", lag <= bound,
                   f"a new head reaches it within {lag} s (poll {poll} s + deployment "
                   f"{deployment.get('DeploymentDurationInMinutes', 0)} min), bound {bound} s",
                   f"a new head reaches it only after {lag} s (poll {poll} s + deployment "
                   f"{deployment.get('DeploymentDurationInMinutes')} min of strategy "
                   f"{deployment.get('DeploymentStrategyId')}), past the readers' {bound} s staleness bound",
                   kind="stale", resource=deployment.get("DeploymentStrategyId", ""))


def hop_overrides(ctx: Context, hop: Hop) -> None:
    """Hop 7-overrides: the Console API and interceptors name one overrides profile the API can deploy."""
    console, foundation = ctx.stack("console"), ctx.stack("gateway_foundation")
    owners = {"AIGP_GATEWAY_APPCONFIG_APPLICATION": ctx.output(foundation, "GatewayControlApplicationId"),
              "AIGP_GATEWAY_OVERRIDES_ENVIRONMENT": ctx.output(foundation, "GatewayOverridesEnvironmentId"),
              "AIGP_GATEWAY_OVERRIDES_PROFILE": ctx.output(foundation, "GatewayOverridesProfileId")}
    env = ctx.function_env(console, "ConsoleApiFunction")
    compare_env(hop, "publisher-env", env, owners, "ConsoleApiFunction")
    strategy = env.get("AIGP_GATEWAY_OVERRIDES_STRATEGY")
    if not hop.expect("strategy", bool(strategy), f"strategy {strategy}", "the Console API names no overrides strategy",
                      kind="missing_setting"):
        return
    appconfig = ctx.live("appconfig")
    appconfig.get_deployment_strategy(DeploymentStrategyId=strategy)
    application, environment, profile = owners.values()
    draft04(hop, "validators", appconfig, application, profile)
    base = f"arn:{ctx.partition}:appconfig:{ctx.region}:{ctx.account}"
    role = ctx.function(ctx.physical(console, "ConsoleApiFunction"))["Role"]
    simulate(ctx, hop, "publisher-role", role, needs("console.ConsoleApiRole", [
        f"{base}:application/{application}/configurationprofile/{profile}",
        f"{base}:application/{application}/environment/{environment}", f"{base}:deploymentstrategy/{strategy}"]))


# --- stage agentcore-wiring ------------------------------------------------------------------------------------------

def gateway(ctx: Context) -> dict:
    """Return the np Gateway description (cached)."""
    if "gateway" not in ctx.cache:
        ctx.cache["gateway"] = ctx.live("bedrock-agentcore-control").get_gateway(
            gatewayIdentifier=ctx.output(ctx.stack("gateway_foundation"), "GatewayId"))
    return ctx.cache["gateway"]


def identity(ctx: Context, key: str) -> str:
    """Return an identity stack output."""
    return ctx.output(ctx.stack("identity"), key)


def resource_server_scopes(ctx: Context) -> set[str]:
    """Return the scopes of the shared pool's resource server."""
    identifier = ctx.config["identity_stack"]["ResourceServerIdentifier"]
    server = ctx.live("cognito-idp").describe_resource_server(UserPoolId=ctx.pool_id(), Identifier=identifier)
    return {f"{identifier}/{item['ScopeName']}" for item in server["ResourceServer"].get("Scopes", ())}


def hop_gateway_inbound(ctx: Context, hop: Hop) -> None:
    """Hop gateway-inbound: the Gateway's JWT authorizer, admitted clients, scopes and persona groups."""
    found = gateway(ctx)
    hop.expect("status", found.get("status") == "READY", "READY", f"the Gateway is {found.get('status')}: "
               f"{found.get('statusReasons')}", kind="not_ready", resource=found.get("gatewayArn", ""))
    jwt = (found.get("authorizerConfiguration") or {}).get("customJWTAuthorizer") or {}
    issuer = identity(ctx, "Issuer")
    hop.expect("authorizer", found.get("authorizerType") == "CUSTOM_JWT" and ctx.pool_id() in issuer
               and jwt.get("discoveryUrl") == f"{issuer}/.well-known/openid-configuration",
               f"CUSTOM_JWT on {issuer}", f"{found.get('authorizerType')} on {jwt.get('discoveryUrl')}, the shared "
               f"pool's issuer is {issuer}", resource=found.get("gatewayArn", ""))
    # T10.9 (decision Z3): admission is issuer, scope and token_use = access, no client list; Cedar authorizes per client.
    allowed = set(jwt.get("allowedScopes") or ())
    access = {"inboundTokenClaimName": "token_use", "inboundTokenClaimValueType": "STRING", "authorizingClaimMatchValue": {
        "claimMatchOperator": "EQUALS", "claimMatchValue": {"matchValueString": "access"}}}
    hop.expect("admission", not jwt.get("allowedClients") and bool(allowed) and access in (jwt.get("customClaims") or ()),
               f"scopes {sorted(allowed)} with token_use = access, no client list",
               f"allowedClients {jwt.get('allowedClients')}, allowedScopes {sorted(allowed)}, customClaims "
               f"{jwt.get('customClaims')}: run np-gw-foundation-final (T10.9)", resource=found.get("gatewayArn", ""))
    _pool_clients_registered(ctx, hop, allowed)
    scopes = resource_server_scopes(ctx)
    required = {ctx.config["identity"]["RequiredOAuthScope"], *allowed}
    hop.expect("scopes", required <= scopes, f"{sorted(required)} are pool scopes",
               f"{sorted(required - scopes)} are not scopes of the pool resource server ({sorted(scopes)})",
               resource=ctx.config["identity_stack"]["ResourceServerIdentifier"])
    groups = {item["GroupName"] for item in dp._pages(ctx.live("cognito-idp"), "list_groups", "Groups",
                                                        UserPoolId=ctx.pool_id())}
    personas = set(json.loads(ctx.config["identity"]["GroupScopeMappingsJson"]))
    hop.expect("persona-groups", personas <= groups, f"{len(personas)} persona groups exist",
               f"persona groups {sorted(personas - groups)} are not in the pool", kind="not_found")


def _pool_clients_registered(ctx: Context, hop: Hop, admitted: set[str]) -> None:
    """T10.9: every pool client holding a scope the Gateway admits is the Console client or an approved registry
    record's gateway client; Cognito has no IAM condition on the scopes a new client gets, so any other is a finding."""
    cognito, table = ctx.live("cognito-idp"), ctx.output(ctx.stack("console"), "ConsoleStateTableName")
    registered = {identity(ctx, "ClientId")}
    for item in dp._pages(ctx.live("dynamodb"), "query", "Items", TableName=table, ConsistentRead=True,
                          KeyConditionExpression="pk = :kind", ExpressionAttributeValues={":kind": {"S": "use_cases"}}):
        record = json.loads(item["document"]["S"])
        source = record["use_case"].get("gateway_client_from_ssm") if record["status"] == "approved" else None
        if source:  # a stack/output name, as the rate limit reads it (host.use_case_rate_limit)
            registered.add(ctx.output(*source.split("/", 1)))
    for listed in dp._pages(cognito, "list_user_pool_clients", "UserPoolClients", UserPoolId=ctx.pool_id()):
        client = cognito.describe_user_pool_client(UserPoolId=ctx.pool_id(), ClientId=listed["ClientId"])["UserPoolClient"]
        held = admitted & set(client.get("AllowedOAuthScopes") or ())
        if held:
            hop.expect(f"pool-client:{client['ClientId']}", client["ClientId"] in registered,
                       f"{client.get('ClientName')} holds {sorted(held)} and is registered",
                       f"{client.get('ClientName')} holds {sorted(held)} but no approved use-case record or the Console "
                       f"names it: a Control finding (remove the scope or register the client)",
                       kind="unregistered_client", resource=client["ClientId"])


def use_case_stages(ctx: Context) -> Iterable[tuple[str, str, str]]:
    """(use case, stage, stage stack) for every use case's hub CD stage (live_state.stage_stacks)."""
    live_state = _tool("live_state")
    for use_case in ctx.config["teardown"]["use_cases"]:
        for stage, stack in live_state.stage_stacks(ctx.config, use_case).items():
            yield use_case, stage, stack


def runtime(ctx: Context, arn: str) -> dict:
    """Return an AgentCore Runtime description by ARN (cached)."""
    key = ("runtime", arn)
    if key not in ctx.cache:
        ctx.cache[key] = ctx.live("bedrock-agentcore-control").get_agent_runtime(agentRuntimeId=arn.rsplit("/", 1)[1])
    return ctx.cache[key]


def hop_runtime_inbound(ctx: Context, hop: Hop) -> None:
    """Hop runtime-inbound: each stage Runtime is READY and admits only the Gateway runtime client."""
    issuer, client = identity(ctx, "Issuer"), identity(ctx, "GatewayRuntimeClientId")
    scope = identity(ctx, "GatewayRuntimeScope")
    for _, stage, stack in use_case_stages(ctx):
        if not ctx.deployed(stack):
            hop.ok(f"{stage}:deployed", f"{stack} is not deployed; skipped")
            continue
        arn = ctx.output(stack, "RuntimeArn")
        found = runtime(ctx, arn)
        hop.expect(f"{stage}:status", found.get("status") == "READY", "READY", f"{arn} is {found.get('status')}",
                   kind="not_ready", resource=arn)
        jwt = (found.get("authorizerConfiguration") or {}).get("customJWTAuthorizer") or {}
        hop.expect(f"{stage}:authorizer", jwt.get("discoveryUrl") == f"{issuer}/.well-known/openid-configuration"
                   and set(jwt.get("allowedClients") or ()) == {client} and set(jwt.get("allowedScopes") or ()) == {scope},
                   f"CUSTOM_JWT {issuer}, allowedClients [{client}], allowedScopes [{scope}]",
                   f"discoveryUrl {jwt.get('discoveryUrl')}, allowedClients {jwt.get('allowedClients')}, allowedScopes "
                   f"{jwt.get('allowedScopes')}; the owner (identity stack) says {issuer}, [{client}] and [{scope}]",
                   resource=arn)
        allowed = ((found.get("requestHeaderConfiguration") or {}).get("requestHeaderAllowlist"))
        hop.expect(f"{stage}:envelope", not lacks_envelope(allowed), "the request header allowlist holds the envelope",
                   f"requestHeaderConfiguration.requestHeaderAllowlist {allowed} lacks {', '.join(ENVELOPE_HEADERS)}",
                   resource=arn)


def lacks_envelope(headers: Any) -> bool:
    """True unless ``headers`` names every ENVELOPE_HEADERS entry (HTTP names are case-insensitive)."""
    names = {item.lower() for item in headers if isinstance(item, str)} if isinstance(headers, list) else set()
    return not {item.lower() for item in ENVELOPE_HEADERS} <= names


def pascal(value: Any) -> Any:
    """The API's camelCase shape in CloudFormation's PascalCase: what the IAM module's run_time_permissions read."""
    if isinstance(value, dict):
        return {key[:1].upper() + key[1:]: pascal(item) for key, item in value.items()}
    return [pascal(item) for item in value] if isinstance(value, list) else value


def _lambda_policy_names(policy: dict, gateway_arn: str) -> bool:
    for statement in dp._statements(policy):
        principal = (statement.get("Principal") or {}).get("Service") if isinstance(statement.get("Principal"),
                                                                                    dict) else None
        conditions = json.dumps(statement.get("Condition") or {})
        if principal == "bedrock-agentcore.amazonaws.com" and statement.get("Effect") == "Allow":
            arns = re.findall(r'"AWS:SourceArn":\s*"([^"]+)"', conditions, flags=re.IGNORECASE)
            if any(fnmatch.fnmatchcase(gateway_arn, arn) for arn in arns):
                return True
    return False


def _invoke_policy(ctx: Context, hop: Hop, check: str, function_arn: str, gateway_arn: str) -> None:
    try:
        policy = json.loads(ctx.live("lambda").get_policy(FunctionName=function_arn)["Policy"])
    except Exception as error:  # noqa: BLE001 - a function without a resource policy is a NotFound
        if dp.error_kind(error) != "not_found":
            raise
        policy = None
    same_account = function_arn.split(":")[4] == ctx.account
    if policy is None:
        hop.expect(check, same_account, "no resource policy; same account, the Gateway role's identity policy decides",
                   f"{function_arn} is in another account and has no resource policy for {gateway_arn}",
                   kind="denied", resource=function_arn)
        return
    names = _lambda_policy_names(policy, gateway_arn)
    hop.expect(check, names or same_account, "its resource policy lets this Gateway invoke it" if names else
               "its resource policy names no Gateway; same account, the Gateway role's identity policy decides",
               f"its resource policy lets bedrock-agentcore invoke it only from another SourceArn, not {gateway_arn}",
               kind="denied", resource=function_arn)


def _runtime_endpoint(ctx: Context, hop: Hop, check: str, arn: str, qualifier: str | None) -> None:
    found = runtime(ctx, arn)
    hop.expect(f"{check}:runtime", found.get("status") == "READY", f"{arn} READY", f"{arn} is {found.get('status')}",
               kind="not_ready", resource=arn)
    endpoint = ctx.live("bedrock-agentcore-control").get_agent_runtime_endpoint(
        agentRuntimeId=arn.rsplit("/", 1)[1], endpointName=qualifier or "DEFAULT")
    hop.expect(f"{check}:endpoint", endpoint.get("status") == "READY", f"endpoint {endpoint.get('name')} READY",
               f"endpoint {endpoint.get('name')} is {endpoint.get('status')} {endpoint.get('failureReason', '')}",
               kind="not_ready", resource=endpoint.get("agentRuntimeEndpointArn", arn))


def gateway_targets(ctx: Context) -> list[dict]:
    """Return every target of the np Gateway, all pages (cached)."""
    if "targets" not in ctx.cache:
        control, gateway_id = ctx.live("bedrock-agentcore-control"), gateway(ctx)["gatewayId"]
        items, token = [], None
        while True:
            page = control.list_gateway_targets(gatewayIdentifier=gateway_id, **({"nextToken": token} if token else {}))
            items += page.get("items", ())
            token = page.get("nextToken")
            if not token:
                break
        ctx.cache["targets"] = [control.get_gateway_target(gatewayIdentifier=gateway_id, targetId=item["targetId"])
                                for item in items]
    return ctx.cache["targets"]


def hop_gateway_targets(ctx: Context, hop: Hop) -> None:
    """Hop gateway-targets: each target, its Lambda, Runtime or model, and the Gateway role grants."""
    found = gateway(ctx)
    gateway_arn, role = found["gatewayArn"], found["roleArn"]
    targets = gateway_targets(ctx)
    hop.ok("targets", f"{len(targets)} targets on {found.get('name')}")
    resources, models = [], set()
    for target in targets:
        name, configuration = target.get("name", target["targetId"]), target.get("targetConfiguration") or {}
        hop.expect(f"{name}:status", target.get("status") == "READY", "READY", f"{name} is {target.get('status')}: "
                   f"{target.get('statusReasons')}", kind="not_ready", resource=target["targetId"])
        function_arn = ((configuration.get("mcp") or {}).get("lambda") or {}).get("lambdaArn")
        if function_arn:
            ctx.live("lambda").get_function_configuration(FunctionName=function_arn)  # function + qualifier exist
            hop.ok(f"{name}:function", f"{function_arn} exists")
            _invoke_policy(ctx, hop, f"{name}:invoke-policy", function_arn, gateway_arn)
        agent_runtime = (configuration.get("http") or {}).get("agentcoreRuntime")
        if agent_runtime:
            _runtime_endpoint(ctx, hop, name, agent_runtime["arn"], agent_runtime.get("qualifier"))
            protocol = (runtime(ctx, agent_runtime["arn"]).get("protocolConfiguration") or {}).get("serverProtocol")
            hop.expect(f"{name}:schema", not runtime_target_schema_missing(pascal(agent_runtime), protocol),
                       f"{protocol} Runtime target has the schema its protocol needs",
                       f"{name} routes to a {protocol or 'HTTP'} Runtime without a schema ({RUNTIME_SCHEMA_DOC})",
                       kind="runtime_target_schema_missing", resource=target["targetId"])
            allowed = (target.get("metadataConfiguration") or {}).get("allowedRequestHeaders")
            hop.expect(f"{name}:envelope", not lacks_envelope(allowed), "the target forwards the envelope headers",
                       f"metadataConfiguration.allowedRequestHeaders {allowed} lacks {', '.join(ENVELOPE_HEADERS)}",
                       resource=target["targetId"])
        properties = {"GatewayIdentifier": found["gatewayId"], "TargetConfiguration": pascal(configuration),
                      "CredentialProviderConfigurations": pascal(target.get("credentialProviderConfigurations") or [])}
        models |= {value for value in _values(properties, "TargetConfiguration.Inference.Provider.Operations.*.Models.*"
                                              ".Model") if isinstance(value, str)}
        resources.append(dp._Resource(name, dp.GATEWAY_TARGET, properties, target["targetId"], None,
                                      "live GetGatewayTarget", ("read",), {}))
    failures = dp.gateway_role_failures(ctx.live, resources, account=ctx.account, region=ctx.region,
                                        partition=ctx.partition)
    for item in failures:
        hop.fail("gateway-role", item.message, kind=item.kind, role=item.role or role, action=item.action,
                 resource=item.resource)
    if not failures:
        hop.ok("gateway-role", f"the Gateway role may call every target ({len(resources)}) on its run-time ARNs")
    for item in dp.model_failures(ctx.live, sorted(models)):
        hop.fail("model-access", item.message, kind=item.kind, action=item.action, resource=item.resource)
    for model in sorted(models):
        profile = ctx.live("bedrock").get_inference_profile(inferenceProfileIdentifier=model)
        foundation_models = [item["modelArn"] for item in profile.get("models") or ()]
        if foundation_models:  # a call through a profile authorizes each model with the profile ARN as context
            simulate(ctx, hop, "foundation-models", role, needs(GATEWAY_ROLE_ID, foundation_models), context=[{
                "ContextKeyName": "bedrock:InferenceProfileArn", "ContextKeyValues": [profile["inferenceProfileArn"]],
                "ContextKeyType": "string"}])


def _values(properties: Any, path: str) -> list[Any]:
    found = [properties]
    for part in path.split("."):
        found = [item for node in found for item in (
            (node if isinstance(node, list) else list(node.values()) if isinstance(node, dict) else [])
            if part == "*" else ([node[part]] if isinstance(node, dict) and part in node else []))]
    return found


def repins(ctx: Context, name: str) -> bool:
    """The np.toml step ``name`` deploys the Gateway (the foundation stack) with the interceptor stack's alias ARNs."""
    step, source = ctx.config["stack_steps"].get(name) or {}, ctx.stack("gateway_interceptors") + "/"
    return step.get("stack") == ctx.stack("gateway_foundation") and any(
        str(value).startswith(source) and str(value).endswith("InterceptorArn")
        for value in (step.get("from_outputs") or {}).values())


def hop_interceptor_versions(ctx: Context, hop: Hop) -> None:
    """Hop interceptor-versions: the pinned interceptor versions exist and the Gateway role can invoke them."""
    found, stack = gateway(ctx), ctx.stack("gateway_interceptors")
    pinned = {((item.get("interceptor") or {}).get("lambda") or {}).get("arn")
              for item in found.get("interceptorConfigurations") or ()} - {None}
    owners = {ctx.output(stack, "RequestInterceptorArn"), ctx.output(stack, "ResponseInterceptorArn")}
    repin = next((name for name in ctx.pending if repins(ctx, name)), None)
    if pinned != owners and repin:
        hop.ok("pinned", f"not applicable yet: the Gateway pins {sorted(pinned)}; {repin}, still to apply in this "
                         f"deploy chain, repins {stack}'s {sorted(owners)}")
    else:
        hop.expect("pinned", pinned == owners, f"{sorted(pinned)}",
                   f"the Gateway pins {sorted(pinned)}, {stack} publishes {sorted(owners)}; run np-gw-foundation-final",
                   kind="drift", resource=found.get("gatewayArn", ""))
    for arn in sorted(pinned):
        ctx.live("lambda").get_function_configuration(FunctionName=arn)
        hop.ok(f"{arn.rsplit(':', 2)[-2]}:exists", f"{arn} exists")
        _invoke_policy(ctx, hop, f"{arn.rsplit(':', 2)[-2]}:invoke-policy", arn, found["gatewayArn"])
    if pinned:
        simulate(ctx, hop, "gateway-role", found["roleArn"], needs(GATEWAY_ROLE_ID, sorted(pinned)))


CONSOLE_TEMPLATE = "apps/console/infra/templates/console.yaml"


def code_stacks(ctx: Context) -> dict[str, tuple[str, str]]:
    """stack -> (template path, artifact): the Console stack (console-lambda) and every np.toml step coded from an
    artifact (host.artifact_coded: gateway-interceptors, hookup-task)."""
    host = _tool("host")  # the artifact rules are host.py's (roll-artifact, verify_artifact_code); defined once
    found = {ctx.stack("console"): (CONSOLE_TEMPLATE, host.CONSOLE_ARTIFACT)}
    for step in ctx.config["stack_steps"].values():
        if artifact := host.artifact_coded(step):
            found[step["stack"]] = (step["template"], artifact)
    return found


def _code_matches(hop: Hop, check: str, name: str, found: dict, artifact: str, record) -> None:
    expected = _tool("live_state").hex_to_code_sha256(record.sha256)
    hop.expect(check, found.get("CodeSha256") == expected, f"CodeSha256 {expected} is artifacts.{artifact}",
               f"{name} runs CodeSha256 {found.get('CodeSha256')}, the register's artifacts.{artifact} is {expected} "
               f"({record.key}); run host.py roll-artifact", kind="drift", resource=found.get("FunctionArn", name))


def hop_console_siblings(ctx: Context, hop: Hop) -> None:
    """#821 (np, 12 Dec): Console `up` records every component artifact of the bundle it deploys (host.deploy) but
    rolls only the Console stack. Every other artifact-coded stack (np-hookup, np-test-call, np-provisioning,
    np-gateway-operator: hookup-task; the interceptors) must run the CodeSha256 that `up` just recorded, else it runs
    the previous Console code (its validators reject what the new Console writes). Each stale stack names its fix."""
    host, environment = _tool("host"), ctx.config["environment"]
    steps = {step["stack"]: name for name, step in ctx.config["stack_steps"].items() if host.artifact_coded(step)}
    for stack, (template, artifact) in sorted(code_stacks(ctx).items()):
        if stack == ctx.stack("console"):
            continue  # hop deployed-code (agentcore-wiring) checks the Console's own functions
        if not ctx.deployed(stack):
            hop.ok(stack, f"{stack} is not deployed: no code to compare")
            continue
        record = ctx._register(f"artifacts.{artifact}")
        expected = _tool("live_state").hex_to_code_sha256(record.sha256)
        found = {logical: ctx.function(ctx.physical(stack, logical)).get("CodeSha256")
                 for logical in sorted(host.artifact_functions(ctx.template(template)))}
        stale = {logical: sha for logical, sha in found.items() if sha != expected}
        hop.expect(stack, not stale, f"{sorted(found)} run artifacts.{artifact} {expected}",
                   f"{stack} {sorted(stale)} run CodeSha256 {sorted(set(stale.values()))}, not the candidate's "
                   f"artifacts.{artifact} {expected} ({record.key}, from {record.source_revision or 'unrecorded'}); "
                   f"run host.py roll-artifact --environment {environment} (all stale stacks) or host.py stack-step "
                   f"--environment {environment} --step {steps[stack]}", kind="stale", resource=stack,
                   family=CONSOLE_SIBLINGS)


def sdk_candidate(ctx: Context, hop: Hop, record) -> None:
    """The deployed bundle's signed SDK candidate has the SDK sources of the revision the artifacts were built from
    (build_bundle.require_fresh_sdk_candidate, #427: the 2026-11-13 stale-candidate incident)."""
    bundle = ROOT / ctx.config["live_runner"]["doctor"]["bundle"]
    try:
        manifest = json.loads((bundle / "bundle.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        hop.fail("sdk-candidate", f"no readable {bundle / 'bundle.json'}: cannot confirm the deployed SDK",
                 kind="not_found")
        return
    if not hop.expect("bundle", manifest.get("lambda_sha256") == record.sha256 and bool(record.source_revision),
                      f"the local bundle is the deployed one ({record.sha256[:12]})",
                      f"the local bundle has console-lambda {str(manifest.get('lambda_sha256'))[:12]}, the register "
                      f"{record.sha256[:12]} from {record.source_revision or 'an unrecorded revision'}: cannot "
                      "confirm the deployed SDK candidate", kind="not_found"):
        return
    build_bundle = _tool("build_bundle")
    candidate = bundle / build_bundle.SIGNED_MANIFEST
    if not candidate.is_file():
        hop.ok("sdk-candidate", f"published SDK release {manifest.get('sdk_version')} (no signed candidate)")
        return
    try:
        sdk = build_bundle.require_fresh_sdk_candidate(candidate, root=ROOT, revision=record.source_revision)
    except build_bundle.StaleSdkCandidate as stale:
        hop.fail("sdk-candidate", f"artifacts built from {record.source_revision[:12]}: {stale}", kind="stale")
        return
    hop.ok("sdk-candidate", f"SDK candidate {sdk[:12]} has the SDK sources of {record.source_revision[:12]}")


def hop_deployed_code(ctx: Context, hop: Hop) -> None:
    """DR20 point 4: every artifact-coded Lambda (Console API, worker, outbox, claims; the four interceptors and the
    versions the Gateway pins; the hook-up TaskFunction) runs the CodeSha256 of its register artifacts.<name>, and
    the deployed bundle's SDK candidate is fresh for the revision they were built from."""
    records = {}
    for stack, (template, artifact) in sorted(code_stacks(ctx).items()):
        if not ctx.deployed(stack):
            hop.ok(f"{stack}:deployed", f"{stack} is not deployed: no code to compare")
            continue
        record = records[artifact] = ctx._register(f"artifacts.{artifact}")
        for logical in sorted(_tool("host").artifact_functions(ctx.template(template))):
            name = ctx.physical(stack, logical)
            _code_matches(hop, logical, name, ctx.function(name), artifact, record)
        if stack == ctx.stack("gateway_interceptors"):
            for arn in sorted({((item.get("interceptor") or {}).get("lambda") or {}).get("arn")
                               for item in gateway(ctx).get("interceptorConfigurations") or ()} - {None}):
                # The qualified ARN reads that published version's code: the one the Gateway invokes.
                _code_matches(hop, arn.rsplit(":", 2)[-2] + ":" + arn.rsplit(":", 1)[-1], arn, ctx.function(arn),
                              artifact, record)
    if "console-lambda" in records:
        sdk_candidate(ctx, hop, records["console-lambda"])


def _key_policy(ctx: Context, key: str) -> str:
    return ctx.live("kms").get_key_policy(KeyId=key, PolicyName="default")["Policy"]


def hop_runtime_outbound(ctx: Context, hop: Hop) -> None:
    """Hop runtime-outbound: per stage, Token Vault, workload identity, Memory, KB, Guardrail and grants."""
    control, cognito = ctx.live("bedrock-agentcore-control"), ctx.live("cognito-idp")
    provider_name, scope = identity(ctx, "AgentCredentialProviderName"), identity(ctx, "AgentGatewayScope")
    agent = cognito.describe_user_pool_client(UserPoolId=ctx.pool_id(),
                                              ClientId=identity(ctx, "AgentClientId"))["UserPoolClient"]
    allowed = set(((gateway(ctx).get("authorizerConfiguration") or {}).get("customJWTAuthorizer") or {})
                  .get("allowedScopes") or ())
    hop.expect("m2m-client", "client_credentials" in (agent.get("AllowedOAuthFlows") or ())
               and scope in (agent.get("AllowedOAuthScopes") or ()) and (not allowed or scope in allowed),
               f"{agent['ClientId']} client_credentials with {scope}",
               f"{agent['ClientId']} flows {agent.get('AllowedOAuthFlows')}, scopes {agent.get('AllowedOAuthScopes')}; "
               f"the Gateway requires {sorted(allowed) or scope}", resource=agent["ClientId"])
    provider = control.get_oauth2_credential_provider(name=provider_name)
    hop.expect("token-vault", provider.get("status", "READY") == "READY", f"provider {provider_name} READY",
               f"provider {provider_name} is {provider.get('status')} {provider.get('failureReason', '')}",
               kind="not_ready", resource=provider.get("credentialProviderArn", provider_name))
    secret = (provider.get("clientSecretArn") or {}).get("secretArn")
    base = f"arn:{ctx.partition}:bedrock-agentcore:{ctx.region}:{ctx.account}"
    provider_arn = f"{base}:token-vault/default/oauth2credentialprovider/{provider_name}"
    interceptors, template_name = interceptor_functions(ctx)
    # the interceptor roles that apply Guardrails: their catalog role acts on a Guardrail, their matrix row on the key
    guardrail_roles = {ctx.function(ctx.physical(ctx.stack("gateway_interceptors"), logical))["Role"]:
                       role_id(template_name, body) for logical, body in sorted(interceptors.items())}
    for _, stage, stack in use_case_stages(ctx):
        if not ctx.deployed(stack):
            hop.ok(f"{stage}:deployed", f"{stack} is not deployed; skipped")
            continue
        role, key = ctx.output(stack, "RuntimeRoleArn"), ctx.output(stack, "UseCaseKeyArn")
        workload = (runtime(ctx, ctx.output(stack, "RuntimeArn")).get("workloadIdentityDetails") or {}).get(
            "workloadIdentityArn")
        if hop.expect(f"{stage}:workload-identity", bool(workload), f"{workload}", "the Runtime has no workload identity",
                      kind="not_found"):
            control.get_workload_identity(name=workload.rsplit("/", 1)[1])
        memory = control.get_memory(memoryId=ctx.output(stack, "MemoryId"))["memory"]
        hop.expect(f"{stage}:memory", memory.get("status") == "ACTIVE" and memory.get("encryptionKeyArn") == key,
                   f"{memory['arn']} ACTIVE on the use-case key",
                   f"{memory['arn']} is {memory.get('status')}, key {memory.get('encryptionKeyArn')} (owner {key})",
                   kind="not_ready", resource=memory["arn"])
        simulate(ctx, hop, f"{stage}:runtime-role", role,
                 needs(RUNTIME_ROLE_ID, [arn for arn in (provider_arn, workload, secret, memory["arn"]) if arn]))
        policy = _key_policy(ctx, key)
        simulate(ctx, hop, f"{stage}:runtime-key", role, {key: key_operations(RUNTIME_ROLE_ID.rsplit(".", 1)[1])},
                 key_policy=policy)
        base_kb = ctx.live("bedrock-agent").get_knowledge_base(knowledgeBaseId=ctx.output(stack, "KnowledgeBaseId"))
        kb = base_kb["knowledgeBase"]
        hop.expect(f"{stage}:knowledge-base", kb.get("status") == "ACTIVE", f"{kb.get('knowledgeBaseArn')} ACTIVE",
                   f"{kb.get('knowledgeBaseArn')} is {kb.get('status')}", kind="not_ready",
                   resource=kb.get("knowledgeBaseArn", ""))
        guardrail_id = ctx.output(stack, "GuardrailId")
        guardrail = ctx.live("bedrock").get_guardrail(guardrailIdentifier=guardrail_id)
        hop.expect(f"{stage}:guardrail", guardrail.get("status") == "READY" and guardrail.get("kmsKeyArn") == key,
                   f"{guardrail_id} READY on the use-case key",
                   f"{guardrail_id} is {guardrail.get('status')}, key {guardrail.get('kmsKeyArn')} (owner {key})",
                   kind="not_ready", resource=guardrail.get("guardrailArn", guardrail_id))
        grants_found = dp._pages(ctx.live("kms"), "list_grants", "Grants", KeyId=key)
        hop.expect(f"{stage}:guardrail-grant", any(str(item.get("Name", "")).endswith(guardrail_id)
                                                   for item in grants_found),
                   f"the key holds the Guardrail's grant ({len(grants_found)} grants)",
                   f"the key holds no grant named for Guardrail {guardrail_id}", kind="key_policy", resource=key)
        via = [{"ContextKeyName": "kms:ViaService", "ContextKeyValues": [f"bedrock.{ctx.region}.amazonaws.com"],
                "ContextKeyType": "string"}]
        for interceptor_role, catalog_id in sorted(guardrail_roles.items()):
            grants = needs(catalog_id, [guardrail["guardrailArn"]])
            if not grants:
                continue  # this interceptor applies no Guardrail
            simulate(ctx, hop, f"{stage}:guardrail-apply", interceptor_role, grants)
            simulate(ctx, hop, f"{stage}:guardrail-key", interceptor_role,
                     {key: key_operations(catalog_id.rsplit(".", 1)[1])}, key_policy=policy, context=via)


def hop_policy_engine(ctx: Context, hop: Hop) -> None:
    """Hop policy-engine: the Gateway's policy engine and mode match the Console's, then enforce readiness."""
    console, foundation = ctx.stack("console"), ctx.stack("gateway_foundation")
    # hosted_settings.py: the API fills AIGP_POLICY_ENGINE from the stack's agents parameter unless its env sets it
    published = ctx.function_env(console, "ConsoleApiFunction").get("AIGP_POLICY_ENGINE") or json.loads(
        ctx.live("ssm").get_parameter(Name=ctx.physical(console, "AigpAgentsSettings"))["Parameter"]["Value"]).get(
        "AIGP_POLICY_ENGINE", "")
    mode, _, engine = str(published).strip().partition(" ")
    configured = gateway(ctx).get("policyEngineConfiguration") or {}
    owner = ctx.output(foundation, "PolicyEngineArn")
    hop.expect("engine", configured.get("arn") == engine == owner and configured.get("mode") == mode,
               f"{mode} {engine}", f"the Gateway runs {configured.get('mode')} {configured.get('arn')}, the Console "
               f"publishes {mode or 'no mode'} {engine or 'no engine'}, the foundation's engine is {owner}",
               resource=owner)
    # DR35: the 7-day log scans only when asked (host.py agentcore-wiring, use_case_kit) or the mode switches.
    switches = any(str(values.get("PolicyEngineMode", configured.get("mode"))) != configured.get("mode")
                   for _, values in ctx.planned.values())
    full = ctx.readiness or switches
    enforce_readiness(ctx, hop, owner, enforce=configured.get("mode") == "ENFORCE", observed=full)
    if not full:
        return
    # The policy session reaches the engine: no AuthorizeAction span ends in error over the readiness window.
    since = ctx.now - timedelta(days=ctx.settings("enforce_readiness_days"))
    errors = [span for span in _log_messages(ctx, SPANS_LOG_GROUP, int(since.timestamp() * 1000), '"AuthorizeAction"')
              if "AuthorizeAction" in str(span.get("name", "")) and (span.get("status") or {}).get("code") == "ERROR"]
    hop.expect("session-propagated", not errors, f"0 AuthorizeAction spans in error since {since:%Y-%m-%d}",
               f"{len(errors)} AuthorizeAction spans in error since {since:%Y-%m-%d}: the policy session or its context "
               f"did not reach the engine", resource=owner)


SPANS_LOG_GROUP = "aws/spans"  # CloudWatch Transaction Search: the Gateway's spans as structured logs
POLICY_METRICS = "AWS/Bedrock-AgentCore"  # policy-test-a-policy.html "Observe LOG_ONLY results"


def enforced_permits(ctx: Context, engine_arn: str) -> list[Mapping]:
    """The engine's permits that decide today: lifecycle status ACTIVE *and* enforcementMode ACTIVE. A LOG_ONLY
    policy is evaluated but never enforced (policy-test-a-policy.html), so under ENFORCE it permits nothing."""
    return [policy for policy in engine_policies(ctx, engine_arn) if policy.get("status") == "ACTIVE"
            and policy.get("enforcementMode") == "ACTIVE" and cedar_statement(policy).lstrip().startswith("permit")]


def permit_covers(statement: str, action: str, principal: str | None = None) -> bool:
    """Does this permit name ``action`` (exactly, or as its target's action group ``action in
    AgentCore::Action::"<target>"``, policy-scope.html) and, when ``principal`` is given, admit it? A bare target
    name (an HTTP span names no operation) matches any ``<target>___`` action. A permit with no ``when`` admits every
    principal; one matching a ``client_id`` claim tag is taken to admit the observed one (shortcut: the decision
    record names only the token's sub, not its tags; the DenyDecisions{Mode=LOG_ONLY} = 0 rule catches a wrong one)."""
    target = action.split("___", 1)[0]
    names = (f'AgentCore::Action::"{target}"', f'AgentCore::Action::"{action}"' if "___" in action
             else f'AgentCore::Action::"{target}___')
    if not any(name in statement for name in names):
        return False
    if principal is None or not re.search(r"\bwhen\s*\{", statement):
        return True
    return f'principal.id == "{principal}"' in statement or 'principal.getTag("client_id")' in statement


def _log_messages(ctx: Context, group: str, start_ms: int, pattern: str) -> list[dict]:
    logs = ctx.live("logs")
    return [json.loads(event["message"]) for event in dp._pages(logs, "filter_log_events", "events",
                                                                logGroupName=group, startTime=start_ms,
                                                                filterPattern=pattern)
            if str(event.get("message", "")).startswith("{")]


def observed_calls(ctx: Context, since: datetime) -> tuple[set[tuple[str, str]], list[str]]:
    """({(principal, action)}, unmatched request IDs) of every Gateway request the engine decided since ``since``:
    the APPLICATION_LOGS decision record (``body.policy.principal.entityId``) joined on ``request_id`` with the
    request's span in aws/spans (``AgentCore.Gateway.InvokeTool`` ``tool.name``; an HTTP span's
    ``aws.agentcore.gateway.resolved_target_name``). A decision with no span naming its action is unmatched, never
    guessed."""
    foundation, start = ctx.stack("gateway_foundation"), int(since.timestamp() * 1000)
    decisions = {}
    for record in _log_messages(ctx, ctx.physical(foundation, "GatewayLogGroup"), start, '"policyEngineArn"'):
        principal = (((record.get("body") or {}).get("policy") or {}).get("principal") or {}).get("entityId")
        if record.get("request_id") and principal:
            decisions[record["request_id"]] = principal
    actions = {}
    for span in _log_messages(ctx, SPANS_LOG_GROUP, start, f'"{ctx.output(foundation, "GatewayId")}"'):
        attributes = span.get("attributes") or {}
        action = attributes.get("tool.name") if span.get("name") == "AgentCore.Gateway.InvokeTool" else \
            attributes.get("aws.agentcore.gateway.resolved_target_name")
        if attributes.get("aws.request.id") in decisions and action:
            actions[attributes["aws.request.id"]] = action
    return ({(decisions[request], actions[request]) for request in decisions if request in actions},
            sorted(set(decisions) - set(actions)))


def _metric_sum(ctx: Context, name: str, dimensions: Mapping[str, str], since: datetime) -> float:
    points = ctx.live("cloudwatch").get_metric_statistics(
        Namespace=POLICY_METRICS, MetricName=name, StartTime=since, EndTime=ctx.now, Period=3600,
        Dimensions=[{"Name": key, "Value": value} for key, value in dimensions.items()], Statistics=["Sum"])
    return sum(point.get("Sum", 0) for point in points.get("Datapoints", ()))


def enforce_readiness(ctx: Context, hop: Hop, engine_arn: str, *, enforce: bool, observed: bool = True) -> None:
    """ENFORCE readiness (always family enforce_readiness; preflight-modes.yaml blocks it when the target edition's
    PolicyEngineMode is ENFORCE). Ready when (1) every Gateway target and (2) every principal x action observed in
    the window (``enforce_readiness_days``) has a permit with status and enforcementMode ACTIVE, and (3) the shadow
    signal is quiet: DenyDecisions{Mode=LOG_ONLY} and LogOnlyDecisionFlips sum to 0 since the window start or the
    last permit change, whichever is later. No observed traffic is not ready (unknown stays unknown).
    ``observed`` False (a deploy that keeps the mode, DR35): (1) only; the log scan and metrics are skipped."""
    def expect(check, ok, passed, failed, **extra):
        hop.expect(check, ok, passed, failed, family=ENFORCE_READINESS, **extra)

    refused = "every call is refused" if enforce else "every call would be refused under ENFORCE"
    statements = [cedar_statement(policy) for policy in enforced_permits(ctx, engine_arn)]
    for target in gateway_targets(ctx):
        name = target.get("name", target["targetId"])
        expect(f"permit:{name}", any(permit_covers(text, name) for text in statements),
               "an ACTIVE, enforced permit names it",
               f"no permit with status and enforcementMode ACTIVE names an action of target {name}: {refused}",
               kind="denied", resource=target["targetId"])
    if not observed:
        return
    since = ctx.now - timedelta(days=ctx.settings("enforce_readiness_days"))
    pairs, unmatched = observed_calls(ctx, since)
    expect("observed", bool(pairs) and not unmatched, f"{len(pairs)} principal x action pairs since {since:%Y-%m-%d}",
           f"{len(pairs)} pairs observed since {since:%Y-%m-%d}, {len(unmatched)} decisions with no span naming the "
           f"action{' (' + ', '.join(unmatched[:5]) + ')' if unmatched else ''}: readiness is unknown",
           kind="unknown")
    for principal, action in sorted(pairs):
        expect(f"observed:{principal}:{action}", any(permit_covers(text, action, principal) for text in statements),
               "an ACTIVE, enforced permit admits it",
               f"{principal} called {action} and no permit with status and enforcementMode ACTIVE admits it: {refused}",
               kind="denied", resource=engine_arn)
    changed = [policy.get("updatedAt") for policy in enforced_permits(ctx, engine_arn)]
    start = max([since, *(item for item in changed if isinstance(item, datetime))])
    engine_id = engine_arn.rsplit("/", 1)[1]
    for metric, dimensions in (("DenyDecisions", {"OperationName": "AuthorizeAction", "Mode": "LOG_ONLY",
                                                  "PolicyEngine": engine_id}),
                               ("LogOnlyDecisionFlips", {"OperationName": "AuthorizeAction",
                                                         "PolicyEngine": engine_id}),
                               # An evaluation that errored (a temporal policy with no session) is a denial
                               # under ENFORCE, not a quiet shadow.
                               ("LogOnlyEvalIncomplete", {"OperationName": "AuthorizeAction",
                                                          "PolicyEngine": engine_id})):
        total = _metric_sum(ctx, metric, dimensions, start)
        label = metric + "{" + ",".join(f"{key}={value}" for key, value in dimensions.items()) + "}"
        expect(f"shadow:{metric}", total == 0, f"{label} sum 0 since {start:%Y-%m-%dT%H:%M}Z",
               f"{label} sum {total:g} since {start:%Y-%m-%dT%H:%M}Z: the shadow decisions still deny calls",
               kind="denied", resource=engine_arn)


def engine_policies(ctx: Context, engine_arn: str) -> list[dict]:
    """Every policy on the engine (GetPolicy of each ListPolicies page), once a run."""
    if "policies" not in ctx.cache:
        control, engine_id = ctx.live("bedrock-agentcore-control"), engine_arn.rsplit("/", 1)[1]
        items = dp._pages(control, "list_policies", "policies", policyEngineId=engine_id)  # every nextToken page
        ctx.cache["policies"] = [control.get_policy(policyEngineId=engine_id, policyId=item["policyId"])
                                 for item in items]
    return ctx.cache["policies"]


def cedar_statement(policy: Mapping) -> str:
    """Return a policy's Cedar statement text, or an empty string."""
    return str(((policy.get("definition") or {}).get("cedar") or {}).get("statement") or "")


DOCUMENTED_PATHS = Path(__file__).resolve().parents[1] / "iam-catalog" / "documented-call-paths.yaml"


def documented_needs(path_id: str, arns: Iterable[str]) -> dict[str, list[str]]:
    """ARN -> the actions the AWS page of documented path ``path_id`` names that act on it: what the live role must
    be allowed, independent of what the catalog lists (a catalog gap then fails here, not as a live 403)."""
    paths = {item["id"]: item for item in _yaml(DOCUMENTED_PATHS).get("paths") or ()}
    if path_id not in paths:
        raise Unreadable(f"documented-call-paths.yaml has no path {path_id}")
    resource_types = _tool("resource_types")
    actions = sorted({action for group in paths[path_id]["actions"].values() for action in group})
    found = {arn: [action for action in actions if action.split(":", 1)[0] == arn.split(":", 3)[2]
                   and resource_types.resource_types(action) and resource_types.applies(action, arn)] for arn in arns}
    return {arn: names for arn, names in found.items() if names}


# The live function of each catalog role a documented path names: (register stack role, logical function ID). The
# Gateway execution role is read from the Gateway, the live-check role from np.toml; a role not here (the hook-up
# roles) is documented only.
ROLE_FUNCTIONS = {"console.ConsoleApiRole": ("console", "ConsoleApiFunction"),
                  "console.ControlBundleOutboxRole": ("console", "ControlBundleOutboxFunction"),
                  **{f"shared-interceptors.{name}Role": ("gateway_interceptors", f"{name}Function")
                     for name in ("Request", "Response", "Reconcile", "Observation")}}


def documented_role_arn(ctx: Context, role_id: str) -> str | None:
    """Return the live ARN for a documented role ID, or None when it is not known here."""
    if role_id == GATEWAY_ROLE_ID:
        return gateway(ctx)["roleArn"]
    if role_id == LIVE_CHECK_ROLE_ID:  # the role this preflight runs as (np.toml [live_runner])
        return f"arn:{ctx.partition}:iam::{ctx.account}:role/{ctx.config['live_runner']['live_check_role']}"
    if role_id not in ROLE_FUNCTIONS:
        return None
    stack, logical = ROLE_FUNCTIONS[role_id]
    return ctx.function(ctx.physical(ctx.stack(stack), logical))["Role"]


def documented_arn(ctx: Context, template: str) -> str:
    """A documented path's resource template with its placeholders filled from the register and the live pin."""
    def fill(match: re.Match) -> str:
        name = match.group(1)
        if name in ("partition", "region", "account"):
            return getattr(ctx, name)
        if name == "pool":
            return ctx.pool_id()
        if name == "pin":
            bucket, key, _version = pinned_object(ctx)
            return s3_object_arn(ctx, bucket, key)
        kind, _, ref = name.partition(":")
        role, _, key = ref.partition(".")
        if kind not in ("output", "param") or not key:
            raise Unreadable(f"documented-call-paths.yaml: unknown placeholder {{{name}}}")
        return (ctx.output if kind == "output" else ctx.parameter)(ctx.stack(role), key)
    return re.sub(r"\{([^}]+)\}", fill, template)


def hop_documented_paths(ctx: Context, hop: Hop) -> None:
    """DR31: every path of documented-call-paths.yaml, simulated against each live role it names on the ARNs its
    ``resources`` list, so an AWS-documented action (service-side checks included) the role lacks fails here, not as
    a live 403. A path with no live role or no ARN is reported as documented only; an unreadable ARN fails."""
    for path in _yaml(DOCUMENTED_PATHS).get("paths") or ():
        try:
            arns = [documented_arn(ctx, item) for items in (path.get("resources") or {}).values() for item in items]
        except Unreadable as error:
            hop.fail(path["id"], str(error), kind="not_found")
            continue
        for role_id in [path["role"], *path.get("also_roles", ())]:
            check = f"{path['id']}:{role_id.rsplit('.', 1)[1]}"
            role = documented_role_arn(ctx, role_id)
            grants = documented_needs(path["id"], arns) if role else {}
            if not grants:
                hop.ok(check, "documented only: " + ("no live ARN on this path" if role else
                                                     f"no register stack role names {role_id}'s function"))
                continue
            simulate(ctx, hop, check, role, grants, logical=role_id.rsplit(".", 1)[1])


def hop_client_permits(ctx: Context, hop: Hop) -> None:
    """Every tool and Runtime route an approved client identity may call has its permit (policy_routes.client_tool_permits over the
    interceptors' approved configuration) on the Gateway's engine, ACTIVE and enforced: the engine denies by
    default, so a missing one is logged as denied now and refuses every call under ENFORCE (np 2026-11-13)."""
    from aigp_console_api.policy_routes import client_tool_permits

    owner = ctx.output(ctx.stack("gateway_foundation"), "PolicyEngineArn")
    expected, skipped = client_tool_permits(approved_configuration(ctx),
                                            [target.get("name", target["targetId"]) for target in gateway_targets(ctx)])
    for tool in skipped:
        hop.fail(f"target:{tool}", f"approved route {tool} has no Gateway target: no permit can name it",
                 kind="not_found", resource=gateway(ctx)["gatewayArn"])
    if not expected:
        hop.ok("tools", "the approved configuration gives no client a route with a Gateway target")
        return
    found = {cedar_statement(policy): (policy.get("status"), policy.get("enforcementMode"))
             for policy in engine_policies(ctx, owner)}
    for permit in expected:
        state = found.get(permit.statement)
        hop.expect(f"permit:{permit.name}", state == ("ACTIVE", "ACTIVE"), "ACTIVE and enforced",
                   f"the engine holds it {'nowhere' if state is None else 'as ' + ', '.join(map(str, state))}: run probe_kit.py "
                   "client-permits, then activate it after its shadow test", kind="denied", resource=owner)


HOPS: dict[str, tuple[tuple[str, Callable[[Context, Hop], None]], ...]] = {
    "control-delivery": (("1-publish", hop_publish), ("2-stream", hop_stream), ("3-outbox-env", hop_outbox_env),
                         ("4-pointer", hop_pointer), ("5-gateway-head", hop_gateway_head),
                         ("6-interceptors", hop_interceptors), ("7-overrides", hop_overrides),
                         ("8-binding", hop_binding), ("9-versions", hop_versions), ("10-scopes", hop_scopes),
                         ("11-dead-letters", hop_dead_letters), ("12-console-siblings", hop_console_siblings)),
    "agentcore-wiring": (("gateway-inbound", hop_gateway_inbound), ("runtime-inbound", hop_runtime_inbound),
                         ("gateway-targets", hop_gateway_targets), ("interceptor-versions", hop_interceptor_versions),
                         ("runtime-outbound", hop_runtime_outbound), ("policy-engine", hop_policy_engine),
                         ("client-permits", hop_client_permits), ("documented-paths", hop_documented_paths),
                         ("deployed-code", hop_deployed_code)),
}
# The register stack roles each stage reads: a step deploying one of them runs the stage in its preflight and verify.
READS = {"control-delivery": ("console", "gateway_foundation", "gateway_interceptors"),
         "agentcore-wiring": ("identity", "gateway_foundation", "gateway_interceptors", "gateway_execution_role")}


# DR35: a change set of only these types changes deployed code, versions, aliases, their permissions and triggers, or SSM
# values; its preflight runs CODE_HOPS. Any other type (or an unknown one) runs every hop (fail closed).
CODE_TYPES = frozenset({"AWS::Lambda::Function", "AWS::Lambda::Version", "AWS::Lambda::Alias", "AWS::Lambda::Permission",
                        "AWS::Lambda::EventSourceMapping", "AWS::Events::Rule", "AWS::SSM::Parameter"})
CODE_HOPS = frozenset({"2-stream", "3-outbox-env", "6-interceptors", "7-overrides",  # env, role and trigger hops
                       "gateway-targets", "interceptor-versions", "deployed-code", "12-console-siblings"})


def hops(stage: str, ctx: Context) -> tuple[tuple[str, Callable[[Context, Hop], None]], ...]:
    """The hops of ``stage`` this run checks: CODE_HOPS for a code-only change set, else every hop."""
    if ctx.changed is not None and ctx.changed <= CODE_TYPES:
        return tuple(item for item in HOPS[stage] if item[0] in CODE_HOPS)
    return HOPS[stage]


def report_only(stage: str, family_modes: Mapping[str, str]) -> bool:
    """Every family a finding of ``stage`` can route to reports (preflight-modes.yaml): it can block nothing."""
    families = {STAGES[stage], *((ENFORCE_READINESS,) if stage == "agentcore-wiring"
                                 else (OUTBOX_DEAD_LETTERS, CONSOLE_SIBLINGS))}
    return all(family_modes.get(family, "block") == "report" for family in families)


# Hops that read what another hop of the run leaves in ctx.cache (the Gateway head 5-gateway-head deploys): they run
# after the others. Every other hop reads only through getters that fetch on a miss, so they run at once.
AFTER = {"6-interceptors": "5-gateway-head", "8-binding": "5-gateway-head", "9-versions": "5-gateway-head"}
HOP_WORKERS = 6  # read-only hops of one stage at once (each AWS client is shared; Live creates them under a lock)


def run_hop(stage: str, ctx: Context, name: str, check: Callable[[Context, Hop], None]) -> Hop:
    """Run one hop; an unreadable input becomes a failing finding, an ARN mismatch is raised."""
    hop = Hop(stage, name)
    try:
        check(ctx, hop)
    except dp.ArnMismatch:
        raise  # a programming error, never a finding
    except Unreadable as error:
        hop.fail("read", str(error), kind="not_found")
    except PermissionError as error:  # the read-only guard
        hop.fail("read", str(error), kind="unknown")
    except Exception as error:  # noqa: BLE001 - typed, never swallowed
        hop.fail("read", dp._code(error), kind=dp.error_kind(error))
    return hop


def run(stage: str, ctx: Context) -> list[Finding]:
    """Every hop of ``stage`` (``hops``); a hop that cannot read what it needs fails, naming it. Never stops at the
    first. Independent hops run concurrently (AFTER ones once the rest finished); findings keep the hop order."""
    selected = hops(stage, ctx)
    done: dict[str, Hop] = {}
    with _tool("live_runner").timed(f"{stage} ({len(selected)} hops)"), \
            ThreadPoolExecutor(max_workers=HOP_WORKERS, thread_name_prefix="hop") as pool:
        for wave in ([item for item in selected if item[0] not in AFTER], [item for item in selected if item[0] in AFTER]):
            for hop in pool.map(lambda item: run_hop(stage, ctx, *item), wave):
                done[hop.hop] = hop
    return [finding for name, _check in selected for finding in done[name].found]


def stages_for(config: dict, stack: str) -> list[str]:
    """Return the stages that read the given stack."""
    return [stage for stage, roles in READS.items() if stack in {config["stacks"][role] for role in roles}]


def report(findings: Iterable[Finding], family_modes: Mapping[str, str] | None = None, stream=None) -> list[str]:
    """Print every finding; return the hops that fail in a block-mode family ("<stage> hop <hop>"). A report-mode
    family (preflight-modes.yaml) prints REPORT and fails nothing until it is calibrated."""
    family_modes = dp.modes() if family_modes is None else family_modes
    failing = []
    for item in findings:
        mode = dp.mode_of(item.kind, item.family or STAGES[item.stage], family_modes)
        print(item.line(mode), file=stream or sys.stdout)
        if not item.ok and mode == "block" and f"{item.stage} hop {item.hop}" not in failing:
            failing.append(f"{item.stage} hop {item.hop}")
    return failing


def target_edition(ctx: Context) -> dict[str, str]:
    """The edition values preflight-modes.yaml ``block_when`` reads. PolicyEngineMode: the planned
    gateway_foundation value when this step plans it (the stack step takes it from the bundle's edition), else the
    Gateway's live association; unreadable: ENFORCE. HardeningMode: the deployed Console's parameter (the edition's
    hardening profile); unreadable: production. Both fail closed."""
    try:
        hardening = str(ctx.parameter(ctx.stack("console"), "HardeningMode"))
    except Exception:  # noqa: BLE001 - an unknown hardening mode blocks
        hardening = "production"
    foundation = ctx.stack("gateway_foundation")
    planned = ctx.planned.get(foundation, ({}, {}))[1]
    if "PolicyEngineMode" in planned:
        return {"PolicyEngineMode": str(planned["PolicyEngineMode"]), "HardeningMode": hardening}
    try:
        return {"PolicyEngineMode": (gateway(ctx).get("policyEngineConfiguration") or {})["mode"],
                "HardeningMode": hardening}
    except Exception:  # noqa: BLE001 - an unknown target mode blocks the readiness gaps
        return {"PolicyEngineMode": "ENFORCE", "HardeningMode": hardening}


def family_modes(ctx: Context) -> dict[str, str]:
    """Return the block or report mode per check family for the target edition."""
    return dp.modes(edition=target_edition(ctx))


def merge(result, findings: Iterable[Finding], family_modes: Mapping[str, str] | None = None):
    """The deploy preflight result with the stage's failures routed by preflight-modes.yaml (report or block)."""
    family_modes = dp.modes() if family_modes is None else family_modes
    findings = list(findings)
    blocking, reports = dp.route([item.failure() for item in findings if not item.ok], family_modes)
    stages = sorted({STAGES[item.stage] for item in findings})
    return replace(result, checks=(*result.checks, *stages), failures=(*result.failures, *blocking),
                   reports=(*result.reports, *reports))


def register_paths(config: dict, stage: str) -> list[str]:
    """The register values a stage reads before any AWS call (the live_runner doctor checks them locally)."""
    stacks = config["stacks"]
    console, foundation, interceptors = stacks["console"], stacks["gateway_foundation"], stacks["gateway_interceptors"]
    if stage == "control-delivery":
        return [*(f"stacks.{console}.outputs.{key}" for key in ("ConsoleStateTableName", "ControlBundleBucketName",
                                                               "ControlBundleSigningKeyArn", "ConsoleManifestBucketName")),
                f"stacks.{console}.parameters.HookupApprovalTableName",
                *(f"stacks.{foundation}.outputs.{key}" for key in (
                    "GatewayControlApplicationId", "GatewayHeadEnvironmentId", "GatewayHeadProfileId",
                    "GatewayOverridesEnvironmentId", "GatewayOverridesProfileId",
                    "GatewayApprovedConfigurationEnvironmentId", "GatewayApprovedConfigurationProfileId")),
                f"artifacts.{_tool('live_state').APPROVED_CONFIGURATION}"]
    identity_stack = stacks["identity"]
    return [_tool("live_state").SHARED_POOL_ID, f"stacks.{foundation}.outputs.GatewayId",
            f"stacks.{foundation}.outputs.PolicyEngineArn",
            *(f"stacks.{identity_stack}.outputs.{key}" for key in ("Issuer", "ClientId", "AgentClientId",
                                                                   "AgentCredentialProviderName", "AgentGatewayScope",
                                                                   "GatewayRuntimeClientId", "GatewayRuntimeScope")),
            *(f"stacks.{interceptors}.outputs.{key}" for key in ("RequestInterceptorArn", "ResponseInterceptorArn"))]


def doctor(config: dict, stage: str, register) -> tuple[bool, str]:
    """Local: the register holds every ID the stage reads (fix: live_state.py refresh)."""
    missing = []
    for path in register_paths(config, stage):
        try:
            register.require(path, max_age=None)
        except RuntimeError:  # live_state.LiveStateError (Missing), from whichever copy of live_state built it
            missing.append(path)
    environment = config["environment"]
    return (not missing, f"the register holds the {len(register_paths(config, stage))} IDs {stage} reads" if not missing
            else f"the register lacks {missing}; run live_state.py refresh --environment {environment}")
