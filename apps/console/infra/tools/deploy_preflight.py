"""Deploy readiness, layers 2 and 3 (deploy-readiness proposal, owner-approved 2026-11-11).

Layer 2 (offline, before any change set): the template's ``Rules`` (all-or-none parameter groups) hold for
the resolved parameters, and every resource type has a resource-requirements entry (its permissions: the IAM
and KMS modules, read through tools/permissions.py).
Layer 3 (live, read-only, as aigp-np-live-check, before execute): the deploying role is *sufficient*, not just
safe — ``iam:SimulatePrincipalPolicy`` on the real role ARN with real resource ARNs, the module's context
entries and the role's attached permissions boundary; a KMS key's policy goes in as the resource policy.
Each Gateway target the change set creates or changes is also simulated as the Gateway's own execution role (read
live with GetGateway): the IAM module's run_time_permissions for the target's kind and outbound credential type, on
the real ARNs (the function a Lambda target names, the Runtime, the routed profiles, the Gateway). Every simulated
ARN brings the ARNs of the other resource types its action requires (tools/resource_types.py), simulated too.
Then Service Quotas and Lambda concurrency headroom, model access and an inference profile in the Region,
referenced roles and SSM names exist, fixed names are free, and the role's live policy has not drifted
from the IAM catalog.

Every failure is a typed :class:`Failure` that names the role, action, resource and the catalog line it came
from. :class:`PreflightResult` has a content digest; host.py binds it into the approval digest, so a change
set approved on another (or a failing, or a missing) preflight is refused.
"""
from __future__ import annotations

import collections
import fnmatch
import functools
import hashlib
import importlib.util
import json
import re
import sys
import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Protocol

import yaml

ROOT = Path(__file__).resolve().parents[4]
IAM_CATALOG = ROOT / "apps/console/infra/iam-catalog/aigp-iam.yaml"
HARNESS_REQUIREMENTS = ROOT / "blueprints/delivery/iam/manifests/harness-permissions.yaml"
IAM_DEPLOY_TIME = "blueprints/delivery/iam/manifests/deploy-time/"  # catalog lines of deploy-time actions
KEY_ACTIONS_LINE = "apps/console/infra/kms-access-matrix/references/resource-type-key-actions.yaml"
# FilterLogEvents reads log events only (the ENFORCE readiness decisions and spans, wiring_preflight.py).
READ_ONLY = re.compile(r"^((Describe|List|Get|Simulate|Lookup)[A-Z]|FilterLogEvents$)")
MODES = ROOT / "apps/console/infra/iam-catalog/preflight-modes.yaml"
EXCEPTIONS = ROOT / "apps/console/infra/iam-catalog/resource-type-exceptions.yaml"
CALIBRATION_DAYS = 7
LAMBDA_UNRESERVED_FLOOR = 100  # Lambda keeps 100 unreserved units (configuration-concurrency.html)
SIMULATE_BATCH = 50


# --- the requirements port (tools/permissions.py: the IAM and KMS modules' permissions, resource-requirements' facts)

class RequirementsPort(Protocol):
    """``get`` raises FileNotFoundError for a type without a resource-requirements file (its non-IAM facts);
    ``deploy_actions`` returns the IAM actions of ``handlers`` from the IAM module (registry + overlay),
    ``scope="key"`` the KMS module's key actions on the type's key_property."""

    def get(self, resource_type: str) -> Any:  # .key_property .fixed_names
        """Return the non-IAM requirements entry for a resource type."""

    def deploy_actions(self, resource_type: str, handlers: Iterable[str] = ..., *, scope: str | None = None) -> set[str]:
        """Return the IAM (or, with scope="key", KMS key) actions the handlers need for the type."""
        ...


class RequirementsUnavailable(RuntimeError):
    """The permissions reader is not installed: every deploy is refused (fail closed)."""


def default_requirements() -> RequirementsPort:
    """tools/permissions.py itself satisfies the port (it reads permissions only from the IAM and KMS modules);
    without it nothing is proven."""
    path = Path(__file__).with_name("permissions.py")
    if not path.is_file():
        raise RequirementsUnavailable("tools/permissions.py (the IAM and KMS modules' reader) is not "
                                      "installed; no preflight can prove the deploying role sufficient")
    spec = importlib.util.spec_from_file_location("aigp_console_permissions", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


_LOAD_LOCK = threading.RLock()  # wiring hops run on threads: never hand out a half-executed module


def _resource_types():
    """tools/resource_types.py: every resource type an action requires (the IAM module's service-reference slice)."""
    with _LOAD_LOCK:
        module = sys.modules.get("aigp_resource_types")
        if module is None or not hasattr(module, "applies"):
            # Cached only once fully executed (np 2026-12-09: a round thread got a module without ``applies``).
            spec = importlib.util.spec_from_file_location("aigp_resource_types",
                                                          Path(__file__).with_name("resource_types.py"))
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            sys.modules[spec.name] = module
        return module


def entry(requirements: RequirementsPort, resource_type: str) -> Any | None:
    """Return the resource-requirements entry for a type, or None when the catalog has none."""
    try:
        return requirements.get(resource_type)
    except FileNotFoundError:
        return None


# ARN format and name property by type, for the simulation's real resource ARNs and the fixed-name check
# (identifier=True: the name is the Cloud Control primary identifier).
# shortcut: kept here until the resource-requirements entries carry an ARN format; move it there then.
@dataclass(frozen=True)
class ArnFormat:
    """How to build a resource type's ARN from its name property for the role checks."""
    arn: str
    name_property: str | None = None
    identifier: bool = False
    parent: bool = False  # the ARN is the parent's (name_property names it): the resource's Ref is not that name


PHYSICAL = "AIGP::PhysicalIds"  # env key: logical id -> physical id of the resources the stack already has
GENERATED_NAMES = {"AWS::IAM::Role", "AWS::Lambda::Function", "AWS::DynamoDB::Table", "AWS::S3::Bucket"}
# An action the registry lists for a handler but CloudFormation calls only when the template leaves this property
# out (np run 2026-11-11: the role's boundary denies removing a boundary, so it is never called while one is set).
# shortcut: kept here until the resource-requirements entries say which property an action depends on.
CALLED_ONLY_WITHOUT = {("AWS::IAM::Role", "iam:DeleteRolePermissionsBoundary"): "PermissionsBoundary"}
# ... and actions it calls only when the template sets the property (a policy attaches to the principals it names).
CALLED_ONLY_WITH = {(kind, f"iam:{verb}{principal}Policy"): f"{principal}s" for kind in
                    ("AWS::IAM::Policy", "AWS::IAM::ManagedPolicy") for principal in ("Group", "User", "Role")
                    for verb in ("Put", "Delete", "Attach", "Detach")} | {
    # The Lambda create handler lists these; it calls each only when the template sets the property. A SAM
    # function takes the same property names (np 2026-12-10: VPC and mount-target reads blocked a VPC-less function).
    (kind, action): prop for kind in ("AWS::Lambda::Function", "AWS::Serverless::Function") for action, prop in (
        ("ec2:DescribeSecurityGroups", "VpcConfig"),
        ("ec2:DescribeSubnets", "VpcConfig"),
        ("ec2:DescribeVpcs", "VpcConfig"),
        ("elasticfilesystem:DescribeMountTargets", "FileSystemConfigs"),
        ("s3files:ListMountTargets", "FileSystemConfigs"),
        ("lambda:PutFunctionConcurrency", "ReservedConcurrentExecutions"),
        ("lambda:DeleteFunctionConcurrency", "ReservedConcurrentExecutions"),
        ("lambda:PutFunctionRecursionConfig", "RecursiveLoop"),
        ("lambda:PutRuntimeManagementConfig", "RuntimeManagementConfig"),
        ("lambda:GetCodeSigningConfig", "CodeSigningConfigArn"),
        ("lambda:PutFunctionCodeSigningConfig", "CodeSigningConfigArn"),
        ("lambda:DeleteFunctionCodeSigningConfig", "CodeSigningConfigArn"),
        ("lambda:GetLayerVersion", "Layers"),
        ("lambda:PassCapacityProvider", "CapacityProviderConfig"),
        ("lambda:PutFunctionScalingConfig", "CapacityProviderConfig"),
        ("lambda:AssociateRuntimeAlias", "CapacityProviderConfig"))} | {
    # The Trail handlers list the organization-trail and CloudWatch Logs delivery calls; CloudTrail makes them only
    # for an organization trail or a trail with a Logs role (cloudtrail/latest/userguide/creating-an-organizational-trail-prepare.html).
    ("AWS::CloudTrail::Trail", action): prop for action, prop in (
        ("organizations:DescribeOrganization", "IsOrganizationTrail"),
        ("organizations:ListAWSServiceAccessForOrganization", "IsOrganizationTrail"),
        ("iam:CreateServiceLinkedRole", "IsOrganizationTrail"),
        ("iam:PassRole", "CloudWatchLogsRoleArn"))}
# Resources whose IAM actions act on the roles a property names (an inline policy acts on its roles).
ROLE_TARGETS = {"AWS::IAM::Policy": "Roles", "AWS::IAM::RolePolicy": "RoleName", "AWS::IAM::ManagedPolicy": "Roles"}
HANDLERS_BY_CHANGE = {"Add": ("create", "read", "delete"), "Modify": ("update", "read"), "Remove": ("delete",)}
_REGIONAL = "arn:${Partition}:%s:${Region}:${Account}:%s"
ARNS: dict[str, ArnFormat] = {
    "AWS::Lambda::Function": ArnFormat(_REGIONAL % ("lambda", "function:${Name}"), "FunctionName", True),
    "AWS::Lambda::Permission": ArnFormat(_REGIONAL % ("lambda", "function:${Name}"), "FunctionName"),  # its function
    "AWS::IAM::Role": ArnFormat("arn:${Partition}:iam::${Account}:role/${Name}", "RoleName", True),
    "AWS::IAM::ManagedPolicy": ArnFormat("arn:${Partition}:iam::${Account}:policy/${Name}", "ManagedPolicyName"),
    "AWS::S3::Bucket": ArnFormat("arn:${Partition}:s3:::${Name}", "BucketName", True),
    "AWS::DynamoDB::Table": ArnFormat(_REGIONAL % ("dynamodb", "table/${Name}"), "TableName", True),
    "AWS::Logs::LogGroup": ArnFormat(_REGIONAL % ("logs", "log-group:${Name}"), "LogGroupName", True),
    "AWS::SSM::Parameter": ArnFormat(_REGIONAL % ("ssm", "parameter/${Name}"), "Name", True),
    "AWS::ECR::Repository": ArnFormat(_REGIONAL % ("ecr", "repository/${Name}"), "RepositoryName", True),
    "AWS::StepFunctions::StateMachine": ArnFormat(_REGIONAL % ("states", "stateMachine:${Name}"),
                                                  "StateMachineName"),
    "AWS::S3Vectors::VectorBucket": ArnFormat(_REGIONAL % ("s3vectors", "bucket/${Name}"), "VectorBucketName"),
    "AWS::S3Vectors::Index": ArnFormat(_REGIONAL % ("s3vectors", "bucket/*/index/${Name}"), "IndexName"),
    "AWS::Bedrock::Guardrail": ArnFormat(_REGIONAL % ("bedrock", "guardrail/*")),
    "AWS::Bedrock::KnowledgeBase": ArnFormat(_REGIONAL % ("bedrock", "knowledge-base/*")),
    "AWS::Bedrock::ApplicationInferenceProfile": ArnFormat(_REGIONAL % ("bedrock", "application-inference-profile/*")),
    "AWS::BedrockAgentCore::Memory": ArnFormat(_REGIONAL % ("bedrock-agentcore", "memory/*")),
    "AWS::BedrockAgentCore::Runtime": ArnFormat(_REGIONAL % ("bedrock-agentcore", "runtime/*")),
    "AWS::BedrockAgentCore::Gateway": ArnFormat(_REGIONAL % ("bedrock-agentcore", "gateway/*")),
    "AWS::BedrockAgentCore::GatewayTarget": ArnFormat(_REGIONAL % ("bedrock-agentcore", "gateway/${Name}"),
                                                      "GatewayIdentifier"),
    "AWS::BedrockAgentCore::WorkloadIdentity": ArnFormat(
        _REGIONAL % ("bedrock-agentcore", "workload-identity-directory/default/workload-identity/${Name}"), "Name"),
    "AWS::KMS::Key": ArnFormat(_REGIONAL % ("kms", "key/*")),
    # Cognito authorizes client, group and resource-server actions on the user pool (service reference: userpool).
    **{kind: ArnFormat(_REGIONAL % ("cognito-idp", "userpool/${Name}"), "UserPoolId", parent=True)
       for kind in ("AWS::Cognito::UserPoolClient", "AWS::Cognito::UserPoolGroup",
                    "AWS::Cognito::UserPoolResourceServer")},
    "AWS::BedrockAgentCore::OAuth2CredentialProvider": ArnFormat(
        _REGIONAL % ("bedrock-agentcore", "token-vault/default/oauth2credentialprovider/${Name}"), "Name"),
}
# ARNs a resource's deploy also acts on that the template never names: the OAuth2 provider's client secret, which
# AgentCore Identity keeps in Secrets Manager under its own name (the token vault is a companion, resource_types.py).
OWNED_ARNS: dict[str, tuple[str, ...]] = {
    "AWS::BedrockAgentCore::OAuth2CredentialProvider": (
        _REGIONAL % ("secretsmanager", "secret:bedrock-agentcore-identity!default/oauth2/${Name}-*"),),
}


# --- result ---------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Failure:
    """One preflight finding: its kind, message and the role, action and resource it concerns."""
    kind: str  # rule | missing_requirements | denied | boundary | scp | key_policy | quota | concurrency |
    #            model_access | inference_profile | not_found | access_denied | name_taken | role_drift |
    #            backstop_gap (a Budgets deny that would not deny) | unknown
    message: str
    role: str = ""
    action: str = ""
    resource: str = ""
    catalog: str = ""
    family: str = ""  # the check family (preflight-modes.yaml); "companions": an ARN only companion expansion added


class ArnMismatch(AssertionError):
    """A programming error: an action was about to be simulated on an ARN of a type it does not list (np 2026-11-12:
    a Permission's statement id as a function, GetMemory on a runtime). Never swallowed into a Failure."""


MISSING_CONTEXT = "missing_context"  # the modes() key: how missing context routes in a block-mode family


def modes(path: Path = MODES, edition: Mapping[str, str] | None = None, *,
          iam_analysis: str | None = None) -> dict[str, str]:
    """family -> block | report. A family the file does not name blocks (fail closed). A row's ``block_when``
    (edition parameter -> value) blocks whenever the target ``edition`` has every one of those values (data, not a
    code branch; enforce_readiness has none since 15 Nov: report-only, its blocking version is prod R28). A row that blocks, by mode or by
    block_when, needs a valid calibration receipt (raises); a block_when row that does not block now needs none.
    ``iam_analysis`` (else the edition's IamAnalysis, else report; hardening.toml ``iam_analysis``): ``block``
    (production) makes missing context block in a block-mode family; ``report`` (demo) reports it."""
    iam_analysis = iam_analysis or str((edition or {}).get("IamAnalysis") or "report")
    if iam_analysis not in {"block", "report"}:
        raise ValueError(f"iam_analysis must be block or report, not {iam_analysis!r}")
    rows = yaml.safe_load(path.read_text(encoding="utf-8")).get("families") or {}
    found = {}
    for name, row in rows.items():
        if row["mode"] not in {"block", "report"}:
            raise ValueError(f"{path.name} {name}: mode {row['mode']!r} is not block or report")
        found[name] = "block" if row.get("block_when") and all(
            str((edition or {}).get(key)) == str(value) for key, value in row["block_when"].items()) else row["mode"]
        if found[name] == "block":
            calibration_receipt(name, str(row.get("calibration", "")))
    return {**found, MISSING_CONTEXT: iam_analysis}


# T4.1: the families that judge the caller's own IAM shape against the AIGP deploy role catalog (its boundary, its
# catalog entry). simulate stays: it also tests key policies and SCPs on the template's resources.
CALLER_ROLE_FAMILIES = ("role", "role_drift")


def owner_caller_modes(family_modes: Mapping[str, str]) -> dict[str, str]:
    """An owner step run as the owner (host.py --owner, the caller already equals the bootstrap's
    OperatorPrincipalArn): the caller is outside AIGP by design, so its own IAM shape only reports."""
    return {**family_modes, **dict.fromkeys(CALLER_ROLE_FAMILIES, "report")}


def calibration_receipt(family: str, receipt: str) -> None:
    """A block row's receipt: a sha256 digest, a repo path that pins the family, or a committed calibration receipt
    (.json, live_runner.write_receipt) whose digest verifies and whose evidence names the family with 0 false
    positives. Anything else refuses block (raises)."""
    if re.fullmatch(r"sha256:[0-9a-f]{64}", receipt):
        return
    path = ROOT / receipt if receipt else None
    if path is None or not path.is_file():
        raise ValueError(f"{family}: block needs a calibration receipt (preflight-modes.yaml calibration)")
    if path.suffix != ".json":
        return
    body = json.loads(path.read_text(encoding="utf-8"))
    evidence = body.get("evidence") or {}
    if (body.get("receipt_digest") != digest({key: value for key, value in body.items() if key != "receipt_digest"})
            or evidence.get("family") != family or evidence.get("false_positives") != 0):
        raise ValueError(f"{family}: {receipt} is not a verified zero-false-positive calibration of this family")


def mode_of(kind: str, family: str, family_modes: Mapping[str, str]) -> str:
    """block | report for one finding. A report family never blocks; missing context in a block family follows
    family_modes[MISSING_CONTEXT] (report when absent: the simulator could not decide, it did not deny)."""
    mode = family_modes.get(family, "block")
    if mode == "block" and kind == "unknown_context":
        return family_modes.get(MISSING_CONTEXT, "report")
    return mode


def boundary_by_design(path: Path = EXCEPTIONS) -> dict[tuple[str, str], str]:
    """(run-time role logical id, action) -> reason: a grant the boundary denies on purpose in this environment."""
    rows = yaml.safe_load(path.read_text(encoding="utf-8")).get("boundary_by_design") or ()
    return {(row["role"], row["action"]): row["reason"] for row in rows}


def route(failures: Iterable[Failure], family_modes: Mapping[str, str]) -> tuple[list[Failure], list[Failure]]:
    """(blocking, report-only), by mode_of: missing context blocks only where family_modes says so (production)."""
    blocking, reports = [], []
    for item in failures:
        (reports if mode_of(item.kind, item.family, family_modes) == "report" else blocking).append(item)
    return blocking, reports


def _tagged(family: str, failures: Iterable[Failure]) -> list[Failure]:
    return [item if item.family else replace(item, family=family) for item in failures]


def _decided(result: Mapping, policy: bool = False) -> str:
    """The kind of a non-allowed simulation result; missing context first (the simulator could not decide)."""
    if result.get("MissingContextValues"):
        return "unknown_context"
    if (result.get("OrganizationsDecisionDetail") or {}).get("AllowedByOrganizations") is False:
        return "scp"
    if (result.get("PermissionsBoundaryDecisionDetail") or {}).get("AllowedByPermissionsBoundary") is False:
        return "boundary"
    if policy and result.get("EvalDecision") == "explicitDeny" and not result.get("MatchedStatements"):
        return "key_policy"
    return "denied"


@dataclass(frozen=True)
class PreflightResult:
    """The preflight subject, checks run, blocking failures, report-only findings and bound live facts."""
    subject: dict  # account, region, stack, role ARN, template digest
    checks: tuple[str, ...]
    failures: tuple[Failure, ...] = ()
    facts: dict = field(default_factory=dict)  # stable live facts the approval binds (policy digests, boundary)
    reports: tuple[Failure, ...] = ()  # report-only findings (a report-mode family, missing context): never block

    @property
    def passed(self) -> bool:
        """True when no blocking failure was found."""
        return not self.failures

    def as_json(self) -> dict:
        """Return the result as a JSON-ready dict."""
        return {"subject": self.subject, "checks": list(self.checks), "failures": [asdict(item) for item in
                                                                                      self.failures],
                "reports": [asdict(item) for item in self.reports], "facts": self.facts, "passed": self.passed}

    @property
    def digest(self) -> str:
        """Return the digest of the JSON result, which the approval binds."""
        return digest(self.as_json())


class PreflightRefused(RuntimeError):
    """The preflight failed; nothing was created or executed."""

    def __init__(self, result: PreflightResult):
        self.result = result
        super().__init__("deploy preflight failed:\n" + "\n".join(
            f"  [{item.kind}] {item.message} (role {item.role or '-'}, action {item.action or '-'}, resource "
            f"{item.resource or '-'}, catalog {item.catalog or '-'})" for item in result.failures))


def digest(value: Any) -> str:
    """Return the sha256 digest of a value's canonical JSON (sorted keys, compact)."""
    return "sha256:" + hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                                 default=str).encode()).hexdigest()


