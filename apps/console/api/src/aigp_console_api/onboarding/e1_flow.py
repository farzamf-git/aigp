"""The E1 shared-platform flow: adopt or set up the shared Gateway (plan WP EXE-3, gaps 56, 67, 32).

The same deterministic steps as the per-stage flow (EXE-1), for the platform every use case
shares: the Gateway execution role, the Gateway with its policy engine, the shared (hub) MCP
servers as targets, the baseline permit policies and the interceptors. Every step is "create if
absent, else read back and verify", so a run on the existing AIGP demo Gateway makes zero create
calls. A failed read-back is the only path to a re-create, and only for a step a human approved.
A failure after a create runs the compensation (removes the bootstrap trust), returns the call
list and stops for a human-approved re-run: never a blind retry. Outputs pass as typed state.
"""

from __future__ import annotations

import base64
import hashlib
import re
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any, Protocol
from urllib.parse import quote

from pydantic import Field

from agentic_harness.core.control_bundle import ControlBundle
from agentic_harness.core.control_catalog import CatalogLevel, ControlCatalog, RegistryLifecycle
from agentic_harness.shared.config.canonical import canonical_bytes, content_digest
from agentic_harness.shared.contracts import ImmutableSchema
from agentic_harness_delivery.deployment.hookup_kit import PlatformFact, PlatformFactsReceipt
from aigp_console_api.build_review import IamAnalysisReport, RuleResult, RuleStatus, iam_results
from aigp_console_api.onboarding.hookup_flow import PreflightFailed, SpokeMcpTarget

E1_STAGE = "e1"

# F5.2: the fresh-Gateway setup order as one dependency list. Each step needs only what it names.
SETUP_DEPENDS_ON: Mapping[str, tuple[str, ...]] = {
    "execution_role": (),
    "gateway": ("execution_role",),
    "targets": ("gateway",),
    "policies": ("targets",),  # baseline permits after the targets, before any client is admitted
    "interceptors": ("gateway", "policies"),
}


def setup_order(depends_on: Mapping[str, tuple[str, ...]] = SETUP_DEPENDS_ON) -> tuple[str, ...]:
    """A dependency order of the steps; a cycle or an unknown dependency fails closed."""
    order: list[str] = []
    pending = dict(depends_on)
    while pending:
        ready = sorted(name for name, needs in pending.items() if all(item in order for item in needs))
        if not ready:
            raise ValueError(f"the setup order has a cycle or an unknown step: {', '.join(sorted(pending))}")
        order += ready
        for name in ready:
            del pending[name]
    return tuple(order)


def teardown_order(depends_on: Mapping[str, tuple[str, ...]] = SETUP_DEPENDS_ON) -> tuple[str, ...]:
    """F11.3: the reverse of setup, so the interceptor stack goes before the Gateway and its role."""
    return tuple(reversed(setup_order(depends_on)))


class ReadBackFailed(RuntimeError):
    """A resource exists but does not verify; only a human-approved re-create may follow."""


class HumanRerunRequired(RuntimeError):
    """A step failed after this run created something; compensation ran and the run stopped."""

    def __init__(self, message: str, calls: tuple[str, ...]) -> None:
        super().__init__(message)
        self.calls = calls


class Step(Protocol):
    """One E1 step. ``state`` holds the typed outputs of the steps before it (D9)."""

    name: str

    def read(self, state: Mapping[str, str]) -> Mapping[str, str] | None: ...
    def frozen(self, observed: Mapping[str, str], state: Mapping[str, str]) -> list[str]: ...
    def problems(self, observed: Mapping[str, str], state: Mapping[str, str]) -> list[str]: ...
    def create(self, state: Mapping[str, str]) -> None: ...


class E1Run(ImmutableSchema):
    state: dict[str, str]
    calls: tuple[str, ...]  # the flow's own recorded call list: the primary zero-create evidence
    created: tuple[str, ...]


