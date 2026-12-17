"""np live batch 1, runbook step 15: a use case's settings bundle, then its kit and its hook-up request.

The use case is data (np.toml ``[[use_cases]]``, use_cases.py): its kit checkout, its scopes and its bundle generator
name come from its record, matched by the kit manifest's ``use_case_ref`` (or ``--use-case``); nothing here names one.
``probe_kit.py`` is the compatibility entry point the runbooks call (the same commands and arguments).

``hub-publish`` publishes hub v1 through the Console API as the owner (the edition: hardening.toml's seed with the
environment's ``[edition_overrides]``; PolicyEngineMode ENFORCE is only flagged when wiring enforce_readiness fails: report-only, the blocking version
is prod R28): it
writes the three scope records the API authorizes against (``hub:np``, the use case's application and the approved
client's routing scope, create-only;
``scopes`` writes only them), reads the owner's ``console-admin`` access
token from a hidden prompt (never stored: the np Console client allows only the hosted-UI code flow to the CloudFront
callback, and SRP tokens lack the ``aigp-np/console`` scope), then sends ``POST /v1/control/drafts`` and
``POST /v1/control/drafts/<ref>/catalog`` with the rules and hub catalog from the hub file (``np-hub-v2.json``) and the tagged
inference profiles, and prints the published head. ``use-case-bundle`` reads the published Control head (the Console state table, the authoritative pointer), verifies
the bundle with its existing signing key (KMS ``Verify``) and writes the digest-pinned settings bundle the Runtime
image carries (``<kit checkout>/build/bundle`` and ``bundle.expected.json``): the primary catalog route and, only
when the hardening profile allows a forced model failure (``model_fault_injection``), the hub's fallback drill alias.
The agent calls only its primary; the Gateway applies the fallback (native GatewayRule). The image digest pins it, and
the signed kit pins the image digest. ``hookup-request`` runs after the image push: it fills the kit's account, image
(the latest image the live-state register holds for the kit's repository, its tag and digest) and bundle pins, the
models (the hub catalog's primary route and its fallback, ``hub_models``), the GatewayRule inputs (the
primary route's ``gateway_fallback`` and drill from the published hub catalog, the rule priorities from the register,
checked free on the Gateway),
checks every SSM name the kit reads against the stacks the register records, runs the BLD-1 generator (Access
Analyzer checks, the kit signed with the hook-up flow's existing ``KitKeyArn``; a payload signed before is not signed
again, so the content-addressed envelope is rebuilt byte for byte), uploads every object the flow reads create-only
to ``KitBucket``, creates and submits one AWS Agent Registry record per kit artifact (agent: AGENT, Lambda tool: MCP)
in the first stage's registry (the live-state register row tagged ``aigp:stage``; the Control approver approves them,
never this role) and
writes the ``POST /v1/execute/hookups`` body with the register's next ``attempt_seq`` and the record ids.
``register-aigp-agents`` does the same once for AIGP's own agents (CUSTOM records, publisher ``aigp-platform``).
``client-permits`` publishes one Cedar permit per approved client tool and Runtime route (and, with
``--model-routes``, model route as its target action groups, the fallbacks read from the Gateway rules;
``policy_routes.client_tool_permits``)
in the hub scope, so the Gateway's default-deny engine admits the client's and the Runtime's calls (wiring_preflight
``client-permits`` checks each is ACTIVE). ``tool-rate-limit`` publishes, the same way, the LOG_ONLY tool rate limit
on one approved agent tool route (``policy_routes.tool_rate_limit_policy``, the use case's ``tool_calls_per_hour``) whose Gateway spans the
``policy-session`` acceptance check reads.
Every stage takes the use case's one key (``UseCaseKeyArn``, the key stack's output in the register);
``hub-publish`` lists only the platform key, and the hook-up key rule approves the use case's key from its approved
record and tags (T8.16). No key is created. Runs only as ``aigp-np-live-check``; every check fails closed. Each command records what it made
(bundle heads, signed artifacts, the requested attempt) in the register (``live_state.py``).
"""

from __future__ import annotations

import argparse
import base64
import dataclasses
import functools
import getpass
import hashlib
import importlib.util
import json
import re
import subprocess
import sys
import threading
import time
import tomllib
import types
import typing
import uuid
from argparse import Namespace
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path

import boto3
import yaml
from botocore.exceptions import ClientError

from agentic_harness.core.control_bundle import (
    BudgetRule,
    ControlBundle,
    EditionSwitches,
    GatewayBudget,
    KeysStorageRules,
    ModelRequestLimits,
)
from agentic_harness.core.control_bundle_signing import (
    CATALOG_FILENAME,
    CONFIGURATION_FILENAME,
    CONTROL_BUNDLE_PAYLOAD_TYPE,
    POLICIES_FILENAME,
    read_control_bundle,
)
from agentic_harness.core.control_catalog import (
    CiCdBaseline,
    ControlCatalog,
    FallbackDrill,
    GatewayFallback,
    GuardrailDefinition,
    ModelRoute,
)
from agentic_harness.core.control_profiles import ControlProfileManifest
from agentic_harness.shared.aws import RetryMode, sdk_config
from agentic_harness.shared.config import CompiledBindingSubject, CompiledBundleExpectation
from agentic_harness.shared.config.canonical import (
    CANONICALIZATION_VERSION,
    canonical_bytes,
    content_digest,
)
from agentic_harness.shared.config.signed import SignedEnvelope
from agentic_harness.shared.identity.propagation import ENVELOPE_HEADERS
from agentic_harness_delivery.deployment.hookup_kit import (
    REGISTRY_RECORD_IDS,
    CfnLintGuardChecker,
    KitControlInputs,
    KitManifest,
    KitProfile,
    KitRefused,
    RegistryArtifactKind,
    RegistryRecordRef,
    generate_kit,
    load_template,
    registry_artifacts,
    write_kit,
)
from aigp_console_api import catalog_validation
from aigp_console_api.build_review import IamAnalysisReport
from aigp_console_api.contracts import ScopeRef
from aigp_console_api.control_bundle_routes import CatalogActivationRequest
from aigp_console_api.control_bundles import (
    HEAD_KIND,
    OBJECT_PREFIX,
    ControlBundleHead,
    S3CreateOnlyStore,
)
from aigp_console_api.demo_mode import hardening_profile
from aigp_console_api.hookup_routes import HookupPrepareRequest
from aigp_console_api.onboarding.hookup_flow import BUILD_USE_CASE_KEY_PATTERN, KIT_GUARD_FILE
from aigp_console_api.onboarding.hookup_lambda import KmsSignatureVerifier
from aigp_console_api.providers.aws.state import DynamoModelMap

ROOT = Path(__file__).resolve().parents[4]
# The kit names its image repository only; the account, the image tag and the repository ARN come from the
# environment data and the live-state register (live_state.py), never from the kit.
# The GatewayRule inputs come from the published hub catalog (policy as data) and the register (priorities).
FALLBACK_PARAMETERS = ("ModelAlias", "ModelRulePriority", "FallbackStatusCodes", "FallbackErrors", "FallbackFirstByteTimeoutMs",
                       "FallbackCircuitBreaker", "DrillModelAlias", "DrillUnservableModel", "DrillRulePriority",
                       "DrillStatusCodes", "DrillErrors", "DrillCircuitBreaker", "DrillFirstByteTimeoutMs")
# Control policy from the published bundle and hub catalog (the hub owns it; the kit and its template name neither).
CONTROL_PARAMETERS = ("MemoryExpiryDays", "GuardrailPromptAttackStrength", "GuardrailContentFilterStrength")
# The models: the hub catalog's primary route and its fallback (hub_models; with_model_fallback fills them).
HUB_MODEL_PARAMETERS = ("PrimaryModelId", "SecondaryModelId")
# The tag policy's kit tags (apps/console/infra/guard/tag-policy.json kit.parameters): the environment and the stage.
TAG_PARAMETERS = ("AigpEnvironment", "AigpStage")
REGISTERED_PARAMETERS = ("RuntimeImageUri", "RuntimeRepositoryArn", "UseCaseKeyArn", *FALLBACK_PARAMETERS,
                         *CONTROL_PARAMETERS, *HUB_MODEL_PARAMETERS, *TAG_PARAMETERS)
TEMPLATE = "template:agent-settings"  # settings only; no generated wiring code
CLIENT_CONFIG = sdk_config(connect_timeout=5, read_timeout=30, mode=RetryMode.STANDARD, total_max_attempts=3)


class StepRefused(RuntimeError):
    """A step 15 input is missing or does not match; nothing is written or uploaded."""


class NoControlHead(StepRefused):
    """The scope has no published Control bundle yet."""


class FallbackDrillRefused(StepRefused):
    """A fallback drill under a hardening profile that refuses a forced model failure (production)."""


class ModelLimitRefused(StepRefused, catalog_validation.ModelLimitRefused):
    """A hub names a model without limits in model-limits.yaml, or its model_request.max_tokens is outside them."""


MODEL_LIMITS = catalog_validation.MODEL_LIMITS_FILE


def require_model_limits(data: dict, limits_file: Path = MODEL_LIMITS) -> None:
    """DR32 on the hub file before any read or write: the Console's one check (catalog_validation), so the API
    refuses the same hub sent to it directly."""
    try:
        catalog_validation.require_model_limits(data["models"].values(),
                                                (data.get("model_request") or {}).get("max_tokens"), limits_file)
    except catalog_validation.ModelLimitRefused as error:
        raise ModelLimitRefused(str(error)) from error


def fault_injection_on() -> bool:
    """The active hardening profile allows a forced model failure (np: on; production: off)."""
    return hardening_profile()[1].get("model_fault_injection") == "on"


def require_live_check(session, environment_name: str) -> str:
    arn = session.client("sts", config=CLIENT_CONFIG).get_caller_identity()["Arn"]
    role = environment(environment_name)["live_runner"]["live_check_role"]  # the environment data owns the role name
    if f":assumed-role/{role}/" not in arn:
        raise StepRefused(f"step 15 runs only as {role}, not {arn}")
    return arn


def stack(session, name: str) -> dict:
    found = session.client("cloudformation", config=CLIENT_CONFIG).describe_stacks(StackName=name)["Stacks"][0]
    return {"Outputs": {item["OutputKey"]: item["OutputValue"] for item in found.get("Outputs") or ()},
            "Parameters": {item["ParameterKey"]: item.get("ParameterValue") for item in found.get("Parameters") or ()}}


def control_head(session, *, console_stack: str, scope_ref: str) -> tuple[dict, ControlBundleHead]:
    """The Console stack outputs and the scope's head row, signed by the Console's Control bundle key."""
    outputs = stack(session, console_stack)["Outputs"]
    table = session.resource("dynamodb", config=CLIENT_CONFIG).Table(outputs["ConsoleStateTableName"])
    head = DynamoModelMap(table, kind=HEAD_KIND, model=ControlBundleHead).get(scope_ref)
    if head is None:
        raise NoControlHead(f"{scope_ref} has no published Control bundle (publish hub v1 in the Console first)")
    if head.signing_key_arn != outputs["ControlBundleSigningKeyArn"]:
        raise StepRefused("the head names another key than the Console's Control bundle key")
    return outputs, head


def published_bundle(session, *, console_stack: str, scope_ref: str, live=None):
    """The head row, its verified bundle and the exact catalog bytes it pins."""
    outputs, head = control_head(session, console_stack=console_stack, scope_ref=scope_ref)
    s3 = session.client("s3", config=CLIENT_CONFIG)

    def read(pin) -> bytes:
        body = s3.get_object(Bucket=outputs["ControlBundleBucketName"], Key=pin.key, VersionId=pin.version_id)
        content = body["Body"].read()
        if hashlib.sha256(content).hexdigest() != pin.sha256:
            raise StepRefused(f"{pin.key} differs from its head pin")
        return content

    files = {CONFIGURATION_FILENAME: read(head.configuration)}
    if head.catalog:
        files[CATALOG_FILENAME] = read(head.catalog)
    if head.policies:
        files[POLICIES_FILENAME] = read(head.policies)
    kms = KmsSignatureVerifier(session.client("kms", config=CLIENT_CONFIG))
    bundle, catalog = read_control_bundle(read(head.envelope), files, expected=head.expectation,
                                          verifiers={head.signing_key_arn: kms})
    if (bundle.ref, bundle.digest) != (head.bundle_ref, head.bundle_digest) or catalog is None:
        raise StepRefused("the verified bundle differs from its head or has no hub catalog")
    if live is not None:
        live.record("bundle_heads", scope_ref, live_state().BundleHeadRecord, scope_ref=scope_ref,
                    version=bundle.version, bundle_ref=bundle.ref, bundle_digest=bundle.digest,
                    catalog_digest=content_digest(catalog), **dict(zip(("rules_digest", "rules_catalog_digest"),
                                                                       kit_content_digests(bundle, catalog))),
                    model_request=limits(bundle))
    return head, bundle, files[CATALOG_FILENAME]