def _canonical_policy(node: Any) -> Any:
    """A policy document with every list sorted: statement, action, principal and value order mean nothing."""
    if isinstance(node, dict):
        return {key: _canonical_policy(value) for key, value in node.items()}
    if isinstance(node, list):
        return sorted((_canonical_policy(item) for item in node), key=lambda item: json.dumps(item, sort_keys=True))
    return node


def policy_digest(text: str) -> str:
    """What a policy says, as a digest of its parsed, list-sorted document. The raw text of an unchanged key policy
    gave two digests on alternate np rounds (round26 to 29, nothing applied), so the approval digest flipped.
    Any change in what the policy says still changes the digest; text that is not JSON is digested as it is."""
    try:
        return digest(_canonical_policy(json.loads(text)))
    except (TypeError, ValueError):
        return digest(text)


# --- a small intrinsic evaluator (Rules, Conditions, property values) ------------------------------------

def environment(template: Mapping, parameters: Mapping[str, str], *, account: str, region: str,
                stack: str, partition: str = "aws") -> dict[str, Any]:
    """Ref values: declared defaults, then the given parameters, then the pseudo parameters."""
    env: dict[str, Any] = {}
    for name, spec in (template.get("Parameters") or {}).items():
        value = parameters.get(name, spec.get("Default") if isinstance(spec, dict) else None)
        if value is not None:
            kind = str(spec.get("Type", "")) if isinstance(spec, dict) else ""
            listed = kind == "CommaDelimitedList" or kind.startswith("List<")
            env[name] = [item.strip() for item in str(value).split(",")] if listed else str(value)
    env.update({"AWS::AccountId": account, "AWS::Region": region, "AWS::Partition": partition,
                "AWS::StackName": stack, "AWS::URLSuffix": "amazonaws.com", "AWS::NoValue": None})
    return env


_SUB = re.compile(r"\$\{([A-Za-z0-9:._-]+)\}")


def evaluate(node: Any, env: Mapping[str, Any], template: Mapping) -> Any:
    """Resolve what parameters decide; anything a deploy decides (GetAtt, resources) is None (unknown)."""
    if isinstance(node, bool):
        return "true" if node else "false"
    if isinstance(node, int | float | str):
        return str(node)
    if isinstance(node, list):
        return [evaluate(item, env, template) for item in node]
    if not isinstance(node, dict):
        return None
    if len(node) != 1 or not (next(iter(node)) in ("Ref", "Condition") or next(iter(node)).startswith("Fn::")):
        return {key: evaluate(value, env, template) for key, value in node.items()}  # properties, not a function
    (function, argument), = node.items()
    if function == "Ref":
        return env[argument] if argument in env else _resource_name(argument, env, template)
    if function == "Fn::GetAtt":
        logical, attribute = argument if isinstance(argument, list) else argument.split(".", 1)
        name = _resource_name(logical, env, template)
        kind = ((template.get("Resources") or {}).get(logical) or {}).get("Type", "")
        return arn_of(kind, name, account=env["AWS::AccountId"], region=env["AWS::Region"],
                      partition=env["AWS::Partition"]) if attribute == "Arn" and name and kind in ARNS else None
    if function == "Condition":
        return condition(argument, env, template)
    if function == "Fn::Sub":
        text, extra = (argument, {}) if isinstance(argument, str) else (argument[0], argument[1])
        values = {**env, **{key: evaluate(value, env, template) for key, value in extra.items()}}
        names = _SUB.findall(text)
        if any(not isinstance(values.get(name), str) for name in names):
            return None
        return _SUB.sub(lambda match: values[match[1]], text)
    if function == "Fn::Join":
        parts = evaluate(argument[1], env, template)
        return argument[0].join(parts) if isinstance(parts, list) and all(isinstance(p, str) for p in parts) \
            else None
    if function == "Fn::If":
        chosen = condition(argument[0], env, template)
        return None if chosen is None else evaluate(argument[1] if chosen else argument[2], env, template)
    values = evaluate(argument, env, template) if function.startswith("Fn::") else None
    if function == "Fn::Equals":
        return None if None in values else values[0] == values[1]
    if function == "Fn::Not":
        return None if values[0] is None else not _truth(values[0])
    if function in {"Fn::And", "Fn::Or"}:
        known = [_truth(value) for value in values if value is not None]
        if function == "Fn::And":
            return False if False in known else (None if len(known) < len(values) else True)
        return True if True in known else (None if len(known) < len(values) else False)
    if function == "Fn::Contains":
        return None if values[0] is None or values[1] is None else values[1] in values[0]
    if function == "Fn::EachMemberEquals":
        return None if values[0] is None or values[1] is None else all(item == values[1] for item in values[0])
    if function == "Fn::Select":
        return values[1][int(values[0])] if isinstance(values[1], list) and values[0] is not None else None
    return None  # GetAtt, ImportValue, GetAZs, ...: decided by the deploy, not the parameters


def _resource_name(logical: str, env: Mapping[str, Any], template: Mapping) -> str | None:
    """A resource's fixed name (its Ref for the named types), when the template fixes it."""
    resource = (template.get("Resources") or {}).get(logical) or {}
    if (env.get(PHYSICAL) or {}).get(logical):
        return env[PHYSICAL][logical]  # the stack already made it: its Ref is its physical ID, whatever the type
    form = ARNS.get(resource.get("Type", ""))
    if not form or not form.name_property:
        return None
    if form.parent:
        return None  # a new client's Ref is its client id, which only the deploy decides
    value = evaluate((resource.get("Properties") or {}).get(form.name_property), env, template)
    if isinstance(value, str):
        return value
    if resource.get("Type") in GENERATED_NAMES and form.name_property not in (resource.get("Properties") or {}):
        # CloudFormation names it <stack>-<logical id>-<random suffix>.
        name = f"{env['AWS::StackName']}-{logical}-*"
        return name.lower() if resource["Type"] == "AWS::S3::Bucket" else name
    return None


def _truth(value: Any) -> bool:
    return value is True or value == "true"


def condition(name: str, env: Mapping[str, Any], template: Mapping) -> bool | None:
    """Evaluate a template condition against the parameters; None when it is unknown or undecidable."""
    body = (template.get("Conditions") or {}).get(name)
    if body is None:
        return None
    value = evaluate(body, env, template)
    return None if value is None else _truth(value)