def run_e1(steps: Mapping[str, Step], *, approved_recreate: frozenset[str] = frozenset(),
           compensate: Callable[[Mapping[str, str]], None] | None = None,
           order: tuple[str, ...] | None = None) -> E1Run:
    """Run every step in the setup order: adopt what verifies, create what is absent."""
    order = setup_order() if order is None else order
    missing = sorted(set(order) - set(steps))
    if missing:
        raise PreflightFailed(f"no E1 step for {', '.join(missing)}")
    state: dict[str, str] = {}
    calls: list[str] = []
    created: list[str] = []
    for name in order:
        step = steps[name]
        try:
            calls.append(f"read:{name}")
            observed = step.read(state)
            if observed is not None:
                frozen = step.frozen(observed, state)
                if frozen:  # F1.2: name and KmsKeyArn are set at create, never changed
                    raise PreflightFailed(f"{name}: create-time-only values differ: {'; '.join(frozen)}")
                problems = step.problems(observed, state)
                if problems and name not in approved_recreate:
                    raise ReadBackFailed(f"{name} does not verify: {'; '.join(problems)}")
            if observed is None or problems:
                calls.append(f"create:{name}")
                created.append(name)
                step.create(state)
                calls.append(f"read_back:{name}")
                observed = step.read(state)
                if observed is None or step.problems(observed, state):
                    raise ReadBackFailed(f"{name} does not verify after create")
        except Exception as error:
            if not created:
                raise
            if compensate is not None:
                calls.append("compensate")
                compensate(state)
            raise HumanRerunRequired(f"E1 stopped at {name}: {error}", tuple(calls)) from error
        state.update(observed)
    return E1Run(state=state, calls=tuple(calls), created=tuple(created))


# --- CloudFormation-backed steps (role, Gateway, interceptors) ------------------------------------


class StackStep:
    """A step backed by one of the existing shared templates; outputs become typed state."""

    def __init__(self, name: str, cfn, *, stack_name: str, template_url: str,
                 parameters: Callable[[Mapping[str, str]], Mapping[str, str]],
                 required_outputs: tuple[str, ...], frozen_parameters: tuple[str, ...] = (),
                 client_token: str, before_create: Callable[[Mapping[str, str]], object] | None = None) -> None:
        # before_create: on a fresh account, shared_gateway_bootstrap.validate for the stage; a raise blocks the write
        self.name, self._cfn, self._stack, self._before = name, cfn, stack_name, before_create
        self._url, self._parameters, self._outputs = template_url, parameters, required_outputs
        self._frozen, self._token = frozen_parameters, client_token

    def _describe(self) -> dict | None:
        from botocore.exceptions import ClientError

        try:
            stacks = self._cfn.describe_stacks(StackName=self._stack)["Stacks"]
        except ClientError as error:
            if "does not exist" in str(error.response.get("Error", {}).get("Message", "")):
                return None
            raise
        return stacks[0] if stacks else None

    def read(self, state):
        stack = self._describe()
        if stack is None or stack.get("StackStatus") == "DELETE_COMPLETE":
            return None
        self._observed = stack
        return {item["OutputKey"]: item["OutputValue"] for item in stack.get("Outputs") or []}

    def frozen(self, observed, state):
        current = {item["ParameterKey"]: item.get("ParameterValue") for item in self._observed.get("Parameters") or []}
        wanted = self._parameters(state)
        return [f"{key} is {current.get(key)!r}, the plan has {wanted.get(key)!r}"
                for key in self._frozen if key in wanted and current.get(key) != wanted[key]]

    def problems(self, observed, state):
        status = self._observed.get("StackStatus", "")
        found = [] if status in {"CREATE_COMPLETE", "UPDATE_COMPLETE"} else [f"stack status {status}"]
        return found + [f"output {key} is missing" for key in self._outputs if not observed.get(key)]

    def create(self, state):
        if self._before is not None:
            self._before(self._parameters(state))
        self._cfn.create_stack(
            StackName=self._stack, TemplateURL=self._url, ClientRequestToken=self._token,
            Parameters=[{"ParameterKey": key, "ParameterValue": value} for key, value in sorted(self._parameters(state).items())],
            Capabilities=["CAPABILITY_NAMED_IAM"], EnableTerminationProtection=True)
        self._cfn.get_waiter("stack_create_complete").wait(StackName=self._stack)


# --- shared (hub) MCP servers as Gateway targets (v25), with Token Vault on-behalf-of --------------