@functools.cache
def live_state():
    spec = importlib.util.spec_from_file_location("aigp_console_live_state", Path(__file__).with_name("live_state.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # pydantic resolves annotations through sys.modules
    spec.loader.exec_module(module)
    return module


@functools.cache
def use_cases():
    spec = importlib.util.spec_from_file_location("aigp_console_use_cases", Path(__file__).with_name("use_cases.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # pydantic resolves annotations through sys.modules
    spec.loader.exec_module(module)
    return module


@functools.cache
def host():
    spec = importlib.util.spec_from_file_location("aigp_console_host", Path(__file__).with_name("host.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@functools.cache
def deploy_preflight():
    spec = importlib.util.spec_from_file_location("aigp_console_deploy_preflight",
                                                  Path(__file__).with_name("deploy_preflight.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def live_preflight(session, *, template: dict, parameters: dict, stack: str, role: str, boundary_arn: str,
                   account: str, region: str):
    """Deploy readiness layers 2 and 3 for the kit (read-only, as aigp-np-live-check), as the stage role would
    create it: every resource is an Add (the stage stack of this attempt does not exist yet)."""
    checks = deploy_preflight()
    return checks.run(checks.Live(session, CLIENT_CONFIG), template=template, parameters=parameters, stack=stack,
                      role=role, boundary_arn=boundary_arn, requirements=checks.default_requirements(),
                      account=account, region=region)


def environment(name: str) -> dict:
    """The environment data with its [[use_cases]] values derived (live_state.environment_config)."""
    return live_state().environment_config(name)


def use_case_record(config: dict, use_case_ref: str) -> dict:
    """The [[use_cases]] record of a kit's ``use_case_ref``; a kit no record names is refused."""
    try:
        return use_cases().find(config, use_case_ref)
    except ValueError as error:
        raise StepRefused(str(error)) from None


def kit_dir(args) -> Path:
    """``--kit-dir``, or the kit checkout of ``--use-case`` ([[use_cases]] record); one of them is needed."""
    if args.kit_dir is not None:
        return args.kit_dir
    if not args.use_case:
        raise StepRefused("name the kit: --use-case <id> (its [[use_cases]] checkout) or --kit-dir")
    return ROOT / use_case_record(environment(args.environment), args.use_case)["kit"]["dir"]


def live_register(name: str):
    """The environment's live-state register, next to its receipts (np.toml [live_runner] receipts_dir)."""
    return live_state().Register.for_environment(name)


def load_manifest(kit_dir: Path, config: dict, image=None) -> tuple[KitManifest, str]:
    """The kit manifest with what the kit may not name filled in: the account and the tag policy's AigpEnvironment and
    AigpStage from the environment data and, with
    ``image`` (a live-state ImageRecord), the image URI, the repository ARN and package_digest."""
    raw = yaml.safe_load((kit_dir / "manifest.yaml").read_text(encoding="utf-8"))
    repository = raw.pop("runtime_repository", None)
    if not repository:
        raise StepRefused("the kit manifest names no runtime_repository")
    for stage in raw["stages"]:
        named = sorted({"account_id", *REGISTERED_PARAMETERS} & {*stage, *stage.get("parameters", {})})
        if named:
            raise StepRefused(f"the kit names {named} for stage {stage['name']}; they come from the register "
                              "or the Control bundle")
        if stage["region"] != config["region"]:
            raise StepRefused(f"stage {stage['name']} is in {stage['region']}, the environment in {config['region']}")
        stage["account_id"] = config["account"]
        if not config.get("environment"):
            raise StepRefused("the environment data names no environment (the aigp:environment tag)")
        stage.setdefault("parameters", {}).update(AigpEnvironment=config["environment"], AigpStage=stage["name"])
        if image is not None:
            if image.repository != repository:
                raise StepRefused(f"the image is in {image.repository}; the kit names {repository}")
            stage["parameters"].update(RuntimeImageUri=image.uri, RuntimeRepositoryArn=image.repository_arn)
    if image is not None:
        raw["package_digest"] = image.digest
    return KitManifest.model_validate(raw), repository


def with_edition(manifest: KitManifest, templates: list[dict], edition: EditionSwitches) -> KitManifest:
    """Every stage takes the bundle's edition switches its templates declare (DataDeletionPolicy, ...); a kit that
    names one itself is refused (owner rule: the Control bundle owns them)."""
    declared = {name for template in templates for name in template.get("Parameters") or {}}
    covered = sorted(host().EDITION_PARAMETERS & declared)
    named = sorted({key for stage in manifest.stages for key in stage.parameters} & host().EDITION_PARAMETERS)
    missing = [key for key in covered if key not in edition.parameters]
    if named or missing:
        raise StepRefused(f"the Control bundle's edition owns {covered}: the kit names {named}, the edition lacks "
                          f"{missing}")
    switches = {key: edition.parameters[key] for key in covered}
    stages = [{**stage.model_dump(mode="json"), "parameters": {**stage.parameters, **switches}}
              for stage in manifest.stages]
    return KitManifest.model_validate({**manifest.model_dump(mode="json"), "stages": stages})


def with_use_case_key(manifest: KitManifest, config: dict, live) -> KitManifest:
    """Every stage takes the use case's one key (owner rule: one key per use case) from the register. The key step's
    stage prefixes must be the kit's: the key policy binds each stage's vectors to them."""
    _name, step = live_state().use_case_key_step(config, manifest.use_case_ref)
    kit = {stage.name: stage.parameters.get("ResourcePrefix") for stage in manifest.stages}
    keyed = {name: step["parameters"].get(f"{name.title()}ResourcePrefix") for name in kit}
    if kit != keyed:
        raise StepRefused(f"the kit's stage prefixes {kit} are not the use-case key's {keyed}")
    arn = live.use_case_key_arn(config, manifest.use_case_ref)
    stages = [{**stage.model_dump(mode="json"), "parameters": {**stage.parameters, "UseCaseKeyArn": arn}}
              for stage in manifest.stages]
    return KitManifest.model_validate({**manifest.model_dump(mode="json"), "stages": stages})


def with_control_policy(manifest: KitManifest, bundle: ControlBundle, catalog: ControlCatalog) -> KitManifest:
    """The hub's policy in every stage: its CD stages are the kit's stages (in order), the Memory expiry is the
    bundle's retention_days and the Guardrail filter is the hub catalog's definition (fail closed without one)."""
    stages = tuple(stage.name for stage in manifest.stages)
    if catalog.ci_cd is None or stages != catalog.ci_cd.cd_stages:
        raise StepRefused(f"the kit's stages {list(stages)} are not the hub's CD stages "
                          f"{list(catalog.ci_cd.cd_stages) if catalog.ci_cd else []}")
    if catalog.guardrail is None:
        raise StepRefused("the hub catalog defines no use-case Guardrail (publish the hub with guardrail)")
    if bundle.keys_storage.retention_days is None:
        raise StepRefused("the Control bundle sets no retention_days (the Memory expiry)")
    policy = {"MemoryExpiryDays": str(bundle.keys_storage.retention_days),
              "GuardrailPromptAttackStrength": catalog.guardrail.prompt_attack_input_strength.value,
              "GuardrailContentFilterStrength": getattr(catalog.guardrail.content_filter_strength, "value", "NONE")}
    return KitManifest.model_validate({**manifest.model_dump(mode="json"), "stages": [
        {**stage.model_dump(mode="json"), "parameters": {**stage.parameters, **policy}} for stage in manifest.stages]})


def require_published_ssm_names(manifest: KitManifest, config: dict, live) -> None:
    """Every SSM name the kit reads is one a recorded stack publishes (an output under ssm_prefix, or its own
    AWS::SSM::Parameter): a guessed name fails here, not in CloudFormation."""
    state, prefix = live.load(), config["ssm_prefix"]
    for stage in manifest.stages:
        for key, value in stage.parameters.items():
            if not value.startswith(prefix) or value in state.ssm_parameters:
                continue
            stack, _, output = value.removeprefix(prefix).partition("/")
            if output not in getattr(state.stacks.get(stack), "outputs", {}):
                raise StepRefused(f"{key} names {value}, which no stack in the live-state register publishes; "
                                  "check the name, or run live_state.py refresh")


class ReplaySigner:
    """Signs each payload once: a payload the register holds a signature for gets that signature again, so a re-run
    rebuilds the byte-identical, content-addressed kit envelope instead of a re-signed one that collides with it."""

    def __init__(self, signer, recorded: dict[str, str]):
        self._signer, self._recorded, self.used = signer, recorded, {}

    @property
    def algorithm(self) -> str:
        return self._signer.algorithm

    @property
    def key_id(self) -> str:
        return self._signer.key_id

    def sign(self, payload: bytes) -> bytes:
        key = hashlib.sha256(payload).hexdigest()
        signature = self._recorded.get(key) or base64.b64encode(self._signer.sign(payload)).decode("ascii")
        self.used[key] = signature
        return base64.b64decode(signature)


def require_published_docs(manifest: KitManifest, live) -> None:
    """DR26: a kit that pins Knowledge Base documents ships only the set publish_docs.py last published (same
    manifest sha256, same document count), so the flow never ingests a set other than the one the kit names."""
    pin = manifest.docs_manifest
    if pin is None:
        return
    published = {f"sha256:{item.manifest_sha256}": len(item.documents)
                 for item in live.load().source_documents.values()}
    if published.get(pin.digest) != pin.documents:
        raise StepRefused(f"the kit pins docs manifest {pin.digest} ({pin.documents} documents); the register holds "
                          f"{sorted(published.items()) or 'no published set'}: run the use case's publish_docs.py first")


HOOKUP_ARTIFACT = "hookup-task"


def require_kit_reader(live, *, run=subprocess.run) -> None:
    """Reader before writer: the RUNNING hook-up Lambda is built from a commit that contains the last change to the kit
    format, else it rejects the kit this tool signs. An artifact recorded but not running (uploaded, not rolled), or
    no recorded source revision, refuses too: the rows ``live_state.py versions`` reports (live_state.format_rows)."""
    states = _loaded("live_state")
    for row in states.format_rows(live.load(), "hookup-kit", states.format_readers()["hookup-kit"], root=ROOT, run=run,
                                  head="HEAD"):
        if row["drift"] == "unknown":
            raise StepRefused(f"hookup_reader_unknown: {row['name']}: {row['detail']} (artifacts.{HOOKUP_ARTIFACT}); "
                              "roll the hook-up artifact (host.py roll-artifact) and refresh the register "
                              "(live_state.py refresh) first")
        if row["drift"] != "no":
            raise StepRefused(f"hookup_reader_stale: {row['name']}: the reader ({row['version'][:12]}) predates this kit "
                              f"format (commit {row['compared_to'][:12]}); roll the hook-up artifact "
                              "(host.py roll-artifact) first")


def require_stage_registries(config: dict, live) -> None:
    """One READY Agent Registry per CD stage on one schema (live_state.registry_rows, as ``versions`` reports it)."""
    bad = [f"{row['name']}: {row['detail']}" for row in live_state().registry_rows(live.load(), config)
           if row["drift"] != "no"]
    if bad:
        raise StepRefused(f"stage registries not ready: {'; '.join(bad)}; deploy np-agent-registry, then refresh")


def hookup_preconditions(config: dict, manifest: KitManifest | None, live, *, run=subprocess.run) -> list:
    """The hook-up request's live preconditions as findings (T2.2): each runs and reports, none stops the next. A kit
    that did not load (``manifest`` None; the kit check names why) leaves its two kit checks failing."""
    hop = _loaded("wiring_preflight").Hop(ONBOARDING_STAGE, "hookup-preconditions")
    for check, needs_kit, body in (
            ("docs", True, lambda: require_published_docs(manifest, live)),
            ("kit-reader", False, lambda: require_kit_reader(live, run=run)),
            ("stage-registries", False, lambda: require_stage_registries(config, live))):
        try:
            if needs_kit and manifest is None:
                raise StepRefused("the kit manifest did not load (see the kit check)")
            body()
        except (RuntimeError, ValueError, KeyError) as error:  # StepRefused and LiveStateError are RuntimeErrors
            code = str(error).split(":", 1)[0]  # a coded refusal keeps its code (hookup_reader_stale)
            hop.fail(check, str(error), kind=code if re.fullmatch(r"[a-z_]+", code) else "hookup_precondition_unmet")
        else:
            hop.ok(check, "met")
    return [dataclasses.replace(item, family=ONBOARDING_FAMILY) for item in hop.found]


# --- AWS Agent Registry: Build writes and submits one record per kit artifact; the Control approver approves it ---
# The kit fields every record's customMetadata needs (owner decision). KitManifest keeps them optional so an older
# kit still loads; the DR21 kit check and the hook-up request refuse a kit without them.
REGISTRY_FIELDS = ("owner", "owner_contact", "risk_tier", "keywords", "description", "data_classification")
# shortcut: a pattern list, not gitleaks; upgrade to the repository's gitleaks rules if a kit field takes free text
# from anyone but its Builder.
_SECRET_LIKE = re.compile(r"AKIA[0-9A-Z]{16}|ASIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY|"
                          r"(?i:password|secret|api[_-]?key|access[_-]?token)\s*[:=]")


def registry_field_gaps(manifest: KitManifest) -> list[str]:
    """The registry fields a kit is missing; a secret-looking description counts as missing."""
    gaps = [name for name in REGISTRY_FIELDS if not getattr(manifest, name)]
    if manifest.description and _SECRET_LIKE.search(manifest.description):
        gaps.append("description (secret-looking content)")
    return gaps


# The identity pins come from the platform's own Runtime role (the IAM catalog pins templates to the IAM module):
# these two statements' actions and condition key, never literals here (value-owners iam-permission-actions).
RUNTIME_PINS_TEMPLATE = ROOT / "apps/console/infra/templates/use-case-dedicated-services.yaml"
PIN_SIDS = ("WorkloadIdentityForPoolJwt", "DenyInvokeForUser")


def _actions(statement) -> set[str]:
    found = statement.get("Action") or []
    return {found} if isinstance(found, str) else set(found)


def _role_statements(resource) -> list[dict]:
    return [item for policy in (resource.get("Properties") or {}).get("Policies") or ()
            for item in (policy.get("PolicyDocument") or {}).get("Statement") or () if isinstance(item, dict)]


def runtime_pins() -> tuple[str, str, str]:
    """(the JWT token action, its issuer condition key, the denied for-user action) from the platform template."""
    template = load_template(RUNTIME_PINS_TEMPLATE.read_text(encoding="utf-8"))
    by_sid = {item.get("Sid"): item for resource in template["Resources"].values()
              if isinstance(resource, dict) and resource.get("Type") == "AWS::IAM::Role"
              for item in _role_statements(resource)}
    jwt, deny = (by_sid[sid] for sid in PIN_SIDS)
    (condition,) = {key for test in jwt["Condition"].values() for key in test}
    return next(iter(_actions(jwt))), condition, next(iter(_actions(deny)))


def runtime_iss_gaps(templates) -> list[str]:
    """Kit roles that may mint a workload token from a JWT without the identity pins (identity redesign): every
    Allow of that action carries the issuer condition, and the role Denies the for-user invoke (the user identity
    comes from the inbound JWT only, never a caller-asserted ID)."""
    jwt_action, issuer, for_user = runtime_pins()
    actions = _actions
    gaps = []
    for template in templates:
        for logical, resource in (template.get("Resources") or {}).items():
            if not isinstance(resource, dict) or resource.get("Type") != "AWS::IAM::Role":
                continue
            statements = _role_statements(resource)
            jwt = [item for item in statements if item.get("Effect") == "Allow" and jwt_action in actions(item)]
            if not jwt:
                continue
            if any(issuer not in {key for test in (item.get("Condition") or {}).values() for key in test}
                   for item in jwt):
                gaps.append(f"{logical}: {jwt_action} without a {issuer} condition")
            if not any(item.get("Effect") == "Deny" and for_user in actions(item) for item in statements):
                gaps.append(f"{logical}: no Deny of {for_user}")
    return gaps


def _mcp_schema(node):
    """A CloudFormation ToolSchema InputSchema (Type, Properties, Required, ...) as MCP JSON Schema (lower case)."""
    if not isinstance(node, dict):
        return node
    out = {}
    for key, value in node.items():
        name = key[:1].lower() + key[1:]
        out[name] = ({prop: _mcp_schema(child) for prop, child in value.items()} if name == "properties"
                     else _mcp_schema(value) if isinstance(value, dict) else value)
    return out


def kit_registry_manifests(manifest: KitManifest, template: dict, *, kit_digest: str, gateway_url: str,
                           source_revision: str) -> dict:
    """One registration manifest per kit artifact, by record name: the agent (AGENT, the Runtime behind its Gateway
    target) and each Lambda tool target (MCP). Names are stage-independent so promotion finds the same record in the
    next stage's registry. ``artifact_digest`` is the kit digest: one kit digest runs every stage (EXE-4)."""
    from agentic_harness.control_plane.registry import (
        AgentManifest,
        AgentSkill,
        McpServerManifest,
        RegistrationRequirements,
    )

    gaps = registry_field_gaps(manifest)
    if gaps:
        raise StepRefused(f"kit_registry_fields_missing: the kit manifest lacks {gaps}")
    requirements = RegistrationRequirements(
        owner_ref=manifest.owner, owner_contact=manifest.owner_contact, use_case_ref=manifest.use_case_ref,
        risk_tier=manifest.risk_tier, data_classification=manifest.data_classification, keywords=manifest.keywords,
        artifact_digest=kit_digest, source_revision=source_revision, publisher=manifest.owner)
    common = {"version": str(manifest.release_seq), "requirements": requirements}
    slug = manifest.use_case_ref.split(":", 1)[-1]
    found: dict = {}
    for name, (kind, logical) in registry_artifacts(manifest.use_case_ref, template).items():
        properties = template["Resources"][logical]["Properties"]
        target = properties["TargetConfiguration"]
        if kind is RegistryArtifactKind.AGENT:
            found[name] = AgentManifest(
                name=name, display_name=manifest.agent_ref, description=manifest.description, endpoint=gateway_url,
                skills=(AgentSkill(skill_id=slug, name=manifest.agent_ref, description=manifest.description,
                                   role="use-case", tags=(f"gateway-target:{logical}",)),), **common)
        else:
            tools = tuple({"name": tool["Name"], "description": tool["Description"],
                           "inputSchema": _mcp_schema(tool["InputSchema"])}
                          for tool in target["Mcp"]["Lambda"]["ToolSchema"]["InlinePayload"])
            found[name] = McpServerManifest(name=name, description=properties.get("Description") or manifest.description,
                                            server_name=f"{manifest.use_case_ref.replace(':', '.')}/{name}", endpoint=gateway_url, tools=tools, **common)
    if not found:
        raise StepRefused("kit_registry_artifacts_missing: the kit template has no Runtime or Lambda Gateway target")
    return found


def registry_control(session, config: dict):
    from agentic_harness.control_plane.registry.providers.aws.control import (
        AgentRegistryControlPlane,
    )

    return AgentRegistryControlPlane(config["region"], client_factory=lambda service, region: session.client(
        service, region_name=region, config=CLIENT_CONFIG))


def kit_commit(checkout: Path) -> str:
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=checkout, capture_output=True, text=True,
                          check=True).stdout.strip()


# The record fields that are its content; source_revision is where it was built (promotion keeps the approved one).
RECORD_CONTENT = ("name", "recordType", "descriptors", "recordVersion", "description", "displayName", "customMetadata")


def _record_content(record: dict) -> dict:
    content = {key: record.get(key) for key in RECORD_CONTENT}
    content["customMetadata"] = {k: v for k, v in (record.get("customMetadata") or {}).items() if k != "source_revision"}
    card = (content["descriptors"] or {}).get("a2aAgentCard")
    if card and isinstance(card.get("dataSchemaVersion"), str):
        # GetRegistryRecord answers the A2A card version as major.minor ("0.3" for the "0.3.0" sent); only a trailing
        # ".0" is dropped, so any other version change is still a change.
        version = card["dataSchemaVersion"]
        content["descriptors"] = {**content["descriptors"], "a2aAgentCard": {
            **card, "dataSchemaVersion": version[:-2] if version.count(".") == 2 and version.endswith(".0") else version}}
    return content


def publish_kit_records(control, registry_id: str, manifests: dict) -> dict:
    """Create (or revise) and submit each record; the Control approver approves it, never Build. Returns the
    hook-up input ``registry_record_ids`` (hookup_kit.REGISTRY_RECORD_IDS): artifact ref -> RegistryRecordRef.
    An APPROVED record whose content is unchanged is not rewritten, so AWS keeps its approval (value-owners.yaml
    registries stage-registries update rule, T2.6)."""
    from agentic_harness.control_plane.registry.registration.descriptors import (
        aws_create_record_params,
    )

    ids = {}
    for name, item in sorted(manifests.items()):
        listed = control.find_record(registry_id, name)
        record = control.get_record(registry_id, listed["recordId"]) if listed else {}
        unchanged = record.get("status") == "APPROVED" and \
            _record_content(record) == _record_content(aws_create_record_params(registry_id, item))
        record_id = listed["recordId"] if unchanged else control.publish(registry_id, item, submit=True)
        ids[name] = RegistryRecordRef(record_id=record_id, name=name, record_version=item.version).model_dump(mode="json")
    return ids


def promote_records(control, live, manifests: dict, *, source_stage: str, target_stage: str,
                    kit_digest: str) -> dict:
    """``aigp promote``: each approved source-stage record becomes a new submitted record in the next stage's registry,
    with the approved record's customMetadata (same artifact_digest). Synchronous; refuses an unapproved, other-kit or
    changed record. Approved means the flow's own rule (hookup_flow.registry_result) on the source stage's records."""
    from agentic_harness.control_plane.registry.registration.descriptors import aws_custom_metadata
    from aigp_console_api.onboarding.hookup_flow import RuleStatus, registry_result

    # The stage registries come from the live-state register (the aigp:stage tag), never a name lookup.
    source, target = (live.stage_registry(stage).registry_id for stage in (source_stage, target_stage))
    listed = {name: control.find_record(source, name) for name in sorted(manifests)}
    refs = {name: {"record_id": found["recordId"], "name": name, "record_version": manifests[name].version}
            for name, found in listed.items() if found}  # the rule validates each entry (RegistryRecordRef)
    result = registry_result(dict.fromkeys(manifests, kit_digest), refs, registry_id=source,
                             get_record=control.get_record)
    if result.status is not RuleStatus.MET:
        raise StepRefused(f"registry_record_unapproved: {source_stage} records for {kit_digest}: {result.reason}")
    copies = {}
    for name, item in sorted(manifests.items()):
        metadata = control.get_record(source, listed[name]["recordId"]).get("customMetadata") or {}
        # The approved revision's source revision, not this checkout's.
        item = item.model_copy(update={"requirements": item.requirements.model_copy(
            update={"source_revision": metadata.get("source_revision")})})
        if aws_custom_metadata(item.requirements) != metadata:
            raise StepRefused(f"registry_metadata_drift: {name} differs from its approved {source_stage} record")
        copies[name] = item
    return publish_kit_records(control, target, copies)


AIGP_PUBLISHER = "aigp-platform"


AIGP_AGENTS = ROOT / "apps/console/api/src/aigp_console_api/aigp_agents/agents"


def aigp_agent_manifests(settings: dict, source_revision: str, scope_ref: str) -> dict:
    """AIGP's own agents (aigp_agents/agents/*.toml, read as data: only the assistant adapter imports the agents) as
    CUSTOM records: they run in the Console API, not on a Runtime endpoint an A2A card could name. ``artifact_digest``
    is the agent file's sha256; the owner is its owner_package. Their scope is the platform's (the hub ``scope_ref``),
    in the same customMetadata ``use_case`` field a use case's records hold their use_case_ref in."""
    from agentic_harness.control_plane.registry import CustomManifest, RegistrationRequirements
    from agentic_harness.control_plane.registry.registration.manifests import DataClassification

    found = {}
    for path in sorted(AIGP_AGENTS.glob("*.toml")):
        agent = tomllib.loads(path.read_text(encoding="utf-8"))
        name = f"aigp.{agent['agent_id']}"
        found[name] = CustomManifest(
            name=name, display_name=agent["title"], description=f"AIGP {agent['title']} agent ({agent['status']}).",
            payload={"kind": "aigp-agent", "agent_id": agent["agent_id"], "status": agent["status"],
                     "model_profile": agent.get("model_profile"), "tools": agent.get("tools", []),
                     "prompt_version": agent.get("prompt", {}).get("version")},
            requirements=RegistrationRequirements(
                owner_ref=agent["owner_package"], owner_contact=settings["owner_contact"], use_case_ref=scope_ref,
                risk_tier=settings["risk_tier"], data_classification=DataClassification(settings["data_classification"]),
                keywords=("aigp", *agent.get("personas", ())), source_revision=source_revision,
                publisher=AIGP_PUBLISHER, artifact_digest="sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()))
    return found


def register_aigp_agents(session, args) -> dict:
    """One-off: create and submit AIGP's own agent records in one stage's registry (the Control approver approves)."""
    require_live_check(session, args.environment)
    config = environment(args.environment)
    control = registry_control(session, config)
    registry_id = live_register(args.environment).stage_registry(args.stage).registry_id
    ids = publish_kit_records(control, registry_id, aigp_agent_manifests(
        config["agent_registry"]["aigp_agents"], kit_commit(ROOT), str(live_state().hub_value(config, "scope_ref"))))
    print(json.dumps({"stage": args.stage, REGISTRY_RECORD_IDS: ids}, sort_keys=True))
    return ids


def search_tool(kit_dir: Path, prefix: str) -> str:
    """The Gateway tool name of the kit's search_docs target: ``<target name>___<tool name>``."""
    target = load_template((kit_dir / "search-docs.yaml").read_text(encoding="utf-8"))["Resources"]["SearchDocsTarget"]
    name = target["Properties"]["Name"]["Fn::Sub"].replace("${ResourcePrefix}", prefix)
    (tool,) = target["Properties"]["TargetConfiguration"]["Mcp"]["Lambda"]["ToolSchema"]["InlinePayload"]
    return f"{name}___{tool['Name']}"


def fallback_route(catalog: ControlCatalog, primary: ModelRoute) -> ModelRoute | None:
    """The catalog route ``primary.fallback_profile_arn`` names (rule R4), or None when it names none."""
    if primary.fallback_profile_arn is None:
        return None
    found = [model for model in catalog.models if model.inference_profile_arn == primary.fallback_profile_arn]
    if len(found) != 1:
        raise StepRefused(f"the catalog holds {len(found)} routes for the fallback {primary.fallback_profile_arn}")
    return found[0]


def primary_route(catalog: ControlCatalog, model: str) -> ModelRoute:
    """The hub catalog route of the kit's primary model, with its catalog fallback and Gateway fallback chain."""
    routes = [route for route in catalog.models if route.model_id == model]
    if len(routes) != 1:
        raise StepRefused(f"the hub catalog holds {len(routes)} routes for {model}, not one")
    if routes[0].gateway_fallback is None or fallback_route(catalog, routes[0]) is None:
        raise StepRefused(f"the hub catalog route {model} has no Gateway fallback (publish the hub with model_fallback)")
    return routes[0]


def fallback_drill(catalog: ControlCatalog, route: ModelRoute, *, fault_injection: bool) -> FallbackDrill | None:
    """The route's fallback drill; a drill under a profile without fault injection is refused (fail closed)."""
    drills = [drill for drill in catalog.fallback_drills if drill.model_id == route.model_id]
    if drills and not fault_injection:
        raise FallbackDrillRefused(f"the hub catalog has a fallback drill for {route.model_id}, but this hardening "
                                   "profile refuses a forced model failure (production hubs carry no drill)")
    if len(drills) > 1:
        raise StepRefused(f"the hub catalog holds {len(drills)} fallback drills for {route.model_id}, not one")
    return drills[0] if drills else None


def _chain(prefix: str, chain: GatewayFallback) -> dict[str, str]:
    return {f"{prefix}StatusCodes": ",".join(chain.status_codes),
            f"{prefix}Errors": ",".join(error.value for error in chain.errors),
            f"{prefix}FirstByteTimeoutMs": str(chain.first_byte_timeout_ms),
            f"{prefix}CircuitBreaker": chain.circuit_breaker.value}


def hub_models(catalog: ControlCatalog) -> dict[str, str]:
    """The kit's two models (the hub owns them): the hub catalog's one route with a Gateway fallback (the primary)
    and the catalog fallback it names (rule R4, the secondary)."""
    primaries = [route for route in catalog.models if route.gateway_fallback is not None]
    if len(primaries) != 1:
        raise StepRefused(f"the hub catalog holds {len(primaries)} routes with a Gateway fallback, not one "
                          "(publish the hub with model_fallback)")
    secondary = fallback_route(catalog, primaries[0])
    if secondary is None:
        raise StepRefused(f"the hub catalog route {primaries[0].model_id} names no fallback route")
    return {"PrimaryModelId": primaries[0].model_id, "SecondaryModelId": secondary.model_id}


def with_hub_models(kit: dict, catalog: ControlCatalog) -> dict:
    """A kit manifest (as data) with every stage's models from the hub catalog, as the Memory expiry comes from the
    bundle; a kit that names a model itself is refused (one owner)."""
    models, stages = hub_models(catalog), []
    for stage in kit["stages"]:
        named = sorted(set(models) & set(stage.get("parameters", {})))
        if named:
            raise StepRefused(f"the kit names {named} for stage {stage['name']}; the hub catalog owns them")
        stages.append({**stage, "parameters": {**stage.get("parameters", {}), **models}})
    return {**kit, "stages": stages}


def stage_models(catalog: ControlCatalog, manifest: KitManifest, *, fault_injection: bool) -> dict[str, dict]:
    """Per stage (by ResourcePrefix, the Runtime's AIGP_RESOURCE_PREFIX): the stage-scoped alias the agent requests
    and, under a profile that allows a forced model failure, its drill alias. Both come from the hub catalog's
    model_alias_pattern, so no two stages' rules match the same model string."""
    found, route = {}, primary_route(catalog, hub_models(catalog)["PrimaryModelId"])
    for stage in manifest.stages:
        drill = fallback_drill(catalog, route, fault_injection=fault_injection)
        found[stage.parameters["ResourcePrefix"]] = {
            "model": catalog.model_alias(manifest.use_case_ref, stage.name, "primary", route.model_id),
            "drill": catalog.model_alias(manifest.use_case_ref, stage.name, "drill", route.model_id) if drill else None}
    return found


def rule_models(manifest: KitManifest) -> dict[str, str]:
    """Every model string a kit GatewayRule matches -> its stage; refuses two rules that match the same string."""
    found: dict[str, str] = {}
    for stage in manifest.stages:
        for name in ("ModelAlias", "DrillModelAlias"):
            value = stage.parameters.get(name)
            if value and value in found:
                raise StepRefused(f"{name} {value} of stage {stage.name} is also matched by stage {found[value]}")
            if value:
                found[value] = stage.name
    return found


def with_model_fallback(manifest: KitManifest, catalog: ControlCatalog, live, *, fault_injection: bool,
                        rules: tuple[dict, ...] = ()) -> KitManifest:
    """Every stage's models (``hub_models``) and GatewayRule inputs: its own model alias (and drill alias), the
    primary route's Gateway fallback chain and drill from the published hub catalog, and the rule priorities from
    the register. ``rules`` (the
    Gateway's rules: priority, description, matched models) refuses a priority or a model another rule holds."""
    aliases = stage_models(catalog, manifest, fault_injection=fault_injection)
    route, stages = primary_route(catalog, hub_models(catalog)["PrimaryModelId"]), []
    # The targets and rules call the tagged application profiles, never the system profile: the Gateway role invokes
    # models only through them (Z5). By ARN: Bedrock refuses an application profile's bare ID (np, after #660).
    models = {"PrimaryModelId": route.inference_profile_arn,
              "SecondaryModelId": fallback_route(catalog, route).inference_profile_arn}
    for stage in manifest.stages:
        prefix = stage.parameters["ResourcePrefix"]
        values = {**models, "ModelAlias": aliases[prefix]["model"],
                  "ModelRulePriority": live.gateway_rule_priority(manifest.use_case_ref, stage.name, "model-fallback"),
                  **_chain("Fallback", route.gateway_fallback)}
        drill = fallback_drill(catalog, route, fault_injection=fault_injection)
        if drill is not None:
            values |= {"DrillModelAlias": aliases[prefix]["drill"], "DrillUnservableModel": drill.unservable_model,
                       "DrillRulePriority": live.gateway_rule_priority(manifest.use_case_ref, stage.name,
                                                                       "fallback-drill"),
                       **_chain("Drill", drill.trigger_on)}
        mine = {values["ModelAlias"], values.get("DrillModelAlias")}
        for rule in rules:
            if rule["description"].startswith(f"{prefix}:"):
                continue  # this stage's own rules (an UPDATE of the same stack)
            if rule["priority"] in {values["ModelRulePriority"], values.get("DrillRulePriority")}:
                raise StepRefused(f"priority {rule['priority']} (stage {stage.name}) is held on the Gateway by "
                                  f"another rule ({rule['description']!r})")
            if mine & set(rule["models"]):
                raise StepRefused(f"stage {stage.name}'s model alias is matched by another rule on the Gateway "
                                  f"({rule['description']!r})")
        stages.append({**stage.model_dump(mode="json"),
                       "parameters": {**stage.parameters, **{key: str(value) for key, value in values.items()}}})
    resolved = KitManifest.model_validate({**manifest.model_dump(mode="json"), "stages": stages})
    rule_models(resolved)
    return resolved


def gateway_rules(session, gateway_id: str) -> tuple[dict, ...]:
    """Every rule on the Gateway: priority, description, the model strings it matches and its actions (the
    routeToTarget fallback chains policy_routes.gateway_fallbacks reads) (read-only)."""
    client = session.client("bedrock-agentcore-control", config=CLIENT_CONFIG)
    rules = [rule for page in client.get_paginator("list_gateway_rules").paginate(gatewayIdentifier=gateway_id)
             for rule in page["gatewayRules"]]
    return tuple({"priority": int(rule["priority"]), "description": rule.get("description", ""),
                  "models": tuple(entry["value"] for condition in rule.get("conditions", ())
                                  for entry in condition.get("matchModels", {}).get("anyOf", ())),
                  "actions": tuple(rule.get("actions", ()))} for rule in rules)


def use_case_files(bundle: ControlBundle, catalog: ControlCatalog, manifest: KitManifest, *, gateway_url: str,
                   tool: str, source_ref: str, sdk_ref: str, generator: str,
                   fault_injection: bool) -> tuple[dict[str, bytes], CompiledBundleExpectation]:
    """The onboarding agent's settings as a generated bundle (``AgentSettings`` reads ``settings``): per stage, the
    alias of the primary catalog route (the Gateway applies its fallback) and, only when the profile allows a forced
    model failure, the drill alias (``fault: primary_server_error`` requests it)."""
    stage = manifest.stages[0]
    model = hub_models(catalog)["PrimaryModelId"]
    routes = [arn for arn in bundle.catalog_arns if arn.endswith(f":inference-profile/{model}")]
    if len(routes) != 1:
        raise StepRefused(f"the bundle's catalog_arns hold {len(routes)} inference profiles for {model}, not one")
    primary = [route for route in catalog.models if route.source_profile_arn == routes[0]]
    if len(primary) != 1:
        raise StepRefused(f"the hub catalog holds {len(primary)} routes for {routes[0]}, not one")
    models = stage_models(catalog, manifest, fault_injection=fault_injection)
    subject = CompiledBindingSubject(
        application_ref=f"application:{manifest.package_ref}", environment=f"environment:{stage.name}",
        scope_ref=bundle.scope_ref, target_binding_ref=f"target:{manifest.stack_name}", source_subject_ref=source_ref,
        sdk_release_ref=sdk_ref, adopter_ref="adopter:build", compiler_revision=generator, compilation_ref=bundle.ref)
    # One bundle for every stage (one image dev -> test -> prod): the agent picks its stage's aliases by the
    # Runtime's AIGP_RESOURCE_PREFIX, and each alias reaches only that stage's GatewayRule.
    # The agent's request limits are Control's (the Gateway refuses anything past them), never its own defaults.
    if bundle.model_request is None:
        raise StepRefused(f"{bundle.ref} holds no model_request limits; publish a hub version with them first")
    settings = {"stage_models": models, "gateway_url": gateway_url, "region": stage.region, "search_tool": tool,
                "model_request": bundle.model_request.model_dump(mode="json")}
    files = {CONFIGURATION_FILENAME: canonical_bytes({
        "schema_version": "aigp.compiled-configuration.v1", **subject.model_dump(), "settings": settings,
        "runtime_binding_plan": {}, "secret_policies": []})}
    manifest_bytes = canonical_bytes({
        "schema_version": "aigp.generated-bundle.v1", "canonicalization_revision": CANONICALIZATION_VERSION,
        "generator_version": generator, "subject": subject, "wiring_template_ref": TEMPLATE,
        "files": [{"filename": name, "size_bytes": len(data), "digest": "sha256:" + hashlib.sha256(data).hexdigest()}
                  for name, data in files.items()]})
    files["bundle.manifest.json"] = manifest_bytes
    expectation = CompiledBundleExpectation(bundle_digest="sha256:" + hashlib.sha256(manifest_bytes).hexdigest(),
                                            subject=subject, generator_version=generator, wiring_template_ref=TEMPLATE)
    return files, expectation


def _sha256(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def write_bundle(out: Path, files: dict[str, bytes], expected: bytes) -> None:
    """Write the bundle and its expectation, replacing this tool's own previous output: a file is replaced only when
    it is what the previous bundle.manifest.json (and bundle.expected.json, its digest) names, so a rerun needs no
    hand deletes while a hand-edited or unknown file still refuses."""
    bundle, expectation = out / "bundle", out / "bundle.expected.json"
    wanted = {bundle / name: data for name, data in files.items()} | {expectation: expected}
    previous = bundle / "bundle.manifest.json"
    own: dict[Path, str] = {}  # path -> the digest the previous run wrote; nothing is trusted unless both agree
    if previous.exists() and expectation.exists():
        old, old_expected = previous.read_bytes(), expectation.read_bytes()
        if json.loads(old_expected).get("bundle_digest") == _sha256(old):
            own = {bundle / item["filename"]: item["digest"] for item in json.loads(old).get("files", [])} | {
                previous: _sha256(old), expectation: _sha256(old_expected)}
    for path, data in wanted.items():
        if path.exists() and path.read_bytes() != data and own.get(path) != _sha256(path.read_bytes()):
            raise StepRefused(f"{path} already holds other content; remove it to rebuild")
    for path, data in wanted.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def use_case_bundle(session, args) -> dict:
    require_live_check(session, args.environment)
    live = live_register(args.environment)
    _head, bundle, catalog = published_bundle(session, console_stack=args.console_stack, scope_ref=args.scope_ref,
                                              live=live)
    catalog = ControlCatalog.model_validate_json(catalog)
    args.kit_dir = kit_dir(args)
    config = environment(args.environment)
    manifest, _repository = load_manifest(args.kit_dir, config)
    checkout = args.kit_dir.parent
    commit = kit_commit(checkout)
    pins = tomllib.loads((checkout / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["uv"]["sources"]
    files, expectation = use_case_files(
        bundle, catalog, manifest,
        gateway_url=stack(session, args.gateway_stack)["Outputs"]["GatewayUrl"],
        tool=search_tool(args.kit_dir, manifest.stages[0].parameters["ResourcePrefix"]),
        source_ref=f"source:{manifest.package_ref}@{commit}", sdk_ref=f"sdk:{pins['aigp-agentic-harness']['rev']}",
        generator=use_case_record(config, manifest.use_case_ref)["generator"],
        # The hardening profile decides (production: "off"): only then does the bundle carry the drill alias.
        fault_injection=fault_injection_on())
    write_bundle(args.out, files, expectation.model_dump_json().encode())
    live.record("signed_artifacts", expectation.bundle_digest, live_state().SignedArtifactRecord,
                kind="use-case-bundle", digest=expectation.bundle_digest, bundle_digest=expectation.bundle_digest,
                control_bundle_ref=bundle.ref, control_bundle_digest=bundle.digest,
                control_catalog_digest=content_digest(catalog), **rules_fields(bundle, catalog),
                model_request=limits(bundle))
    receipt = {"bundle_digest": expectation.bundle_digest, "control_bundle_ref": bundle.ref,
               "control_bundle_digest": bundle.digest, "out": str(args.out)}
    print(json.dumps(receipt, sort_keys=True))
    return receipt


def plan_report(generated) -> IamAnalysisReport:
    """The generator's analysis of exactly this kit's policies, bound to the kit digest the flow approves."""
    return IamAnalysisReport.model_validate({**generated.analysis.model_dump(mode="json"), "subject_kind": "plan",
                                             "subject_digest": generated.kit.digest})


# T8.7: hub content a kit was not approved for, so a platform-wide change leaves every kit pin valid. The Gateway
# enforces each from the head per client: the edition, the model request limits (the kit-hub row flags an image whose
# copy is looser), the Guardrail pin, the budgets and caps. The approved keys hold the platform key; the hook-up
# flow's key rule refuses a kit key that is neither that nor the key its use-case record names and tags (key_results).
NOT_PINNED = {"edition": None, "model_request": None, "guardrails": (), "budgets": (), "gateway_budget": None}


def kit_content_digests(bundle: ControlBundle, catalog: ControlCatalog) -> tuple[str, str]:
    """The (rules, catalog) digests a kit pins: the bundle without NOT_PINNED and its approved key list, and its
    catalog bound to that digest. Signing, the head and receipts keep the full ``bundle.digest``."""
    data = bundle.model_dump(mode="json")
    rules = ControlBundle.model_validate({**data, **NOT_PINNED,
                                          "keys_storage": {**data["keys_storage"], "kms_key_arns": ()}})
    bound = ControlCatalog.model_validate({**catalog.model_dump(mode="json"), "bundle_ref": bundle.ref,
                                           "bundle_digest": rules.digest})
    return rules.digest, content_digest(bound)


def limits(bundle: ControlBundle) -> dict | None:
    """The bundle's model request limits as the register records them (the kit-hub row compares them)."""
    return bundle.model_request.model_dump(mode="json") if bundle.model_request else None


def rules_fields(bundle: ControlBundle, catalog: ControlCatalog) -> dict[str, str]:
    """kit_content_digests as SignedArtifactRecord fields."""
    return dict(zip(("control_rules_digest", "control_rules_catalog_digest"), kit_content_digests(bundle, catalog)))


def recorded_bundle_digests(live) -> dict[str, set[tuple[str, str]]]:
    """Every kit_content_digests pair the register has seen per Control bundle ref (heads and the artifacts signed
    on them). A record without them (written before the edition left the pin, or from the API's head JSON) pins no
    content, so it is left out; record-bundle-digests backfills it."""
    state, found = live.load(), {}
    pairs = [(head.bundle_ref, head.rules_digest, head.rules_catalog_digest) for head in state.bundle_heads.values()]
    pairs += [(item.control_bundle_ref, item.control_rules_digest, item.control_rules_catalog_digest)
              for item in state.signed_artifacts.values()]
    for ref, digest, catalog_digest in pairs:
        if ref and digest and catalog_digest:
            found.setdefault(ref, set()).add((digest, catalog_digest))
    return found


# The subject fields an older version shares with the head: the same Console, scope and publisher signed both.
SHARED_SUBJECT = ("application_ref", "environment", "scope_ref", "target_binding_ref", "adopter_ref",
                  "compiler_revision")


def signed_version(head: ControlBundleHead, ref: str, rules_digest: str, *, keys, read,
                   verifiers) -> tuple[ControlBundle, ControlCatalog]:
    """An older version of the head's scope, read back from the Console's create-only, content-addressed bundle
    objects: its signed envelope verified with the head's key and expectation (only the version's own ref,
    manifest digest, source and SDK refs differ), and its rules digest the one the register recorded for ``ref``.
    The head row keeps only the current version, so the envelope is found by the ref its signed manifest names."""
    found = []
    for key in keys:
        envelope = read(key)
        try:
            parsed = SignedEnvelope.model_validate_json(envelope)
            payload = base64.b64decode(parsed.payload, validate=True)
            subject = json.loads(payload)["subject"]
        except (ValueError, KeyError, TypeError):
            continue  # a configuration, catalog or policy object, not an envelope
        if parsed.payloadType != CONTROL_BUNDLE_PAYLOAD_TYPE or subject.get("compilation_ref") != ref:
            continue
        shared = head.expectation.subject.model_dump()
        expected = head.expectation.model_copy(update={
            "bundle_digest": "sha256:" + hashlib.sha256(payload).hexdigest(),
            "subject": CompiledBindingSubject.model_validate(
                {**subject, **{name: shared[name] for name in SHARED_SUBJECT}})})
        files = {item["filename"]: read(f"{OBJECT_PREFIX}{item['digest'].removeprefix('sha256:')}.json")
                 for item in json.loads(payload)["files"]}
        try:
            bundle, catalog = read_control_bundle(envelope, files, expected=expected, verifiers=verifiers)
        except (ValueError, ClientError) as error:  # KMS Verify raises KMSInvalidSignatureException on a bad signature
            raise StepRefused(f"{key} names {ref} but does not verify: {error}") from error
        if bundle.ref == ref and bundle.digest == rules_digest and catalog is not None:
            found.append((bundle, catalog))
    if len(found) != 1:
        raise StepRefused(f"{len(found)} signed {ref} bundles with a hub catalog have the rules digest the register "
                          f"recorded ({rules_digest}); one is needed")
    return found[0]


def backfill_catalog_digest(live, ref: str, read_version) -> dict:
    """Add the verified catalog digest to every register artifact signed on ``ref`` that lacks it (recorded before
    #437 put the catalog in the #421 pin), so ``recorded_bundle_digests`` holds the pair the pin rule compares.
    ``read_version(rules_digest)`` returns the verified (bundle, catalog) of ``ref``."""
    items = {key: item for key, item in live.load().signed_artifacts.items() if item.control_bundle_ref == ref}
    rules = {item.control_bundle_digest for item in items.values()}
    if len(rules) != 1 or None in rules:
        raise StepRefused(f"the register holds {len(rules - {None})} rules digests for {ref}; one is needed")
    (rules_digest,) = rules
    bundle, catalog = read_version(rules_digest)
    catalog_digest = content_digest(catalog)  # as published_bundle and use_case_bundle record it
    for key, item in items.items():
        if item.control_catalog_digest not in (None, catalog_digest):
            raise StepRefused(f"signed_artifacts.{key} holds another catalog digest for {ref}")
        live.set(f"signed_artifacts.{key}", item.model_copy(update={"control_catalog_digest": catalog_digest,
                                                                    **rules_fields(bundle, catalog),
                                                                    "model_request": limits(bundle)}))
    return {"control_bundle_ref": ref, "control_bundle_digest": bundle.digest,
            "control_catalog_digest": catalog_digest, **rules_fields(bundle, catalog), "records": sorted(items)}


def record_bundle_digests(session, args) -> dict:
    """Read-only on AWS: backfill an older hub version's catalog digest into the register (backfill_catalog_digest)."""
    require_live_check(session, args.environment)
    outputs, head = control_head(session, console_stack=args.console_stack, scope_ref=args.scope_ref)
    s3, bucket = session.client("s3", config=CLIENT_CONFIG), outputs["ControlBundleBucketName"]
    keys = [item["Key"] for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=OBJECT_PREFIX)
            for item in page.get("Contents", ())]

    def read(key: str) -> bytes:
        return s3.get_object(Bucket=bucket, Key=key)["Body"].read()  # digest-checked by the signed manifest

    verifiers = {head.signing_key_arn: KmsSignatureVerifier(session.client("kms", config=CLIENT_CONFIG))}
    ref = f"{args.scope_ref}@{args.version}"
    receipt = backfill_catalog_digest(live_register(args.environment), ref, lambda rules_digest: signed_version(
        head, ref, rules_digest, keys=keys, read=read, verifiers=verifiers))
    print(json.dumps(receipt, sort_keys=True))
    return receipt


def _leaves(value, path: str = "") -> dict:
    """Every scalar under ``value`` by its dotted path (list items by index)."""
    items = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else None
    if items is None:
        return {path: value}
    found = {}
    for key, item in items:
        found.update(_leaves(item, f"{path}.{key}" if path else str(key)))
    return found or {path: value}


def pinned_value_changes(approved: tuple[ControlBundle, ControlCatalog],
                         head: tuple[ControlBundle, ControlCatalog]) -> list[dict]:
    """T10.1: each value a use case was approved against (the content kit_content_digests pins) that ``head`` holds
    differently, as path, old and new. NOT_PINNED, the approved key list and the version identity are left out."""
    def pinned(bundle: ControlBundle, catalog: ControlCatalog) -> dict:
        data = bundle.model_dump(mode="json")
        rules = {**data, **NOT_PINNED, "keys_storage": {**data["keys_storage"], "kms_key_arns": ()},
                 "version": None, "base_version": None}
        bound = {**catalog.model_dump(mode="json"), "bundle_ref": None, "bundle_digest": None}
        return _leaves(json.loads(json.dumps({"bundle": rules, "catalog": bound})))  # tuples as lists
    old, new = pinned(*approved), pinned(*head)
    return [{"path": path, "old": old.get(path), "new": new.get(path)}
            for path in sorted(old.keys() | new.keys()) if old.get(path) != new.get(path)]


def head_drift(session, args) -> dict:
    """T10.1, read-only on AWS: for each use case whose kit pins an older version of the head's scope, the pinned
    values the published head changes. A finding only: the Controller decides; pause stays the Console action."""
    require_live_check(session, args.environment)
    live = live_register(args.environment)
    outputs, head = control_head(session, console_stack=args.console_stack, scope_ref=args.scope_ref)
    _, bundle, catalog = published_bundle(session, console_stack=args.console_stack, scope_ref=args.scope_ref)
    catalog = ControlCatalog.model_validate_json(catalog)
    s3, bucket = session.client("s3", config=CLIENT_CONFIG), outputs["ControlBundleBucketName"]
    keys = [item["Key"] for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=OBJECT_PREFIX)
            for item in page.get("Contents", ())]
    verifiers = {head.signing_key_arn: KmsSignatureVerifier(session.client("kms", config=CLIENT_CONFIG))}
    state, findings = live.load(), []
    for use_case, pin in sorted(state.kit_pins.items()):
        ref = pin.control_bundle_ref
        if not ref or ref == bundle.ref or ref.rpartition("@")[0] != args.scope_ref:
            continue
        finding = {"use_case": use_case, "stages": "every stage of the kit (one pin)", "pinned": ref,
                   "head": bundle.ref}
        digests = {item.control_bundle_digest for item in state.signed_artifacts.values()
                   if item.control_bundle_ref == ref and item.control_bundle_digest}
        try:
            if len(digests) != 1:
                raise StepRefused(f"the register holds {len(digests)} bundle digests for {ref}; one is needed")
            approved = signed_version(head, ref, next(iter(digests)), keys=keys, verifiers=verifiers,
                                      read=lambda key: s3.get_object(Bucket=bucket, Key=key)["Body"].read())
        except StepRefused as error:  # fail closed: an unreadable pin is a finding too
            findings.append({**finding, "unreadable": str(error)})
            continue
        if changes := pinned_value_changes(approved, (bundle, catalog)):
            findings.append({**finding, "changes": changes})
    receipt = {"head": bundle.ref, "findings": findings}
    print(json.dumps(receipt, sort_keys=True))
    return receipt


def require_kit_bundle_content(kit_ref: str, bundle: ControlBundle, catalog: ControlCatalog,
                               recorded: dict[str, set[tuple[str, str]]]) -> str:
    """The kit pins hub content, not a head number: a later head passes only when its rules and its catalog (routes,
    CI/CD baseline, drills, Guardrail) are the pinned version's. NOT_PINNED is compared by neither
    (kit_content_digests): a LOG_ONLY -> ENFORCE flip or a limit change is platform enforcement, not a new approval.

    Re-numbering the head to the pinned version (the publisher sets ``base_version`` to the head it built on, one
    below) and re-binding its catalog to that bundle must reproduce the pinned pair's recorded digests exactly, so
    any rule or catalog difference refuses. A publish that puts the same content back (np_acceptance
    ``check_budget``'s restore) moves the head number only.
    """
    if kit_ref == bundle.ref:
        return kit_ref
    scope, _, number = kit_ref.rpartition("@")
    if scope != bundle.bundle_id or not number.isdigit() or not 1 <= int(number) < bundle.version:
        raise StepRefused(f"the kit names {kit_ref}; the published bundle is {bundle.ref}")
    pinned = recorded.get(kit_ref, set())
    if not pinned:
        raise StepRefused(f"the kit names {kit_ref}; the published bundle is {bundle.ref}, and the register holds "
                          f"0 digests for {kit_ref} (one rules and catalog pair is needed to compare); record them: "
                          "use_case_kit.py record-bundle-digests --environment <env> --region <region> "
                          f"--console-stack <stack> --scope-ref {scope} --version {number}")
    version = int(number)
    renumbered = ControlBundle.model_validate({**bundle.model_dump(mode="json"), "version": version,
                                               "base_version": version - 1 or None})
    rules, rebound = kit_content_digests(renumbered, catalog)
    # The pair is computed here by the current rule; a pair an older kit_content_digests rule recorded for the same
    # version (before T8.7) cannot equal it unless the content is the same, so equality with any recorded pair proves
    # the pin and no recorded pair is picked by date.
    catalogs = {catalog_digest for rules_digest, catalog_digest in pinned if rules_digest == rules}
    if not catalogs:
        raise StepRefused(f"the kit names {kit_ref}; the published bundle {bundle.ref} has other rules "
                          "(name the new version in the kit)")
    if len(catalogs) > 1:  # two catalogs for the current rules digest is a register conflict
        raise StepRefused(f"the kit names {kit_ref}; the register holds {len(catalogs)} catalog digests for its "
                          "rules digest (one is needed to compare)")
    if rebound not in catalogs:
        raise StepRefused(f"the kit names {kit_ref}; the published bundle {bundle.ref} has another catalog "
                          "(name the new version in the kit)")
    return kit_ref


def hookup_request(session, args) -> dict:
    require_live_check(session, args.environment)
    config, live = environment(args.environment), live_register(args.environment)
    args.kit_dir = kit_dir(args)
    head, bundle, catalog = published_bundle(session, console_stack=args.console_stack, scope_ref=args.scope_ref,
                                             live=live)
    _unpinned, repository = load_manifest(args.kit_dir, config)
    # DR21: the use case's data end to end before its first hook-up request (nothing is signed or uploaded yet).
    # T2.2: the live preconditions report with it, so one run names every unmet one.
    require_onboarding(onboarding_preflight(config, _unpinned.use_case_ref, onboarding_facts(
        session, config, live, bundle=bundle, catalog=ControlCatalog.model_validate_json(catalog)))
        + hookup_preconditions(config, _unpinned, live))
    # The latest image pushed to the kit's repository (ECR tags are immutable: each rebuild is a new tag).
    manifest, _ = load_manifest(args.kit_dir, config, live.latest_image(repository))
    manifest = with_use_case_key(manifest, config, live)
    gateway_id = live.require(f"stacks.{config['stacks']['gateway_foundation']}.outputs.GatewayId")
    hub = ControlCatalog.model_validate_json(catalog)
    manifest = with_model_fallback(manifest, hub, live, fault_injection=fault_injection_on(),
                                   rules=gateway_rules(session, gateway_id))
    manifest = with_control_policy(manifest, bundle, hub)
    require_published_ssm_names(manifest, config, live)
    kit_bundle_ref = require_kit_bundle_content(manifest.control_bundle_ref, bundle, hub,
                                                recorded_bundle_digests(live))
    manifest = KitManifest.model_validate({**manifest.model_dump(mode="json"), "control_bundle_ref": bundle.ref,
                                           "control_bundle_digest": bundle.digest,
                                           "approved_bundle_version": bundle.version})
    if bundle.edition is None:
        raise StepRefused(f"{bundle.ref} has no edition; publish the next hub version (hub-publish) first")
    templates = [load_template((args.kit_dir / name).read_text(encoding="utf-8")) for name in manifest.templates]
    manifest = with_edition(manifest, templates, bundle.edition)
    stage = manifest.stages[0]
    hookup = stack(session, args.hookup_stack)["Parameters"]
    from agentic_harness_delivery.cd.integrations.aws.kms_signing import AwsKmsManifestSigner
    from agentic_harness_delivery.iam.providers.aws import AwsIamProvider

    kms_signer = AwsKmsManifestSigner(key_arn=hookup["KitKeyArn"], region_name=stage.region,
                                      client=session.client("kms", config=CLIENT_CONFIG))
    recorded = {key: signature for item in live.load().signed_artifacts.values()
                if item.kind == "hookup-kit" and item.key_id == kms_signer.key_id
                for key, signature in item.signatures.items()}
    signer = ReplaySigner(kms_signer, recorded)
    generated = generate_kit(
        manifest, templates,
        profile=KitProfile(iam_analysis=bundle.edition.parameters["IamAnalysis"], key_mode=bundle.edition.key_mode),
        control=KitControlInputs(permissions_boundary_arn=hookup["PermissionsBoundaryArn"],
                                 denied_actions=bundle.denied_iam_actions,
                                 bundle_signing_key_refs=(head.signing_key_arn,)),
        checks=AwsIamProvider.from_environment(stage.region),
        # AIGP's own guard file, never a copy in the kit repository; the flow refuses a kit checked with another.
        template_checker=CfnLintGuardChecker((KIT_GUARD_FILE,)),
        signer=signer, declarations={})
    write_kit(generated, args.out / "kit")
    attempt_seq = live.next_attempt_seq(generated.kit.use_case_ref, stage.name)
    # Deploy readiness (layers 2 and 3) before anything is uploaded, once per kit stage: each stage's stack, its
    # parameters and the stage role the flow deploys it with (the use case's record stage_service_role_arns, from the
    # register, mapped as the flow maps them) must be sufficient for this template, not only safe. The flow
    # refuses a preflight whose subject stack or role is another stage's, so promotion needs each stage's own.
    from aigp_console_api.onboarding.hookup_lambda import (
        iam_role_tags,
        record_stage_roles,  # the flow's own (use case, stage) -> role map (S3)
    )
    from aigp_console_api.onboarding.hookup_lambda import stack_name as stage_stack_name
    use_case_ref = generated.kit.use_case_ref
    found = record_stage_roles([(use_case_ref, live.use_case_by_ref(use_case_ref).stage_service_role_arns)],
                               iam_role_tags(session.client("iam", config=CLIENT_CONFIG)))
    missing = [item.name for item in manifest.stages if (use_case_ref, item.name) not in found]
    if missing:
        raise StepRefused(f"the {use_case_ref} record has no stage service role for kit stages {missing}: deploy "
                          "their np-stage-service-role steps and approve a record version naming them first")
    # The flow refuses a kit whose ResourcePrefix is not its stage role's aigp:resource-prefix; refuse it here first.
    wrong = [item.name for item in manifest.stages
             if item.parameters.get("ResourcePrefix") != found[(use_case_ref, item.name)].resource_prefix]
    if wrong:
        raise StepRefused(f"kit stages {wrong}: ResourcePrefix is not the stage role's aigp:resource-prefix")
    roles = {item.name: found[(use_case_ref, item.name)].arn for item in manifest.stages}
    preflights = {}
    for item in manifest.stages:
        preflight = live_preflight(
            session, template=json.loads(generated.files["template.json"]),
            parameters={entry["ParameterKey"]: entry["ParameterValue"]
                        for entry in json.loads(generated.files[f"parameters/{item.name}.json"])},
            stack=stage_stack_name(generated.kit.use_case_ref, item.name, attempt_seq), role=roles[item.name],
            boundary_arn=hookup["PermissionsBoundaryArn"], account=item.account_id, region=item.region)
        name = "live-preflight.json" if item.name == stage.name else f"live-preflight-{item.name}.json"
        (args.out / name).write_text(json.dumps(preflight.as_json(), indent=2) + "\n", encoding="utf-8")
        if not preflight.passed:
            raise StepRefused(f"{item.name}: {deploy_preflight().PreflightRefused(preflight)}")
        preflights[item.name] = preflight
    store = S3CreateOnlyStore(bucket=hookup["KitBucket"], client=session.client("s3", config=CLIENT_CONFIG))
    prefix = f"hookup-kits/{generated.kit.digest.removeprefix('sha256:')}/"

    def pin(name: str, content: bytes) -> dict:
        return {"bucket": hookup["KitBucket"], "key": prefix + name, "sha256": hashlib.sha256(content).hexdigest(),
                "version_id": store.put_create_only(prefix + name, content)}

    envelope = generated.envelope.encode("utf-8")
    envelope_pin = pin("kit.envelope.json", envelope)
    records = live_state()
    live.record("signed_artifacts", generated.kit.digest, records.SignedArtifactRecord, kind="hookup-kit",
                digest=generated.kit.digest, key_id=signer.key_id, package_digest=manifest.package_digest,
                control_bundle_ref=bundle.ref, control_bundle_digest=bundle.digest,
                control_catalog_digest=content_digest(hub), **rules_fields(bundle, hub), signatures=signer.used,
                envelope=envelope_pin)
    live_pins = {name: pin(f"live-preflight-{attempt_seq}-{name}.json", json.dumps(
        {**result.as_json(), "digest": result.digest, "kit_digest": generated.kit.digest},
        sort_keys=True).encode("utf-8")) for name, result in preflights.items()}
    # One registry record per artifact in the first stage's registry, created and submitted by Build (this role);
    # the Control approver approves them (qualification.py). Their ids ride the request inputs to Exec.
    gateway_url = live.require(f"stacks.{config['stacks']['gateway_foundation']}.outputs.GatewayUrl")
    control = registry_control(session, config)
    revision = kit_commit(args.kit_dir.parent)
    # The kit commit beside the request: a later rollback rebuilds this kit's records from its own files.
    (args.out / "kit-source-revision").write_text(revision + "\n", encoding="utf-8")
    record_ids = publish_kit_records(control, live.stage_registry(stage.name).registry_id, kit_registry_manifests(
        manifest, json.loads(generated.files["template.json"]), kit_digest=generated.kit.digest,
        gateway_url=gateway_url, source_revision=revision))
    request = HookupPrepareRequest.model_validate({
        "application_ref": args.application_ref, "use_case_ref": generated.kit.use_case_ref, "stage": stage.name,
        "attempt_seq": attempt_seq, "kit_envelope": base64.b64encode(envelope).decode("ascii"),
        "inputs": {
            "kit_envelope": envelope_pin,
            "artifacts": {name: pin(name, text.encode("utf-8")) for name, text in sorted(generated.files.items())},
            "template_artifact": "template.json", "declarations_artifact": "declarations.json",
            "bundle": pin("bundle.json", canonical_bytes(bundle)), "hub_catalog": pin("hub-catalog.json", catalog),
            "iam_report": pin("iam-report.json", canonical_bytes(plan_report(generated))),
            # The flow's preflight step refuses the run unless this passed for this kit and template (layer 4).
            # Per attempt: a rebuilt kit has the same digest, but each attempt's preflight is a new run.
            # Per stage: np_acceptance.py stage_request swaps in the promoted stage's own pin as live_preflight.
            "live_preflights": live_pins,
            "live_preflight": live_pins[stage.name],
            REGISTRY_RECORD_IDS: record_ids,
            "parameters": {item["ParameterKey"]: item["ParameterValue"]
                           for item in json.loads(generated.files[f"parameters/{stage.name}.json"])},
        }})
    (args.out / "hookup-request.json").write_text(request.model_dump_json(indent=2) + "\n", encoding="utf-8")
    hookup_ref = f"hookup:{request.use_case_ref}:{request.stage}:{attempt_seq}"  # hookup_routes names it so
    live.record("hookup_attempts", hookup_ref, records.HookupAttemptRecord, hookup_ref=hookup_ref,
                use_case_ref=request.use_case_ref, stage=request.stage, attempt_seq=attempt_seq,
                kit_digest=generated.kit.digest, status="requested", request=str(args.out / "hookup-request.json"))
    receipt = {"kit_digest": generated.kit.digest, "package_digest": manifest.package_digest,
               "live_preflight_digest": preflights[stage.name].digest,
               "image": stage.parameters["RuntimeImageUri"], "attempt_seq": attempt_seq, "hookup_ref": hookup_ref,
               "control_bundle_ref": bundle.ref, "control_bundle_digest": bundle.digest,
               "kit_bundle_ref": kit_bundle_ref, "edition": bundle.edition.model_dump(mode="json"),  # audit only
               REGISTRY_RECORD_IDS: record_ids,
               "request": str(args.out / "hookup-request.json")}
    print(json.dumps(receipt, sort_keys=True))
    return receipt


def hub_bodies(session, args) -> tuple[ControlProfileManifest, CatalogActivationRequest, dict]:
    """The draft manifest and the catalog activation body, from the policy file and the deployed stacks."""
    data = json.loads(args.hub_file.read_text(encoding="utf-8"))
    require_model_limits(data)  # before any read or write
    profiles = stack(session, args.profiles_stack)["Outputs"]
    hookup = stack(session, args.hookup_stack)["Parameters"]
    bedrock = session.client("bedrock", config=CLIENT_CONFIG)

    def route(name: str, fallback: str | None = None, chain: GatewayFallback | None = None) -> ModelRoute:
        arn = profiles[f"{name}ProfileArn"]
        destinations = tuple(item["modelArn"] for item in bedrock.get_inference_profile(
            inferenceProfileIdentifier=arn)["models"])
        source = profiles[f"{name}SourceProfileArn"]
        return ModelRoute(model_id=source.rsplit("/", 1)[1], region=args.region, inference_profile_arn=arn,
                          source_profile_arn=source, destination_model_arns=destinations,
                          use_case_ref=profiles["UseCaseTag"], lob_ref=profiles["LobTag"], fallback_profile_arn=fallback,
                          gateway_fallback=chain)

    # The hub file owns the model IDs; the profiles stack takes them as inputs (np.toml from_hub) and must serve them.
    served = {name.lower(): profiles[f"{name}SourceProfileArn"].rsplit("/", 1)[1] for name in ("Primary", "Fallback")}
    if served != data["models"]:
        raise StepRefused(f"{args.profiles_stack} serves {served}; the hub file names {data['models']} "
                          "(apply np-inference-profiles from the hub file first)")
    scope = data["scope_ref"]
    # Control simulation refuses a draft without every required profile reference (services.simulate).
    profile_refs = {k: tuple(v) if isinstance(v, list) else v for k, v in data["profiles"].items()}
    # A re-publish (np_acceptance.py budget) names the next version and may add Control budget rules.
    version = data.get("version", 1)
    manifest = ControlProfileManifest(profile_id=data["profile_id"], version=version, scope_ref=scope, **profile_refs)
    rules = ControlBundle(
        bundle_id=scope, version=version, scope_ref=scope, stages=tuple(data["stages"]),
        denied_iam_actions=tuple(data["denied_iam_actions"]),
        budgets=tuple(BudgetRule.model_validate(item) for item in data.get("budgets", ())),
        # The Gateway's per-request and per-window caps: Control owns them, signed with the bundle.
        gateway_budget=GatewayBudget.model_validate(data["gateway_budget"]) if "gateway_budget" in data else None,
        # The model request maxima (the inputs to each model route's price ceiling): Control's too.
        model_request=ModelRequestLimits.model_validate(data["model_request"]) if "model_request" in data else None,
        # The platform key only (decision 14): a use case's key is approved by its record and tags in the hook-up key
        # rule (hookup_lambda.use_case_key_check), so a new use case needs no hub publish.
        keys_storage=KeysStorageRules(kms_key_arns=(hookup["PlatformEncryptionKeyArn"],),
                                      key_policy_pattern_ref=BUILD_USE_CASE_KEY_PATTERN,
                                      encryption_required_resource_types=tuple(data["encryption_required_resource_types"]),
                                      retention_days=data["retention_days"]),
        # The edition switches: production/hardening.toml seeds them here, the signed bundle owns them from now on.
        edition=EditionSwitches.model_validate(edition_with_overrides(args.environment)))
    # The publisher re-binds bundle_ref and bundle_digest to the bundle it builds.
    # The native Gateway fallback of the primary route and the np-only drill are hub data (policy as data).
    chain = GatewayFallback.model_validate(data["model_fallback"]) if "model_fallback" in data else None
    drills = tuple(FallbackDrill.model_validate(item) for item in data.get("fallback_drills", ()))
    if drills and not fault_injection_on():
        raise FallbackDrillRefused(f"{args.hub_file.name} has fallback drills; this hardening profile refuses them")
    catalog = ControlCatalog(bundle_ref=f"{scope}@1", bundle_digest="sha256:" + "0" * 64, level="hub",
                             allowed_regions=(args.region,),
                             models=(route("Primary", profiles["FallbackProfileArn"], chain), route("Fallback")),
                             ci_cd=CiCdBaseline(**data["ci_cd"]), fallback_drills=drills,
                             model_alias_pattern=data.get("model_alias_pattern"),
                             # The kit refuses a catalog without one (with_control_policy), as without model_fallback.
                             guardrail=GuardrailDefinition.model_validate(data["guardrail"]) if "guardrail" in data
                             else None)
    return manifest, CatalogActivationRequest(expected_digest="sha256:" + "0" * 64, catalog=catalog, rules=rules), data


def write_scopes(session, args, data) -> list[str]:
    """The hub's scope record hosted authorization reads; create-only, an existing equal record is kept."""
    if "use_case_scope" in data:
        raise StepRefused(f"{args.hub_file.name} holds use_case_scope; the hub names no use case (T8.5c): remove the "
                          "field, the use case's record owns its scopes")
    console = stack(session, args.console_stack)
    domains = set(json.loads(console["Parameters"]["ProviderTenantMappingsJson"]).values())
    if len(domains) != 1:
        raise StepRefused(f"the Console maps {len(domains)} security domains, not one")
    (domain,) = domains
    table = session.resource("dynamodb", config=CLIENT_CONFIG).Table(console["Outputs"]["ConsoleStateTableName"])
    scopes = DynamoModelMap(table, kind="scopes", model=ScopeRef)
    written = []
    # T8.5c: the hub names no use case; each use case's scopes are its registry record's (seed-use-cases, the route).
    for record in (ScopeRef(scope_type="organisation", safe_ref=data["scope_ref"], display_name=data["display_name"],
                            security_domain_ref=domain),):
        if not scopes.put_if_absent(record.safe_ref, record) and scopes.get(record.safe_ref) != record:
            raise StepRefused(f"scope {record.safe_ref} already exists with other content")
        written.append(record.safe_ref)
    return written


def seed_use_cases(session, args) -> list[str]:
    """Load np.toml [[use_cases]] into the use-case registry once (T8.5): the DB owns a record from then on, so an
    existing record is kept and named, never overwritten. The seed is reviewed code, so it is approved as itself."""
    from aigp_console_api.use_case_registry import (
        UseCaseGrants,
        UseCaseRecord,
        use_case_scopes,
        version_key,
    )

    config, live = environment(args.environment), live_register(args.environment)
    console = stack(session, args.console_stack)
    domains = set(json.loads(console["Parameters"]["ProviderTenantMappingsJson"]).values())
    if len(domains) != 1:
        raise StepRefused(f"the Console maps {len(domains)} security domains, not one")
    table = session.resource("dynamodb", config=CLIENT_CONFIG).Table(console["Outputs"]["ConsoleStateTableName"])
    heads = DynamoModelMap(table, kind="use_cases", model=UseCaseRecord)
    versions = DynamoModelMap(table, kind="use-case-versions", model=UseCaseRecord)
    scopes = DynamoModelMap(table, kind="scopes", model=ScopeRef)
    keyed = {step["parameters"]["UseCaseRef"] for step in config.get("stack_steps", {}).values()
             if step["template"] == live_state().USE_CASE_KEY_TEMPLATE}
    grants, stamp, seeded = config["use_case_grants"], datetime.now(UTC), []
    for item in use_cases().records(config):
        if heads.get(item.id) is not None:
            print(f"KEPT {item.id}: the registry already holds it")
            continue
        record = UseCaseRecord(
            use_case=item.model_dump(), environments=(config["environment"],),
            grants=UseCaseGrants(application=tuple(grants["application"]), environment=tuple(grants["environment"])),
            try_agent_target_name=host().kit_value(config, item.try_agent_target.removeprefix("kit:"), item.id),
            key_arn=live.use_case_key_arn(config, item.use_case_ref) if item.use_case_ref in keyed else None,
            version=1, status="approved", reason=f"bootstrap seed from {args.environment}.toml [[use_cases]]",
            prepared_by=SEED_ACTOR, prepared_at=stamp, approved_by=SEED_ACTOR, approved_at=stamp)
        for scope in use_case_scopes(record.use_case, record.environments, next(iter(domains))):
            if not scopes.put_if_absent(scope.safe_ref, scope) and scopes.get(scope.safe_ref) != scope:
                raise StepRefused(f"scope {scope.safe_ref} already exists with other content")
        versions.put_if_absent(version_key(item.id, 1), record)
        if not heads.put_if_absent(item.id, record):
            raise StepRefused(f"{item.id} was registered while seeding; read it back in the Console")
        seeded.append(item.id)
    return seeded


SEED_ACTOR = "seed:np.toml"


def read_token(prompt=getpass.getpass, clock=time.time, *, environment_name: str) -> str:
    """The owner's access token; checked for shape only here, the API verifies it. The Console scope is derived
    (host.py platform_scope: the token catalog's name on the environment's resource server)."""
    scope = host().platform_scope(environment(environment_name), "console")
    token = prompt("Paste the console-admin access token (Console DevTools > Network > a /v1 request > the "
                   "Authorization header, without 'Bearer '): ").strip().removeprefix("Bearer ").strip()
    try:
        claims = json.loads(base64.urlsafe_b64decode(token.split(".")[1] + "=" * (-len(token.split(".")[1]) % 4)))
    except (IndexError, ValueError) as error:
        raise StepRefused("that is not a JWT access token") from error
    if claims.get("token_use") != "access" or scope not in str(claims.get("scope", "")).split():
        raise StepRefused(f"paste the access token with the {scope} scope, not the ID token")
    if "console-admin" not in claims.get("cognito:groups", []) or claims.get("exp", 0) <= clock() + 60:
        raise StepRefused("the token is not a console-admin token valid for another minute; sign in again")
    return token


def _send(method: str, url: str, *, token: str, body: dict | None = None) -> tuple[int, dict]:
    import httpx

    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    if method == "POST":
        headers["Idempotency-Key"] = str(uuid.uuid4())
    response = httpx.request(method, url, headers=headers, json=body, timeout=60, follow_redirects=False)
    return response.status_code, response.json() if response.content else {}


def require_next_hub_version(hub_file: Path, data: dict, head_version: int) -> None:
    """The hub file's version (<environment>-hub-v<N>.json, its "version") must be the next head number: the Console
    numbers heads one by one (every Guardrail, policy or profile publish too), so any other version would land under
    another @N. The file is never renumbered here: it is reviewed, signed content, so a mismatch refuses."""
    version = data.get("version", 1)
    named = re.fullmatch(r"([a-z][a-z0-9]{1,7})-hub-v([0-9]+)\.json", hub_file.name)
    if named and int(named[2]) != version:
        raise StepRefused(f"{hub_file.name} says version {version}; the file name and its version must match")
    if head_version == 0 and version != 1:
        prefix = named[1] if named else "<environment>"
        raise StepRefused(f"{data['scope_ref']} has no head yet, so the first publish is version 1; the hub file is "
                          f"version {version}. Copy it to {prefix}-hub-v1.json with \"version\": 1, point "
                          "[np_acceptance] hub_file at it and publish that (docs/user-manual.md step 4)")
    if version != head_version + 1:
        raise StepRefused(f"{data['scope_ref']} head is @{head_version}, so this publish becomes @{head_version + 1}; "
                          f"the hub file is version {version}. Publish np-hub-v{head_version + 1}.json "
                          "(or renumber the file) so the head number and the file version stay one value")


# The edition switches an environment data file may override (np.toml [edition_overrides]) and their values.
EDITION_OVERRIDES = {"PolicyEngineMode": frozenset({"LOG_ONLY", "ENFORCE"}), "GuardrailsDefault": frozenset({"on", "off"})}


def edition_overrides(name: str) -> dict[str, str]:
    """The environment's edition overrides (np.toml [edition_overrides]): only EDITION_OVERRIDES keys and values."""
    found = environment(name).get("edition_overrides") or {}
    wrong = sorted(key for key, value in found.items() if value not in EDITION_OVERRIDES.get(key, ()))
    if wrong:
        raise StepRefused(f"{name}.toml [edition_overrides] sets {wrong}: only {sorted(EDITION_OVERRIDES)} with "
                          "their listed values may be overridden")
    return dict(found)


def edition_with_overrides(name: str) -> dict:
    """production/hardening.toml's edition seed with the environment's overrides applied: the signed bundle then
    carries them (the edition is the single owner), so other environments keep the shared demo profile."""
    seed = host().edition_seed()
    return {**seed, "parameters": {**seed["parameters"], **edition_overrides(name)}}


def require_enforce_readiness(session, name: str) -> None:
    """Flag (never refuse) an ENFORCE edition unless wiring_preflight.enforce_readiness passes on the live Gateway (read-only):
    every target and every principal x action observed in the window has an ACTIVE, enforced permit and the shadow
    signal (DenyDecisions{Mode=LOG_ONLY}, LogOnlyDecisionFlips) is 0."""
    wiring = host().sibling_tool("wiring_preflight")
    config = environment(name)
    ctx = wiring.Context(wiring.dp.Live(session, CLIENT_CONFIG), config, live_register(name), config["account"],
                         config["region"], lambda path: {})
    hop = wiring.Hop("agentcore-wiring", "policy-engine")
    try:
        engine = ctx.output(ctx.stack("gateway_foundation"), "PolicyEngineArn")
        wiring.enforce_readiness(ctx, hop, engine, enforce=True)
    except wiring.Unreadable as error:
        print(f"WARN ENFORCE readiness cannot be read: {error}", file=sys.stderr)
        return
    gaps = [item.line() for item in hop.found if not item.ok]
    if gaps:  # report-only (owner, 14 Nov): a flag, never a refusal; blocking is a prod roadmap item
        print(f"WARN {name}.toml [edition_overrides] sets PolicyEngineMode ENFORCE and enforce_readiness has "
              f"{len(gaps)} gaps: " + "; ".join(gaps[:10]), file=sys.stderr)


def hub_publish(session, args, *, prompt=getpass.getpass, send=_send) -> dict:
    require_live_check(session, args.environment)
    if edition_overrides(args.environment).get("PolicyEngineMode") == "ENFORCE":
        require_enforce_readiness(session, args.environment)  # before any read or write of the publish
    manifest, request, data = hub_bodies(session, args)
    table = session.resource("dynamodb", config=CLIENT_CONFIG).Table(
        stack(session, args.console_stack)["Outputs"]["ConsoleStateTableName"])
    current = DynamoModelMap(table, kind=HEAD_KIND, model=ControlBundleHead).get(data["scope_ref"])
    if data["scope_ref"] != f"hub:{args.environment}":  # the Console grants hub:<environment> only (group_scopes)
        raise StepRefused(f"{args.hub_file.name} is scope {data['scope_ref']}; environment {args.environment} "
                          f"publishes hub:{args.environment} (set its scope_ref)")
    require_next_hub_version(args.hub_file, data, current.version if current else 0)  # before any write
    scopes = write_scopes(session, args, data)
    base = stack(session, args.console_stack)["Outputs"]["ConsoleUrl"].rstrip("/")
    token = read_token(prompt, environment_name=args.environment)

    def call(method, path, body=None):
        status, answer = send(method, base + path, token=token, body=body)
        if status >= 300:  # the Console's refusal passes through unchanged
            raise StepRefused(f"{method} {path} answered {status}: {json.dumps(answer)[:4000]}")
        return answer

    draft = call("POST", "/v1/control/drafts", manifest.model_dump(mode="json"))
    body = request.model_copy(update={"expected_digest": draft["effective_digest"]}).model_dump(mode="json")
    activation = call("POST", f"/v1/control/drafts/{draft['draft_ref']}/catalog", body)
    head = call("GET", f"/v1/control/bundles/head?scope_ref={data['scope_ref']}")
    live_register(args.environment).record(
        "bundle_heads", data["scope_ref"], live_state().BundleHeadRecord, scope_ref=data["scope_ref"],
        version=head["version"], bundle_ref=head["bundle_ref"], bundle_digest=head["bundle_digest"])
    receipt = {"scopes": scopes, "draft_ref": draft["draft_ref"], "activation": activation.get("profile_ref"),
               "head": {name: head.get(name) for name in ("scope_ref", "version", "bundle_ref", "bundle_digest")}}
    print(json.dumps(receipt, sort_keys=True))
    return receipt


def approved_configuration(session, args) -> dict:
    """The approved configuration the interceptors read (DR24 A1: the pin approved-configuration recorded)."""
    pin = live_register(args.environment).require(f"artifacts.{live_state().APPROVED_CONFIGURATION}", max_age=None)
    return json.loads(session.client("s3", config=CLIENT_CONFIG).get_object(
        Bucket=pin.bucket, Key=pin.key, VersionId=pin.version_id)["Body"].read())


def gateway_target_names(session, approved: dict) -> list[str]:
    """The live target names of the approved configuration's Gateway: the engine refuses a policy naming an action
    with no target, so only tools whose target exists get a policy."""
    gateway_id = approved["shared_gateway"]["gateway_arn"].rsplit("/", 1)[1]
    control = session.client("bedrock-agentcore-control", config=CLIENT_CONFIG)
    return [item["name"] for page in control.get_paginator("list_gateway_targets").paginate(
        gatewayIdentifier=gateway_id) for item in page.get("items", ())]


def client_permits(session, args, *, prompt=getpass.getpass, send=_send) -> dict:
    """Publish the Gateway tool permits of every approved client (policy_routes.client_tool_permits over the approved
    configuration the interceptors read and the live Gateway targets; a tool with no target is skipped and listed in
    the receipt) in the hub scope, through the Console's policy route as the owner. Every
    other policy of the scope is kept; new or changed permits start LOG_ONLY (the owner activates each after its
    shadow test, one ``POST /v1/control/policies/activate`` for the whole list)."""
    from aigp_console_api.policy_routes import client_tool_permits, gateway_fallbacks

    require_live_check(session, args.environment)
    approved = approved_configuration(session, args)
    gateway_id = approved["shared_gateway"]["gateway_arn"].rsplit("/", 1)[1]
    fallbacks = gateway_fallbacks(gateway_rules(session, gateway_id)) if args.model_routes else {}
    permits, skipped = client_tool_permits(approved, gateway_target_names(session, approved),
                                           model_routes=args.model_routes, fallbacks=fallbacks)
    if not permits:
        raise StepRefused("the approved configuration gives no client a route with a Gateway target: nothing to permit")
    return publish_policies(session, args, permits, skipped=skipped, prompt=prompt, send=send)


def approved_use_case(session, args, use_case_id: str) -> dict:
    """T10.7: the approved registry record's use case (the DB owns it; np.toml [[use_cases]] is only its seed)."""
    from aigp_console_api.use_case_registry import UseCaseRecord

    console = stack(session, args.console_stack)
    table = session.resource("dynamodb", config=CLIENT_CONFIG).Table(console["Outputs"]["ConsoleStateTableName"])
    record = DynamoModelMap(table, kind="use_cases", model=UseCaseRecord).get(use_case_id)
    if record is None or record.status != "approved":
        raise StepRefused(f"the use-case registry holds no approved record {use_case_id}; seed or approve it first")
    return record.use_case.model_dump()


def tool_rate_limit(session, args, *, prompt=getpass.getpass, send=_send) -> dict:
    """Publish the LOG_ONLY tool rate limit on one approved agent tool route of ``--use-case``
    (policy_routes.tool_rate_limit_policy, the limit from that use case's approved record ``tool_calls_per_hour``) the
    same way as ``client-permits``; np_acceptance ``policy-session`` reads its temporal evaluation in the Gateway
    spans. A use case without the value gets no tool-rate-limit policy (nothing is read or published)."""
    from aigp_console_api.policy_routes import tool_rate_limit_policy

    require_live_check(session, args.environment)
    record = approved_use_case(session, args, args.use_case)
    if record.get("tool_calls_per_hour") is None:
        return {"published": [], "reason": f"the approved record {record['id']} sets no tool_calls_per_hour"}
    try:
        approved = approved_configuration(session, args)
        policy = tool_rate_limit_policy(approved, args.tool, gateway_target_names(session, approved),
                                        record["tool_calls_per_hour"], record["application_ref"])
    except ValueError as error:
        raise StepRefused(str(error)) from None
    require_rate_limit_ready(live_register(args.environment),
                             approved["shared_gateway"]["gateway_arn"].rsplit("/", 1)[1], args.tool, policy.name)
    return publish_policies(session, args, (policy,), prompt=prompt, send=send)


RATE_LIMIT_REGISTER_AGE = timedelta(hours=1)  # the engine's policies change by the minute while a round runs


def require_rate_limit_ready(live, gateway_id: str, tool: str, name: str) -> None:
    """DR38 (np 15 Nov): an engine that took a temporal policy before its permit, beside a failed one, or while other
    policies were still changing refused every later temporal create ("internal error"). So publish the rate limit
    only when the register (fresh) shows the tool's permit ACTIVE, every other policy ACTIVE, and no earlier
    tool_rate_limit_ policy in a failure status; anything else refuses, with the policy and its AWS reason."""
    from aigp_console_api.policy_routes import _permit_name

    try:
        engine = live.require(f"policy_engines.{gateway_id}", max_age=RATE_LIMIT_REGISTER_AGE)
    except (live_state().Missing, live_state().Stale) as error:
        raise StepRefused(f"tool rate limit: {error}") from None
    permit = engine.policies.get(_permit_name(tool))
    if permit is None or permit.status != "ACTIVE":
        raise StepRefused(f"tool rate limit: publish the permit {_permit_name(tool)} first and wait until it is ACTIVE "
                          f"(now {permit.status if permit else 'absent'})")
    blocking = sorted(f"{key} {item.status} {'; '.join(item.status_reasons)}".strip()
                      for key, item in engine.policies.items()
                      if key != name and (item.status != "ACTIVE" or (key.startswith("tool_rate_limit_")
                                                                       and "FAIL" in item.status)))
    if blocking:
        raise StepRefused("tool rate limit: other policies are not ACTIVE; publish one policy at a time: "
                          + ", ".join(blocking))


def guardrail_policies(session, args, *, prompt=getpass.getpass, send=_send) -> dict:
    """Publish, LOG_ONLY like every new policy, the guardrail forbid of each approved Runtime route
    (policy_routes.runtime_guardrail_policies) from the hub file's optional ``guardrail_policy``. Nothing to publish
    when the key is absent; refused in a Region without guardrails in policy (ApplyGuardrail stays on model routes)."""
    from aigp_console_api.policy_routes import (
        GUARDRAILS_IN_POLICY_REGIONS,
        runtime_guardrail_policies,
    )

    if args.region not in GUARDRAILS_IN_POLICY_REGIONS:
        raise StepRefused(f"{args.region} has no guardrails in policy (policy-guardrails-in-policies.html)")
    guardrail = json.loads(args.hub_file.read_text(encoding="utf-8")).get("guardrail_policy")
    if guardrail is None:
        return {"published": [], "reason": f"{args.hub_file.name} has no guardrail_policy"}
    require_live_check(session, args.environment)
    try:
        approved = approved_configuration(session, args)
        policies = runtime_guardrail_policies(approved, guardrail, gateway_target_names(session, approved))
    except ValueError as error:
        raise StepRefused(str(error)) from None
    if not policies:
        raise StepRefused("the approved configuration has no Runtime route with a Gateway target")
    return publish_policies(session, args, policies, prompt=prompt, send=send)


# The Console fails a policy operation not committed within 15 min (policy_routes.OPERATION_DEADLINE); poll past it.
POLICY_OPERATION_POLL_SECONDS, POLICY_OPERATION_WAIT_SECONDS = 5, 16 * 60


def publish_policies(session, args, permits, *, skipped=(), prompt=getpass.getpass, send=_send,
                     sleep=time.sleep, clock=time.monotonic) -> dict:
    """Keep every policy of the hub scope, add or replace ``permits``, publish through the Console as the owner, and
    wait on the operation (202) until the engine reports every policy ACTIVE and the Console committed the set."""
    config = environment(args.environment)
    scope = str(live_state().hub_value(config, "scope_ref"))
    base = stack(session, args.console_stack)["Outputs"]["ConsoleUrl"].rstrip("/")
    token = read_token(prompt, environment_name=args.environment)

    def call(method, path, body=None):
        status, answer = send(method, base + path, token=token, body=body)
        if status >= 300:  # the Console's refusal passes through unchanged
            raise StepRefused(f"{method} {path} answered {status}: {json.dumps(answer)[:4000]}")
        return answer

    current = call("GET", f"/v1/control/policies?scope_ref={scope}")
    kept = {item["name"]: {key: item[key] for key in ("name", "language", "statement")}
            for item in current["policies"]}
    kept.update({item.name: item.model_dump(mode="json") for item in permits})
    operation = call("POST", "/v1/control/policies", {"scope_ref": scope,
                                                      "expected_head_version": current["head_version"],
                                                      "policies": list(kept.values()),
                                                      "reason": f"use_case_kit: rendered {sorted(item.name for item in permits)}"[:1000]})
    deadline = clock() + POLICY_OPERATION_WAIT_SECONDS
    while operation["state"] == "running":
        if clock() > deadline:
            raise StepRefused(f"policy operation {operation['operation_ref']} still running: {operation['statuses']}")
        sleep(POLICY_OPERATION_POLL_SECONDS)
        operation = call("GET", f"/v1/control/policies/operations/{operation['operation_ref']}?scope_ref={scope}")
    if operation["state"] != "succeeded":
        raise StepRefused(f"policy operation {operation['operation_ref']} {operation['state']}: "
                          f"{operation.get('failure')}")
    view = call("GET", f"/v1/control/policies?scope_ref={scope}")
    head = call("GET", f"/v1/control/bundles/head?scope_ref={scope}")
    live_register(args.environment).record(
        "bundle_heads", scope, live_state().BundleHeadRecord, scope_ref=scope,
        version=head["version"], bundle_ref=head["bundle_ref"], bundle_digest=head["bundle_digest"])
    receipt = {"scope_ref": scope, "permits": sorted(item.name for item in permits), "skipped": list(skipped),
               "head": head["version"], "operation_ref": operation["operation_ref"],
               "modes": {item["name"]: item["enforcement_mode"] for item in view["policies"]}}
    print(json.dumps(receipt, sort_keys=True))
    return receipt


# --- DR21: the use-case onboarding preflight ------------------------------------------------------------------------
# Before a new [[use_cases]] record is accepted (and inside hookup-request), its data is checked end to end. Each
# check is one wiring_preflight Hop (stage "use-case-onboarding", family use_case_onboarding in preflight-modes.yaml);
# every failure is a typed finding, and the command refuses on any block-mode failure. Nothing here writes.
ONBOARDING_STAGE, ONBOARDING_FAMILY = "use-case-onboarding", "use_case_onboarding"
# Service Quotas the use case consumes on the shared np Gateway and its control application (read live in preflight).
ONBOARDING_QUOTAS = {"gateway-targets": ("bedrock-agentcore", "L-3601D726"),  # Targets per gateway (100)
                     "appconfig-profiles": ("appconfig", "L-FA210A1F"),  # configuration profiles per application
                     "appconfig-environments": ("appconfig", "L-A52E46BE")}  # environments per application
APPCONFIG_TYPES = {"appconfig-profiles": "AWS::AppConfig::ConfigurationProfile",
                   "appconfig-environments": "AWS::AppConfig::Environment"}
GATEWAY_TARGET = "AWS::BedrockAgentCore::GatewayTarget"
AGENT_RUNTIME, MEMORY = "AWS::BedrockAgentCore::Runtime", "AWS::BedrockAgentCore::Memory"
# The e2e observability mandate: one entry per Gateway target type, its identity carrier, log/trace delivery and
# response-side record (owner rule 14 Nov). DR21 check "observability" refuses a kit target that does not meet it.
TARGET_OBSERVABILITY = ROOT / "apps/console/infra/config/target-observability.yaml"
LAMBDA_FUNCTION, LOG_GROUP = "AWS::Lambda::Function", "AWS::Logs::LogGroup"


def _lacks_envelope(headers) -> bool:
    """True unless ``headers`` is a list naming every ENVELOPE_HEADERS entry (HTTP names are case-insensitive)."""
    names = {item.lower() for item in headers if isinstance(item, str)} if isinstance(headers, list) else set()
    return not {item.lower() for item in ENVELOPE_HEADERS} <= names


@functools.cache
def observability_mandate(path: Path = TARGET_OBSERVABILITY) -> dict:
    """target-observability.yaml, validated: its schema, and every rule a target type requires has a refusal code."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if data.get("schema_version") != "aigp.target-observability.v1":
        raise ValueError(f"{path.name}: schema_version is not aigp.target-observability.v1")
    unknown = sorted({rule for entry in data["targets"] for rule in entry["requires"]} - set(data["rules"]))
    if unknown or set(data["rules"].values()) - set(OBSERVABILITY_MUST):
        raise ValueError(f"{path.name}: rules without a refusal code or message: {unknown}")
    return data


def target_type(target: dict, mandate: dict) -> dict | None:
    """The mandate entry of a GatewayTarget: the first whose dotted ``match`` path is in its TargetConfiguration."""
    config = (target.get("Properties") or {}).get("TargetConfiguration") or {}
    for entry in mandate["targets"]:
        node = config
        for part in entry["match"].split("."):
            node = node.get(part) if isinstance(node, dict) else None
        if node is not None:
            return entry
    return None


def _forwards_headers(target: dict) -> bool:
    """A Gateway target whose type's mandate entry requires the envelope headers (MetadataConfiguration)."""
    entry = target_type(target, observability_mandate())
    return entry is not None and "envelope_headers" in entry["requires"]


def _lacks_aigp(target: dict) -> bool:
    """A Lambda tool target whose inline tools do not all accept an optional ``_aigp`` object (S3 schemas: unread,
    fail closed)."""
    tools = ((target.get("Properties") or {}).get("TargetConfiguration") or {}).get("Mcp", {}).get("Lambda", {}) \
        .get("ToolSchema", {}).get("InlinePayload")
    if not isinstance(tools, list):
        return True
    for tool in tools:
        schema = tool.get("InputSchema") if isinstance(tool, dict) else None
        if not isinstance(schema, dict):
            return True
        aigp = (schema.get("Properties") or {}).get("_aigp")
        if not isinstance(aigp, dict) or aigp.get("Type") != "object" or "_aigp" in (schema.get("Required") or ()):
            return True
    return False
STAGE_ROLE_TEMPLATE = "apps/console/infra/templates/stage-service-role.yaml"
# The finding kind of a check whose data cannot be read or parsed (its own checks name finer kinds).
READ_KINDS = {"records": "invalid_record", "kit": "kit_manifest_invalid", "pin": "kit_pin_stale",
              "scopes": "scopes_underivable", "targets": "target_name_invalid", "permits": "permit_gap",
              "models": "model_limits", "stage-stacks": "key_stack_missing", "catalogs": "missing_requirements",
              "owned-values": "owned_value_copy", "observability": "target_observability_unreadable"}


_LOAD_LOCK = threading.RLock()


def _loaded(name: str):
    """A sibling tool module, shared by name with wiring_preflight's loader (one copy per process)."""
    key = f"aigp_console_{name}"
    with _LOAD_LOCK:  # wiring hops call this on threads: never hand out a half-executed module
        if key not in sys.modules:
            spec = importlib.util.spec_from_file_location(key, Path(__file__).with_name(f"{name}.py"))
            module = importlib.util.module_from_spec(spec)
            sys.modules[key] = module
            spec.loader.exec_module(module)
        return sys.modules[key]


class OnboardingFacts(typing.NamedTuple):  # a NamedTuple: the tests load this file without a sys.modules entry
    """What the preflight reads live (read-only); a missing fact fails its check (fail closed), never skips it."""
    bundle: ControlBundle | None = None  # the published hub head's verified bundle and its catalog
    catalog: ControlCatalog | None = None
    recorded: Mapping[str, set[tuple[str, str]]] = types.MappingProxyType({})  # recorded_bundle_digests
    gateway_targets: tuple[str, ...] | None = None  # live ListGatewayTargets names on the np Gateway
    quotas: Mapping[str, tuple[float, int]] = types.MappingProxyType({})  # name -> (limit, used)
    approved_applications: tuple[str, ...] | None = None  # application_ref of each client on the Gateway head
    gateway_arn: str = ""
    client_id: str = ""  # the np Console client (Runtime routes' exact principal)
    agent_client_id: str = ""  # the agent's M2M client (tool and model routes' exact principal)
    use_case_records: Mapping[str, typing.Any] | None = None  # the register's approved records by id (T8.5)
    unread: Mapping[str, str] = types.MappingProxyType({})  # fact -> why it was not read


ENVELOPE_KINDS = ("runtime_envelope_headers_missing", "target_envelope_headers_missing", "lambda_tool_aigp_missing")
# The developer-facing fix of each mandate refusal code: "your agent kit must <this> on <logical IDs>".
OBSERVABILITY_MUST = {
    "runtime_envelope_headers_missing": "set RequestHeaderConfiguration.RequestHeaderAllowlist to include "
                                        + ", ".join(ENVELOPE_HEADERS) + " on Runtimes",
    "target_envelope_headers_missing": "set MetadataConfiguration.AllowedRequestHeaders to include "
                                       + ", ".join(ENVELOPE_HEADERS) + " on Gateway targets",
    "lambda_tool_aigp_missing": "declare an optional `_aigp` object property (Type object, not required) in the inline "
                                "InputSchema of every tool on Lambda targets",
    "runtime_log_delivery_missing": "deliver APPLICATION_LOGS (AWS::Logs::DeliverySource on the Runtime ARN, a "
                                    "Delivery to a DeliveryDestination on a kit log group) for Runtimes",
    "memory_log_delivery_missing": "deliver APPLICATION_LOGS (AWS::Logs::DeliverySource on the Memory ARN, a "
                                   "Delivery to a DeliveryDestination on a kit log group) for Memories",
    "runtime_trace_delivery_missing": "deliver TRACES (AWS::Logs::DeliverySource on the Runtime ARN, a Delivery to an "
                                      "XRAY DeliveryDestination) for Runtimes",
    "lambda_tracing_missing": "set TracingConfig.Mode Active on the kit function (LambdaArn: !GetAtt <function>.Arn) "
                              "of Lambda targets",
    "lambda_log_group_missing": "set LoggingConfig.LogGroup to !Ref a kit AWS::Logs::LogGroup on the function of "
                                "Lambda targets",
    "log_retention_missing": "set RetentionInDays (!Ref LogRetentionDays, the edition's) on log groups",
    "log_masking_missing": "set a DataProtectionPolicy with a Deidentify (masking) statement on log groups",
    "target_type_unmapped": "use a Gateway target type that target-observability.yaml has an entry for, on targets",
}


def envelope_gaps(templates: list[dict]) -> dict[str, list[str]]:
    """The offline DR21 envelope rules (finding kind -> logical IDs): Runtimes and header-forwarding targets allow
    every ENVELOPE_HEADERS entry, and every Lambda tool accepts an optional ``_aigp`` object."""
    resources = {logical: body for t in templates for logical, body in t["Resources"].items()}
    targets = _kit_targets(templates)
    return dict(zip(ENVELOPE_KINDS, (
        sorted(logical for logical, body in resources.items() if body.get("Type") == AGENT_RUNTIME
               and _lacks_envelope(((body.get("Properties") or {}).get("RequestHeaderConfiguration") or {})
                                   .get("RequestHeaderAllowlist"))),
        sorted(logical for logical, body in targets.items() if _forwards_headers(body)
               and _lacks_envelope((body["Properties"].get("MetadataConfiguration") or {}).get("AllowedRequestHeaders"))),
        sorted(logical for logical, body in targets.items()
               if "Lambda" in ((body["Properties"].get("TargetConfiguration") or {}).get("Mcp") or {})
               and _lacks_aigp(body))), strict=True))


def _ref(value, attribute: str | None = None) -> str | None:
    """The logical ID a ``Ref`` (or, with ``attribute``, a ``Fn::GetAtt`` of it) names; None for anything else."""
    if not isinstance(value, dict):
        return None
    if attribute is None:
        return value.get("Ref") if isinstance(value.get("Ref"), str) else None
    att = value.get("Fn::GetAtt")
    return att[0] if isinstance(att, list) and len(att) == 2 and att[1] == attribute else None


def _delivered(resources: dict[str, dict], runtime: str, log_type: str, arn: str = "AgentRuntimeArn") -> list[dict]:
    """The DeliveryDestinations a ``log_type`` DeliverySource on the resource's ``arn`` reaches through a Delivery."""
    def props(logical):
        return resources.get(logical, {}).get("Properties") or {}

    sources = {logical for logical, body in resources.items() if body.get("Type") == "AWS::Logs::DeliverySource"
               and props(logical).get("LogType") == log_type
               and _ref(props(logical).get("ResourceArn"), arn) == runtime}
    return [props(_ref(props(logical).get("DeliveryDestinationArn"), "Arn"))
            for logical, body in resources.items() if body.get("Type") == "AWS::Logs::Delivery"
            and _ref(props(logical).get("DeliverySourceName")) in sources
            and resources.get(_ref(props(logical).get("DeliveryDestinationArn"), "Arn"), {}).get("Type")
            == "AWS::Logs::DeliveryDestination"]


def observability_gaps(templates: list[dict], mandate: dict | None = None) -> dict[str, list[str]]:
    """Every mandate refusal code -> the kit logical IDs that miss it (envelope_gaps plus the log/trace rules)."""
    mandate = mandate or observability_mandate()
    resources = {logical: body for t in templates for logical, body in t["Resources"].items()}
    by_type = {entry["type"]: set(entry["requires"]) for entry in mandate["targets"]}
    gaps: dict[str, set[str]] = {kind: set() for kind in OBSERVABILITY_MUST}
    for kind, logicals in envelope_gaps(templates).items():
        gaps[kind].update(logicals)
    log_groups: set[str] = set()
    runtime_rules = by_type.get("runtime", set())
    for logical, body in resources.items():
        if body.get("Type") != AGENT_RUNTIME:
            continue
        logs = [dest for dest in _delivered(resources, logical, "APPLICATION_LOGS")
                if resources.get(_ref(dest.get("DestinationResourceArn"), "Arn"), {}).get("Type") == LOG_GROUP]
        if "runtime_log_delivery" in runtime_rules and not logs:
            gaps["runtime_log_delivery_missing"].add(logical)
        log_groups.update(_ref(dest["DestinationResourceArn"], "Arn") for dest in logs)
        if "runtime_trace_delivery" in runtime_rules and not any(
                dest.get("DeliveryDestinationType") == "XRAY" for dest in _delivered(resources, logical, "TRACES")):
            gaps["runtime_trace_delivery_missing"].add(logical)
    for logical, body in resources.items():  # T-obs-4: a kit Memory's APPLICATION_LOGS reach a kit log group
        if body.get("Type") != MEMORY:
            continue
        logs = [_ref(dest.get("DestinationResourceArn"), "Arn")
                for dest in _delivered(resources, logical, "APPLICATION_LOGS", "MemoryArn")]
        logs = [group for group in logs if resources.get(group or "", {}).get("Type") == LOG_GROUP]
        if "memory_log_delivery" in mandate["rules"] and not logs:
            gaps["memory_log_delivery_missing"].add(logical)
        log_groups.update(logs)
    for logical, body in _kit_targets(templates).items():
        entry = target_type(body, mandate)
        if entry is None:
            gaps["target_type_unmapped"].add(logical)
            continue
        if entry["type"] != "lambda":
            continue
        arn = ((body["Properties"]["TargetConfiguration"].get("Mcp") or {}).get("Lambda") or {}).get("LambdaArn")
        function = resources.get(_ref(arn, "Arn") or "", {})
        props = function.get("Properties") or {} if function.get("Type") == LAMBDA_FUNCTION else {}
        if "lambda_active_tracing" in entry["requires"] and (props.get("TracingConfig") or {}).get("Mode") != "Active":
            gaps["lambda_tracing_missing"].add(logical)
        group = _ref((props.get("LoggingConfig") or {}).get("LogGroup"))
        if "lambda_log_group" in entry["requires"] and resources.get(group or "", {}).get("Type") != LOG_GROUP:
            gaps["lambda_log_group_missing"].add(logical)
        elif group:
            log_groups.add(group)
    for group in log_groups:
        props = resources[group].get("Properties") or {}
        if props.get("RetentionInDays") is None:
            gaps["log_retention_missing"].add(group)
        statements = (props.get("DataProtectionPolicy") or {}).get("Statement") or []
        if not any(isinstance(item, dict) and "Deidentify" in (item.get("Operation") or {}) for item in statements):
            gaps["log_masking_missing"].add(group)
    return {kind: sorted(logicals) for kind, logicals in gaps.items()}


def _kit_targets(templates: list[dict]) -> dict[str, dict]:
    return {logical: body for template in templates for logical, body in template["Resources"].items()
            if body["Type"] == GATEWAY_TARGET}


def _target_name_pattern() -> re.Pattern[str]:
    """The CloudFormation resource schema's GatewayTarget Name pattern (cfn-lint ships the provider schema)."""
    from cfnlint.schema import PROVIDER_SCHEMA_MANAGER

    schema = PROVIDER_SCHEMA_MANAGER.get_resource_schema("us-east-1", GATEWAY_TARGET).schema
    return re.compile(schema["properties"]["Name"]["pattern"])


def _routes(targets: dict[str, dict], names: dict[str, str]) -> tuple[list[dict], list[str]]:
    """The approved-configuration routes the kit's targets give one stage (a2a, tool, model), and the agent's."""
    routes, agent = [], []
    for logical, body in targets.items():
        target, config = names[logical], body["Properties"].get("TargetConfiguration") or {}
        if "AgentcoreRuntime" in (config.get("Http") or {}):
            routes.append({"name": target, "target_id": target, "route_kind": "a2a"})
        elif "Inference" in config:
            routes.append({"name": target, "target_id": target, "route_kind": "model"})
            agent.append(target)
        elif "Mcp" in config:
            payload = ((config["Mcp"].get("Lambda") or {}).get("ToolSchema") or {}).get("InlinePayload")
            if not isinstance(payload, list):
                raise ValueError(f"{logical} names its tools outside the template (no InlinePayload)")
            for tool in payload:
                routes.append({"name": f"{target}___{tool['Name']}", "target_id": target, "route_kind": "tool"})
                agent.append(f"{target}___{tool['Name']}")
    return routes, agent


def onboarding_preflight(config: dict, use_case: str, facts: OnboardingFacts, *, run=subprocess.run) -> list:
    """Every DR21 check of one [[use_cases]] record (id or use-case ref); typed findings, never stops at the first."""
    wiring, ucs = _loaded("wiring_preflight"), use_cases()
    found: list = []
    state: dict = {}

    def check(name: str, body) -> None:
        hop = wiring.Hop(ONBOARDING_STAGE, name)
        try:
            body(hop)
        except (RuntimeError, KitRefused, ValueError, KeyError, TypeError) as error:  # typed, never swallowed
            detail = "; ".join(error.reasons) if isinstance(error, KitRefused) else str(error)
            hop.fail("read", detail, kind="duplicate_ref" if "values repeat" in detail else READ_KINDS[name])
        found.extend(dataclasses.replace(item, family=ONBOARDING_FAMILY) for item in hop.found)

    def records(hop) -> None:  # unique id and refs, each field valid (use_cases.records)
        items = ucs.records(config)
        state["raw"] = ucs.find(config, use_case)
        state["record"] = next(item for item in items if item.id == state["raw"]["id"])
        hop.ok("unique", f"{len(items)} [[use_cases]] records, ids and refs unique")

    def kit(hop) -> None:  # repository + commit resolvable, the manifest valid, its stages the hub's
        record, raw = state["record"], state["raw"]
        # T8.6b: the approved head record owns the kit pin (T8.17); np.toml's kit.commit only seeds seed-use-cases.
        if facts.use_case_records is None or record.id not in facts.use_case_records:
            hop.fail("commit", f"no approved registry record of {record.id} was read, so its kit pin is unknown; "
                     f"approve it, then refresh {facts.unread.get('use_case_records', '')}".strip(),
                     kind="kit_unresolvable")
            return
        pin = facts.use_case_records[record.id].kit_commit
        ok, detail = _loaded("live_runner")._kit_checkout({**raw["kit"], "commit": pin}, root=ROOT, run=run)
        if not hop.expect("commit", ok, detail, detail, kind="kit_unresolvable"):
            return
        directory = ROOT / raw["kit"]["dir"]
        manifest, _ = load_manifest(directory, config)
        hop.expect("use-case-ref", manifest.use_case_ref == record.use_case_ref, "the manifest names its record",
                   f"the manifest names {manifest.use_case_ref}, the record {record.use_case_ref}", kind="kit_mismatch")
        stages = tuple(item.name for item in manifest.stages)
        cd = live_state().cd_stages(config)
        hop.expect("stages", stages == cd, f"kit stages {list(stages)} are the hub's CD stages",
                   f"kit stages {list(stages)}, the hub's CD stages {list(cd)}", kind="kit_mismatch")
        gaps = registry_field_gaps(manifest)
        hop.expect("registry-fields", not gaps, f"the kit names its registry fields {list(REGISTRY_FIELDS)}",
                   f"the kit manifest lacks registry fields {gaps}", kind="kit_registry_fields_missing")
        state["manifest"] = manifest
        state["templates"] = [load_template((directory / name).read_text(encoding="utf-8"))
                              for name in manifest.templates]
        unpinned = runtime_iss_gaps(state["templates"])
        hop.expect("runtime-iss", not unpinned, "every JWT-token role pins the pool issuer and denies ForUser",
                   "; ".join(unpinned), kind="kit_runtime_iss_unpinned")
        state["prefixes"] = {item.name: item.parameters["ResourcePrefix"] for item in manifest.stages}

    def pin(hop) -> None:  # the #421 rule: the kit pins the published hub rules content
        if facts.bundle is None or facts.catalog is None:
            hop.fail("hub-pin", f"no published hub bundle was read; the pin is not proven "
                     f"{facts.unread.get('bundle', '')}".strip(), kind="unknown")
            return
        ref = require_kit_bundle_content(state["manifest"].control_bundle_ref, facts.bundle, facts.catalog,
                                         facts.recorded)
        hop.ok("hub-pin", f"{ref} has the rules of the published {facts.bundle.ref}")

    def scopes(hop) -> None:  # #404: every pausing group gets the record's environment scope (its registry grants)
        record = state["record"]
        if facts.use_case_records is None or record.id not in facts.use_case_records:
            hop.fail("grants", f"no approved registry record of {record.id} was read; its grants are not proven "
                     f"{facts.unread.get('use_case_records', '')}".strip(), kind="unknown")
            return
        roles = json.loads((ROOT / "apps/console/infra/config/roles.json").read_text(encoding="utf-8"))["role_actions"]
        pausing = {group for group, actions in roles.items() if "execute:resilience" in actions}
        missing = sorted(f"{group}:{record.environment_scope_ref(config['environment'])}"
                         for group in pausing - set(facts.use_case_records[record.id].environment_grants))
        hop.expect("grants", not missing, f"every pausing group is granted {record.environment_scope_ref(config['environment'])}",
                   f"groups lack their scope grants: {missing}", kind="scopes_underivable")

    def targets(hop) -> None:  # Try-the-agent and Gateway target names valid, unique, within the quotas
        record, kit_targets = state["record"], _kit_targets(state["templates"])
        pattern, names = _target_name_pattern(), {}
        for stage in state["prefixes"]:
            names[stage] = {logical: host().kit_value(config, f"{stage}/{logical}.Name", record.id)
                            for logical in kit_targets}
        every = [name for stage in names.values() for name in stage.values()]
        bad = sorted(name for name in every if not pattern.fullmatch(name))
        hop.expect("names", not bad and len(set(every)) == len(every), f"{len(every)} target names valid, unique",
                   f"target names invalid {bad} or repeated", kind="target_name_invalid")
        others = {host().kit_value(config, f"{stage}/{logical}.Name", item.id)
                  for item in ucs.records(config) if item.id != record.id
                  for stage, logical in _other_targets(config, item.id)}
        clash = sorted(set(every) & others)
        hop.expect("other-use-cases", not clash, "no target name of another use case",
                   f"another use case's kit names {clash}", kind="target_name_invalid")
        try_target = host().kit_value(config, record.try_agent_target.removeprefix("kit:"), record.id)
        runtimes = {name for stage in names.values() for logical, name in stage.items()
                    if "AgentcoreRuntime" in (kit_targets[logical]["Properties"].get("TargetConfiguration") or {})
                    .get("Http", {})}
        hop.expect("try-agent", try_target in runtimes, f"Try the agent calls {try_target}, a kit Runtime target",
                   f"try_agent_target {record.try_agent_target} resolves to {try_target}, not a kit Runtime target",
                   kind="target_name_invalid")
        resources = {logical: body for t in state["templates"] for logical, body in t["Resources"].items()}
        unschemed = []
        for logical, body in kit_targets.items():
            agent_runtime = (body["Properties"].get("TargetConfiguration") or {}).get("Http", {}).get("AgentcoreRuntime")
            if agent_runtime is None:
                continue
            arn = agent_runtime.get("Arn")
            runtime = resources.get(arn["Fn::GetAtt"][0], {}) if isinstance(arn, dict) and "Fn::GetAtt" in arn else {}
            protocol = (runtime.get("Properties") or {}).get("ProtocolConfiguration")  # unresolved: HTTP (fail closed)
            if wiring.runtime_target_schema_missing(agent_runtime, protocol if isinstance(protocol, str) else None):
                unschemed.append(logical)
        hop.expect("runtime-schema", not unschemed, "every HTTP Runtime target has a schema",
                   f"HTTP Runtime targets without a schema: {sorted(unschemed)} ({wiring.RUNTIME_SCHEMA_DOC})",
                   kind="runtime_target_schema_missing")
        state["names"] = names
        live = set(facts.gateway_targets) if facts.gateway_targets is not None else None
        adds = {"gateway-targets": len(set(every) - live) if live is not None else None}
        for quota, kind in APPCONFIG_TYPES.items():
            adds[quota] = len(names) * sum(body["Type"] == kind for t in state["templates"]
                                           for body in t["Resources"].values())
        for quota, add in adds.items():
            service, code = ONBOARDING_QUOTAS[quota]
            if add is None or quota not in facts.quotas:
                hop.fail(quota, f"{service} {code} headroom was not read {facts.unread.get('quotas', '')}".strip(),
                         kind="unknown")
                continue
            limit, used = facts.quotas[quota]
            hop.expect(quota, used + add <= limit, f"{service} {code}: {used} used + {add} new <= {int(limit)}",
                       f"{service} {code}: {used} used + {add} new > {int(limit)}", kind="quota")
        from aigp_console_api.providers.aws.control_bundle_outbox import GATEWAY_HEAD_CLIENTS_MAX

        if facts.approved_applications is None:
            hop.fail("head-clients", "the approved clients on the Gateway head were not read "
                     f"{facts.unread.get('approved_applications', '')}".strip(), kind="unknown")
        else:
            clients = len({*facts.approved_applications, record.application_ref})
            hop.expect("head-clients", clients <= GATEWAY_HEAD_CLIENTS_MAX,
                       f"{clients} approved clients <= the Gateway head cap {GATEWAY_HEAD_CLIENTS_MAX} (R13)",
                       f"{clients} approved clients > the Gateway head cap {GATEWAY_HEAD_CLIENTS_MAX} (R13)",
                       kind="quota")

    def observability(hop) -> None:  # the e2e observability mandate (target-observability.yaml), one code per rule
        for kind, logicals in observability_gaps(state["templates"]).items():
            hop.expect(kind.removesuffix("_missing").replace("_", "-"), not logicals,
                       f"every kit resource meets {kind.removesuffix('_missing')}",
                       f"your agent kit must {OBSERVABILITY_MUST[kind]} {logicals}", kind=kind)

    def permits(hop) -> None:  # #424/#428: a permit per tool, model and Runtime route, exact principals
        from aigp_console_api.policy_routes import client_tool_permits

        if not (facts.gateway_arn and facts.client_id and facts.agent_client_id):
            hop.fail("principals", "the Gateway ARN and the client IDs were not read "
                     f"{facts.unread.get('gateway_arn', '')}".strip(), kind="unknown")
            return
        kit_targets, clients, names = _kit_targets(state["templates"]), [], set()
        for stage, by_logical in state["names"].items():
            routes, agent = _routes(kit_targets, by_logical)
            clients.append({"client_id": facts.client_id, "tools": routes,
                            "agent_client": {"client_id": facts.agent_client_id, "tools": agent}})
            names |= set(by_logical.values())
        approved = {"shared_gateway": {"gateway_arn": facts.gateway_arn, "clients": clients}}
        generated, skipped = client_tool_permits(approved, names, model_routes=True)
        wanted = {route["name"] for client in clients for route in client["tools"]}
        hop.expect("generated", generated and not skipped, f"{len(generated)} permits for {len(wanted)} routes",
                   f"routes without a permit: {list(skipped)}", kind="permit_gap")
        loose = sorted(item.name for item in generated if " like " in item.statement or not any(
            f'"{principal}"' in item.statement for principal in (facts.client_id, facts.agent_client_id)))
        hop.expect("principals", not loose, "every permit names its principal exactly",
                   f"permits without an exact principal: {loose}", kind="permit_gap")

    def models(hop) -> None:  # DR32: model families in model-limits.yaml, max_tokens >= each floor
        try:
            require_model_limits(live_state().hub_document(config))
        except ModelLimitRefused as error:
            hop.fail("limits", str(error), kind="model_limits")
            return
        hop.ok("limits", "every hub model has limits and model_request.max_tokens is within them")

    def stage_stacks(hop) -> None:  # the use case's one key stack and the stage roles the hook-up flow passes
        record, prefixes = state["record"], state["prefixes"]
        key_step = (config.get("teardown", {}).get("use_cases", {}).get(record.use_case_ref) or {}).get("key_step")
        step = config["stack_steps"].get(key_step or "", {})
        expected = {"UseCaseRef": record.use_case_ref,
                    **{f"{stage.capitalize()}ResourcePrefix": prefix for stage, prefix in prefixes.items()}}
        hop.expect("use-case-key", step.get("template") == live_state().USE_CASE_KEY_TEMPLATE
                   and step.get("parameters") == expected, f"{key_step} is the use case's key stack",
                   f"[teardown.use_cases.\"{record.use_case_ref}\"] key_step {key_step!r} is no use-case-key step "
                   f"with parameters {expected}", kind="key_stack_missing")
        # S3: one stage role per (use case, stage), tagged with its use case and ResourcePrefix (stage-service-role.yaml).
        served = {step["parameters"].get("ResourcePrefix") for step in config["stack_steps"].values()
                  if step.get("template") == STAGE_ROLE_TEMPLATE
                  and step.get("parameters", {}).get("UseCaseRef") == record.use_case_ref}
        missing = sorted(set(prefixes.values()) - served)
        hop.expect("stage-roles", not missing, f"a stage role of {record.use_case_ref} acts on each kit prefix "
                   f"{sorted(prefixes.values())}",
                   f"no stage-service-role step with UseCaseRef {record.use_case_ref} acts on {missing}: add one "
                   "per stage (np-stage-service-role*) and pass it to np-hookup", kind="stage_role_missing")

    def catalogs(hop) -> None:  # IAM catalog, KMS matrix and tag policy entries for every kit resource type
        checks, requirements = deploy_preflight(), deploy_preflight().default_requirements()
        kinds = sorted({body["Type"] for t in state["templates"] for body in t["Resources"].values()})
        for template in state["templates"]:
            for failure in checks.coverage_failures(template, requirements):
                hop.fail("iam", failure.message, kind=failure.kind, resource=failure.resource)
        for kind in kinds:
            entry = checks.entry(requirements, kind)
            try:
                requirements.deploy_actions(kind, scope="resource")
            except FileNotFoundError:
                hop.fail("iam", f"{kind} has no IAM module file", kind="missing_requirements", resource=kind)
            if entry is not None and entry.key_property and not requirements.deploy_actions(kind, scope="key"):
                hop.fail("kms", f"{kind} names a key ({entry.key_property}) the KMS matrix has no actions for",
                         kind="missing_requirements", resource=kind)
        policy = live_state().tag_policy()["kit"]["parameters"]
        declared = {name for t in state["templates"] for name in t.get("Parameters") or {}}
        missing = sorted(set(policy.values()) - declared)
        hop.expect("tags", not missing, f"the kit declares the tag policy's parameters {sorted(policy.values())}",
                   f"the kit declares none of {missing} (tag-policy.json kit.parameters)", kind="tag_parameter_missing")
        hop.ok("types", f"{len(kinds)} resource types checked against the catalogs")

    def owned_values(hop) -> None:  # value_owners: no literal copy of an owned value in the kit
        owners, record, raw = _loaded("value_owners"), state["record"], state["raw"]
        checkout = ROOT / raw["kit"]["checkout"]
        label = record.kit.label
        found_copies = owners.scan(owners.load_registry(), {".": ROOT, label: checkout},
                                   list_files=lambda base: owners.git_files(base) if base == checkout else [])
        copies = sorted(item for item in found_copies - owners.load_baseline() if f":{label}:" in item)
        hop.expect("copies", not copies, f"no owned value is copied into {label}",
                   f"owned values copied into the kit: {copies}", kind="owned_value_copy")

    check("records", records)
    if "record" in state:
        check("kit", kit)
    if "manifest" in state:
        for name, body in (("pin", pin), ("scopes", scopes), ("targets", targets), ("observability", observability),
                           ("permits", permits),
                           ("models", models), ("stage-stacks", stage_stacks), ("catalogs", catalogs),
                           ("owned-values", owned_values)):
            check(name, body)
    return found


def _other_targets(config: dict, use_case: str) -> list[tuple[str, str]]:
    """(stage, logical id) of every GatewayTarget another use case's kit holds (its checkout must be present)."""
    directory = ROOT / use_cases().kit_dir(config, use_case)
    manifest = yaml.safe_load((directory / "manifest.yaml").read_text(encoding="utf-8"))
    templates = [load_template((directory / name).read_text(encoding="utf-8")) for name in manifest["templates"]]
    return [(stage["name"], logical) for stage in manifest["stages"] for logical in _kit_targets(templates)]


def require_onboarding(findings: list) -> None:
    """Refuse on any failing finding in a block-mode family; report-mode ones print REPORT (preflight-modes.yaml)."""
    failing = _loaded("wiring_preflight").report(findings, stream=sys.stderr)
    if failing:
        raise StepRefused(f"use-case onboarding preflight: {', '.join(failing)}")


def onboarding_facts(session, config: dict, live, *, bundle=None, catalog=None) -> OnboardingFacts:
    """The live facts, read-only as aigp-np-live-check: the hub head, the Gateway's targets, quotas, approved clients
    and the identity clients (register outputs). A read that fails leaves its fact unset and names why in
    ``unread``: its check fails (unknown), the others still run."""
    from botocore.exceptions import BotoCoreError, ClientError

    foundation, identity = config["stacks"]["gateway_foundation"], config["stacks"]["identity"]
    facts, unread = {}, {}

    def read(names: tuple[str, ...], body) -> None:
        try:
            facts.update(zip(names, body(), strict=True))
        except (RuntimeError, ClientError, BotoCoreError, KeyError) as error:  # LiveStateError is a RuntimeError
            unread.update(dict.fromkeys(names, f"{type(error).__name__}: {error}"))

    def hub():
        if bundle is not None:
            return bundle, catalog
        _head, found, raw = published_bundle(session, console_stack=config["stacks"]["console"],
                                             scope_ref=str(live_state().hub_value(config, "scope_ref")))
        return found, ControlCatalog.model_validate_json(raw)

    def gateway():
        gateway_id = live.require(f"stacks.{foundation}.outputs.GatewayId")
        application = live.require(f"stacks.{foundation}.outputs.GatewayControlApplicationId")
        control = session.client("bedrock-agentcore-control", config=CLIENT_CONFIG)
        appconfig = session.client("appconfig", config=CLIENT_CONFIG)
        targets = tuple(item["name"] for page in control.get_paginator("list_gateway_targets").paginate(
            gatewayIdentifier=gateway_id) for item in page.get("items", ()))
        used = {"gateway-targets": len(targets),
                **{name: sum(len(page.get("Items", ())) for page in appconfig.get_paginator(operation).paginate(
                    ApplicationId=application)) for name, operation in (
                    ("appconfig-profiles", "list_configuration_profiles"),
                    ("appconfig-environments", "list_environments"))}}
        quotas = session.client("service-quotas", config=CLIENT_CONFIG)
        return targets, {name: (quotas.get_service_quota(ServiceCode=service, QuotaCode=code)["Quota"]["Value"],
                                used[name]) for name, (service, code) in ONBOARDING_QUOTAS.items()}

    def approved():
        clients = (approved_configuration(session, Namespace(environment=config["environment"]))
                   .get("shared_gateway") or {}).get("clients") or ()
        return (tuple(item["application_ref"] for item in clients),)

    read(("bundle", "catalog"), hub)
    read(("recorded",), lambda: (recorded_bundle_digests(live),))
    read(("gateway_targets", "quotas"), gateway)
    read(("approved_applications",), approved)
    read(("use_case_records",), lambda: ({key: live.use_case(key) for key in live.load().use_cases},))
    read(("gateway_arn", "client_id", "agent_client_id"), lambda: (
        live.require(f"stacks.{foundation}.outputs.GatewayArn"), live.require(f"stacks.{identity}.outputs.ClientId"),
        live.require(f"stacks.{identity}.outputs.AgentClientId")))
    return OnboardingFacts(**facts, unread=types.MappingProxyType(unread))


def preflight(session, args) -> list:
    """``preflight --use-case <id>``: the onboarding preflight alone (read-only); refuses on any blocking finding."""
    require_live_check(session, args.environment)
    config, live = environment(args.environment), live_register(args.environment)
    try:
        manifest = load_manifest(ROOT / use_cases().kit_dir(config, args.use_case), config)[0]
    except (RuntimeError, ValueError, KeyError, OSError):  # the kit check below reports why
        manifest = None
    findings = onboarding_preflight(config, args.use_case, onboarding_facts(session, config, live)) \
        + hookup_preconditions(config, manifest, live)
    require_onboarding(findings)
    return findings


# --- aigp init: a new use-case kit from the reference kit (onboarding proposal section 3, 10.3) -------------------
# Copied from the default kit at its record's pinned commit, so it is compliant by default (envelope headers, _aigp);
# the developer still owns compliance and DR21 refuses a kit that drops them. Nothing here calls AWS.
UNPINNED = "sha256:" + "0" * 64  # package_digest / control_bundle_digest until the first build and bundle
INIT_NAME = re.compile(r"^[a-z][a-z0-9]{2,11}$")  # + "prod" stays within ResourcePrefix ^[a-z][a-z0-9]{2,15}$
TOOLS_ONLY = ("kit/search-docs.yaml", "data", "tools/publish_docs.py", "tests/test_publish_docs.py")


def reference_kit(kit: dict, out: Path, *, run=subprocess.run) -> None:
    """Export the default kit repository at its record's pinned commit (the register snapshot, no AWS) into ``out``:
    the local checkout when its HEAD is the pin, else a fresh clone of the record's repository (committed files only,
    never local changes)."""
    import io
    import tarfile
    import tempfile

    local, commit = ROOT / kit["checkout"], live_state().snapshot_kit_commit(kit["use_case"])  # the record's pin
    head = run(["git", "rev-parse", "HEAD"], cwd=local, capture_output=True, text=True, check=False) \
        if local.is_dir() else None
    with tempfile.TemporaryDirectory() as scratch:
        source = local
        if head is None or head.returncode != 0 or head.stdout.strip() != commit:
            source = Path(scratch) / "kit"
            run(["git", "clone", "--quiet", "--no-checkout", kit["repository"], str(source)], check=True)
        archive = run(["git", "archive", "--format=tar", commit], cwd=source, capture_output=True, check=True)
        with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
            tar.extractall(out, filter="data")


def init(args, *, run=subprocess.run) -> dict:
    """``init --name <use-case> --template hello|tools``: write the kit, validate it offline, print the record."""
    import shutil

    name, out = args.name, args.out or Path.cwd() / args.name
    if not INIT_NAME.fullmatch(name):
        raise StepRefused(f"--name {name!r} must match {INIT_NAME.pattern} (it is the kit's ResourcePrefix)")
    if out.exists():
        raise StepRefused(f"{out} exists; init never overwrites")
    config = environment(args.environment)
    hub = json.loads((ROOT / config["np_acceptance"]["hub_file"]).read_text(encoding="utf-8"))
    reference_kit(config["kit"], out, run=run)
    path = out / "kit/manifest.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    environment_name = config["environment"]
    raw.update(runtime_repository=f"aigp-{environment_name}-{name}", kit_id=f"{name}-dev-1",
               use_case_ref=f"use-case:{name}", agent_ref=f"agent:{name}", package_ref=name,
               package_digest=UNPINNED, control_bundle_ref=f"{hub['scope_ref']}@{hub['version']}",
               approved_bundle_version=hub["version"], control_bundle_digest=UNPINNED, release_seq=1,
               stack_name=f"aigp-{environment_name}-{name}-dev")
    for stage in raw["stages"]:
        stage["parameters"].update(ResourcePrefix=name + ("" if stage["name"] == "dev" else stage["name"]),
                                   UseCaseRef=f"use-case:{name}")
    if args.template == "hello":  # no tools: no search_docs target, no documents
        raw["templates"] = [item for item in raw["templates"] if item != "search-docs.yaml"]
        raw.pop("docs_manifest", None)
        for item in TOOLS_ONLY:
            target = out / item
            shutil.rmtree(target) if target.is_dir() else target.unlink(missing_ok=True)
    path.write_text(f"# aigp init --name {name} --template {args.template}: package_digest and "
                    "control_bundle_digest are placeholders until the first build and bundle.\n"
                    + yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    load_manifest(out / "kit", config)
    templates = [load_template((out / "kit" / item).read_text(encoding="utf-8")) for item in raw["templates"]]
    if gaps := {kind: found for kind, found in envelope_gaps(templates).items() if found}:
        raise StepRefused(f"the new kit fails the DR21 envelope rules: {gaps}")
    print(f"""# Add to apps/console/infra/config/{environment_name}.toml (init never writes it):
[[use_cases]]
id = "{name}"
use_case_ref = "use-case:{name}"
application_ref = "application:{name}"
display_name = "{name}"
try_agent_target = "kit:dev/RuntimeTarget.Name"
generator = "aigp-{name}-kit-v1"

[use_cases.kit]
repository = "<your kit repository>"
commit = "<your kit commit>"
path = "kit"
""")
    return raw


def main(argv=None, *, session_factory=None, prompt=getpass.getpass, send=_send) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    hub = commands.add_parser("hub-publish")
    hub.add_argument("--environment", required=True, help="Environment data (np.toml) and live-state register")
    hub.add_argument("--region", required=True)
    hub.add_argument("--console-stack", required=True)
    hub.add_argument("--hookup-stack", required=True)
    hub.add_argument("--profiles-stack", required=True)
    hub.add_argument("--hub-file", type=Path, required=True)
    # The scope records alone (create-only, no token, no publish): for a Console whose hub is already published.
    records = commands.add_parser("scopes")
    for name in ("--environment", "--region", "--console-stack"):
        records.add_argument(name, required=True)
    records.add_argument("--hub-file", type=Path, required=True)
    seed = commands.add_parser("seed-use-cases", help="T8.5: load [[use_cases]] into the use-case registry once")
    for name in ("--environment", "--region", "--console-stack"):
        seed.add_argument(name, required=True)
    permits = commands.add_parser("client-permits")
    limit = commands.add_parser("tool-rate-limit")
    guardrails = commands.add_parser("guardrail-policies")
    for command in (permits, limit, guardrails):
        for name in ("--environment", "--region", "--console-stack"):
            command.add_argument(name, required=True)
    permits.add_argument("--model-routes", action="store_true",
                         help="Also permit the model routes: each route's primary target and the fallback targets its "
                              "Gateway rule names, as target action groups (policy-scope.html).")
    limit.add_argument("--tool", required=True, help="The approved agent tool route, <target>___<tool>.")
    limit.add_argument("--use-case", required=True, help="The [[use_cases]] id whose tool_calls_per_hour applies")
    guardrails.add_argument("--hub-file", type=Path, required=True, help="The hub file whose guardrail_policy applies")
    backfill = commands.add_parser("record-bundle-digests",
                                   help="Record an older hub version's verified rules and catalog digest pair (read-only on AWS)")
    for name in ("--environment", "--region", "--console-stack", "--scope-ref"):
        backfill.add_argument(name, required=True)
    backfill.add_argument("--version", type=int, required=True)
    drift = commands.add_parser("head-drift", help="T10.1: the pinned values the published head changes, per use "
                                "case (read-only on AWS; a finding, no pause)")
    for name in ("--environment", "--region", "--console-stack", "--scope-ref"):
        drift.add_argument(name, required=True)
    start = commands.add_parser("init", help="A new use-case kit from the reference kit (offline, no AWS call)")
    start.add_argument("--name", required=True, help="The use case id; every ref and the ResourcePrefix derive from it")
    start.add_argument("--template", choices=("hello", "tools"), required=True)
    start.add_argument("--environment", required=True, help="Environment data (<name>.toml): reference kit and hub head")
    start.add_argument("--out", type=Path, help="The kit directory to write (default: ./<name>)")
    aigp_agents = commands.add_parser("register-aigp-agents",
                                      help="Create and submit AIGP's own agent records in one stage's Agent Registry")
    for name in ("--environment", "--region", "--stage"):
        aigp_agents.add_argument(name, required=True)
    onboarding = commands.add_parser("preflight", help="DR21: the use-case onboarding preflight (read-only)")
    for name in ("--environment", "--region"):
        onboarding.add_argument(name, required=True)
    onboarding.add_argument("--use-case", required=True, help="The [[use_cases]] id (or use-case ref) to check")
    for name in ("use-case-bundle", "hookup-request"):
        command = commands.add_parser(name)
        command.add_argument("--environment", required=True, help="Environment data (np.toml) and live-state register")
        command.add_argument("--region", required=True)
        command.add_argument("--console-stack", required=True)
        command.add_argument("--scope-ref", required=True, help="The Control scope whose head the kit pins.")
        command.add_argument("--kit-dir", type=Path, help="The kit directory (default: --use-case's checkout)")
        command.add_argument("--use-case", help="The [[use_cases]] id whose kit checkout to read")
        command.add_argument("--out", type=Path, required=True)
        if name == "use-case-bundle":
            command.add_argument("--gateway-stack", required=True)
        else:
            command.add_argument("--hookup-stack", required=True)
            command.add_argument("--application-ref", required=True)
    args = parser.parse_args(argv)
    session = None if args.command == "init" else (session_factory or boto3.Session)(region_name=args.region)
    try:
        if args.command == "init":
            init(args)
        elif args.command == "hub-publish":
            hub_publish(session, args, prompt=prompt, send=send)
        elif args.command in ("client-permits", "tool-rate-limit", "guardrail-policies"):
            {"client-permits": client_permits, "tool-rate-limit": tool_rate_limit,
             "guardrail-policies": guardrail_policies}[args.command](session, args, prompt=prompt, send=send)
        elif args.command == "record-bundle-digests":
            record_bundle_digests(session, args)
        elif args.command == "head-drift":
            head_drift(session, args)
        elif args.command == "preflight":
            preflight(session, args)
        elif args.command == "register-aigp-agents":
            register_aigp_agents(session, args)
        elif args.command == "seed-use-cases":
            require_live_check(session, args.environment)
            print(json.dumps({"seeded": seed_use_cases(session, args)}))
        elif args.command == "scopes":
            require_live_check(session, args.environment)
            print(json.dumps({"scopes": write_scopes(session, args, json.loads(args.hub_file.read_text()))}))
        else:
            (use_case_bundle if args.command == "use-case-bundle" else hookup_request)(session, args)
    except StepRefused as refused:
        print(f"STOP: {refused}", file=sys.stderr)
        return 1
    except live_state().LiveStateError as refused:
        print(f"STOP: {refused}", file=sys.stderr)
        return 1
    except KitRefused as refused:
        print(json.dumps({"refused": list(refused.reasons)}, indent=2), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