def strings(value: Any) -> Iterable[str]:
    """Yield every string nested in a template value."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from strings(item)


# --- layer 2: validators before the change set -----------------------------------------------------------

def rule_failures(template: Mapping, env: Mapping[str, Any]) -> list[Failure]:
    """Every template Rule assertion holds (all-or-none parameter groups); one CloudFormation cannot judge yet
    is refused rather than assumed (fail closed)."""
    failures = []
    for name, rule in (template.get("Rules") or {}).items():
        applies = evaluate(rule["RuleCondition"], env, template) if "RuleCondition" in rule else True
        if applies is not None and not _truth(applies):
            continue
        for assertion in rule.get("Assertions") or ():
            held = evaluate(assertion.get("Assert"), env, template)
            if held is None or not _truth(held) or applies is None:
                failures.append(Failure("rule", f"Rules.{name}: {assertion.get('AssertDescription', 'assertion')}"
                                        + (" (cannot be evaluated from the parameters)" if held is None
                                           or applies is None else ""), catalog=f"template Rules.{name}"))
    return failures


def coverage_failures(template: Mapping, requirements: RequirementsPort) -> list[Failure]:
    """Return a failure per resource type that has no resource-requirements entry."""
    missing: dict[str, list[str]] = {}
    for logical, resource in (template.get("Resources") or {}).items():
        if entry(requirements, resource["Type"]) is None:
            missing.setdefault(resource["Type"], []).append(logical)
    return [Failure("missing_requirements", f"{kind} has no resource-requirements entry ({', '.join(sorted(ids))})",
                    resource=kind, catalog="apps/console/infra/resource-requirements/")
            for kind, ids in sorted(missing.items())]


def validate(template: Mapping, env: Mapping[str, Any], requirements: RequirementsPort) -> list[Failure]:
    """Run the static template rules and the requirements-coverage check."""
    return [*rule_failures(template, env), *coverage_failures(template, requirements)]


# --- the IAM catalog (role drift) ------------------------------------------------------------------------

def catalog_actions(role_name: str, catalog_path: Path = IAM_CATALOG,
                    harness_path: Path = HARNESS_REQUIREMENTS) -> tuple[str, set[str]] | None:
    """The catalog role entry for a live role name and every action its requirement refs grant."""
    catalog = yaml.safe_load(catalog_path.read_text(encoding="utf-8"))
    harness = yaml.safe_load(harness_path.read_text(encoding="utf-8"))
    refs = {item["ref"]: set(item.get("actions") or ()) for item in
            [*(catalog.get("requirements") or ()), *(harness.get("requirements") or ())]}
    roles = [entry for entry in catalog.get("roles") or () if "requirements" in entry]
    matches = [entry for entry in roles if entry.get("name") == role_name] or [
        entry for entry in roles if str(entry.get("name", "")).startswith("<generated")
        and f"-{entry['id'].rsplit('.', 1)[-1]}-" in role_name]
    if len(matches) != 1:
        return None
    entry = matches[0]
    return entry["id"], set().union(*(refs.get(ref, set()) for ref in entry["requirements"]))


def _catalog_role(role_name: str, catalog_path: Path) -> dict:
    catalog = yaml.safe_load(catalog_path.read_text(encoding="utf-8"))
    roles = [entry for entry in catalog.get("roles") or () if "requirements" in entry]
    matches = [entry for entry in roles if entry.get("name") == role_name] or [
        entry for entry in roles if str(entry.get("name", "")).startswith("<generated")
        and f"-{entry['id'].rsplit('.', 1)[-1]}-" in role_name]
    return matches[0] if len(matches) == 1 else {}


def catalog_exclusions(role_name: str, catalog_path: Path = IAM_CATALOG) -> dict[str, str]:
    """The role's reviewed deploy_exclusions (action -> reason): handler actions for features its templates
    don't use. The coverage gate already excludes them; the live simulation must not demand them either."""
    return dict(_catalog_role(role_name, catalog_path).get("deploy_exclusions") or {})


def expected_boundary(role_name: str, boundary_arn: str, catalog_path: Path = IAM_CATALOG) -> str:
    """The boundary the deploying role must carry: none when its catalog definition_source defines the role without
    one on purpose (the owner-level aigp-np-identity-cfn, np-live-check-role.guard), else ``boundary_arn``. A role
    whose definition cannot be read is expected to carry ``boundary_arn`` (fail closed)."""
    path, _, pointer = str(_catalog_role(role_name, catalog_path).get("definition_source", "")).partition("#")
    if not pointer.startswith("Resources.") or not path.endswith((".yaml", ".yml")) or not (ROOT / path).is_file():
        return boundary_arn
    from agentic_harness_delivery.iam.manifest.compiler import _load_cloudformation
    resource = (_load_cloudformation(ROOT / path).get("Resources") or {}).get(pointer.split(".", 1)[1]) or {}
    unbounded = resource.get("Type") == "AWS::IAM::Role" and "PermissionsBoundary" not in (
        resource.get("Properties") or {})
    return "" if unbounded else boundary_arn


# --- layer 3: the live preflight -------------------------------------------------------------------------

@dataclass(frozen=True)
class Quota:
    """One Service Quotas check: the quota code, how to count current use, and an optional per-parent scope."""
    service: str
    code: str
    count: Callable[..., int]  # (client) -> used, or (client, scope value) -> used when ``scope`` is set
    region: str | None = None  # a global service's quotas are read in us-east-1
    scope: str | None = None  # a per-parent quota: the property naming the parent (targets per Gateway)


def _pages(client, operation: str, key: str, **arguments) -> list:
    live = getattr(client, "__dict__", {}).get("aigp_live")  # a Live IAM client: its round cache serves simulations
    if live is not None and operation == "simulate_principal_policy":
        return live.simulated(arguments, lambda: _read_pages(client, operation, key, arguments))
    return _read_pages(client, operation, key, arguments)


def _read_pages(client, operation: str, key: str, arguments: Mapping) -> list:
    return [item for page in client.get_paginator(operation).paginate(**arguments) for item in page.get(key, ())]


class RoundCache:
    """Reads one round's step preflights share (np.toml preflight_reuse_minutes; host.py deploy_preflight): a
    simulation keyed by its whole request and the simulated role's policy digest (Live.policy_digest: its policies,
    boundary ARN and boundary version), so any IAM change misses; a quota limit by its code. Usage counts are never
    cached (an earlier step may add resources). An entry past ``max_age``, unreadable or for another key is a miss."""

    def __init__(self, path: Path, *, max_age, now: Callable[[], Any]):
        self.path, self.max_age, self.now = path, max_age, now

    def _file(self, key: Mapping) -> Path:
        return self.path / f"{digest(key).removeprefix('sha256:')}.json"

    def get(self, key: Mapping) -> Any:
        """Return the cached value for a key, or None when it is missing, stale or unreadable."""
        from datetime import datetime

        try:
            body = json.loads(self._file(key).read_text(encoding="utf-8"))
            age = self.now() - datetime.fromisoformat(body["at"])
            return body["value"] if body["key"] == digest(key) and 0 <= age.total_seconds() <= \
                self.max_age.total_seconds() else None
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def put(self, key: Mapping, value: Any) -> None:
        """Store a value for a key atomically (write a part file, then replace)."""
        file = self._file(key)
        file.parent.mkdir(parents=True, exist_ok=True)
        part = file.with_suffix(f".{threading.get_ident()}.part")  # round workers may put one key at once
        part.write_text(json.dumps({"key": digest(key), "at": self.now().isoformat(), "value": value}), encoding="utf-8")
        part.replace(file)


GATEWAY_TARGET = "AWS::BedrockAgentCore::GatewayTarget"
# Count quotas by the resource type that consumes them; a type not listed has no count quota checked here.
QUOTAS: dict[str, Quota] = {
    "AWS::DynamoDB::Table": Quota("dynamodb", "L-F98FE922",
                                  lambda client: len(_pages(client("dynamodb"), "list_tables", "TableNames"))),
    "AWS::IAM::Role": Quota("iam", "L-FE177D64", lambda client: len(_pages(client("iam"), "list_roles", "Roles")),
                            region="us-east-1"),
    "AWS::BedrockAgentCore::Memory": Quota("bedrock-agentcore", "L-81002DCC", lambda client: len(_pages(
        client("bedrock-agentcore-control"), "list_memories", "memories"))),
    "AWS::BedrockAgentCore::Gateway": Quota("bedrock-agentcore", "L-410A4D7F", lambda client: len(_pages(
        client("bedrock-agentcore-control"), "list_gateways", "items"))),
    # Targets per Gateway (about 25 use-case stages fill one, plan R13); use_case_kit.ONBOARDING_QUOTAS reads the same.
    GATEWAY_TARGET: Quota("bedrock-agentcore", "L-3601D726", lambda client, gateway: len(_pages(
        client("bedrock-agentcore-control"), "list_gateway_targets", "items", gatewayIdentifier=gateway)),
        scope="GatewayIdentifier"),
}
QUOTA_WARN = 0.8  # above this share of a limit the quota_warnings family reports (never blocks)
NOT_FOUND = {"NoSuchEntity", "NoSuchEntityException", "ParameterNotFound", "ResourceNotFoundException",
             "NotFoundException", "NotFound", "ValidationException"}


def error_kind(error: Exception) -> str:
    """Classify an AWS error as access_denied, not_found or unknown from its error code."""
    code = str(getattr(error, "response", {}).get("Error", {}).get("Code", ""))
    if code in {"AccessDenied", "AccessDeniedException", "UnauthorizedOperation", "UnauthorizedException"}:
        return "access_denied"
    return "not_found" if code in NOT_FOUND else "unknown"


def _code(error: Exception) -> str:
    """The provider's code and message, unchanged (errors pass through)."""
    found = getattr(error, "response", {}).get("Error", {})
    text = f"{found.get('Code', type(error).__name__)}: {found.get('Message', str(error))}"
    # A long message (a ValidationError echoing a policy) keeps its end, where AWS names the failed constraint.
    return text if len(text) <= 400 else f"{text[:150]} ... {text[-250:]}"


class Live:
    """Read-only clients: any operation that is not Describe/List/Get/Simulate/Lookup or FilterLogEvents is refused
    before it is sent."""

    def __init__(self, session, client_config=None, cache: RoundCache | None = None):
        self._session, self._config, self._clients = session, client_config, {}
        self.roles_read: set[str] = set()  # every IAM role a check read or simulated (preflight reuse binds them)
        self.cache, self._digests = cache, {}
        self._lock = threading.Lock()  # wiring hops run on threads; a Session creates clients one at a time

    def __call__(self, name: str, region: str | None = None):
        with self._lock:
            return self._client(name, region)

    def _client(self, name: str, region: str | None):
        key = (name, region)
        if key not in self._clients:
            arguments = {"config": self._config} if self._config is not None else {}
            client = self._session.client(name, **({"region_name": region} if region else {}), **arguments)
            client.meta.events.register("before-call", _refuse_writes)
            if name == "iam":
                client.meta.events.register("before-parameter-build.iam", self._read_role)
                if self.cache is not None:
                    client.aigp_live = self
            self._clients[key] = client
        return self._clients[key]


    def policy_digest(self, role_name: str) -> str:
        """The role's policies, boundary ARN and boundary default version, read once per Live (one step's preflight)."""
        if role_name not in self._digests:
            iam = self("iam")
            role = iam.get_role(RoleName=role_name)["Role"]
            boundary = (role.get("PermissionsBoundary") or {}).get("PermissionsBoundaryArn", "")
            version = iam.get_policy(PolicyArn=boundary)["Policy"]["DefaultVersionId"] if boundary else ""
            documents = [json.loads(item) if isinstance(item, str) else item for item in _documents(iam, role_name)]
            self._digests[role_name] = digest({"boundary": boundary, "boundary_version": version,
                                               "policies": documents})
        return self._digests[role_name]

    def simulated(self, request: Mapping, simulate: Callable[[], list]) -> list:
        """SimulatePrincipalPolicy through the round cache; a role whose policies cannot be read is simulated."""
        source = str(request.get("PolicySourceArn", ""))
        try:
            held = self.policy_digest(source.rsplit("/", 1)[-1]) if ":role/" in source else None
        except Exception:  # noqa: BLE001 - an unreadable role is never assumed unchanged: no cache
            held = None
        key = {"kind": "simulate", "role_digest": held, "request": request}
        found = self.cache.get(key) if held else None
        if found is not None:
            return found
        results = simulate()
        if held:
            self.cache.put(key, results)
        return results

    def _read_role(self, params, **_):
        source = params.get("PolicySourceArn", "")
        role = params.get("RoleName") or (source.rsplit("/", 1)[-1] if ":role/" in source else "")
        if role:
            self.roles_read.add(role)


def role_digest(iam, role_name: str) -> str:
    """One role's deployed policies and boundary, as a digest; "absent" for a role not created yet. A preflight is
    reused only while every role it read still has the digest it had (role-final changes the Gateway role)."""
    try:
        role = iam.get_role(RoleName=role_name)["Role"]
    except Exception as error:  # noqa: BLE001 - only a missing role has a digest; anything else stops the reuse
        if error_kind(error) == "not_found":
            return "absent"
        raise
    documents = [json.loads(item) if isinstance(item, str) else item for item in _documents(iam, role_name)]
    return digest({"boundary": (role.get("PermissionsBoundary") or {}).get("PermissionsBoundaryArn", ""),
                   "policies": documents})


def _refuse_writes(model, **_):
    if not READ_ONLY.match(model.name):
        raise PermissionError(f"deploy preflight is read-only; {model.service_model.service_name}:{model.name} "
                              "refused")


def _service(arn: str) -> str:
    return arn.split(":", 3)[2] if arn.startswith("arn:") and arn.count(":") >= 3 else ""


def _subst(text: str, *, account: str, region: str, partition: str, name: str = "*") -> str:
    return (text.replace("${Partition}", partition).replace("${Region}", region).replace("${Account}", account)
            .replace("${Name}", name))


@dataclass
class _Resource:
    logical: str
    kind: str
    properties: dict
    physical: str | None
    entry: Any  # the type's resource-requirements entry
    source: str  # its file, cited in failures
    handlers: tuple[str, ...]  # the handlers this deploy runs on it
    raw: dict  # the template properties, unresolved


def _resources(template, env, requirements, physical, changes):
    """The resources the deploy touches: the change set's (``changes``: logical id -> Add/Modify/Remove), or every
    resource of a template that has no change set yet (a hook-up kit: all Adds)."""
    found = []
    for logical, resource in (template.get("Resources") or {}).items():
        if "Condition" in resource and condition(resource["Condition"], env, template) is False:
            continue
        change = "Add" if changes is None else changes.get(logical)
        item = entry(requirements, resource["Type"])
        if item is not None and change:
            properties = evaluate(resource.get("Properties") or {}, env, template) or {}
            found.append(_Resource(logical, resource["Type"], properties, physical.get(logical), item,
                                   "resource-requirements/" + resource["Type"].replace("::", ".") + ".yaml",
                                   HANDLERS_BY_CHANGE[change], resource.get("Properties") or {}))
    return found