def shared_mcp_targets(hub: ControlCatalog, bundle: ControlBundle, *, credential_providers: Mapping[str, str],
                       on_behalf_of: frozenset[str], region: str) -> tuple[SpokeMcpTarget, ...]:
    """One target per approved hub server, attached once per hub; spoke servers are EXE-1's."""
    if hub.level is not CatalogLevel.HUB:
        raise ValueError("shared MCP servers come from the hub catalog")
    if on_behalf_of and not bundle.identity.on_behalf_of_allowed:
        raise ValueError("the bundle does not allow on-behalf-of access")
    servers = {item.server_id: item for item in hub.mcp_servers if item.lifecycle is RegistryLifecycle.APPROVED}
    unknown = sorted(on_behalf_of - set(servers))
    if unknown:
        raise ValueError(f"on-behalf-of names servers that are not approved hub servers: {', '.join(unknown)}")
    targets = []
    for server_id, server in sorted(servers.items()):
        provider = credential_providers.get(server_id)
        if provider is None:
            raise ValueError(f"{server_id} has no outbound credential provider")
        if server_id in on_behalf_of and ":token-vault/" not in provider:
            raise ValueError(f"{server_id} needs an AgentCore Identity Token Vault credential provider")
        endpoint = server.endpoint or (f"https://bedrock-agentcore.{region}.amazonaws.com/runtimes/"
                                       f"{quote(server.server_arn or '', safe='')}/invocations?qualifier=DEFAULT")
        targets.append(SpokeMcpTarget(
            server_id=server_id, target_name=re.sub(r"[^A-Za-z0-9-]", "-", f"hub-{server_id}")[:100],
            endpoint=endpoint, outbound_credential_provider_arn=provider,
            tool_names=tuple(item.tool_name for item in server.tool_policies),
            policy_refs=tuple(item.policy_ref for item in server.tool_policies)))
    return tuple(targets)


def shared_target_request(gateway_id: str, target: SpokeMcpTarget, *, plan_digest: str,
                          on_behalf_of: bool) -> dict[str, Any]:
    """``CreateGatewayTarget``; on-behalf-of exchanges the caller's token (``TOKEN_EXCHANGE``)."""
    provider: dict[str, Any] = {"providerArn": target.outbound_credential_provider_arn, "scopes": []}
    if on_behalf_of:
        provider["grantType"] = "TOKEN_EXCHANGE"
    return {
        "gatewayIdentifier": gateway_id, "name": target.target_name,
        "clientToken": hashlib.sha256(f"{plan_digest}:{target.target_name}".encode()).hexdigest()[:64],
        "targetConfiguration": {"mcp": {"mcpServer": {"endpoint": target.endpoint}}},
        "credentialProviderConfigurations": [{"credentialProviderType": "OAUTH",
                                              "credentialProvider": {"oauthCredentialProvider": provider}}],
    }


class TargetsStep:
    """The shared targets on the Gateway the ``gateway`` step produced (``GatewayId`` in state)."""

    name = "targets"

    def __init__(self, gateway, targets: tuple[SpokeMcpTarget, ...], *, plan_digest: str,
                 on_behalf_of: frozenset[str]) -> None:
        self._gateway, self._targets, self._digest, self._obo = gateway, targets, plan_digest, on_behalf_of

    def _listed(self, state) -> dict[str, dict]:
        items = self._gateway.list_gateway_targets(gatewayIdentifier=state["GatewayId"]).get("items") or []
        return {item["name"]: item for item in items}

    def read(self, state):
        listed = self._listed(state)
        if not all(target.target_name in listed for target in self._targets):
            return None  # create adds only the absent ones (client tokens make it idempotent)
        return {f"Target:{target.server_id}": listed[target.target_name]["targetId"] for target in self._targets}

    def frozen(self, observed, state):
        return []

    def problems(self, observed, state):
        listed = self._listed(state)
        return [f"target {target.target_name} is {listed[target.target_name].get('status')}" for target in self._targets
                if listed[target.target_name].get("status") not in {"READY", None}]

    def create(self, state):
        listed = self._listed(state)
        for target in self._targets:
            if target.target_name not in listed:
                self._gateway.create_gateway_target(**shared_target_request(
                    state["GatewayId"], target, plan_digest=self._digest, on_behalf_of=target.server_id in self._obo))


# --- D9: the invoke-grant list comes from the bundle, never from hand-copied outputs ---------------