def arn_of(kind: str, name: str | None, *, account: str, region: str, partition: str) -> str:
    """Return the ARN for a resource type and name in the account and Region, or "*" when it has no known form."""
    form = ARNS.get(kind)
    if name and name.startswith("arn:"):
        return name
    if form is None:
        return "*"
    return _subst(form.arn, account=account, region=region, partition=partition,
                  name=(name or "*").lstrip("/") if kind == "AWS::SSM::Parameter" else name or "*")


def _name(item: _Resource) -> str | None:
    form = ARNS.get(item.kind)
    value = item.properties.get(form.name_property) if form and form.name_property else None
    # The named property first: a Lambda::Permission's physical id is its statement id, not its function's name.
    return value if isinstance(value, str) else item.physical


def run(live: Live, *, template: Mapping, parameters: Mapping[str, str], stack: str, role: str,
        boundary_arn: str, requirements: RequirementsPort, account: str, region: str,
        model_ids: Iterable[str] = (), tags: Mapping[str, str] | None = None,
        changes: Mapping[str, str] | None = None, partition: str = "aws",
        catalog_path: Path = IAM_CATALOG, calibrate: bool = False, producers: Mapping[str, str] | None = None,
        family_modes: Mapping[str, str] | None = None, catalog_profiles: Iterable[str] = (),
        kit_roles: Iterable[str] = ()) -> PreflightResult:
    """Layers 2 and 3; nothing here writes. ``tags`` are the stack tags CloudFormation propagates; ``changes`` the
    change set's logical id -> action (None: every resource is an Add); ``producers`` names, per parameter, the
    producer stack output that holds its current value (a stale reference names it); ``catalog_profiles`` the inference
    profile ARNs a Budgets deny is simulated on (budget_backstop_failures). Each failure carries its check family;
    a ``report`` family (preflight-modes.yaml) and missing context go to ``reports`` and do not block.
    ``calibrate``: each simulated denial with a successful CloudTrail call by that role in the last
    CALIBRATION_DAYS days becomes kind ``simulator_gap`` (still blocking: the simulator, not the role, needs fixing)."""
    family_modes = modes() if family_modes is None else family_modes
    tags = dict(tags or {})
    env = environment(template, parameters, account=account, region=region, stack=stack, partition=partition)
    failures = _tagged("references", resolve_ssm_parameters(live, template, env))
    failures += _tagged("rules", rule_failures(template, env))
    failures += _tagged("requirements", coverage_failures(template, requirements))
    subject = {"account": account, "region": region, "stack": stack, "role": role,
               "template_sha256": digest(template)}
    checks = ["rules", "requirements"]
    if failures:  # no live call proves anything about a template the validators refuse
        blocking, reports = route(failures, family_modes)
        return PreflightResult(subject, tuple(checks), tuple(blocking), reports=tuple(reports))
    facts: dict[str, Any] = {}
    iam = live("iam")
    role_name = role.rsplit("/", 1)[-1]
    try:
        described = iam.get_role(RoleName=role_name)["Role"]
    except Exception as error:  # noqa: BLE001 - typed below, never swallowed
        return PreflightResult(subject, ("rules", "requirements", "role"), (Failure(
            error_kind(error), f"the deploying role cannot be read: {_code(error)}", role=role,
            action="iam:GetRole", catalog=str(catalog_path.relative_to(ROOT)), family="role"),))
    role_arn = described["Arn"]
    subject["role"] = role_arn
    attached = (described.get("PermissionsBoundary") or {}).get("PermissionsBoundaryArn", "")
    facts["boundary_arn"] = attached
    expected = expected_boundary(role_name, boundary_arn, catalog_path)
    if attached != expected:
        failures.append(Failure("boundary", f"the role's permissions boundary is {attached or 'none'}, expected "
                                f"{expected or 'none'}", role=role_arn, resource=attached, family="role"))
    physical = {}
    try:
        physical = {item["LogicalResourceId"]: item.get("PhysicalResourceId") for item in
                    _pages(live("cloudformation"), "list_stack_resources", "StackResourceSummaries", StackName=stack)}
    except Exception as error:  # noqa: BLE001
        if "does not exist" not in str(error):  # a stack not yet created has no physical resources
            failures.append(Failure(error_kind(error), f"stack resources unreadable: {_code(error)}",
                                    action="cloudformation:ListStackResources", resource=stack, family="references"))
    env[PHYSICAL] = physical
    resources = _resources(template, env, requirements, physical, changes)
    checks += ["simulate", "quotas", "lambda_concurrency", "models", "references", "fixed_names", "role_drift"]
    excluded = catalog_exclusions(role_name, catalog_path)
    facts["deploy_exclusions"] = sorted(excluded)
    failures += _tagged("simulate", simulate(live, resources, requirements, role_arn=role_arn, account=account,
                                             region=region, partition=partition, facts=facts, tags=tags,
                                             template=template, env=env, excluded=excluded))
    checks.append("gateway_role")
    failures += _tagged("gateway_role", gateway_role_failures(live, resources, account=account, region=region,
                                                              partition=partition))
    checks.append("runtime_roles")
    failures += _tagged("runtime_roles", runtime_role_failures(live, template, env, account=account, region=region,
                                                               facts=facts))
    if any(body.get("Type") == BUDGETS_ACTION for body in (template.get("Resources") or {}).values()):
        checks.append("budget_backstop")
        failures += _tagged("budget_backstop", budget_backstop_failures(
            live, template, env, boundary_arn=boundary_arn, catalog_profiles=catalog_profiles, facts=facts,
            kit_roles=kit_roles))
    failures += _tagged("quotas", quota_failures(live, resources, region=region, env=env, template=template))
    failures += _tagged("quotas", policy_size_failures(template, env))
    failures += _tagged("quotas", lambda_environment_failures(template, env))
    failures += _tagged("lambda_concurrency", concurrency_failures(live, resources))
    failures += _tagged("models", model_failures(live, [*model_ids, *(value for key, value in env.items()
                                                                      if key.endswith("ModelId")
                                                                      and isinstance(value, str) and value)]))
    failures += _tagged("references", reference_failures(live, template, env, resources, producers))
    failures += _tagged("fixed_names", fixed_name_failures(live, resources))
    failures += _tagged("role_drift", drift_failures(iam, role_arn, role_name, catalog_path, facts))
    if calibrate:
        checks.append("calibrate")
        failures = calibrated(live, failures)
    blocking, reports = route(failures, family_modes)
    return PreflightResult(subject, tuple(checks), tuple(blocking), facts, tuple(reports))


SIMULATED = {"denied", "boundary", "scp", "key_policy"}


def calibrated(live: Live, failures: list[Failure], *, now=None, days: int = CALIBRATION_DAYS) -> list[Failure]:
    """Read-only (CloudTrail LookupEvents by event name): a simulated denial whose role made that call successfully in
    the last ``days`` days is a simulator gap, not a missing permission. Unreadable CloudTrail leaves it as it was."""
    import datetime

    end = now or datetime.datetime.now(datetime.UTC)
    seen: dict[str, list[dict]] = {}
    out = []
    for item in failures:
        if item.kind not in SIMULATED or not item.role or ":" not in item.action:
            out.append(item)
            continue
        name = item.action.split(":", 1)[1]
        if name not in seen:
            try:
                seen[name] = [json.loads(event.get("CloudTrailEvent") or "{}") for event in _pages(
                    live("cloudtrail"), "lookup_events", "Events", StartTime=end - datetime.timedelta(days=days),
                    EndTime=end, LookupAttributes=[{"AttributeKey": "EventName", "AttributeValue": name}])]
            except Exception:  # noqa: BLE001 - calibration only relabels; it never turns a failure into a pass
                seen[name] = []
        role_name = item.role.rsplit("/", 1)[-1]
        service = item.action.split(":", 1)[0]
        if any(not event.get("errorCode") and str(event.get("eventSource", "")).startswith(service + ".")
               and str(((event.get("userIdentity") or {}).get("sessionContext") or {}).get("sessionIssuer", {})
                       .get("arn", "")).rsplit("/", 1)[-1] == role_name for event in seen[name]):
            item = replace(item, kind="simulator_gap", message=item.message + " (CloudTrail: the role made this call "
                           f"successfully in the last {days} days)")
        out.append(item)
    return out


def simulate(live: Live, resources: list[_Resource], requirements: RequirementsPort, *, role_arn: str,
             account: str, region: str, partition: str, facts: dict, tags: Mapping[str, str], template: Mapping,
             env: Mapping[str, Any], excluded: Mapping[str, str] = {}) -> list[Failure]:  # noqa: B006
    """Every deploy and overlay action of every resource, on its real ARN, as the role (boundary and SCPs
    included by the simulator); KMS actions on a referenced key carry its key policy."""
    calls: dict[tuple, dict[str, str]] = {}  # (resource ARN, key policy key, context) -> action -> catalog line
    key_policies: dict[str, str] = {}
    failures: list[Failure] = []
    kms = live("kms")

    def key_policy(arn: str, item: _Resource) -> str:
        if arn not in key_policies:
            try:
                key_policies[arn] = kms.get_key_policy(KeyId=arn, PolicyName="default")["Policy"]
                facts.setdefault("key_policy_digests", {})[arn] = policy_digest(key_policies[arn])
                key_policies[arn] = _key_policy_for_simulation(key_policies[arn], arn)
            except Exception as error:  # noqa: BLE001
                failures.append(Failure(error_kind(error), f"key policy unreadable: {_code(error)}", role=role_arn,
                                        action="kms:GetKeyPolicy", resource=arn, catalog=f"{item.source} key_property"))
                key_policies[arn] = ""
        return arn

    tag_cache: dict[str, dict[str, str]] = {}
    alias_cache: dict[str, tuple[str, ...]] = {}

    def live_aliases(arn: str) -> tuple[str, ...]:
        """A referenced key's aliases: the boundary's key statements condition on kms:ResourceAliases."""
        if arn not in alias_cache:
            try:
                alias_cache[arn] = tuple(sorted(item["AliasName"] for item in _pages(kms, "list_aliases", "Aliases",
                                                                                     KeyId=arn)))
            except Exception as error:  # noqa: BLE001
                failures.append(Failure(error_kind(error), f"key aliases unreadable: {_code(error)}", role=role_arn,
                                        action="kms:ListAliases", resource=arn))
                alias_cache[arn] = ()
        return alias_cache[arn]

    def live_tags(arn: str) -> dict[str, str]:
        """A referenced key's or role's tags: the simulator does not look tags up, so they go in as context."""
        if "*" in arn:
            return dict(tags)  # not made yet: CloudFormation gives it the stack tags
        if arn not in tag_cache:
            try:
                if ":key/" in arn:
                    found = _pages(kms, "list_resource_tags", "Tags", KeyId=arn)
                    tag_cache[arn] = {tag["TagKey"]: tag["TagValue"] for tag in found}
                else:
                    found = _pages(live("iam"), "list_role_tags", "Tags", RoleName=arn.rsplit("/", 1)[-1])
                    tag_cache[arn] = {tag["Key"]: tag["Value"] for tag in found}
            except Exception as error:  # noqa: BLE001
                if error_kind(error) == "not_found":  # made by this deploy (references are checked on their own)
                    tag_cache[arn] = dict(tags)
                else:
                    failures.append(Failure(error_kind(error), f"tags unreadable: {_code(error)}", role=role_arn,
                                            resource=arn))
                    tag_cache[arn] = {}
        return tag_cache[arn]

    def tag_context(prefix: str, values: Mapping[str, str]) -> tuple:
        return tuple((f"{prefix}/{key}", (value,)) for key, value in sorted(values.items()))

    # iam:PermissionsBoundary on PutRolePolicy/AttachRolePolicy is the target role's boundary: an AWS::IAM::Policy
    # writing to a template role carries that role's (np 2026-11-12: a false DenyRoleWithoutBoundary explicitDeny).
    boundaries = {}
    for logical, body in (template.get("Resources") or {}).items():
        if body.get("Type") == "AWS::IAM::Role":
            value = evaluate((body.get("Properties") or {}).get("PermissionsBoundary"), env, template)
            name = _resource_name(logical, env, template)
            if isinstance(value, str) and name:
                boundaries[arn_of("AWS::IAM::Role", name, account=account, region=region, partition=partition)] = value

    for item in resources:
        own = arn_of(item.kind, _name(item), account=account, region=region, partition=partition)
        referenced = sorted({value for value in strings(item.properties) if value.startswith("arn:")} | {
            _subst(form, account=account, region=region, partition=partition, name=_name(item) or "*")
            for form in OWNED_ARNS.get(item.kind, ())})
        resource_actions = {action for action in requirements.deploy_actions(item.kind, item.handlers, scope="resource")
                            if _called(item, action) and action not in excluded}
        key_actions = requirements.deploy_actions(item.kind, item.handlers, scope="key")
        iam_line = IAM_DEPLOY_TIME + item.kind.replace("::", ".") + ".yaml"
        named_roles = item.properties.get(ROLE_TARGETS.get(item.kind, ""))
        role_arns = [arn_of("AWS::IAM::Role", name, account=account, region=region, partition=partition)
                     for name in ([named_roles] if isinstance(named_roles, str) else named_roles or ())
                     if isinstance(name, str)]
        own_service = item.kind.split("::")[1].lower()  # AWS::IAM::Role -> iam (only to tell own from other)
        # The service that runs the deploy's calls (kms:ViaService, iam:PassedToService), e.g. bedrock-agentcore.
        prefixes = collections.Counter(a.split(":", 1)[0] for a in resource_actions if not a.startswith(("kms:", "iam:")))
        caller = min(prefixes, key=lambda prefix: (-prefixes[prefix], prefix)) if prefixes else ""  # the type's own
        resource_tags = {**tags, **_tags(item.properties.get("Tags"))}
        base = (*tag_context("aws:RequestTag", resource_tags), *tag_context("aws:ResourceTag", resource_tags),
                *((("aws:TagKeys", tuple(sorted(resource_tags))),) if resource_tags else ()))
        if isinstance(item.properties.get("PermissionsBoundary"), str):
            base += (("iam:PermissionsBoundary", (item.properties["PermissionsBoundary"],)),)
        for action in sorted(resource_actions - key_actions):
            service = action.split(":", 1)[0]
            if action == "iam:PassRole":
                roles = sorted(set(_role_properties(item.properties)))
                if not roles and any("role" in key.lower() and "policy" not in key.lower() for key in item.raw):
                    failures.append(Failure("unknown", f"the role {item.logical} passes does not resolve from the "
                                            "parameters, so iam:PassRole cannot be checked", role=role_arn,
                                            action=action, resource=item.logical, catalog=item.source))
                for target in roles:
                    context = (*tag_context("aws:ResourceTag", live_tags(target) if target != "*" else {}),
                               *((("iam:PassedToService", (f"{caller}.amazonaws.com",)),) if caller else ()))
                    calls.setdefault((target, "", context), {})[action] = f"{iam_line} ({item.kind} {item.logical})"
                continue
            targets = role_arns if role_arns and service == "iam" else [own] if service == own_service \
                or _service(own) == service else \
                [arn for arn in referenced if _service(arn) == service and ":policy/" not in arn] or ["*"]
            # An action is simulated only on an ARN of a type it lists (DescribeImport is not a table call). A managed
            # policy's version calls are on the policy itself, not on its Roles (np 2026-12-10: "*" was implicitDeny).
            targets = list(dict.fromkeys(target for chosen in targets for target in (
                [chosen] if chosen == "*" or _resource_types().applies(action, chosen) else
                [arn for arn in ([own] if own != "*" else []) + referenced
                 if _resource_types().applies(action, arn)] or ["*"])))
            for target in targets:
                context = base if target == own else (("iam:PermissionsBoundary", (boundaries[target],)),) \
                    if target in role_arns and target in boundaries else ()
                calls.setdefault((target, "", context), {})[action] = f"{iam_line} ({item.kind} {item.logical})"
        key_value = _key_value(item.properties, item.entry.key_property)
        keys = [key_value] if isinstance(key_value, str) and ":key/" in key_value else []
        raw_key = _key_value(item.raw, item.entry.key_property)
        made_here = _same_template_key(raw_key, template)
        key_tags = {}
        if item.kind == "AWS::KMS::Key":
            keys = [own]  # the key's own lifecycle: request and resource tags are the key's
        elif made_here is not None:
            keys = [arn_of("AWS::KMS::Key", None, account=account, region=region, partition=partition)]
            key_tags = {**tags, **_tags(evaluate(made_here.get("Properties") or {}, env, template).get("Tags"))}
        elif key_actions and not keys and raw_key is not None:
            failures.append(Failure("unknown", f"{item.entry.key_property} of {item.logical} does not resolve to a key "
                                    "ARN from the parameters, so its key policy cannot be checked", role=role_arn,
                                    resource=item.logical, catalog=f"{item.source} key_property"))
        # No key property in the template: an AWS owned or managed key, not the deploying role's to grant.
        for key in keys:
            policy = key_policy(key, item) if ":key/" in key and "*" not in key else ""
            context = (("kms:CallerAccount", (account,)),
                       *((("kms:ResourceAliases", aliases),) if policy and (aliases := live_aliases(key)) else ()),
                       *(base if item.kind == "AWS::KMS::Key" else tag_context(
                           "aws:ResourceTag", live_tags(key) if policy else key_tags)),
                       *((("kms:ViaService", (f"{caller}.{region}.amazonaws.com",)),
                          ("kms:GrantIsForAWSResource", ("true",))) if caller and item.kind != "AWS::KMS::Key" else ()),
                       *((name, (own,)) for name in sorted(getattr(item.entry, "context", {}) or {})
                         if name.startswith("kms:EncryptionContext:") and name.endswith(":arn")))
            for action in sorted(key_actions):
                calls.setdefault((key, policy, tuple(sorted(context))), {})[action] = \
                    f"{KEY_ACTIONS_LINE} {item.kind}; {item.source} key_property {item.entry.key_property} " \
                    f"({item.kind} {item.logical})"
    # An action is authorized on every resource type it requires (CreateHostedConfigurationVersion: the application
    # and the configuration profile), so each companion ARN of a target is simulated too.
    companions: set[tuple[str, str]] = set()  # (ARN, action) only companion expansion asks for
    for (target, policy, context), actions in list(calls.items()):
        if policy:
            continue
        for other, names in _resource_types().expand_targets(actions, target).items():
            if other != target:
                for name in names:
                    if name not in calls.get((other, "", context), {}):
                        companions.add((other, name))
                    calls.setdefault((other, "", context), {})[name] = actions[name]
    iam = live("iam")
    for (target, policy, context), actions in sorted(calls.items()):
        if policy and not key_policies.get(policy):
            continue  # already a failure: the key policy could not be read
        names = sorted(actions)
        for start in range(0, len(names), SIMULATE_BATCH):
            request: dict[str, Any] = {"PolicySourceArn": role_arn, "ActionNames": names[start:start + SIMULATE_BATCH],
                                       "ResourceArns": [target]}
            if context:
                request["ContextEntries"] = [{"ContextKeyName": key, "ContextKeyValues": list(values),
                                              "ContextKeyType": "stringList" if len(values) > 1
                                              or key == "kms:ResourceAliases" else "string"}
                                             for key, values in context]
            if policy:
                request.update(ResourcePolicy=key_policies[policy], ResourceOwner=f"arn:{partition}:iam::{account}:root")
            try:
                results = _simulate(iam, request, failures, role_arn=role_arn, catalog=actions)
            except ArnMismatch:
                raise
            except Exception as error:  # noqa: BLE001
                failures.append(Failure(error_kind(error), f"simulation failed: {_code(error)}", role=role_arn,
                                        action="iam:SimulatePrincipalPolicy", resource=target))
                continue
            for result in results:
                action = result["EvalActionName"]
                missing = result.get("MissingContextValues") or []
                failures.append(Failure(_decided(result, bool(policy)), f"{action} is {result.get('EvalDecision')} on "
                                        f"{result.get('EvalResourceName', target)}"
                                        + (f"; missing context {', '.join(missing)}" if missing else ""),
                                        role=role_arn, action=action, resource=result.get("EvalResourceName", target),
                                        catalog=actions[action],
                                        family="companions" if (target, action) in companions else ""))
    return failures