def invoke_grants(bundle: ControlBundle, *, gateway_arn: str, account_id: str) -> tuple[dict[str, str], ...]:
    """One ``lambda:AddPermission`` request per bundle interceptor, scoped to this Gateway."""
    return tuple({"FunctionName": item.function_arn, "Action": "lambda:InvokeFunction",
                  "Principal": "bedrock-agentcore.amazonaws.com", "SourceArn": gateway_arn,
                  "SourceAccount": account_id,
                  "StatementId": "aigp-gw-" + hashlib.sha256(f"{gateway_arn}:{item.function_arn}".encode()).hexdigest()[:24]}
                 for item in bundle.interceptors)


# --- gap 67: IAM analysis of the shared plan; v13: the external and unused access analyzers --------


def shared_plan_iam_results(report: IamAnalysisReport | None, *, plan_digest: str, iam_analysis: str) -> list[RuleResult]:
    """Report-only in the demo profile, blocking in prod; an analysis of anything else counts as absent."""
    if report is not None and (report.subject_kind != "plan" or report.subject_digest != plan_digest):
        report = None
    return iam_results(report, iam_analysis)


def analyzer_requests(account_id: str) -> tuple[dict[str, Any], ...]:
    """``CreateAnalyzer`` for external and unused access (Control defines, Execution enables)."""
    return ({"analyzerName": f"aigp-external-access-{account_id}", "type": "ACCOUNT"},
            {"analyzerName": f"aigp-unused-access-{account_id}", "type": "ACCOUNT_UNUSED_ACCESS",
             "configuration": {"unusedAccess": {"unusedAccessAge": 90}}})


# --- the signed platform-facts receipt --------------------------------------------------------------


class SignedFactsReceipt(ImmutableSchema):
    receipt: PlatformFactsReceipt
    calls: tuple[str, ...]
    key_id: str = Field(min_length=1, max_length=2048)
    algorithm: str = Field(min_length=1, max_length=64)
    signature: str = Field(min_length=1)  # base64 of the KMS signature over the canonical payload

    @staticmethod
    def payload(receipt: PlatformFactsReceipt, calls: tuple[str, ...]) -> bytes:
        return canonical_bytes({"receipt": receipt, "calls": list(calls)})

    @property
    def digest(self) -> str:
        return content_digest(self)


def sign_facts(run: E1Run, *, plan_digest: str, account_id: str, region: str, release_seq: int,
               attempt_seq: int, observed_at: datetime, signer) -> SignedFactsReceipt:
    """Sign the read-back facts and the call list with the ``ManifestSigner`` port (KMS ``Sign``)."""
    receipt = PlatformFactsReceipt(
        receipt_id=f"e1:{account_id}:{region}:{attempt_seq}", kit_digest=plan_digest, stage=E1_STAGE,
        account_id=account_id, region=region, release_seq=release_seq, attempt_seq=attempt_seq,
        client_config_version=1, observed_at=observed_at,
        facts=tuple(PlatformFact(name=name, value=value) for name, value in sorted(run.state.items())))
    signature = signer.sign(SignedFactsReceipt.payload(receipt, run.calls))
    return SignedFactsReceipt(receipt=receipt, calls=run.calls, key_id=signer.key_id, algorithm=signer.algorithm,
                              signature=base64.b64encode(signature).decode())


def zero_creates(run: E1Run) -> list[RuleResult]:
    """The adopt evidence: the run on the existing AIGP demo Gateway made no create call."""
    made = [call for call in run.calls if call.startswith("create:")]
    return [RuleResult(rule_id="e1:zero_creates", source="hub",
                       status=RuleStatus.MISSING if made else RuleStatus.MET,
                       reason=f"the adopt run created {', '.join(made)}" if made else "")]


__all__ = [
    "E1_STAGE",
    "SETUP_DEPENDS_ON",
    "E1Run",
    "HumanRerunRequired",
    "ReadBackFailed",
    "SignedFactsReceipt",
    "StackStep",
    "Step",
    "TargetsStep",
    "analyzer_requests",
    "invoke_grants",
    "run_e1",
    "setup_order",
    "shared_mcp_targets",
    "shared_plan_iam_results",
    "shared_target_request",
    "sign_facts",
    "teardown_order",
    "zero_creates",
]