def _key_value(properties: Mapping[str, Any], key_property: str | None) -> Any:
    """The value at a requirements entry's ``key_property``, a dotted path (``EncryptionConfiguration.KmsKeyArn``).
    An indirect one (``GatewayIdentifier (the Gateway's KmsKeyArn)``: the key is another resource's) is None."""
    if not key_property or " " in key_property:
        return None
    value: Any = properties
    for part in key_property.split("."):
        value = value.get(part) if isinstance(value, Mapping) else None
    return value


def gateway_role_failures(live: Live, resources: list[_Resource], *, account: str, region: str,
                          partition: str = "aws", permissions=None, requirements=None) -> list[Failure]:
    """Each Gateway target in the change set, simulated as its Gateway's execution role (GetGateway roleArn): every
    action the IAM module's run_time_permissions give the target's kind and credential type, on the real ARN.
    np hook-up attempt 7: CreateGatewayTarget refused a Lambda target the Gateway role could not invoke."""
    targets = [item for item in resources if item.kind == GATEWAY_TARGET and item.handlers != ("delete",)]
    if not targets:
        return []
    if permissions is None or requirements is None:
        from agentic_harness_delivery.iam.manifest import (
            load_packaged_iam_manifest,
            load_run_time_permissions,
        )
        permissions = load_run_time_permissions()
        requirements = load_packaged_iam_manifest().requirement_by_ref
    from agentic_harness_delivery.iam.manifest import run_time_needs

    failures: list[Failure] = []
    roles: dict[str, str | None] = {}
    iam = live("iam")
    for item in targets:
        gateway = item.properties.get("GatewayIdentifier")
        if not isinstance(gateway, str) or not gateway:
            failures.append(Failure("unknown", f"{item.logical}: its Gateway does not resolve from the parameters, so "
                                    "the Gateway execution role cannot be checked", resource=item.logical,
                                    catalog=item.source))
            continue
        if gateway not in roles:
            try:
                roles[gateway] = live("bedrock-agentcore-control").get_gateway(gatewayIdentifier=gateway)["roleArn"]
            except Exception as error:  # noqa: BLE001 - typed, never swallowed
                failures.append(Failure(error_kind(error), f"Gateway {gateway} cannot be read: {_code(error)}",
                                        action="bedrock-agentcore:GetGateway", resource=gateway))
                roles[gateway] = None
        role_arn = roles[gateway]
        if role_arn is None:
            continue
        for need in run_time_needs(permissions, requirements, GATEWAY_TARGET, item.properties, account=account,
                                   region=region, partition=partition):
            line = (f"blueprints/delivery/iam/manifests/harness-permissions.yaml run_time_permissions "
                    f"{need.permission.requirement} ({need.permission.doc})")
            for target in need.resources:
                if target is None:
                    failures.append(Failure("unknown", f"{item.logical}: {need.permission.resource} does not resolve "
                                            "to an ARN, so the Gateway execution role cannot be checked",
                                            role=role_arn, resource=item.logical, catalog=line))
                    continue
                for arn, names in _resource_types().expand_targets(need.actions, target).items():
                    request = {"PolicySourceArn": role_arn, "ActionNames": names, "ResourceArns": [arn]}
                    try:
                        results = _simulate(iam, request, failures, role_arn=role_arn,
                                            catalog={action: line for action in names})
                    except ArnMismatch:
                        raise
                    except Exception as error:  # noqa: BLE001
                        failures.append(Failure(error_kind(error), f"simulation failed: {_code(error)}", role=role_arn,
                                                action="iam:SimulatePrincipalPolicy", resource=arn))
                        continue
                    failures += [Failure(_decided(result),
                        f"the Gateway execution role: {result['EvalActionName']} is {result.get('EvalDecision')} on "
                        f"{result.get('EvalResourceName', arn)} ({item.logical})", role=role_arn,
                        action=result["EvalActionName"], resource=result.get("EvalResourceName", arn), catalog=line,
                        family="" if arn == target else "companions") for result in results]
    return failures


BUDGETS_ACTION = "AWS::Budgets::BudgetsAction"


def _logical(node: Any) -> str | None:
    """The logical id a raw Ref or GetAtt names."""
    if isinstance(node, dict) and "Ref" in node:
        return node["Ref"]
    target = node.get("Fn::GetAtt") if isinstance(node, dict) else None
    return (target[0] if isinstance(target, list) else str(target).split(".", 1)[0]) if target else None


def budget_backstop_failures(live: Live, template: Mapping, env: Mapping[str, Any], *, boundary_arn: str,
                             catalog_profiles: Iterable[str], facts: dict,
                             kit_roles: Iterable[str] = ()) -> list[Failure]:
    """Each Budgets IAM action (CTL-7) can attach its deny, and the deny holds. np audit 2026-11-12: the action role's
    iam:AttachRolePolicy was never simulated, and the targets missed the role that signs model calls. Per target role:
    it exists and carries ``boundary_arn``; iam:AttachRolePolicy as the action's execution role (its template policies
    added) with the iam:PolicyARN and iam:PermissionsBoundary context is allowed; and the deny document
    (PolicyInputList) makes bedrock:InvokeModel on every catalog profile an explicitDeny. Read-only: nothing here
    executes or approves the action. Not simulated, listed in ``facts["budget_backstop_skipped"]``: an execution role
    or deny policy the stack has not created yet (its AttachRolePolicy waits for the next run), and a target role
    that does not exist and is one of ``kit_roles`` (a name the kit owns for a stage not deployed yet: not applicable
    until that stage deploys). Any other missing target role stays a finding."""
    kit_roles = set(kit_roles)
    resources = template.get("Resources") or {}
    failures: list[Failure] = []
    skipped: list[str] = []
    profiles = sorted({arn for arn in catalog_profiles if arn})
    iam = live("iam")
    for logical, body in sorted(resources.items()):
        if body.get("Type") != BUDGETS_ACTION or ("Condition" in body and condition(
                body["Condition"], env, template) is False):
            continue
        raw = body.get("Properties") or {}
        properties = evaluate(raw, env, template) or {}
        definition = (properties.get("Definition") or {}).get("IamActionDefinition") or {}
        policy_logical = _logical(((raw.get("Definition") or {}).get("IamActionDefinition") or {}).get("PolicyArn"))
        policy_arn, executor = definition.get("PolicyArn"), properties.get("ExecutionRoleArn")
        line = f"template {logical} (Budgets IAM action)"
        names = [name for name in definition.get("Roles") or () if isinstance(name, str) and name]
        if not names:
            failures.append(Failure("unknown", f"{logical}: no target role resolves from the parameters",
                                    resource=logical, catalog=line))
        targets: dict[str, str] = {}
        for name in names:
            try:
                role = iam.get_role(RoleName=name)["Role"]
            except Exception as error:  # noqa: BLE001 - typed, never swallowed
                if error_kind(error) == "not_found" and name in kit_roles:
                    skipped.append(f"{logical}: target role {name} not deployed yet (a kit stage role)")
                    continue
                failures.append(Failure(error_kind(error), f"{logical}: target role {name} cannot be read: "
                                        f"{_code(error)}", action="iam:GetRole", resource=name, catalog=line))
                continue
            targets[name] = role["Arn"]
            attached = (role.get("PermissionsBoundary") or {}).get("PermissionsBoundaryArn", "")
            if attached != boundary_arn:
                failures.append(Failure("boundary", f"{logical}: target role {name} carries boundary "
                                        f"{attached or 'none'}, expected {boundary_arn}", role=role["Arn"],
                                        resource=attached, catalog=line))
        ready = all(isinstance(value, str) and value.startswith("arn:") and "*" not in value
                    for value in (policy_arn, executor))
        if not ready:
            skipped.append(f"{logical}: its execution role or deny policy is not created yet")
        elif targets:
            documents = [policy.get("PolicyDocument") for policy in
                         (resources.get(_logical(raw.get("ExecutionRoleArn"))) or {}).get("Properties", {})
                         .get("Policies") or () if isinstance(policy, dict)]
            evaluated = [evaluate(document, env, template) for document in documents]
            request = {"PolicySourceArn": executor, "ActionNames": ["iam:AttachRolePolicy"],
                       "ResourceArns": sorted(targets.values()),
                       "PolicyInputList": [json.dumps(document) for document in evaluated if document],
                       "ContextEntries": [
                           {"ContextKeyName": "iam:PolicyARN", "ContextKeyValues": [policy_arn],
                            "ContextKeyType": "string"},
                           {"ContextKeyName": "iam:PermissionsBoundary", "ContextKeyValues": [boundary_arn],
                            "ContextKeyType": "string"}]}
            try:
                denied = _simulate(iam, request, failures, role_arn=executor,
                                   catalog={"iam:AttachRolePolicy": line})
            except ArnMismatch:
                raise
            except Exception as error:  # noqa: BLE001
                failures.append(Failure(error_kind(error), f"simulation failed: {_code(error)}", role=executor,
                                        action="iam:SimulatePrincipalPolicy", catalog=line))
                denied = []
            failures += [Failure(_decided(result), f"{logical}: the Budgets action role cannot attach the deny: "
                                 f"iam:AttachRolePolicy is {result.get('EvalDecision')} on "
                                 f"{result.get('EvalResourceName')}", role=executor, action="iam:AttachRolePolicy",
                                 resource=result.get("EvalResourceName", ""), catalog=line) for result in denied]
        deny = evaluate(((resources.get(policy_logical) or {}).get("Properties") or {}).get("PolicyDocument"),
                        env, template)
        if not deny:
            failures.append(Failure("unknown", f"{logical}: its deny policy document does not resolve",
                                    resource=str(policy_logical), catalog=line))
            continue
        if targets and not profiles:
            failures.append(Failure("unknown", f"{logical}: no catalog inference profile to simulate the deny on",
                                    action="bedrock:InvokeModel", catalog=line))
            continue
        for name, arn in sorted(targets.items()):
            request = {"PolicySourceArn": arn, "ActionNames": ["bedrock:InvokeModel"], "ResourceArns": profiles,
                       "PolicyInputList": [json.dumps(deny)]}
            try:
                results = _pages(iam, "simulate_principal_policy", "EvaluationResults", **request)
            except Exception as error:  # noqa: BLE001
                failures.append(Failure(error_kind(error), f"simulation failed: {_code(error)}", role=arn,
                                        action="iam:SimulatePrincipalPolicy", catalog=line))
                continue
            failures += [Failure("backstop_gap", f"{logical}: with the deny attached, {name} would still get "
                                 f"bedrock:InvokeModel {result.get('EvalDecision')} on {result.get('EvalResourceName')}",
                                 role=arn, action="bedrock:InvokeModel", resource=result.get("EvalResourceName", ""),
                                 catalog=line) for result in results if result.get("EvalDecision") != "explicitDeny"]
    facts["budget_backstop_skipped"] = sorted(set(skipped))
    return failures


def _statements(document: Any) -> list[dict]:
    body = (document or {}).get("Statement") if isinstance(document, dict) else None
    return [item for item in ([body] if isinstance(body, dict) else body or []) if isinstance(item, dict)]


def key_context_entries(live: Live, target: str, failures: list[Failure], cache: dict[str, list[dict]]) -> list[dict]:
    """A KMS key's tags and aliases as simulation context: the simulator does not look them up, and the boundary's key
    statements condition on them (np 2026-11-12: Verify on the kit key was a false explicitDeny without them)."""
    if ":key/" not in target or "*" in target:
        return []
    if target not in cache:
        kms = live("kms")
        try:
            tags = _pages(kms, "list_resource_tags", "Tags", KeyId=target)
            aliases = [item["AliasName"] for item in _pages(kms, "list_aliases", "Aliases", KeyId=target)]
        except Exception as error:  # noqa: BLE001
            failures.append(Failure(error_kind(error), f"key tags unreadable: {_code(error)}", resource=target))
            cache[target] = []
            return []
        cache[target] = [{"ContextKeyName": f"aws:ResourceTag/{tag['TagKey']}", "ContextKeyValues": [tag["TagValue"]],
                          "ContextKeyType": "string"} for tag in tags]
        if aliases:
            cache[target].append({"ContextKeyName": "kms:ResourceAliases", "ContextKeyValues": aliases,
                                  "ContextKeyType": "stringList"})
    return cache[target]


VIA_SERVICE = "kms:ViaService"
RUNTIME_KEY_ACTIONS = ROOT / "apps/console/infra/kms-access-matrix/references/runtime-key-actions.yaml"


@functools.cache
def data_key_operations() -> dict[str, tuple[str, ...]]:
    """IAM action -> the key actions that call makes as the caller on its resource's key (the KMS module owns them)."""
    rows = yaml.safe_load(RUNTIME_KEY_ACTIONS.read_text(encoding="utf-8"))["services"]
    return {f"{row.get('service', name)}:{call}": tuple(row["key_actions"]) for name, row in rows.items()
            for call in row["calls"]}


def _via_service_only(condition: Any) -> list[str] | None:
    """The services of a condition that is only ``StringEquals kms:ViaService``; None for any other condition."""
    inner = condition.get("StringEquals") if isinstance(condition, dict) and list(condition) == ["StringEquals"] \
        else None
    if not isinstance(inner, dict) or list(inner) != [VIA_SERVICE]:
        return None
    values = [inner[VIA_SERVICE]] if isinstance(inner[VIA_SERVICE], str) else inner[VIA_SERVICE]
    return list(values) if isinstance(values, list) and values and all(isinstance(v, str) for v in values) else None


def resource_key(live: Live, arn: str, cache: dict[str, str | None]) -> str | None:
    """The customer managed key that encrypts a DynamoDB table (or its stream or index), SQS queue or S3 bucket, read
    live; None for an AWS owned or AWS managed key (their key policies already allow the service). Raises when
    unreadable."""
    if arn not in cache:
        service, key = _service(arn), None
        if service == "dynamodb":
            table = arn.split("/stream/", 1)[0].split("/index/", 1)[0]
            key = (live("dynamodb").describe_table(TableName=table)["Table"].get("SSEDescription") or {}).get(
                "KMSMasterKeyArn")
        elif service == "sqs":
            account, name = arn.split(":")[4:6]
            sqs = live("sqs")
            url = sqs.get_queue_url(QueueName=name, QueueOwnerAWSAccountId=account)["QueueUrl"]
            key = sqs.get_queue_attributes(QueueUrl=url, AttributeNames=["KmsMasterKeyId"]).get(
                "Attributes", {}).get("KmsMasterKeyId")
        elif service == "s3":
            # shortcut: the bucket's default key; an object written with another key is not seen. Read the object's
            # SSEKMSKeyId if a role ever writes with an explicit key.
            rules = live("s3").get_bucket_encryption(Bucket=arn.split(":::", 1)[1].split("/", 1)[0])[
                "ServerSideEncryptionConfiguration"]["Rules"]
            default = (rules[0].get("ApplyServerSideEncryptionByDefault") or {}) if rules else {}
            key = default.get("KMSMasterKeyID") if str(default.get("SSEAlgorithm", "")).startswith("aws:kms") else None
        if key:
            metadata = live("kms").describe_key(KeyId=key)["KeyMetadata"]
            key = metadata["Arn"] if metadata.get("KeyManager") == "CUSTOMER" else None
        cache[arn] = key
    return cache[arn]


def runtime_role_failures(live: Live, template: Mapping, env: Mapping[str, Any], *, account: str, region: str,
                          facts: dict, by_design: Mapping[tuple[str, str], str] | None = None) -> list[Failure]:
    """Each Lambda run-time role the template defines (Console API, worker, control bundle outbox), simulated as the
    real role with this template's policies added (SimulatePrincipalPolicy PolicyInputList: the boundary and SCPs
    apply), every granted action on every resolved ARN and the ARNs of the other resource types it requires
    (tools/resource_types.py). np 2026-11-12: the outbox's CreateHostedConfigurationVersion was denied on the
    AppConfig application, a type its grant did not name. A statement conditioned only on ``kms:ViaService`` is
    simulated with each service it names as context. Each DynamoDB table (or stream), SQS queue and S3 bucket a role
    reaches is described live, and the KMS operations that call needs on its customer managed key are simulated with
    that service as ``kms:ViaService`` (np 2026-11-12, #381: the interceptors wrote the routing table without
    a Decrypt grant on its key). Not simulated, and listed in ``facts["runtime_skipped"]``:
    a role not created yet, any other conditioned statement (its context is the caller's; the key of the table, queue or bucket it reaches
    is still simulated), a wildcard action, a resource
    the parameters do not resolve, a wildcard key ARN (no key to read tags from, and the boundary's key statements
    condition on them), and a boundary denial listed in resource-type-exceptions.yaml boundary_by_design; the hermetic
    gate (tests/unit/test_iam_resource_types.py) covers their types."""
    by_design = boundary_by_design() if by_design is None else by_design
    resources = template.get("Resources") or {}
    failures: list[Failure] = []
    skipped: list[str] = []
    iam = live("iam")
    key_context: dict[str, list[dict]] = {}
    data_keys: dict[str, str | None] = {}  # table, queue or bucket ARN -> its customer managed key ARN

    def context_of(target: str) -> list[dict]:
        return key_context_entries(live, target, failures, key_context)

    for logical, body in sorted(resources.items()):
        if body.get("Type") != "AWS::IAM::Role" or ("Condition" in body and condition(
                body["Condition"], env, template) is False):
            continue
        properties = evaluate(body.get("Properties") or {}, env, template) or {}
        trust = json.dumps(properties.get("AssumeRolePolicyDocument") or {})
        if "lambda.amazonaws.com" not in trust:
            continue
        documents = [policy.get("PolicyDocument") for policy in properties.get("Policies") or ()
                     if isinstance(policy, dict)]
        for other, attached in resources.items():
            raw = (attached.get("Properties") or {}) if attached.get("Type") in ROLE_TARGETS else {}
            if {"Ref": logical} in [*(raw.get("Roles") or ()), raw.get("RoleName")] and not (
                    "Condition" in attached and condition(attached["Condition"], env, template) is False):
                documents.append((evaluate(raw, env, template) or {}).get("PolicyDocument"))
        name = _resource_name(logical, env, template)
        if not name or "*" in name:
            skipped.append(f"{logical}: not created yet")
            continue
        role_arn = arn_of("AWS::IAM::Role", name, account=account, region=region, partition=env["AWS::Partition"])
        calls: dict[tuple[str, str], set[str]] = {}  # (target ARN, kms:ViaService context or "") -> actions
        companions: set[tuple[str, str]] = set()
        reached: dict[tuple[str, str], str] = {}  # (key ARN, via) -> the table, queue or bucket it encrypts
        added = []
        keyed: dict[str, set[str]] = {}  # conditioned table, queue or bucket ARN -> actions: only its key is simulated
        for document in documents:
            kept = []
            for statement in _statements(document):
                actions = statement.get("Action")
                actions = [actions] if isinstance(actions, str) else [a for a in actions or () if isinstance(a, str)]
                arns = statement.get("Resource")
                arns = [arns] if isinstance(arns, str) else list(arns or ())
                resolved = [arn for arn in arns if isinstance(arn, str)]
                if resolved or "Resource" not in statement:
                    kept.append({**statement, **({"Resource": resolved} if "Resource" in statement else {})})
                if statement.get("Effect") != "Allow" or not actions or "Resource" not in statement:
                    continue
                if len(resolved) < len(arns) or not arns:
                    skipped.append(f"{logical} {statement.get('Sid', actions[0])}: a resource is not resolved")
                arns = resolved
                vias = [""]
                if "Condition" in statement:
                    vias = _via_service_only(statement["Condition"])
                    if vias is None:
                        skipped.append(f"{logical} {statement.get('Sid', actions[0])}: conditioned")
                        # The call's own condition is the caller's context, but the key of the table it reaches is
                        # not: still simulate that key (the shared ledger's counter rows, LeadingKeys-conditioned).
                        for arn in arns:
                            names = {a for a in actions if "*" not in a and _resource_types().applies(a, arn)}
                            if any(name in data_key_operations() for name in names):
                                keyed.setdefault(arn, set()).update(names)
                        continue
                for action in actions:
                    if "*" in action:
                        skipped.append(f"{logical} {action}: a wildcard action")
                        continue
                    for arn in arns:
                        if not _resource_types().applies(action, arn):
                            continue
                        if ":key/" in arn and "*" in arn:
                            skipped.append(f"{logical} {action} {arn}: wildcard key: tag-conditioned boundary")
                            continue
                        for target, names in _resource_types().expand_targets([action], arn).items():
                            for via in vias:
                                calls.setdefault((target, via), set()).update(names)
                            if target != arn:
                                companions.update((target, name) for name in names)
            if kept:
                added.append(kept)
        added = policy_inputs(added)
        for target, names in [*((target, names) for (target, _via), names in calls.items()), *keyed.items()]:
            operations = sorted({operation for name in names for operation in data_key_operations().get(name, ())})
            if not operations or "*" in target:
                continue
            try:
                key = resource_key(live, target, data_keys)
            except Exception as error:  # noqa: BLE001 - unknown stays unknown: a typed finding, never a pass
                if error_kind(error) == "not_found":
                    skipped.append(f"{logical} {target}: not created yet, its key is unknown")
                else:
                    failures.append(Failure(error_kind(error), f"run-time role {logical}: the key of {target} is "
                                            f"unreadable: {_code(error)}", role=role_arn, resource=target))
                continue
            if key:
                via = f"{_service(target)}.{region}.amazonaws.com"
                calls.setdefault((key, via), set()).update(operations)
                reached.setdefault((key, via), target)
        try:
            iam.get_role(RoleName=name)
        except Exception as error:  # noqa: BLE001
            if error_kind(error) == "not_found":
                skipped.append(f"{logical}: not created yet")
                continue
            failures.append(Failure(error_kind(error), f"run-time role unreadable: {_code(error)}", role=role_arn,
                                    action="iam:GetRole"))
            continue
        line = f"template {logical} (run-time role)"
        for (target, via), names in sorted(calls.items()):
            names = sorted(names)
            context = [*context_of(target), *([{"ContextKeyName": VIA_SERVICE, "ContextKeyValues": [via],
                                                "ContextKeyType": "string"}] if via else [])]
            for start in range(0, len(names), SIMULATE_BATCH):
                request = {"PolicySourceArn": role_arn, "ActionNames": names[start:start + SIMULATE_BATCH],
                           "ResourceArns": [target], "PolicyInputList": added}
                if context:
                    request["ContextEntries"] = context
                try:
                    results = _simulate(iam, request, failures, role_arn=role_arn,
                                        catalog={action: line for action in names})
                except ArnMismatch:
                    raise
                except Exception as error:  # noqa: BLE001
                    failures.append(Failure(error_kind(error), f"simulation failed: {_code(error)}", role=role_arn,
                                            action="iam:SimulatePrincipalPolicy", resource=target))
                    continue
                for result in results:
                    kind, action = _decided(result), result["EvalActionName"]
                    if kind == "boundary" and (logical, action) in by_design:
                        skipped.append(f"{logical} {action}: boundary by design ({by_design[logical, action]})")
                        continue
                    missing = result.get("MissingContextValues") or []
                    through = f" via {via}" if via else ""
                    if (target, via) in reached:
                        through += f", the key of {reached[target, via]} it reaches"
                    failures.append(Failure(
                        kind, f"run-time role {logical}: {action} is {result.get('EvalDecision')} on "
                        f"{result.get('EvalResourceName', target)}{through}" + (
                            f"; missing context {', '.join(missing)}" if missing else ""),
                        role=role_arn, action=action, resource=result.get("EvalResourceName", target), catalog=line,
                        family="companions" if (target, action) in companions else ""))
    facts["runtime_skipped"] = sorted(set(skipped))
    return failures


SIMULATE_DOCUMENTS, SIMULATE_DOCUMENT_CHARS = 10, 131072  # SimulatePrincipalPolicy PolicyInputList limits


def policy_inputs(documents: list[list[dict]]) -> list[str]:
    """The template's policy statements as at most 10 PolicyInputList documents (the API's limit; np 2026-12-09: the
    Console role's 11th policy refused every simulation). Identity-policy allows add up, so merging documents does not
    change a decision; a repeated Sid gets a suffix, because a Sid is unique within one document."""
    statements, seen = [], set()
    for statement in (item for document in documents for item in document):
        sid = statement.get("Sid")
        if sid:
            unique, n = sid, 1
            while unique in seen:
                n += 1
                unique = f"{sid}{n}"
            seen.add(unique)
            statement = {**statement, "Sid": unique}
        statements.append(statement)
    chunks: list[list[dict]] = [[]]
    for statement in statements:
        if chunks[-1] and len(json.dumps({"Version": "2012-10-17", "Statement": [*chunks[-1], statement]})) \
                > SIMULATE_DOCUMENT_CHARS:
            chunks.append([])
        chunks[-1].append(statement)
    if len(chunks) > SIMULATE_DOCUMENTS:
        raise ValueError(f"the template's policies need {len(chunks)} simulation documents, over {SIMULATE_DOCUMENTS}")
    return [json.dumps({"Version": "2012-10-17", "Statement": chunk}) for chunk in chunks if chunk]


def _simulate(iam, request: dict, failures: list[Failure], *, role_arn: str, catalog: Mapping[str, str]) -> list[dict]:
    """The results that are not ``allowed``. An action the simulator does not know is a typed failure (the
    requirements entry names it wrongly) and the rest are simulated without it. An implicit deny with no matched
    statement and no boundary decision is an action that does not apply to that resource type: it is simulated
    again on ``*``, as IAM evaluates it."""
    mismatched = [(action, arn) for action in request["ActionNames"] for arn in request["ResourceArns"]
                  if arn != "*" and not _resource_types().applies(action, arn)]
    if mismatched:
        raise ArnMismatch(f"simulated on an ARN of a type the action does not list: {mismatched}")
    try:
        results = _pages(iam, "simulate_principal_policy", "EvaluationResults", **request)
    except Exception as error:
        if not _code(error).startswith("InvalidInput") or len(request["ActionNames"]) == 1:
            raise
        # The simulator refuses some action batches it accepts one by one: simulate each, name the ones it refuses.
        results = []
        for name in request["ActionNames"]:
            try:
                results += _pages(iam, "simulate_principal_policy", "EvaluationResults",
                                  **{**request, "ActionNames": [name]})
            except Exception as single:  # noqa: BLE001
                if not _code(single).startswith("InvalidInput"):
                    raise
                failures.append(Failure("unknown", f"{name}: the simulator refuses it ({_code(single)})",
                                        role=role_arn, action=name, catalog=catalog.get(name, "")))
    denied = [item for item in results if item.get("EvalDecision") != "allowed"]
    inapplicable = sorted({item["EvalActionName"] for item in denied if item.get("EvalDecision") == "implicitDeny"
                           and not item.get("MatchedStatements") and not item.get("PermissionsBoundaryDecisionDetail")
                           and request["ResourceArns"] != ["*"] and "ResourcePolicy" not in request})
    if inapplicable:
        again = _pages(iam, "simulate_principal_policy", "EvaluationResults",
                       **{**request, "ActionNames": inapplicable, "ResourceArns": ["*"]})
        allowed = {item["EvalActionName"] for item in again if item.get("EvalDecision") == "allowed"}
        denied = [item for item in denied if item["EvalActionName"] not in allowed]
    return denied


def _role_properties(properties: Mapping[str, Any]) -> Iterable[str]:
    """Role ARNs in top-level properties named for a role (Role, RoleArn, ExecutionRoleArn): what is passed."""
    for name, value in properties.items():
        if "role" in name.lower() and isinstance(value, str) and ":role/" in value:
            yield value


def _key_policy_for_simulation(policy: str, key_arn: str) -> str:
    """In a key policy ``Resource: "*"`` means this key; the simulator only takes ARNs, so it gets the key's."""
    document = json.loads(policy)
    statements = document["Statement"] if isinstance(document["Statement"], list) else [document["Statement"]]
    for statement in statements:
        if statement.get("Resource") == "*" or statement.get("Resource") == ["*"]:
            statement["Resource"] = key_arn
    return json.dumps(document)


def _called(item: _Resource, action: str) -> bool:
    without, needed = CALLED_ONLY_WITHOUT.get((item.kind, action)), CALLED_ONLY_WITH.get((item.kind, action))
    return (without is None or without not in item.properties) and (needed is None or needed in item.properties)


def _tags(declared: Any) -> dict[str, str]:
    if isinstance(declared, list):
        return {tag["Key"]: tag["Value"] for tag in declared if isinstance(tag, dict)
                and isinstance(tag.get("Key"), str) and isinstance(tag.get("Value"), str)}
    return {key: value for key, value in declared.items() if isinstance(value, str)} \
        if isinstance(declared, dict) else {}


def _same_template_key(raw: Any, template: Mapping) -> dict | None:
    """The AWS::KMS::Key resource a raw ``Ref``/``GetAtt`` names in the same template, if it does."""
    if isinstance(raw, dict) and len(raw) == 1:
        (function, argument), = raw.items()
        logical = argument if function == "Ref" else (argument[0] if isinstance(argument, list)
                                                      else str(argument).split(".")[0]) \
            if function == "Fn::GetAtt" else None
        resource = (template.get("Resources") or {}).get(logical) if logical else None
        if resource and resource.get("Type") == "AWS::KMS::Key":
            return resource
    return None


def iam_limit(resource_type: str, name: str) -> int:
    """An IAM size or count limit from resource-requirements (``limits``); sizes count JSON without whitespace."""
    with _LOAD_LOCK:
        if "aigp_resource_requirements" not in sys.modules:
            spec = importlib.util.spec_from_file_location("aigp_resource_requirements",
                                                          Path(__file__).with_name("resource_requirements.py"))
            module = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = module
            spec.loader.exec_module(module)
    return sys.modules["aigp_resource_requirements"].limit(resource_type, name)


def managed_policy_counts(template: Mapping, present: Callable[[Mapping], bool] = lambda body: True) -> dict[str, int]:
    """Managed policies attached to each role: its ManagedPolicyArns and the ManagedPolicy resources naming it."""
    resources = template.get("Resources") or {}
    counts = {}
    for name, body in resources.items():
        if body.get("Type") == "AWS::IAM::Role" and present(body):
            arns = (body.get("Properties") or {}).get("ManagedPolicyArns") or []
            counts[name] = len(arns) if isinstance(arns, list) else 1  # an intrinsic list: counted as one, a floor
    for body in resources.values():
        if body.get("Type") == "AWS::IAM::ManagedPolicy" and present(body):
            for role in (body.get("Properties") or {}).get("Roles") or ():
                if isinstance(role, dict) and role.get("Ref") in counts:
                    counts[role["Ref"]] += 1
    return counts


_UNKNOWN_VALUE = "x" * 100  # a value only the deploy decides (GetAtt, a new resource's name): a full ARN, to err high


def _policy_size(document: Any, env: Mapping[str, Any], template: Mapping) -> int:
    def known(node):
        if node is None:
            return _UNKNOWN_VALUE
        if isinstance(node, dict):
            return {key: known(value) for key, value in node.items()}
        if isinstance(node, list):
            return [known(item) for item in node]
        return node
    return len(json.dumps(known(evaluate(document, env, template)), separators=(",", ":")))


def policy_size_failures(template: Mapping, env: Mapping[str, Any]) -> list[Failure]:
    """The planned template's IAM policies fit IAM's size limits (np 15 Nov: the Console API role's inline
    policies passed 10,240 bytes and the update rolled back after CloudFormation started)."""
    resources = template.get("Resources") or {}

    def present(body):
        return "Condition" not in body or condition(body["Condition"], env, template) is not False

    def own(body):  # a role's own Policies entries, each possibly an Fn::If (the branch its condition picks)
        entries = [evaluate(item, env, template) for item in (body.get("Properties") or {}).get("Policies") or ()]
        return sum(_policy_size(item["PolicyDocument"], env, template) for item in entries
                   if isinstance(item, dict) and "PolicyDocument" in item)

    inline = {name: own(body) for name, body in resources.items()
              if body.get("Type") == "AWS::IAM::Role" and present(body)}
    for body in resources.values():
        if body.get("Type") == "AWS::IAM::Policy" and present(body):
            for role in (body.get("Properties") or {}).get("Roles") or ():
                if isinstance(role, dict) and role.get("Ref") in inline:
                    inline[role["Ref"]] += _policy_size(body["Properties"]["PolicyDocument"], env, template)
    inline_limit = iam_limit("AWS::IAM::Role", "inline_policy_bytes")
    managed_limit = iam_limit("AWS::IAM::ManagedPolicy", "document_chars")
    count_limit = iam_limit("AWS::IAM::Role", "managed_policies")
    failures = [Failure("quota", f"{role}: inline policies would be {size} bytes, over IAM's {inline_limit} per "
                                 "role; move one to an AWS::IAM::ManagedPolicy", resource=role, action="iam:PutRolePolicy")
                for role, size in sorted(inline.items()) if size > inline_limit]
    failures += [Failure("quota", f"{role}: {count} managed policies attached, over IAM's {count_limit} per role",
                         resource=role, action="iam:AttachRolePolicy")
                 for role, count in sorted(managed_policy_counts(template, present).items()) if count > count_limit]
    for name, body in sorted(resources.items()):
        if body.get("Type") == "AWS::IAM::ManagedPolicy" and present(body):
            size = _policy_size(body["Properties"]["PolicyDocument"], env, template)
            if size > managed_limit:
                failures.append(Failure("quota", f"{name}: managed policy would be {size} characters, over IAM's "
                                                 f"{managed_limit}", resource=name, action="iam:CreatePolicy"))
    return failures


def quota_failures(live: Live, resources: list[_Resource], *, region: str,
                   env: Mapping[str, Any] | None = None, template: Mapping | None = None) -> list[Failure]:
    """Count quotas of the types QUOTAS lists, for the resources this deploy adds; a per-parent quota (``scope``)
    is counted on each parent. Above QUOTA_WARN of a limit reports (quota_warnings); past it blocks."""
    physical = (env or {}).get(PHYSICAL) or {}
    declared = (template or {}).get("Resources") or {}
    adds: dict[tuple[str, str | None], int] = {}
    failures = []
    for item in resources:
        if item.kind in QUOTAS and not item.physical:
            scope = QUOTAS[item.kind].scope
            parent = item.properties.get(scope) if scope else None
            logical = _logical(item.raw.get(scope)) if scope else None
            if scope and not isinstance(parent, str) and physical.get(logical):
                parent = physical[logical]  # a GetAtt on a parent the stack already has: its physical id
            if scope and not isinstance(parent, str):
                if logical not in declared:  # a parent this deploy creates starts empty
                    failures.append(Failure("unknown", f"{item.logical}: {scope} does not resolve from the parameters, "
                                            "so its quota headroom cannot be read", resource=item.logical,
                                            catalog=f"deploy_preflight.QUOTAS[{item.kind}]"))
                continue
            adds[(item.kind, parent)] = adds.get((item.kind, parent), 0) + 1
    for (kind, parent), count in sorted(adds.items()):
        quota = QUOTAS[kind]
        where = f"{kind} on {parent}" if parent else kind
        try:
            cache = getattr(live, "cache", None)
            held = {"kind": "quota", "region": quota.region, "service": quota.service, "code": quota.code}
            limit = cache.get(held) if cache else None
            if limit is None:
                limit = live("service-quotas", quota.region).get_service_quota(
                    ServiceCode=quota.service, QuotaCode=quota.code)["Quota"]["Value"]
                if cache:
                    cache.put(held, limit)
            client = lambda name: live(name, quota.region if name == "iam" else None)  # noqa: E731
            used = quota.count(client, parent) if quota.scope else quota.count(client)
        except Exception as error:  # noqa: BLE001 - unknown headroom is a failure, never a pass
            failures.append(Failure(error_kind(error), f"{quota.service} {quota.code} headroom unreadable: "
                                    f"{_code(error)}", resource=where, catalog=f"deploy_preflight.QUOTAS[{kind}]"))
            continue
        if used + count > limit:
            failures.append(Failure("quota", f"{quota.service} {quota.code}: {used} used + {count} new > {int(limit)}",
                                    resource=where, catalog=f"deploy_preflight.QUOTAS[{kind}]"))
        elif used + count > QUOTA_WARN * limit:
            failures.append(Failure("quota", f"{quota.service} {quota.code}: {used} used + {count} new is over "
                                    f"{QUOTA_WARN:.0%} of {int(limit)}", resource=where,
                                    catalog=f"deploy_preflight.QUOTAS[{kind}]", family="quota_warnings"))
    return failures


LAMBDA_TYPES = ("AWS::Lambda::Function", "AWS::Serverless::Function")


def _chosen(node: Any, env: Mapping[str, Any], template: Mapping) -> Any:
    """The branch a (nested) Fn::If picks; None when its condition is unknown."""
    while isinstance(node, dict) and set(node) == {"Fn::If"}:
        picked = condition(node["Fn::If"][0], env, template)
        if picked is None:
            return None
        node = node["Fn::If"][1 if picked else 2]
    return node


def lambda_environment_failures(template: Mapping, env: Mapping[str, Any]) -> list[Failure]:
    """Each function's environment fits Lambda's limit (resource requirements). Only the known values count: a
    known size over the limit blocks (quotas); a value only the deploy decides is never guessed into a refusal
    (np 18 Nov: 15 such values at 100 characters each made ConsoleApiFunction 4,242 bytes, about 2.7 KB real), so
    one that could pass the limit, or a known size over QUOTA_WARN, is reported (quota_warnings, never blocks)."""
    limit = iam_limit("AWS::Lambda::Function", "environment_bytes")
    failures = []
    for name, body in sorted((template.get("Resources") or {}).items()):
        if body.get("Type") not in LAMBDA_TYPES or ("Condition" in body and condition(
                body["Condition"], env, template) is False):
            continue
        variables = ((body.get("Properties") or {}).get("Environment") or {}).get("Variables")
        if not variables:
            continue
        known, unknown = {}, []
        for key, raw in (variables.items() if isinstance(variables, dict) else ()):
            node = _chosen(raw, env, template)
            if node == {"Ref": "AWS::NoValue"}:
                continue
            value = evaluate(node, env, template) if node is not None else None
            if isinstance(value, str):
                known[key] = value
            else:
                unknown.append(key)
        if not isinstance(variables, dict):
            unknown = ["Variables"]
        size = len(json.dumps(known, separators=(",", ":")))
        most = size + sum(len(key) + len(_UNKNOWN_VALUE) + 6 for key in unknown)  # "key":"value", per entry
        line = f"{name}: environment is {size} bytes of Lambda's {limit}"
        if size > limit:
            failures.append(Failure("quota", f"{line}; move values to a parameter or the configuration artifact",
                                    resource=name, action="lambda:UpdateFunctionConfiguration"))
        elif unknown and most > limit:
            failures.append(Failure("unknown", f"{line} known, plus {len(unknown)} values only the deploy decides "
                                    f"({', '.join(sorted(unknown))}); not counted", resource=name,
                                    family="quota_warnings"))
        elif size > QUOTA_WARN * limit:
            failures.append(Failure("quota", f"{line}, over {QUOTA_WARN:.0%}", resource=name, family="quota_warnings"))
    return failures


def concurrency_failures(live: Live, resources: list[_Resource]) -> list[Failure]:
    """Fail when the template's Lambda reserved concurrency would leave the unreserved pool below its floor."""
    wanted = {item.logical: int(item.properties["ReservedConcurrentExecutions"]) for item in resources
              if item.kind == "AWS::Lambda::Function"
              and str(item.properties.get("ReservedConcurrentExecutions", "")).isdigit()}
    if not wanted:
        return []
    try:
        lambdas = live("lambda")
        unreserved = lambdas.get_account_settings()["AccountLimit"]["UnreservedConcurrentExecutions"]
        current = 0
        for item in resources:  # an existing function's reservation is already outside the unreserved pool
            if item.logical in wanted and item.physical:
                current += lambdas.get_function_concurrency(FunctionName=item.physical).get(
                    "ReservedConcurrentExecutions", 0)
    except Exception as error:  # noqa: BLE001
        return [Failure(error_kind(error), f"Lambda concurrency unreadable: {_code(error)}",
                        action="lambda:GetAccountSettings")]
    needed = sum(wanted.values()) - current
    if unreserved - needed < LAMBDA_UNRESERVED_FLOOR:
        return [Failure("concurrency", f"reserving {needed} more leaves {unreserved - needed} unreserved, below "
                        f"Lambda's floor of {LAMBDA_UNRESERVED_FLOOR} ({', '.join(sorted(wanted))})",
                        resource="AWS::Lambda::Function", catalog="ReservedConcurrentExecutions")]
    return []


_PROFILE_ID = re.compile(r"^(?:us|eu|apac|global|jp|au|ca|us-gov)\.|^arn:")


def model_failures(live: Live, model_ids: Iterable[str]) -> list[Failure]:
    """Fail when a model ID has no active inference profile or a model behind it is not usable in the Region."""
    failures, bedrock = [], live("bedrock")
    for model_id in sorted(set(model_ids)):
        try:
            profile = bedrock.get_inference_profile(inferenceProfileIdentifier=model_id)
        except Exception as error:  # noqa: BLE001
            if error_kind(error) == "not_found" and not _PROFILE_ID.match(model_id):
                profile = {"status": "ACTIVE", "models": [{"modelArn": model_id}]}  # a foundation model id
            else:
                failures.append(Failure("inference_profile" if error_kind(error) == "not_found"
                                        else error_kind(error), f"no inference profile {model_id} in the Region: "
                                        f"{_code(error)}", action="bedrock:GetInferenceProfile", resource=model_id))
                continue
        if profile.get("status") != "ACTIVE":
            failures.append(Failure("inference_profile", f"{model_id} is {profile.get('status')}", resource=model_id))
        for model in sorted({item["modelArn"].rsplit("/", 1)[-1] for item in profile.get("models") or ()}):
            try:
                found = bedrock.get_foundation_model_availability(modelId=model)
            except Exception as error:  # noqa: BLE001
                failures.append(Failure(error_kind(error), f"{model} access unreadable: {_code(error)}",
                                        action="bedrock:GetFoundationModelAvailability", resource=model))
                continue
            state = {"authorization": found.get("authorizationStatus"),
                     "entitlement": found.get("entitlementAvailability"),
                     "region": found.get("regionAvailability"),
                     "agreement": (found.get("agreementAvailability") or {}).get("status")}
            if state != {"authorization": "AUTHORIZED", "entitlement": "AVAILABLE", "region": "AVAILABLE",
                         "agreement": "AVAILABLE"}:
                failures.append(Failure("model_access", f"{model} (via {model_id}) is not usable: {state}",
                                        resource=model))
    return failures


_SSM_REFERENCE = re.compile(r"\{\{resolve:ssm(?:-secure)?:([^:}]+)")
_LAMBDA_ARN = re.compile(r"^arn:[a-z-]+:lambda:[a-z0-9-]+:\d{12}:function:([\w-]+)(?::([\w$-]+))?$")
_ROLE_ARN = re.compile(r"^arn:[a-z-]+:iam::\d{12}:role/(?:[\w+=,.@/-]*/)?([\w+=,.@-]+)$")


def resolve_ssm_parameters(live: Live, template: Mapping, env: dict[str, Any]) -> list[Failure]:
    """An ``AWS::SSM::Parameter::Value<...>`` parameter holds an SSM name: it must exist, and checks read its value."""
    failures = []
    for name, spec in sorted((template.get("Parameters") or {}).items()):
        if not str((spec or {}).get("Type", "")).startswith("AWS::SSM::Parameter::Value") or not env.get(name):
            continue
        try:
            value = live("ssm").get_parameter(Name=str(env[name]))["Parameter"]["Value"]
        except Exception as error:  # noqa: BLE001
            failures.append(Failure(error_kind(error), f"parameter {name}: SSM {env[name]}: {_code(error)}",
                                    action="ssm:GetParameter", resource=str(env[name])))
            continue
        env[name] = [item.strip() for item in value.split(",")] if "List<" in spec["Type"] else value
    return failures


def _outside_conditions(value: Any) -> Iterable[str]:
    """Strings outside IAM ``Condition`` blocks: an ``aws:PrincipalArn`` there is a pattern, so the role it names may
    not exist yet (np 2026-12-08: the boundary exempts aigp-np-provisioning-cfn before np-provisioning creates it)."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key != "Condition":
                yield from _outside_conditions(item)
    elif isinstance(value, list):
        for item in value:
            yield from _outside_conditions(item)
    elif isinstance(value, str):
        yield value


def reference_failures(live: Live, template: Mapping, env: Mapping[str, Any], resources,
                       producers: Mapping[str, str] | None = None) -> list[Failure]:
    """Roles, SSM names and the Lambda functions, versions and aliases the parameters name exist; NoSuchEntity and
    AccessDenied stay apart. ``producers``: parameter -> the producer stack output that holds its current value."""
    values = [value for item in resources for value in _outside_conditions(item.properties)]
    values += [value for value in env.values() if isinstance(value, str)]
    made = {_name(item) for item in resources if item.kind == "AWS::IAM::Role"} | {
        _resource_name(logical, env, template) for logical, body in (template.get("Resources") or {}).items()
        if body.get("Type") == "AWS::IAM::Role"}
    roles = sorted({match[1] for value in values if (match := _ROLE_ARN.match(value))} - made)
    names = {name for value in strings(template.get("Resources") or {}) for name in _SSM_REFERENCE.findall(value)}
    failures = []
    for name in roles:
        try:
            live("iam").get_role(RoleName=name)
        except Exception as error:  # noqa: BLE001
            failures.append(Failure(error_kind(error), f"referenced role {name}: {_code(error)}",
                                    action="iam:GetRole", resource=name))
    for name in sorted(names):
        try:
            live("ssm").get_parameter(Name=name)
        except Exception as error:  # noqa: BLE001
            failures.append(Failure(error_kind(error), f"referenced SSM parameter {name}: {_code(error)}",
                                    action="ssm:GetParameter", resource=name))
    # A pinned version a producer stack replaced is gone (np 2026-11-12: aigp-np-hookup named :2 after :3 replaced it).
    for key in sorted(template.get("Parameters") or {}):
        for arn in sorted(set(strings(env.get(key)))):
            if not (match := _LAMBDA_ARN.match(arn)):
                continue
            try:
                live("lambda").get_function(FunctionName=match[1], **({"Qualifier": match[2]} if match[2] else {}))
            except Exception as error:  # noqa: BLE001
                owner = (producers or {}).get(key)
                failures.append(Failure(error_kind(error), f"parameter {key} names Lambda {arn}: {_code(error)}" + (
                    f"; its producer {owner}" if owner else ""), action="lambda:GetFunction", resource=arn))
    return failures


def fixed_name_failures(live: Live, resources: list[_Resource]) -> list[Failure]:
    """A name the stack fixes is free unless this stack already owns it (Cloud Control read by identifier)."""
    failures = []
    for item in resources:
        if item.physical:
            continue  # this stack already owns it
        form = ARNS.get(item.kind)
        props = {*(getattr(item.entry, "fixed_names", ()) or ()),
                 *((form.name_property,) if form and form.identifier else ())}
        for prop in sorted(props):
            name = item.properties.get(prop)
            if not isinstance(name, str):
                continue
            try:
                live("cloudcontrol").get_resource(TypeName=item.kind, Identifier=name)
            except Exception as error:  # noqa: BLE001
                if not _code(error).startswith("ResourceNotFoundException"):
                    failures.append(Failure(error_kind(error), f"cannot tell whether {item.kind} {name} is free: "
                                            f"{_code(error)}", action="cloudcontrol:GetResource", resource=name,
                                            catalog=f"{item.source} fixed_names.{prop}"))
                continue
            failures.append(Failure("name_taken", f"{item.kind} {name} ({item.logical}.{prop}) already exists "
                                    "outside this stack", resource=name, catalog=f"{item.source} fixed_names.{prop}"))
    return failures


def _documents(iam, role_name: str) -> list[dict]:
    documents = [iam.get_role_policy(RoleName=role_name, PolicyName=name)["PolicyDocument"]
                 for name in _pages(iam, "list_role_policies", "PolicyNames", RoleName=role_name)]
    for policy in _pages(iam, "list_attached_role_policies", "AttachedPolicies", RoleName=role_name):
        version = iam.get_policy(PolicyArn=policy["PolicyArn"])["Policy"]["DefaultVersionId"]
        documents.append(iam.get_policy_version(PolicyArn=policy["PolicyArn"], VersionId=version)
                         ["PolicyVersion"]["Document"])
    return documents


def drift_failures(iam, role_arn: str, role_name: str, catalog_path: Path, facts: dict) -> list[Failure]:
    """The role's live Allow actions are all in its IAM catalog entry; the live policy digest is bound."""
    try:
        documents = _documents(iam, role_name)
    except Exception as error:  # noqa: BLE001
        return [Failure(error_kind(error), f"role policies unreadable: {_code(error)}", role=role_arn,
                        action="iam:GetRolePolicy")]
    documents = [json.loads(item) if isinstance(item, str) else item for item in documents]
    facts["role_policy_digest"] = digest(documents)
    entry = catalog_actions(role_name, catalog_path)
    where = str(catalog_path.relative_to(ROOT)) if catalog_path.is_relative_to(ROOT) else str(catalog_path)
    if entry is None:
        return [Failure("role_drift", "the role has no single IAM catalog entry", role=role_arn, catalog=where)]
    role_id, allowed = entry
    statements = [statement for document in documents for statement in
                  ([document["Statement"]] if isinstance(document["Statement"], dict) else document["Statement"])
                  if statement.get("Effect") == "Allow"]
    live_actions = {action for statement in statements for action in
                    ([statement["Action"]] if isinstance(statement.get("Action"), str) else statement.get("Action")
                     or ())}
    facts["not_action_statements"] = sum(1 for statement in statements if "NotAction" in statement)
    extra = sorted(action for action in live_actions
                   if not any(fnmatch.fnmatchcase(action.lower(), pattern.lower()) for pattern in allowed))
    return [Failure("role_drift", f"{action} is in the live policy but not in the catalog", role=role_arn,
                    action=action, catalog=f"{where} roles[{role_id}]") for action in extra]
