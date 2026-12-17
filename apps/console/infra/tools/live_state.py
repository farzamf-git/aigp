"""The live-state register: what one environment runs, by exact identity, so no tool hard-codes or guesses it.

One JSON file per environment, ``build/live/<environment>/live-state.json`` (not committed: it holds account facts
that change with every deploy, and ``refresh`` rebuilds it from AWS, so a committed copy would be a second, stale
source). Its shape is ``LiveState`` (frozen pydantic records); the committed JSON Schema is
``apps/console/infra/config/live-state.schema.json`` (``live_state.py schema`` regenerates it, a test checks it).

- ``Register.get(path)`` / ``Register.set(path, record, expected_version=)``: dotted paths such as
  ``stacks.aigp-np-console.outputs.ConsoleUrl``; every write re-validates the whole state, bumps ``version``
  (optimistic: a write against another version fails) and replaces the file atomically under a lock.
- ``Register.require(path, max_age=)``: the value, or ``Missing`` / ``Stale`` (fail closed). Records refresh can
  read carry ``observed_at`` and go stale after ``max_age``; content-addressed signed artifacts never do.
- ``refresh(register, session, config)``: reads AWS (Describe/List/Get only; any other call is refused before it
  is sent) and reconciles stacks, Lambdas, images, KMS keys, Cognito resources, the shared pool (by its domain), hook-up attempts and the Console
  Lambda artifact the Console stack pins. Tools record what they make (``record``); refresh confirms it.
- The KMS key inventory: refresh lists every customer managed key of the account and Region and records each with
  its kms-access-matrix row or ``unmapped``; ``unmapped_key_refusals`` is the live preflight rule built on it.
- The tag inventory (``tags``): every AIGP-owned resource (its aigp:environment tag, its stack, an owner-prefixed IAM
  role, or a CloudTrail creator) against the tag policy (apps/console/infra/guard/tag-policy.json); ``tag_refusals``
  blocks a live wave on a gap of a resource changed since the policy's enforced_from, ``tag_warnings`` reports older ones.
- The versions inventory (``appconfig``, ``policy_engines``, ``kit_pins``, ``sdk_candidates``, ``approved_digests``):
  refresh reads the deployed Gateway head and overrides, the policy engine and its policies, and the local pins (kit
  commit and hub ref, SDK candidate, approved change-set digests); ``versions`` reports them with every Lambda's
  source revision and flags drift, including a format writer newer than its reader (config/format-readers.yaml) and a registry file
  past its value-owners.yaml lifecycle max_age (EXPIRED, T2.6).
- The teardown inventory (``outside_stacks``): every AIGP-owned thing no stack holds, by the policy's outside_stacks
  classes (shared-pool test users and the added group, service-created log groups and secrets, images, keys ...),
  with how teardown removes it or why it is kept; host.py teardown-plan prints it with the stack plan.
- ``snapshot``: the one committed copy, ``redacted`` (no email, no person's name, only np.toml's account), test
  input for the rehearsals (apps/console/api/tests/fixtures/np-register-snapshot.json) and the no-AWS reading of
  each use case's record kit pin (``snapshot_kit_commit``, tools/land.sh): nothing compares against it, and the next
  ``live_state.py snapshot --environment np`` replaces it.

Stdlib and pydantic only: onboarding-agent ``tools/build_image.py`` loads this file from the sibling checkout.
"""

from __future__ import annotations

import argparse
import base64
import collections
import contextlib
import fcntl
import fnmatch
import functools
import hashlib
import importlib.util
import json
import os
import re
import sys
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ROOT = Path(__file__).resolve().parents[4]
SCHEMA_VERSION = "aigp.live-state.v1"
KMS_MATRIX = ROOT / "apps/console/infra/kms-access-matrix"
# X-11: the committed shared identity snapshot and do-not-delete list refresh checks the discovered pool against.
DO_NOT_DELETE = ROOT / "apps/console/infra/config/shared-identity-do-not-delete.json"
# The one tag and ownership policy (value-owners.yaml id tag-policy): required tags, the live check, outside_stacks.
TAG_POLICY = ROOT / "apps/console/infra/guard/tag-policy.json"
# The register path of the shared pool ID; every tool reads it here (owner rule: the register owns live IDs).
SHARED_POOL_ID = "shared_identity.pool.pool_id"
DEFAULT_MAX_AGE = timedelta(hours=12)
# The Console Lambda artifact (the Console stack); DR24 A6: the other coded stacks pin their component artifact.
CONSOLE_ARTIFACT = "console-lambda"
# DR24 A1: the approved configuration pin `host.py approved-configuration` deploys to AppConfig and records here.
APPROVED_CONFIGURATION = "approved-configuration"
READ_ONLY = re.compile(r"^(?:(Describe|List|Get|Lookup)[A-Z]|Query$)")  # DynamoDB Query reads too
UNMAPPED = "unmapped"
# An unmapped key in these states does not block a live wave; every other state does, unknown included (fail closed).
DELETING_KEY_STATES = frozenset({"PendingDeletion", "PendingReplicaDeletion"})
_SHA256 = r"^[a-f0-9]{64}$"


def environments():
    """environments.py: the environment data files (plan X-2), their names derived from the environment name."""
    spec = importlib.util.spec_from_file_location("aigp_console_environments", Path(__file__).with_name("environments.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def environment_file(environment: str, root: Path = ROOT) -> Path:
    """``<receipts_dir>/<environment>/live-state.json``: next to the environment's live receipts (its data file)."""
    config = environments().load(environment, root / f"apps/console/infra/config/{environment}.toml")
    return root / config["live_runner"]["receipts_dir"] / environment / "live-state.json"


def digest(value: Any) -> str:
    return "sha256:" + hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


# When the register and its records were observed, not what they hold (a record's own ``version``, e.g. a bundle head's
# hub version, is a fact and stays): a refresh that finds AWS unchanged keeps the content digest.
REGISTER_STAMPS = frozenset({"version", "refreshed_at", "kms_inventory_at", "tag_inventory_at"})


def _content(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _content(item) for key, item in value.items() if key != "observed_at"}
    return [_content(item) for item in value] if isinstance(value, list) else value


def content_digest(state: Any, *, include: Any = None) -> str:
    """The register's facts (``include``: only those parts) without their observation stamps: what a preflight-reuse
    fingerprint binds, so a fresh refresh of an unchanged environment still reuses and any changed fact does not."""
    data = state.model_dump(mode="json", include=include)
    return digest(_content({key: value for key, value in data.items() if key not in REGISTER_STAMPS}))


def hex_to_code_sha256(hex_digest: str) -> str:
    """Lambda ``CodeSha256`` (base64) of a zip whose hex SHA-256 is ``hex_digest``."""
    return base64.b64encode(bytes.fromhex(hex_digest)).decode()


class Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Observed(Record):
    observed_at: datetime  # when AWS (refresh) or the tool that made it last confirmed this record


class ObjectPin(Record):
    bucket: str
    key: str
    version_id: str
    sha256: str = Field(pattern=_SHA256)


class StackRecord(Observed):
    name: str
    stack_id: str
    status: str
    template_sha256: str = Field(pattern=_SHA256)
    outputs: dict[str, str] = {}
    parameters: dict[str, str] = {}
    parameters_digest: str
    change_set_digest: str | None = None  # host.py's Changes digest of the change set that made this state
    source_revision: str | None = None
    last_updated: str | None = None  # CloudFormation LastUpdatedTime (or CreationTime) of this state


class LambdaRecord(Observed):
    function_arn: str
    stack: str
    logical_id: str
    code_sha256: str
    artifact: str | None = None  # the artifacts.<name> whose zip this code is, when it is one


class ArtifactRecord(Observed):
    """A code artifact a stack pins: the Console Lambda zip (recorded at deploy, confirmed by refresh) or, DR24 A6, a
    component zip (gateway-interceptors, hookup-task; recorded at deploy, kept by refresh)."""

    bucket: str
    key: str
    version_id: str
    sha256: str = Field(pattern=_SHA256)  # hex SHA-256 of the zip; CodeSha256 is its base64 form
    # The bundle's source revision (host.py deploy): a coded stack step deploys only templates of this commit.
    source_revision: str | None = None


class ImageRecord(Observed):
    repository: str
    repository_arn: str
    repository_uri: str
    tag: str
    digest: str = Field(pattern=r"^sha256:[a-f0-9]{64}$")
    pushed_at: datetime

    @property
    def uri(self) -> str:
        return f"{self.repository_uri}:{self.tag}"


class DocumentPin(Record):
    version_id: str
    sha256: str = Field(pattern=_SHA256)


class SourceDocumentsRecord(Observed):
    """A use case's Knowledge Base documents as its Build tool published them (onboarding-agent tools/publish_docs.py).

    The manifest is stored content-addressed (``manifest_key`` names its sha256) beside the documents' prefix, which
    is the one the stage data sources read (use-case-dedicated-services.yaml InclusionPrefixes); every document is
    pinned by S3 version and sha256. Refresh keeps these records (it does not list buckets).
    """

    bucket: str
    prefix: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*/$")
    manifest_key: str
    manifest_version_id: str
    manifest_sha256: str = Field(pattern=_SHA256)
    documents: dict[str, DocumentPin]  # by S3 key, every key under ``prefix``


class SignedArtifactRecord(Record):
    """A signed artifact, keyed by its content digest: never stale, reused instead of signed again."""

    kind: Literal["hookup-kit", "use-case-bundle"]
    digest: str  # the kit digest or the generated bundle digest
    key_id: str | None = None
    candidate_manifest: str | None = None  # the SDK candidate manifest the image was built from, when known
    bundle_digest: str | None = None
    control_bundle_ref: str | None = None
    control_bundle_digest: str | None = None
    control_catalog_digest: str | None = None  # the verified hub catalog it was built on (#421 kit pin)
    control_rules_digest: str | None = None  # use_case_kit.kit_content_digests: the pin, without the edition
    control_rules_catalog_digest: str | None = None
    model_request: dict[str, float] | None = None  # a use-case bundle's copy of the head's limits (T8.7 kit-hub row)
    package_digest: str | None = None
    envelope: ObjectPin | None = None
    signatures: dict[str, str] = {}  # sha256(signed payload) -> base64 signature, replayed to rebuild the envelope
    recorded_at: datetime


HEAD_KIND = "control-bundle-head"  # control_bundles.HEAD_KIND (test_live_state keeps them equal)


class BundleHeadRecord(Observed):
    scope_ref: str
    version: int = Field(ge=1)
    bundle_ref: str
    bundle_digest: str
    catalog_digest: str | None = None  # only when the catalog was verified with the bundle (probe_kit), #421
    rules_digest: str | None = None  # use_case_kit.kit_content_digests, with catalog_digest
    rules_catalog_digest: str | None = None
    model_request: dict[str, float] | None = None  # the head's model request limits (T8.7 kit-hub row)


class CognitoRecord(Observed):
    kind: Literal["client", "group", "resource-server"]
    physical_id: str
    stack: str
    logical_id: str


class SharedPoolRecord(Observed):
    """The shared Cognito pool AIGP signs in through but never creates (X-11): found by its hosted UI domain, never
    by a typed ID, and checked against the committed X-11 snapshot. Every tool reads the pool ID here."""

    selector: str  # how refresh found it: "cognito-domain:<domain>" from np.toml [identity] ExternalLoginOrigin
    pool_id: str
    pool_arn: str
    pool_name: str
    snapshot_sha256: str = Field(pattern=_SHA256)  # the committed X-11 snapshot refresh checked the pool ID against
    do_not_delete_sha256: str = Field(pattern=_SHA256)  # the committed do-not-delete file the items below resolve
    do_not_delete: tuple[dict[str, Any], ...] = ()  # its items with {pool_id} replaced by this pool's ID


class HookupAttemptRecord(Observed):
    hookup_ref: str
    use_case_ref: str
    stage: str
    attempt_seq: int = Field(ge=1)
    kit_digest: str | None = None
    execution_arn: str | None = None
    status: str  # requested (use_case_kit wrote the request), then the Step Functions status
    # The hookup-request.json (its kit/ folder beside it) this attempt's kit came from; aigp promote reads it here.
    request: str | None = None
    # The flow's attempt receipt (doctor, cleanup, failure, failed stack events, stage-role CloudTrail errors) as
    # refresh read it from the hook-up table; hookup_learning.py adds the Access Analyzer gaps under "learning".
    receipt: dict[str, Any] | None = None


class KmsKeyRecord(Observed):
    arn: str
    stack: str | None = None  # the environment stack that owns it; None for a key only the inventory found
    logical_id: str | None = None
    purpose: str
    matrix_row: str = UNMAPPED  # kms-access-matrix <file stem> or external:<Key>, else "unmapped"
    key_state: str = "unknown"  # DescribeKey KeyState, or CloudTrail's deletion schedule when DescribeKey is denied
    state_source: Literal["describe-key", "cloudtrail", "none"] = "none"
    aliases: tuple[str, ...] = ()
    created_by: str | None = None  # CloudTrail CreateKey caller (LookupEvents covers 90 days)
    owner: Literal["aigp", "foreign", "unknown-owner"] = "unknown-owner"  # see key_owner; only aigp keys can block
    tags: dict[str, str] = {}  # ListResourceTags where allowed, else the CreateKey request tags
    creation_event: str | None = None  # "<EventId> at <EventTime>" of that CreateKey
    policy_sha256: str | None = None  # policy_digest of the default key policy (refresh; the policy-snapshot drift row)

    @field_validator("matrix_row", mode="before")
    @classmethod
    def _none_is_unmapped(cls, value):  # registers written before the inventory stored None
        return UNMAPPED if value is None else value


class GatewayRulePriorityRecord(Record):
    """A Gateway rule priority the kit's model fallback rules take (unique per Gateway); derived once, then reused."""

    use_case_ref: str
    stage: str
    kind: Literal["model-fallback", "fallback-drill"]
    priority: int = Field(ge=1, le=1_000_000)
    recorded_at: datetime


class TagRecord(Observed):
    """One AIGP-owned live resource and its tags (refresh, tag_inventory). Its gaps against the tag policy are read
    from the policy when the register is read (tag_gaps), never stored: a new rule refuses with no refresh (T2.1)."""

    arn: str
    source: Literal["tagging-api", "cloudformation", "iam", "cloudtrail"]  # cloudtrail: evidence only, never blocks
    owner_evidence: str  # why it is AIGP's: its aigp:environment tag, its stack, its role prefix or its creator
    stack: str | None = None
    tags: dict[str, str] = {}  # aigp:* and aws:cloudformation:stack-name only
    changed_at: datetime | None = None  # created, or its stack last created or updated, when AWS says so
    report_only: bool = False  # a gap that never blocks (a stack whose tags another step sets), see owner_evidence
    not_taggable: str | None = None  # why the API cannot tag it (tag policy live_check.not_taggable_by_api)

    @model_validator(mode="before")
    @classmethod
    def _drop_stored_gaps(cls, value):  # registers written before T2.1 stored the refresh-time gaps
        return {key: item for key, item in value.items() if key not in ("missing", "blocking")} \
            if isinstance(value, dict) else value


class OutsideStackRecord(Observed):
    """One AIGP-owned thing no stack holds (tag policy outside_stacks), with how teardown handles it."""

    item_class: str  # the outside_stacks id
    ref: str  # its ARN, name or "<container>/<name>"
    owner: str
    created_by: str
    teardown: Literal["remove", "retain", "expires", "with-parent"]
    how: str
    detail: dict[str, Any] = {}  # e.g. the group's member usernames, the log group retention


class AppConfigDeploymentRecord(Observed):
    """The newest COMPLETE AppConfig deployment of one Gateway control profile: the document the interceptors are
    served (refresh reads it; the Console outbox and the Executor stay its writers)."""

    application_id: str
    environment_id: str
    profile_id: str
    deployment_number: int
    configuration_version: str
    enforced_bundle_digest: str | None = None  # the Gateway head's enforced.bundle_digest (the head profile only)


class PolicyRecord(Record):
    policy_id: str
    status: str
    enforcement_mode: str | None = None  # ACTIVE or LOG_ONLY (ListPolicies enforcementMode)
    updated_at: datetime | None = None
    created_at: datetime | None = None
    status_reasons: tuple[str, ...] = ()  # AWS's statusReasons, verbatim (a CREATE_FAILED says why only here)
    language: Literal["cedar", "dogwood"] | None = None  # the definition member: cedar, or policy (Dogwood)
    owner: str = "UNKNOWN"  # the owning scope_ref the Console records; UNKNOWN when its owners route did not name it
    owner_source: Literal["console", "unknown"] = "unknown"  # unknown: the engine's owners_detail says why

    @model_validator(mode="before")
    @classmethod
    def _drop_guess(cls, value):  # registers written before T2.1 hold a labelled name-prefix guess: unknown
        return {**value, "owner": "UNKNOWN", "owner_source": "unknown"} \
            if isinstance(value, dict) and value.get("owner_source") == "name-prefix" else value


STUCK_CREATING = timedelta(minutes=10)  # AWS validates a policy in about a minute; longer is stuck


class PolicyEngineRecord(Observed):
    """The Gateway's policy engine as GetGateway names it, and every policy ListPolicies returns, by policy name."""

    gateway_id: str
    engine_arn: str | None = None
    mode: str | None = None  # LOG_ONLY or ENFORCE (GetGateway policyEngineConfiguration.mode)
    policies: dict[str, PolicyRecord] = {}
    owners_status: int | None = None  # the Console owners route's HTTP status (200: owners are the Console's own)
    owners_detail: str = ""  # why owners are UNKNOWN: the owners route error, verbatim


class KitPinRecord(Observed):
    """A use case's kit pin (its approved record's kit.commit) and the hub version its manifest names (local files)."""

    use_case_ref: str
    repository: str
    commit: str
    record_version: int | None = None  # the use-case record version the pin was read from
    checkout: str  # the kit checkout, relative to this repository
    control_bundle_ref: str | None = None  # the kit manifest's control_bundle_ref (<scope>@<version>)
    manifest_sha256: str | None = Field(default=None, pattern=_SHA256)


class UseCaseSnapshotRecord(Observed):
    """An approved use-case record as the Console's registry holds it (T8.5c): its version and its kit pin."""

    use_case_ref: str
    application_ref: str
    version: int = Field(ge=1)
    kit_repository: str
    kit_commit: str = Field(pattern=r"^[0-9a-f]{40}$")
    stage_service_role_arns: tuple[str, ...] = ()  # the roles the hook-up flow passes (hookup_lambda.RecordStageRoles)
    environment_grants: tuple[str, ...] = ()  # the groups granted its environment scopes (the record's grants)


class SdkCandidateRecord(Observed):
    """The SDK release candidate build/packaging/harness holds (its release manifest), when present."""

    path: str
    release_version: str
    manifest_sha256: str = Field(pattern=_SHA256)


class ApprovedDigestsRecord(Observed):
    """A live wave's owner-approved change-set digests (build/live/<wave>/approved-digests.json), when present."""

    path: str
    sha256: str = Field(pattern=_SHA256)
    digests: dict[str, str] = {}  # step name -> approved Changes digest (approval_key)


class RegistryRecord(Observed):
    """One stage's AWS Agent Registry (agent-registry.yaml) as GetRegistry returns it (Track A, one per CD stage)."""

    registry_id: str
    registry_arn: str
    name: str
    status: str
    stack: str
    logical_id: str
    # The registry's aigp:stage tag (agent-registry.yaml): the one owner of which CD stage a registry serves. Build
    # (use_case_kit.py, aigp_up.py promote) reads the stage's registry from this row (stage_registry), never by name.
    stage: str | None = None
    # sha256 of customMetadataSchemaConfiguration.defaultSchema as stored: the schema version (it only grows).
    schema_sha256: str | None = Field(default=None, pattern=_SHA256)


class WebRecord(Record):
    """T1.7: the Console web build host.py web (or web-rollback) published, by its content address
    (host.web_release_digest), and the one it replaced, which web-rollback serves again."""

    digest: str = Field(pattern=_SHA256)
    index_sha256: str = Field(pattern=_SHA256)
    bucket: str
    source_revision: str | None = None  # None after a rollback: the register does not keep the older revision
    previous_digest: str | None = Field(default=None, pattern=_SHA256)
    previous_index_sha256: str | None = Field(default=None, pattern=_SHA256)
    recorded_at: datetime


class ObservabilitySourceRecord(Observed):
    """T-obs-1: one source the conversation view and the e2e trace read. ``unknown`` (a read failed, its AWS error the
    cause) is never ``off``: only a successful read can say a source is off."""

    state: Literal["on", "off", "unknown"]
    cause: str = ""  # why it is off or unknown, verbatim
    facts: dict[str, Any] = {}  # what the read returned that the view and drift checks compare


class LiveState(Record):
    schema_version: Literal["aigp.live-state.v1"] = SCHEMA_VERSION
    environment: str
    version: int = Field(default=0, ge=0)
    account: str | None = None
    region: str | None = None
    refreshed_at: datetime | None = None
    kms_inventory_at: datetime | None = None  # when refresh last listed every key of the account and Region
    # The bootstrap permissions boundary's DefaultVersionId (refresh), against np-policy-snapshot.json's (versions).
    boundary_version: str | None = None
    stacks: dict[str, StackRecord] = {}
    lambdas: dict[str, LambdaRecord] = {}  # by function name
    artifacts: dict[str, ArtifactRecord] = {}
    images: dict[str, ImageRecord] = {}  # by "<repository>:<tag>"
    source_documents: dict[str, SourceDocumentsRecord] = {}  # by "<bucket>/<prefix>"
    signed_artifacts: dict[str, SignedArtifactRecord] = {}  # by content digest
    bundle_heads: dict[str, BundleHeadRecord] = {}  # by scope ref
    cognito: dict[str, CognitoRecord] = {}  # by "<stack>/<logical id>"
    shared_identity: dict[str, SharedPoolRecord] = {}  # "pool": the shared pool (refresh, shared_pool)
    hookup_attempts: dict[str, HookupAttemptRecord] = {}  # by hook-up ref
    kms_keys: dict[str, KmsKeyRecord] = {}  # by key ARN
    ssm_parameters: dict[str, str] = {}  # SSM name -> the stack whose own AWS::SSM::Parameter it is
    gateway_rule_priorities: dict[str, GatewayRulePriorityRecord] = {}  # by "<use case>|<stage>|<kind>"
    tag_inventory_at: datetime | None = None  # when refresh last checked every AIGP resource against the tag policy
    tags: dict[str, TagRecord] = {}  # by ARN: every AIGP-owned resource refresh found (tag_inventory)
    outside_stacks: dict[str, OutsideStackRecord] = {}  # by "<class>|<ref>": the teardown inventory outside stacks
    appconfig: dict[str, AppConfigDeploymentRecord] = {}  # "gateway-head", "gateway-overrides" (control_versions)
    policy_engines: dict[str, PolicyEngineRecord] = {}  # by Gateway ID (control_versions)
    kit_pins: dict[str, KitPinRecord] = {}  # by use case id (local_pins)
    use_cases: dict[str, UseCaseSnapshotRecord] = {}  # by use case id: the registry's approved records (refresh)
    sdk_candidates: dict[str, SdkCandidateRecord] = {}  # "harness" (local_pins)
    approved_digests: dict[str, ApprovedDigestsRecord] = {}  # by live wave (local_pins)
    registries: dict[str, RegistryRecord] = {}  # by registry ARN (refresh, the agent-registry stack)
    web: dict[str, WebRecord] = {}  # "console": host.py web and web-rollback (T1.7); refresh keeps it
    observability: dict[str, ObservabilitySourceRecord] = {}  # OBSERVABILITY_SOURCES (refresh, observability_sources)


COLLECTIONS = {name: field.annotation for name, field in LiveState.model_fields.items()
               if str(field.annotation).startswith("dict[str,")}


class LiveStateError(RuntimeError):
    """The register cannot answer: the caller stops (fail closed)."""


class Missing(LiveStateError, LookupError):
    pass


class Stale(LiveStateError):
    pass


class Conflict(LiveStateError):
    """The file changed since it was read (optimistic version)."""


def _walk(value: Any, parts: list[str], path: str) -> Any:
    for part in parts:
        if isinstance(value, BaseModel) and part in type(value).model_fields:
            value = getattr(value, part)
        elif isinstance(value, dict) and part in value:
            value = value[part]
        else:
            raise Missing(f"live state has no {path} (run live_state.py refresh, or the tool that makes it)")
        if value is None:
            raise Missing(f"live state has no value at {path}")
    return value


class Register:
    def __init__(self, path: Path, environment: str, *, clock: Callable[[], datetime] = lambda: datetime.now(UTC)):
        self.path, self.environment, self.clock = path, environment, clock

    @classmethod
    def for_environment(cls, environment: str, root: Path = ROOT, **kwargs) -> Register:
        return cls(environment_file(environment, root), environment, **kwargs)

    def load(self) -> LiveState:
        if not self.path.is_file():
            return LiveState(environment=self.environment)
        state = LiveState.model_validate_json(self.path.read_text(encoding="utf-8"))
        if state.environment != self.environment:
            raise LiveStateError(f"{self.path} is the register of {state.environment}, not {self.environment}")
        return state

    def get(self, path: str) -> Any:
        return _walk(self.load(), path.split("."), path)

    def require(self, path: str, *, max_age: timedelta | None = DEFAULT_MAX_AGE) -> Any:
        """The value at ``path``; ``Missing`` if absent, ``Stale`` if its record was observed too long ago."""
        state, parts = self.load(), path.split(".")
        value = _walk(state, parts, path)
        record = _walk(state, parts[:2], path) if len(parts) >= 2 else None
        if max_age is not None and isinstance(record, Observed) and self.clock() - record.observed_at > max_age:
            raise Stale(f"{'.'.join(parts[:2])} was observed at {record.observed_at.isoformat()}, more than "
                        f"{max_age} ago; run live_state.py refresh --environment {self.environment}")
        return value

    @contextlib.contextmanager
    def _locked(self) -> Iterator[None]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path.with_suffix(".lock"), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    def update(self, change: Callable[[dict], None], *, expected_version: int | None = None) -> LiveState:
        """Apply ``change`` to the JSON form, re-validate everything, write version + 1 atomically."""
        with self._locked():
            current = self.load()
            if expected_version is not None and current.version != expected_version:
                raise Conflict(f"{self.path} is at version {current.version}, not {expected_version}; read it again")
            data = current.model_dump(mode="json")
            change(data)
            data["version"] = current.version + 1
            state = LiveState.model_validate(data)
            temporary = self.path.with_suffix(".tmp")
            with temporary.open("w", encoding="utf-8") as stream:
                stream.write(state.model_dump_json(indent=2) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            temporary.replace(self.path)
            return state

    def set(self, path: str, value: Any, *, expected_version: int | None = None) -> LiveState:
        """Write one record (``<collection>.<key>``) or a top-level field; nothing deeper is set by hand."""
        parts = path.split(".", 1)
        if parts[0] in COLLECTIONS and len(parts) == 2:
            def change(data):
                data[parts[0]][parts[1]] = value.model_dump(mode="json") if isinstance(value, BaseModel) else value
        elif len(parts) == 1 and parts[0] in {"account", "region"}:
            def change(data):
                data[parts[0]] = value
        else:
            raise LiveStateError(f"{path} is not a record path (<collection>.<key>)")
        return self.update(change, expected_version=expected_version)

    def record(self, collection: str, key: str, model: type[Record], **fields) -> LiveState:
        """Validate and write one record a tool just made, stamped now (``observed_at`` / ``recorded_at``)."""
        stamp = "recorded_at" if "recorded_at" in model.model_fields else "observed_at"
        return self.set(f"{collection}.{key}", model.model_validate({stamp: self.clock(), **fields}))

    # --- queries the tools share -----------------------------------------------------------------------

    def latest_image(self, repository: str, *, max_age: timedelta | None = DEFAULT_MAX_AGE) -> ImageRecord:
        images = [image for image in self.load().images.values() if image.repository == repository]
        if not images:
            raise Missing(f"live state has no pushed image in {repository} (push one, or refresh)")
        latest = max(images, key=lambda image: image.pushed_at)
        self.require(f"images.{latest.repository}:{latest.tag}", max_age=max_age)
        return latest

    def stage_registry(self, stage: str, *, max_age: timedelta | None = DEFAULT_MAX_AGE) -> RegistryRecord:
        """The one AWS Agent Registry tagged ``aigp:stage=<stage>`` (agent-registry.yaml); Missing for none or two."""
        found = [item for item in self.load().registries.values() if item.stage == stage]
        if len(found) != 1:
            raise Missing(f"live state has {len(found)} Agent Registries tagged aigp:stage={stage}, not one "
                          "(deploy np-agent-registry, then live_state.py refresh)")
        self.require(f"registries.{found[0].registry_arn}", max_age=max_age)
        return found[0]

    def use_case(self, use_case_id: str, *, max_age: timedelta | None = DEFAULT_MAX_AGE) -> UseCaseSnapshotRecord:
        """The use case's approved registry record as refresh read it; a missing record refuses (T8.5c)."""
        self.require(f"use_cases.{use_case_id}.version", max_age=max_age)
        return self.load().use_cases[use_case_id]

    def use_case_by_ref(self, use_case_ref: str, *, max_age: timedelta | None = DEFAULT_MAX_AGE) -> UseCaseSnapshotRecord:
        """``use_case`` by its use_case_ref; no approved record refuses."""
        found = [key for key, item in self.load().use_cases.items() if item.use_case_ref == use_case_ref]
        if len(found) != 1:
            raise Missing(f"live state has no approved use-case record for {use_case_ref} (approve it, then refresh)")
        return self.use_case(found[0], max_age=max_age)

    def use_case_key_arn(self, config: dict, use_case_ref: str, *, max_age: timedelta | None = DEFAULT_MAX_AGE) -> str:
        """The use case's one key: the recorded UseCaseKeyArn output of its key stack. Refuses while the register
        holds another UseCaseKey outside the key stacks (a stage that made its own key)."""
        _name, step = use_case_key_step(config, use_case_ref)
        key_stacks = {item["stack"] for item in config.get("stack_steps", {}).values()
                      if item["template"] == USE_CASE_KEY_TEMPLATE}
        stray = sorted(key.arn for key in self.load().kms_keys.values()
                       if key.logical_id == "UseCaseKey" and key.stack not in key_stacks)
        if stray:
            raise LiveStateError(f"keys {stray} are use-case keys outside the use-case key stacks; one key per use case")
        return self.require(f"stacks.{step['stack']}.outputs.UseCaseKeyArn", max_age=max_age)

    def gateway_rule_priority(self, use_case_ref: str, stage: str, kind: str) -> int:
        """The rule's recorded priority, or a new one derived from (use case, stage, kind) and recorded: the first
        free value from a digest-chosen start, so priorities stay unique per Gateway and stable across runs."""
        key = f"{use_case_ref}|{stage}|{kind}"
        state = self.load()
        if key in state.gateway_rule_priorities:
            return state.gateway_rule_priorities[key].priority
        taken = {item.priority for item in state.gateway_rule_priorities.values()}
        priority = 1000 + int(hashlib.sha256(key.encode()).hexdigest(), 16) % 900_000
        while priority in taken:
            priority += 1
        self.record("gateway_rule_priorities", key, GatewayRulePriorityRecord, use_case_ref=use_case_ref,
                    stage=stage, kind=kind, priority=priority)
        return priority

    def latest_attempt(self, use_case_ref: str, stage: str, *, status: str | None = "SUCCEEDED") -> HookupAttemptRecord:
        """The highest attempt of a use case and stage in ``status`` (None: any); Missing names the key (fail closed)."""
        found = [attempt for attempt in self.load().hookup_attempts.values()
                 if (attempt.use_case_ref, attempt.stage) == (use_case_ref, stage) and status in (None, attempt.status)]
        if not found:
            raise Missing(f"no {status or 'recorded'} hookup_attempts.hookup:{use_case_ref}:{stage}:<n> in the register; "
                          "run live_state.py refresh")
        return max(found, key=lambda attempt: attempt.attempt_seq)

    def next_attempt_seq(self, use_case_ref: str, stage: str) -> int:
        seqs = [attempt.attempt_seq for attempt in self.load().hookup_attempts.values()
                if (attempt.use_case_ref, attempt.stage) == (use_case_ref, stage)]
        return max(seqs, default=0) + 1


# --- refresh: read AWS, reconcile -----------------------------------------------------------------------

def _refuse_writes(model, **_):
    if not READ_ONLY.match(model.name):
        raise LiveStateError(f"live_state refresh is read-only; refused {model.service_model.service_name}:{model.name}")


def environment_stacks(config: dict) -> list[str]:
    """Every stack the environment data names (``[stacks]`` and each stack step), never ``aigp-shared-*``."""
    names = [*config.get("stacks", {}).values(), *(step["stack"] for step in config.get("stack_steps", {}).values())]
    return [name for name in dict.fromkeys(names) if not name.startswith("aigp-shared")]


USE_CASE_KEY_TEMPLATE = "apps/console/infra/templates/use-case-key.yaml"


def hub_document(config: dict) -> dict:
    """The environment's hub file (np.toml [np_acceptance] hub_file): the Control policy every copy derives from."""
    return json.loads((ROOT / config["np_acceptance"]["hub_file"]).read_text(encoding="utf-8"))


def hub_value(config: dict, path: str):
    """One value of the hub file by dotted path (np.toml from_hub); a missing key fails closed."""
    value = hub_document(config)
    for part in path.split("."):
        if not isinstance(value, dict) or part not in value:
            raise LiveStateError(f"the hub file {config['np_acceptance']['hub_file']} has no {path}")
        value = value[part]
    return value


def cd_stages(config: dict) -> tuple[str, ...]:
    """The hub's CD stages (ci_cd.cd_stages), the one owner of every stage list."""
    return tuple(hub_value(config, "ci_cd.cd_stages"))


def stage_stacks(config: dict, use_case_ref: str) -> dict[str, str]:
    """Stage -> the stage stack the hook-up flow creates for ``use_case_ref`` (hookup_lambda.stack_name), one per
    hub CD stage."""
    from aigp_console_api.onboarding.hookup_lambda import stack_name

    return {stage: stack_name(use_case_ref, stage, 1) for stage in cd_stages(config)}


def use_case_key_step(config: dict, use_case_ref: str) -> tuple[str, dict]:
    """The one stack step that creates ``use_case_ref``'s key (owner rule: one key per use case, never per stage)."""
    steps = [(name, step) for name, step in config.get("stack_steps", {}).items()
             if step["template"] == USE_CASE_KEY_TEMPLATE and step.get("parameters", {}).get("UseCaseRef") == use_case_ref]
    if len(steps) != 1:
        raise LiveStateError(f"{use_case_ref} has {len(steps)} use-case key steps in the environment data, not one")
    return steps[0]


def matrix_row(logical_id: str, matrix: Path = KMS_MATRIX) -> str:
    rows = sorted(path.stem for path in matrix.glob(f"*.{logical_id}.yaml"))
    return rows[0] if len(rows) == 1 else UNMAPPED


def external_aliases(matrix: Path = KMS_MATRIX) -> dict[str, str]:
    """alias -> external:<Key> for each external/ matrix file that names its key's alias (stdlib only, so no YAML)."""
    found = {}
    for path in sorted((matrix / "external").glob("*.yaml")):
        text = path.read_text(encoding="utf-8")
        key, alias = (re.search(rf"^{field}: (\S+)$", text, re.MULTILINE) for field in ("key", "alias"))
        if key and alias and alias[1].startswith("alias/"):
            found[alias[1]] = f"external:{key[1]}"
    return found


def tagged_rows(matrix: Path = KMS_MATRIX) -> dict[str, dict[str, str]]:
    """<file stem> -> its ``tags`` for each matrix file that owns its key's tags (use-case keys are approved by tag,
    T8.11/T8.16, so a new use case's key needs no row of its own). Stdlib only: a one-line flow map, anchors dropped."""
    found = {}
    for path in sorted(matrix.glob("*.yaml")):
        line = re.search(r"^tags: \{(.*)\}$", path.read_text(encoding="utf-8"), re.MULTILINE)
        if line:
            found[path.stem] = dict(re.findall(r'"([^"]+)": (?:&\S+ )?([^,\s]+)', line[1]))
    return found


def key_events(cloudtrail) -> tuple[dict[str, dict], dict[str, dict]]:
    """CloudTrail LookupEvents (90 days): key ARN -> its CreateKey event, and -> its latest Schedule/CancelKeyDeletion."""
    created: dict[str, dict] = {}
    scheduled: dict[str, dict] = {}
    for name in ("CreateKey", "ScheduleKeyDeletion", "CancelKeyDeletion"):
        for page in cloudtrail.get_paginator("lookup_events").paginate(
                LookupAttributes=[{"AttributeKey": "EventName", "AttributeValue": name}]):
            for event in page["Events"]:
                for arn in {item["ResourceName"] for item in event.get("Resources") or ()
                            if ":key/" in item.get("ResourceName", "")}:
                    if name == "CreateKey":
                        created.setdefault(arn, event)
                    elif arn not in scheduled or event["EventTime"] > scheduled[arn]["EventTime"]:
                        scheduled[arn] = event
    return created, scheduled


def _role_name(arn: str | None) -> str:
    """The role of an assumed-role session or role ARN, else ""."""
    match = re.search(r":(?:assumed-role|role)/([^/]+)", arn or "")
    return match[1] if match else ""


def key_owner(record: KmsKeyRecord, ownership: dict) -> str:
    """aigp: an environment stack holds it, it has a matrix row, it carries an owner tag, or an AIGP role created it
    (np.toml [kms_inventory]). foreign: its tags or creator are known and none is AIGP's (another demo or project in the
    shared account). unknown-owner: neither is readable."""
    tags = ownership["owner_tags"]
    if (record.stack or record.matrix_row != UNMAPPED
            or any(record.tags.get(name) == value for name, value in tags.items())
            or _role_name(record.created_by).startswith(tuple(ownership["owner_role_prefixes"]))):
        return "aigp"
    return "foreign" if record.tags or record.created_by else "unknown-owner"


def key_inventory(kms, cloudtrail, known: dict[str, KmsKeyRecord], now: datetime, ownership: dict,
                  matrix: Path = KMS_MATRIX) -> dict[str, KmsKeyRecord]:
    """Every customer managed key of the account and Region (kms:ListKeys), each with its matrix row or unmapped.

    ``known`` are the keys of the environment stacks (mapped by logical id); any other key maps only through the alias
    an external/ matrix file names, or the tags a matrix file owns (tagged_rows). A key the live-check role may not describe (the boundary hides keys outside np)
    keeps state ``unknown`` unless CloudTrail shows its deletion scheduled; CloudTrail CreateKey names every key's
    creator. AWS managed keys (an alias/aws/* alias, or KeyManager AWS) are skipped. Each key gets its owner
    (``key_owner``); ``ownership`` is np.toml [kms_inventory].
    """
    from botocore.exceptions import ClientError

    aliases: dict[str, list[str]] = {}
    for page in kms.get_paginator("list_aliases").paginate():
        for alias in page["Aliases"]:
            if alias.get("TargetKeyId"):
                aliases.setdefault(alias["TargetKeyId"], []).append(alias["AliasName"])
    by_alias, by_tags, records = external_aliases(matrix), tagged_rows(matrix), {}
    for page in kms.get_paginator("list_keys").paginate():
        for item in page["Keys"]:
            arn, names = item["KeyArn"], tuple(sorted(aliases.get(item["KeyId"], ())))
            if any(name.startswith("alias/aws/") for name in names):
                continue
            if arn in known:
                records[arn] = known[arn].model_copy(update={"aliases": names})
                continue
            try:
                metadata = kms.describe_key(KeyId=arn)["KeyMetadata"]
            except ClientError as error:
                if error.response["Error"]["Code"] != "AccessDeniedException":
                    raise
                metadata = None
            if metadata is not None and metadata.get("KeyManager") != "CUSTOMER":
                continue
            tags = {}
            if metadata is not None:
                try:
                    tags = {tag["TagKey"]: tag["TagValue"] for page in kms.get_paginator("list_resource_tags").paginate(
                        KeyId=arn) for tag in page["Tags"]}
                except ClientError as error:
                    if error.response["Error"]["Code"] != "AccessDeniedException":
                        raise
            records[arn] = KmsKeyRecord(tags=tags,
                observed_at=now, arn=arn, purpose=(metadata or {}).get("Description", ""), aliases=names,
                matrix_row=next((by_alias[name] for name in names if name in by_alias), UNMAPPED),
                key_state=metadata["KeyState"] if metadata else "unknown",
                state_source="describe-key" if metadata else "none")
    created, scheduled = key_events(cloudtrail)
    for arn, record in records.items():
        update: dict[str, Any] = {}
        if arn in created:
            event = created[arn]
            body = json.loads(event["CloudTrailEvent"])
            request = body.get("requestParameters") or {}
            update.update(created_by=body["userIdentity"].get("arn") or event.get("Username"),
                          tags=record.tags or {tag["tagKey"]: tag["tagValue"] for tag in request.get("tags") or ()},
                          creation_event=f"{event['EventId']} at {event['EventTime'].isoformat()}",
                          purpose=record.purpose or request.get("description", ""))
        if record.state_source == "none" and scheduled.get(arn, {}).get("EventName") == "ScheduleKeyDeletion":
            update.update(key_state="PendingDeletion", state_source="cloudtrail")
        if record.matrix_row == UNMAPPED:
            tags = update.get("tags", record.tags)
            update["matrix_row"] = next((stem for stem, want in by_tags.items()
                                         if want and all(tags.get(k) == v for k, v in want.items())), UNMAPPED)
        record = record.model_copy(update=update)
        records[arn] = record.model_copy(update={"owner": key_owner(record, ownership)})
    return records


def unmapped_key_refusals(state: LiveState, now: datetime, max_age: timedelta = DEFAULT_MAX_AGE) -> list[str]:
    """Why no live wave may start: an inventory missing or older than ``max_age``, or an AIGP key with no
    kms-access-matrix row that is not being deleted, named with its creator and creation event. Foreign and
    unknown-owner keys never block (``key_warnings`` reports them)."""
    if state.kms_inventory_at is None or now - state.kms_inventory_at > max_age:
        return [f"the KMS key inventory of {state.environment} is missing or older than {max_age}; "
                f"run live_state.py refresh --environment {state.environment}"]
    return [f"{key.arn} ({key.key_state}{', ' + ' '.join(key.aliases) if key.aliases else ''}) has no kms-access-matrix "
            f"row; created by {key.created_by or 'unknown'}, CloudTrail CreateKey "
            f"{key.creation_event or 'unknown (outside the 90-day LookupEvents window)'}"
            for key in sorted(state.kms_keys.values(), key=lambda item: item.arn)
            if key.owner == "aigp" and key.matrix_row == UNMAPPED and key.key_state not in DELETING_KEY_STATES]


def key_warnings(state: LiveState) -> list[str]:
    """Report-only: each key whose owner the inventory could not determine (no readable tags, no CreateKey event)."""
    return [f"{key.arn} ({key.key_state}{', ' + ' '.join(key.aliases) if key.aliases else ''}): owner unknown (no "
            "readable tags, no CloudTrail CreateKey in the 90-day window); not blocking, check it by hand"
            for key in sorted(state.kms_keys.values(), key=lambda item: item.arn) if key.owner == "unknown-owner"]


# --- tag policy (apps/console/infra/guard/tag-policy.json) ----------------------------------------------

def tag_policy(path: Path = TAG_POLICY) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def required_tags(environment: str | None, capability: str, *, use_case_ref: str | None = None,
                  stage: str | None = None, policy: dict | None = None) -> dict[str, str]:
    """The tag policy's required tags of one stack (host.py plan_tags, live_state.py stack-tags): the hook-up
    flow's one rule (hookup_flow.required_tags), which also tags the stage stacks."""
    from aigp_console_api.onboarding.hookup_flow import required_tags as rule

    try:
        return rule(environment, capability, use_case_ref=use_case_ref, stage=stage, policy=policy or tag_policy())
    except ValueError as error:
        raise LiveStateError(str(error)) from error


def missing_tags(tags: dict[str, str], policy: dict | None = None, *, arn: str = "") -> tuple[str, ...]:
    """Required keys absent from ``tags`` (kit keys too on a kit resource, and each resource_rules row whose
    arn_pattern matches ``arn``), and "<key>=<value>" for a value the policy does not allow."""
    policy = policy or tag_policy()
    kit = policy["kit"]
    required = list(policy["required_tags"])
    if tags.get("aigp:capability") == kit["capability"]:  # a kit resource (the use-case key is not one)
        required += kit["required_tags"]
    for rule in (policy.get("resource_rules") or {}).get("rules", ()):
        if re.fullmatch(rule["arn_pattern"], arn):
            required += [key for key in rule["required_tags"] if key not in required]
    gaps = [key for key in required if not tags.get(key)]
    for key, rule in policy["required_tags"].items():
        allowed = rule.get("allowed") or ([rule["value"]] if "value" in rule else None)
        if key in tags and allowed and tags[key] not in allowed:
            gaps.append(f"{key}={tags[key]}")
    return tuple(gaps)


def _aigp_tags(tags: dict[str, str]) -> dict[str, str]:
    return {key: value for key, value in tags.items()
            if key.startswith("aigp:") or key == "aws:cloudformation:stack-name"}


def _aware(value) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def tag_inventory(clients: Callable[[str], Any], config: dict, now: datetime, stacks: dict[str, dict],
                  policy: dict | None = None) -> dict[str, TagRecord]:
    """Every AIGP-owned resource of the environment and its tag gaps (read-only). AIGP's: tagged with this
    aigp:environment, held by one of its stacks (``stacks``: DescribeStacks entries by name, the hook-up stage stacks
    included), an IAM role with an owner role prefix (np.toml kms_inventory), or created by such a role
    (CloudTrail write events within the policy's lookback, report-only). A gap blocks once the resource (or its stack)
    changed at or after enforced_from; IAM is not in the tagging API, so roles are read with ListRoleTags."""
    policy = policy or tag_policy()
    check, environment = policy["live_check"], config["environment"]
    enforced = _aware(check["enforced_from"])  # only bounds the CloudTrail lookup; tag_gaps judges each record
    prefixes = tuple(config["kms_inventory"]["owner_role_prefixes"])
    stack_time = {name: _aware(stack.get("LastUpdatedTime") or stack.get("CreationTime")) for name, stack in stacks.items()}
    found: dict[str, TagRecord] = {}

    def add(arn, source, evidence, tags, *, stack=None, changed_at=None):
        changed_at = max((value for value in (changed_at, stack_time.get(stack)) if value), default=None)
        found[arn] = TagRecord(observed_at=now, arn=arn, source=source, owner_evidence=evidence, stack=stack,
                               tags=_aigp_tags(tags), changed_at=changed_at)

    stages = set(stage_stack_names(config))
    for name, stack in stacks.items():
        add(stack["StackId"], "cloudformation", f"stack {name}", {item["Key"]: item["Value"] for item in
                                                                   stack.get("Tags") or ()}, stack=name)
        if stack.get("StackStatus") == "REVIEW_IN_PROGRESS":
            # Report-only: a new stack under its first change set has no tags yet; they come with the change set
            # (host.py plan_tags) when it executes (np-agent-registry, 15 Nov).
            found[stack["StackId"]] = found[stack["StackId"]].model_copy(update={
                "report_only": True, "owner_evidence": f"new stack {name} under review (tags arrive with its change set)"})
        if name in stages:
            # Report-only: the hook-up flow's CreateChangeSet sets no stack tags (its kit resources carry their own).
            found[stack["StackId"]] = found[stack["StackId"]].model_copy(update={
                "report_only": True, "owner_evidence": f"hook-up stage stack {name} (the flow sets no stack tags yet)"})
    for page in clients("resourcegroupstaggingapi").get_paginator("get_resources").paginate():
        for item in page["ResourceTagMappingList"]:
            tags = {tag["Key"]: tag["Value"] for tag in item.get("Tags") or ()}
            stack = tags.get("aws:cloudformation:stack-name")
            if item["ResourceARN"] in found:
                continue
            if stack in stacks:
                add(item["ResourceARN"], "tagging-api", f"stack {stack}", tags, stack=stack)
            elif tags.get("aigp:environment") == environment:
                add(item["ResourceARN"], "tagging-api", f"tag aigp:environment={environment}", tags, stack=stack)
    prefixes += tuple(f"{prefix}-" for prefix in kit_prefixes(config))  # the kit's roles: <ResourcePrefix>-*
    iam = clients("iam")
    for page in iam.get_paginator("list_roles").paginate():
        for role in page["Roles"]:
            prefix = next((prefix for prefix in prefixes if role["RoleName"].startswith(prefix)), None)
            if prefix is None:
                continue
            tags = {tag["Key"]: tag["Value"] for tag in iam.list_role_tags(RoleName=role["RoleName"])["Tags"]}
            stack = tags.get("aws:cloudformation:stack-name")
            add(role["Arn"], "iam", f"role prefix {prefix}", tags, stack=stack if stack in stacks else None,
                changed_at=_aware(role.get("CreateDate")))
    # Only creations that can block are looked up: since enforced_from, within the lookback.
    start = max(enforced, now - timedelta(hours=check["lookback_hours"]))
    paginator = clients("cloudtrail").get_paginator("lookup_events")
    pages = paginator.paginate(LookupAttributes=[{"AttributeKey": "ReadOnly", "AttributeValue": "false"}],
                               StartTime=start, EndTime=now,
                               PaginationConfig={"MaxItems": 50 * check["max_cloudtrail_pages"]}) if start < now else ()
    for page in pages:
        for event in page["Events"]:
            name = event["EventName"]
            if not name.startswith("Create") or name in check["ignore_events"]:
                continue
            identity = json.loads(event["CloudTrailEvent"]).get("userIdentity") or {}
            issuer = ((identity.get("sessionContext") or {}).get("sessionIssuer") or {}).get("userName", "")
            if not issuer.startswith(prefixes):
                continue
            for resource in event.get("Resources") or ():
                ref = resource.get("ResourceName") or ""
                if not ref.startswith("arn:") or ref in found:
                    continue
                untaggable = next((rule["reason"] for rule in check.get("not_taggable_by_api", ())
                                   if fnmatch.fnmatchcase(ref, rule["arn_glob"])), None)
                if untaggable:  # report-only with its reason, not a tag gap
                    found[ref] = TagRecord(observed_at=now, arn=ref, source="cloudtrail", not_taggable=untaggable,
                                           owner_evidence=f"CloudTrail {name} by {issuer} ({event['EventId']})",
                                           changed_at=_aware(event["EventTime"]))
                    continue
                # Report-only: an event names the resources it used too, and the resource may be gone since.
                # What blocks is read from AWS itself: the stacks, the tagging API and IAM above.
                found[ref] = TagRecord(
                    observed_at=now, arn=ref, source="cloudtrail",
                    owner_evidence=f"CloudTrail {name} by {issuer} ({event['EventId']}) names it; the tagging API "
                                   "has no tags for it (untagged, deleted since, or only used by that call)",
                    changed_at=_aware(event["EventTime"]))
    return found


def tag_gaps(state: LiveState, policy: dict | None = None) -> list[tuple[TagRecord, tuple[str, ...], bool]]:
    """Each recorded resource with a gap against the tag policy as it is now: (record, missing, blocking). Blocking:
    changed at or after enforced_from, not report-only and not CloudTrail evidence. Read here, never at refresh."""
    policy = policy or tag_policy()
    enforced = _aware(policy["live_check"]["enforced_from"])
    gaps = []
    for item in sorted(state.tags.values(), key=lambda item: item.arn):
        missing = () if item.not_taggable else missing_tags(item.tags, policy, arn=item.arn)
        if missing:
            gaps.append((item, missing, not item.report_only and item.source != "cloudtrail"
                         and item.changed_at is not None and item.changed_at >= enforced))
    return gaps


def tag_refusals(state: LiveState, now: datetime, max_age: timedelta = DEFAULT_MAX_AGE,
                 policy: dict | None = None) -> list[str]:
    """Why no live wave may start: a tag inventory missing or older than ``max_age``, or an AIGP resource created or
    changed since the policy's enforced_from without the required tags (older gaps: ``tag_warnings``)."""
    if state.tag_inventory_at is None or now - state.tag_inventory_at > max_age:
        return [f"the tag inventory of {state.environment} is missing or older than {max_age}; "
                f"run live_state.py refresh --environment {state.environment}"]
    return [f"{item.arn} lacks {', '.join(missing)} (changed {item.changed_at.isoformat()}; {item.owner_evidence})"
            for item, missing, blocking in tag_gaps(state, policy) if blocking]


def tag_warnings(state: LiveState, policy: dict | None = None) -> list[str]:
    """Report-only: tag gaps of resources that last changed before enforced_from (or when AWS does not say)."""
    return [f"{item.arn} lacks {', '.join(missing)} ({item.owner_evidence}); report-only"
            for item, missing, blocking in tag_gaps(state, policy) if not blocking] + [
            f"{item.arn} is not taggable by the API ({item.not_taggable}); report-only"
            for item in sorted(state.tags.values(), key=lambda item: item.arn) if item.not_taggable]


def kit_prefixes(config: dict) -> tuple[str, ...]:
    """Every kit ResourcePrefix the environment's use-case key steps bind (Dev/Test/ProdResourcePrefix)."""
    return tuple(sorted({value for step in config.get("stack_steps", {}).values()
                         if step["template"] == USE_CASE_KEY_TEMPLATE
                         for key, value in step.get("parameters", {}).items() if key.endswith("ResourcePrefix")}))


def outside_stack_inventory(clients: Callable[[str], Any], config: dict, now: datetime, *, pool_id: str | None,
                            state: dict[str, dict], stacks: dict[str, dict],
                            policy: dict | None = None) -> dict[str, OutsideStackRecord]:
    """The teardown inventory: every instance of each outside_stacks class of the tag policy, read-only. Shared
    pool objects are only listed (users by the class's email glob, the added group and its members); no pool
    setting is read beyond that. ``state`` holds the register collections refresh just rebuilt (images, kms_keys)."""
    policy = policy or tag_policy()
    environment = config["environment"]
    found: dict[str, OutsideStackRecord] = {}

    def add(item, ref, **detail):
        found[f"{item['id']}|{ref}"] = OutsideStackRecord(
            observed_at=now, item_class=item["id"], ref=ref, owner=item["owner"], created_by=item["created_by"],
            teardown=item["teardown"], how=item["how"], detail=detail)

    for item in policy["outside_stacks"]:
        discover = item["discover"]
        kind = discover["kind"]
        if kind in {"cognito-users", "cognito-group"} and pool_id is None:
            continue  # no shared pool in this environment
        if kind == "cognito-users":
            pattern = discover["email_glob"].format(environment=environment)
            for page in clients("cognito-idp").get_paginator("list_users").paginate(UserPoolId=pool_id):
                for user in page["Users"]:
                    email = next((a["Value"] for a in user.get("Attributes") or () if a["Name"] == "email"), "")
                    if fnmatch.fnmatchcase(email, pattern):
                        add(item, f"{pool_id}/{user['Username']}", status=user.get("UserStatus"))
        elif kind == "cognito-group":
            cognito, group = clients("cognito-idp"), discover["group"]
            try:
                cognito.get_group(GroupName=group, UserPoolId=pool_id)
            except cognito.exceptions.ResourceNotFoundException:
                continue
            members = [user["Username"] for page in cognito.get_paginator("list_users_in_group").paginate(
                UserPoolId=pool_id, GroupName=group) for user in page["Users"]]
            add(item, f"{pool_id}/{group}", members=members)
        elif kind == "secrets":
            prefix = discover["name_prefix"].format(environment=environment)
            for page in clients("secretsmanager").get_paginator("list_secrets").paginate(
                    Filters=[{"Key": "name", "Values": [prefix]}]):
                for secret in page["SecretList"]:
                    if secret["Name"].startswith(prefix):
                        add(item, secret["ARN"])
        elif kind == "log-groups":
            logs = clients("logs")
            names = [prefix.format(environment=environment, kit_prefix=kit) for prefix in discover["prefixes"]
                     for kit in (kit_prefixes(config) if "{kit_prefix}" in prefix else ("",))]
            for prefix in dict.fromkeys(names):
                for page in logs.get_paginator("describe_log_groups").paginate(logGroupNamePrefix=prefix):
                    for group in page["logGroups"]:
                        arn = group["arn"].removesuffix(":*")
                        if not discover.get("stack_tagged_too") and \
                                "aws:cloudformation:stack-name" in logs.list_tags_for_resource(resourceArn=arn)["tags"]:
                            continue  # its stack owns it (a replaced, retained group keeps the stack tag)
                        add(item, arn, retention_days=group.get("retentionInDays"))
        elif kind == "register":
            for key, record in state.get(discover["collection"], {}).items():
                record = record if isinstance(record, dict) else record.model_dump(mode="json")
                if "key_states" in discover and record.get("key_state") not in discover["key_states"]:
                    continue
                if discover["collection"] == "kms_keys" and record.get("owner") != "aigp":
                    continue
                add(item, key)
        elif kind == "named":
            dynamodb = clients("dynamodb")
            for name in discover["names"]:
                try:
                    table = dynamodb.describe_table(TableName=name)["Table"]
                except dynamodb.exceptions.ResourceNotFoundException:
                    continue
                add(item, table["TableArn"])
        elif kind == "stage-stacks":
            for name in stage_stack_names(config):
                if name in stacks:
                    add(item, stacks[name]["StackId"], status=stacks[name]["StackStatus"])
        elif kind == "stack-buckets":
            for bucket, stack in sorted(state.get("buckets", {}).items()):
                add(item, f"arn:aws:s3:::{bucket}", stack=stack)
        elif kind != "with-stack":
            raise LiveStateError(f"the tag policy names an unknown outside_stacks discover kind {kind!r}")
    return found


def stage_stack_names(config: dict) -> list[str]:
    """The hook-up stage stacks of every use case the environment tears down ([teardown.use_cases])."""
    return [name for use_case in config.get("teardown", {}).get("use_cases", {})
            for name in stage_stacks(config, use_case).values()]


def _template_sha256(body: Any) -> str:
    raw = body.encode() if isinstance(body, str) else json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def stack_record(stack: dict, observed_at: datetime, *, template_sha256: str,
                 change_set_digest: str | None = None) -> StackRecord:
    """A DescribeStacks entry as a record (host.py stack-step and deploy, and refresh)."""
    parameters = {item["ParameterKey"]: item.get("ParameterValue", "") for item in stack.get("Parameters") or ()}
    return StackRecord(
        observed_at=observed_at, name=stack["StackName"], stack_id=stack["StackId"], status=stack["StackStatus"],
        template_sha256=template_sha256, outputs={item["OutputKey"]: item["OutputValue"]
                                                  for item in stack.get("Outputs") or ()},
        parameters=parameters, parameters_digest=digest(parameters), change_set_digest=change_set_digest,
        source_revision=parameters.get("SourceRevision"),
        last_updated=str(stack.get("LastUpdatedTime") or stack.get("CreationTime") or "") or None)


def attempt_receipt(dynamodb, tables: list[str], body: dict) -> dict | None:
    """The flow's attempt receipt (hookup_flow.receipt_ref) from the hook-up stack's table; None before any step wrote it."""
    ref = f"hookup-receipt:{body['use_case_ref']}:{body['stage']}:{body['attempt_seq']}"
    for table in tables:  # the hook-up stack has one table (hookup-flow.yaml HookupTable)
        item = dynamodb.get_item(TableName=table, Key={"pk": {"S": "worker-documents"}, "sk": {"S": ref}},
                                 ConsistentRead=True).get("Item")
        if item:
            return json.loads(item["document"]["S"])["attributes"]
    return None


def pool_domain(config: dict) -> str:
    """The shared pool's hosted UI domain: the prefix of np.toml [identity] ExternalLoginOrigin
    (``<prefix>.auth.<Region>...``), or a custom domain whole."""
    host = re.sub(r"^https://", "", config["identity"]["ExternalLoginOrigin"]).split("/", 1)[0]
    return host.split(".auth.", 1)[0] if ".auth." in host else host


def resolve_do_not_delete(items: list[dict], pool_id: str) -> list[dict]:
    """The do-not-delete items with ``{pool_id}`` replaced: the committed file never names the pool by ID."""
    return json.loads(json.dumps(items).replace("{pool_id}", pool_id))


def identity_snapshot(config: dict) -> Path:
    """The environment's committed X-11 snapshot: [live_runner] identity_snapshot of its data file."""
    return ROOT / config["live_runner"]["identity_snapshot"]


def shared_pool(cognito, config: dict, now: datetime, *, snapshot: Path | None = None,
                do_not_delete: Path = DO_NOT_DELETE) -> SharedPoolRecord:
    """Find the shared pool by its hosted UI domain (a domain names exactly one pool), read it back, and check it is
    the pool the environment's committed X-11 snapshot captured; anything else fails closed."""
    snapshot = snapshot or identity_snapshot(config)
    if not snapshot.is_file():
        raise LiveStateError(f"no X-11 snapshot {snapshot.relative_to(ROOT)}; write it first: identity_snapshot.py "
                             f"snapshot --environment {config['environment']} (manual step 5.4)")
    domain = pool_domain(config)
    pool_id = (cognito.describe_user_pool_domain(Domain=domain).get("DomainDescription") or {}).get("UserPoolId")
    if not pool_id:
        raise LiveStateError(f"no Cognito user pool has the domain {domain} (np.toml [identity] ExternalLoginOrigin)")
    pool = cognito.describe_user_pool(UserPoolId=pool_id)["UserPool"]
    if domain not in {pool.get("Domain"), pool.get("CustomDomain")}:
        raise LiveStateError(f"pool {pool_id} does not report the domain {domain}; refusing to record it")
    captured = json.loads(snapshot.read_text(encoding="utf-8"))["pool_id"]
    if captured != pool_id:
        raise LiveStateError(f"the domain {domain} now names pool {pool_id}, the X-11 snapshot pool {captured}")
    listed = do_not_delete.read_bytes()
    return SharedPoolRecord(
        observed_at=now, selector=f"cognito-domain:{domain}", pool_id=pool_id, pool_arn=pool["Arn"],
        pool_name=pool["Name"], snapshot_sha256=hashlib.sha256(snapshot.read_bytes()).hexdigest(),
        do_not_delete_sha256=hashlib.sha256(listed).hexdigest(),
        do_not_delete=tuple(resolve_do_not_delete(json.loads(listed)["items"], pool_id)))


# --- versions: every version and pin AIGP depends on, read by refresh, reported with drift by ``versions`` ----------

# The Gateway control profiles refresh reads; np.toml [platform_from_outputs] names their IDs as "<stack>/<OutputKey>".
CONTROL_PROFILES = {"gateway-head": ("GatewayHeadEnvironmentId", "GatewayHeadProfileId"),
                    "gateway-overrides": ("GatewayOverridesEnvironmentId", "GatewayOverridesProfileId")}
DEPLOYMENTS_PAGE = 50  # ListDeployments maximum (control_bundle_outbox.DEPLOYMENTS_PAGE)
# The signed SDK release candidate `agentic_harness_testing.publication candidate` writes; batch {sdk_release}.
SDK_RELEASE = "build/packaging/harness"
SDK_CANDIDATE = f"{SDK_RELEASE}/publication/release-manifest.json"
APPROVED_DIGESTS = "approved-digests.json"  # under <receipts_dir>/<wave>/, one per live-batches/<wave>.toml


def approval_key(stack: str) -> str:
    """The approved-digests.json key of a stack ``host.py up`` plans: its step name, the stack name without the aigp-
    prefix (aigp-np-console -> np-console), as np.toml names its stack steps. Every command keys approvals by step."""
    return stack.removeprefix("aigp-")


def approval_line(step: str, digest: str) -> str:
    """The exact approved-digests.json line that approves ``digest`` for ``step``."""
    return json.dumps({step: digest})[1:-1]


LIVE_BATCHES = ROOT / "apps/console/infra/config/live-batches"
FORMAT_READERS = ROOT / "apps/console/infra/config/format-readers.yaml"
# T2.6: each registry's lifecycle row (create, update, delete, prune, max_age) lives in value-owners.yaml.
VALUE_OWNERS = ROOT / "apps/console/infra/config/value-owners.yaml"


def _output(config: dict, stacks: dict, setting: str) -> str | None:
    stack, _, key = (config.get("platform_from_outputs") or {}).get(setting, "").partition("/")
    return stacks[stack].outputs.get(key) if stack in stacks else None


def control_versions(client: Callable[[str], Any], config: dict, stacks: dict, now: datetime,
                     policy_owners: Callable[[str], tuple[int, Any]] | None = None) -> dict[str, dict]:
    """The deployed AppConfig Gateway head and overrides and the Gateway's policy engine with its policies (read-only;
    a stack or output not deployed yet records nothing)."""
    deployments: dict[str, AppConfigDeploymentRecord] = {}
    application = _output(config, stacks, "GatewayAppConfigApplicationId")
    for name, (environment_setting, profile_setting) in CONTROL_PROFILES.items():
        environment, profile = _output(config, stacks, environment_setting), _output(config, stacks, profile_setting)
        if not (application and environment and profile):
            continue
        appconfig = client("appconfig")
        items = appconfig.list_deployments(ApplicationId=application, EnvironmentId=environment,
                                           MaxResults=DEPLOYMENTS_PAGE).get("Items", ())
        done = [item for item in items if item["State"] == "COMPLETE" and item.get("ConfigurationProfileId") == profile]
        if not done:
            continue
        latest = max(done, key=lambda item: item["DeploymentNumber"])
        enforced = None
        if name == "gateway-head":
            content = appconfig.get_hosted_configuration_version(
                ApplicationId=application, ConfigurationProfileId=profile,
                VersionNumber=int(latest["ConfigurationVersion"]))["Content"].read()
            enforced = (json.loads(content).get("enforced") or {}).get("bundle_digest")
        deployments[name] = AppConfigDeploymentRecord(
            observed_at=now, application_id=application, environment_id=environment, profile_id=profile,
            deployment_number=latest["DeploymentNumber"], configuration_version=str(latest["ConfigurationVersion"]),
            enforced_bundle_digest=enforced)
    engines: dict[str, PolicyEngineRecord] = {}
    foundation = stacks.get((config.get("stacks") or {}).get("gateway_foundation", ""))
    gateway_id = foundation.outputs.get("GatewayId") if foundation else None
    if gateway_id:
        agentcore = client("bedrock-agentcore-control")
        engine = agentcore.get_gateway(gatewayIdentifier=gateway_id).get("policyEngineConfiguration") or {}
        policies, owners, owners_status, owners_detail = {}, None, None, "no Console owners route caller"
        console = stacks.get((config.get("stacks") or {}).get("console", ""))
        url = console.outputs.get("ConsoleUrl") if console else None
        if policy_owners and url:
            owners_status, body = policy_owners(url.rstrip("/"))
            owners = body.get("owners") if owners_status == 200 and isinstance(body, dict) else None
            owners_detail = "" if owners is not None else f"Console owners route answered {owners_status}: {body}"[:300]
        elif policy_owners:
            owners_detail = "no ConsoleUrl output"
        if engine.get("arn"):
            for page in agentcore.get_paginator("list_policies").paginate(policyEngineId=engine["arn"].rsplit("/", 1)[-1]):
                for item in page["policies"]:
                    definition = item.get("definition") or {}
                    policies[item["name"]] = PolicyRecord(
                        policy_id=item["policyId"], status=item["status"], enforcement_mode=item.get("enforcementMode"),
                        updated_at=item.get("updatedAt"), created_at=item.get("createdAt"),
                        status_reasons=tuple(item.get("statusReasons") or ()),
                        language="dogwood" if "policy" in definition else "cedar" if "cedar" in definition else None,
                        **({"owner": owners[item["name"]], "owner_source": "console"} if owners and item["name"] in owners
                           else {}))
        engines[gateway_id] = PolicyEngineRecord(observed_at=now, gateway_id=gateway_id, engine_arn=engine.get("arn"),
                                                 mode=engine.get("mode"), policies=policies,
                                                 owners_status=owners_status, owners_detail=owners_detail)
    return {"appconfig": deployments, "policy_engines": engines}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def use_case_snapshot(dynamodb, console: StackRecord, now: datetime) -> dict[str, UseCaseSnapshotRecord]:
    """The approved use-case records (ConsoleStateTable kind use_cases, read-only), by id with their versions."""
    table, records, kwargs = console.outputs.get("ConsoleStateTableName"), {}, {}
    while table:
        page = dynamodb.query(TableName=table, ConsistentRead=True, KeyConditionExpression="pk = :kind",
                              ExpressionAttributeValues={":kind": {"S": "use_cases"}}, **kwargs)
        for item in page.get("Items", ()):
            record = json.loads(item["document"]["S"])
            if record["status"] == "approved":
                case = record["use_case"]
                records[case["id"]] = UseCaseSnapshotRecord(
                    observed_at=now, use_case_ref=case["use_case_ref"], application_ref=case["application_ref"],
                    version=record["version"], kit_repository=case["kit"]["repository"], kit_commit=case["kit"]["commit"],
                    stage_service_role_arns=tuple(record.get("stage_service_role_arns", ())),
                    environment_grants=tuple(record["grants"].get("environment", ())))
        if "LastEvaluatedKey" not in page:
            break
        kwargs = {"ExclusiveStartKey": page["LastEvaluatedKey"]}
    return records


def local_pins(config: dict, now: datetime, root: Path = ROOT,
               records: dict[str, UseCaseSnapshotRecord] | None = None) -> dict[str, dict]:
    """The pins in local files: each kit's commit and manifest hub ref, the SDK candidate, the approved digests.
    A kit's commit is its approved record's (T8.5c, T8.17); np.toml's kit.commit only seeds seed-use-cases, so a
    use case without a record gets no pin (unknown), even when the registry was not read."""
    kits = {}
    for item in config.get("use_cases", ()):
        kit, record = item["kit"], (records or {}).get(item["id"])
        if record is None:
            continue
        checkout = kit.get("checkout") or kit.get("local_path") or f"build/kits/{item['id']}"
        manifest = root / checkout / kit["path"] / "manifest.yaml"
        ref = None
        if manifest.is_file():  # stdlib only (this file's rule): the one top-level scalar, not a YAML parse
            match = re.search(r"^control_bundle_ref:\s*[\"']?([^\"'\s#]+)", manifest.read_text(encoding="utf-8"), re.M)
            ref = match[1] if match else None
        kits[item["id"]] = KitPinRecord(observed_at=now, use_case_ref=item["use_case_ref"], repository=kit["repository"],
                                        commit=record.kit_commit, record_version=record.version, checkout=checkout,
                                        control_bundle_ref=ref,
                                        manifest_sha256=_sha256(manifest) if manifest.is_file() else None)
    candidates, candidate = {}, root / SDK_CANDIDATE
    if candidate.is_file():
        candidates["harness"] = SdkCandidateRecord(
            observed_at=now, path=SDK_CANDIDATE, manifest_sha256=_sha256(candidate),
            release_version=json.loads(candidate.read_text(encoding="utf-8"))["release_version"])
    approvals = {}
    receipts = (config.get("live_runner") or {}).get("receipts_dir")
    for wave in sorted(path.stem for path in LIVE_BATCHES.glob("*.toml")) if receipts else ():
        path = root / receipts / wave / APPROVED_DIGESTS
        if path.is_file():
            approvals[wave] = ApprovedDigestsRecord(observed_at=now, path=str(path.relative_to(root)), sha256=_sha256(path),
                                                    digests=json.loads(path.read_text(encoding="utf-8")))
    return {"kit_pins": kits, "sdk_candidates": candidates, "approved_digests": approvals}


def _git(run: Callable, cwd: Path, *argv: str) -> str | None:
    done = run(["git", *argv], cwd=cwd, capture_output=True, text=True, check=False)
    return done.stdout.strip() if done.returncode == 0 else None


def policy_digest(policy: Any) -> str:
    """sha256 of a policy document as canonical JSON, so a live read and the committed snapshot compare."""
    return hashlib.sha256(json.dumps(policy, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def snapshotted_key(key: KmsKeyRecord) -> bool:
    """The keys policy_snapshot.py writes: AIGP-owned, Enabled and mapped to a matrix row."""
    return (key.owner == "aigp" and key.key_state == "Enabled" and key.matrix_row != UNMAPPED
            and not key.matrix_row.startswith("external:"))


def policy_snapshot_rows(state: LiveState, path: Path) -> list[dict]:
    """The committed condition-bearing policies (np-policy-snapshot.json) against the live ones the register read:
    the boundary's default version and each snapshotted key's policy digest. A stale snapshot makes the preflight's
    simulations check yesterday's policies, so drift is a WARN with the refresh command."""
    if not path.exists():
        return [_row("policy-snapshot", "policy-snapshot", None, None, "unknown", f"WARN no {path.name}")]
    snapshot = json.loads(path.read_text(encoding="utf-8"))
    hint = f"WARN refresh it: {snapshot.get('refresh', 'policy_snapshot.py refresh')}"

    def row(name, recorded, live):
        drift = "unknown" if recorded is None or live is None else "no" if recorded == live else "yes"
        return _row(name, "policy-snapshot", recorded, live, drift, "" if drift == "no" else hint)

    rows = [row("policy-snapshot:boundary", (snapshot.get("boundary") or {}).get("version"), state.boundary_version)]
    live = {key.matrix_row: key.policy_sha256 for key in state.kms_keys.values() if snapshotted_key(key)}
    if not any(live.values()):  # a register refreshed before keys carried their digest: unknown, never drift
        live = {}
    recorded = {name: policy_digest(item["policy"]) for name, item in (snapshot.get("keys") or {}).items()
                if "policy" in item}
    for name in sorted(set(live) | set(recorded)):
        rows.append(row(f"policy-snapshot:key:{name}", recorded.get(name, "absent"),
                        live.get(name, "absent") if live else None))
    return rows


def registry_rows(state: LiveState, config: dict) -> list[dict]:
    """One AWS Agent Registry per CD stage, READY, tagged with its stage, all on one custom-metadata schema."""
    by_stage = {item.stage: item for item in state.registries.values() if item.stage}
    schemas = {item.schema_sha256 for item in state.registries.values()}
    try:
        stages = cd_stages(config)
    except (LiveStateError, KeyError):  # no hub in this config: check the registries the register holds
        stages = tuple(sorted(by_stage))
    rows = []
    for stage in stages:
        item = by_stage.get(stage)
        drift = "yes" if item is None or item.status != "READY" else \
            "unknown" if item.schema_sha256 is None else "yes" if len(schemas) > 1 else "no"
        rows.append(_row(f"registry:{stage}", "registry", item.status if item else None, "READY", drift,
                         f"{item.name}, schema {item.schema_sha256[:12] if item.schema_sha256 else 'unknown'}"
                         + (", stage registries differ in schema" if len(schemas) > 1 else "") if item else
                         "no registry tagged aigp:stage=" + stage))
    return rows


def _row(name: str, kind: str, version: Any, compared_to: Any = None, drift: str = "no", detail: str = "") -> dict:
    return {"name": name, "kind": kind, "version": version, "compared_to": compared_to, "drift": drift, "detail": detail}


def format_readers(path: Path = FORMAT_READERS) -> dict:
    import yaml  # only the versions command reads it; the register itself stays stdlib and pydantic

    return yaml.safe_load(path.read_text(encoding="utf-8"))["formats"]


def lifecycles(path: Path = VALUE_OWNERS) -> list[dict]:
    import yaml  # as format_readers: only the versions command reads it

    return yaml.safe_load(path.read_text(encoding="utf-8"))["registries"]


def max_age(text: str) -> timedelta | None:
    """A lifecycle max_age (value_owners.Lifecycle): ``<n>h``, ``<n>d`` or ``never`` (None)."""
    if text == "never":
        return None
    count, unit = re.fullmatch(r"([1-9][0-9]*)([hd])", text).groups()
    return timedelta(**{"hours" if unit == "h" else "days": int(count)})


def lifecycle_rows(registries: list[dict], *, root: Path, run: Callable, now: datetime) -> list[dict]:
    """Each tracked file a registry row ages (``files``, by its last commit) against the row's max_age: EXPIRED is
    drift, with the refresh and prune text; a file git cannot date is unknown. Reports only; nothing is deleted."""
    rows = []
    for item in registries:
        limit = max_age(item["max_age"])
        if limit is None or not item.get("files"):
            continue
        files = sorted(root.glob(item["files"]), key=lambda path: tuple(int(n) for n in re.findall(r"\d+", path.name)))
        for path in files[:-1] if item.get("versioned") else files:  # the highest version is the active one
            relative = str(path.relative_to(root))
            committed = _git(run, root, "log", "-1", "--format=%cI", "--", relative)
            name = f"lifecycle:{item['id']}:{relative}"
            if not committed:
                rows.append(_row(name, "lifecycle", None, item["max_age"], "unknown", "no commit date (not tracked?)"))
                continue
            age = now - datetime.fromisoformat(committed)
            expired = age > limit
            rows.append(_row(name, "lifecycle", committed, item["max_age"], "yes" if expired else "no",
                             f"EXPIRED {item['id']}: {age.days} days old; refresh: {item.get('refresh') or '-'}; "
                             f"prune: {item['prune']}" if expired else ""))
    return rows


def running_revision(state: LiveState, artifact: str | None) -> str | None:
    """The artifact's source revision, only while a Lambda runs its code (Console ``up`` records a component artifact
    before the roll that deploys it)."""
    if not artifact or not any(function.artifact == artifact for function in state.lambdas.values()):
        return None
    record = state.artifacts.get(artifact)
    return record.source_revision if record else None


def format_rows(state: LiveState, name: str, spec: dict, *, root: Path, run: Callable, head: str | None) -> list[dict]:
    """Readers before writers, the one rule ``versions`` and use_case_kit.require_kit_reader share: one row per reader
    of a format-readers.yaml format, drift when the writer changed the format (the last commit touching its paths, at
    the writer's running revision, else ``head``) after the reader's running revision; no revision is unknown."""
    writer = spec["writer"]
    writer_revision = running_revision(state, writer["artifact"]) if writer.get("artifact") else head
    changed = _git(run, root, "log", "-1", "--format=%H", writer_revision, "--", *writer["paths"]) \
        if writer_revision else None
    rows = []
    for reader in spec["readers"]:
        deployed = running_revision(state, reader.get("artifact"))
        label = reader.get("artifact") or reader.get("image")
        if not (changed and deployed):
            rows.append(_row(f"format:{name}->{label}", "format", deployed, changed, "unknown",
                             "no source revision of running code for the reader or the writer"))
            continue
        behind = run(["git", "merge-base", "--is-ancestor", changed, deployed], cwd=root, capture_output=True,
                     text=True, check=False).returncode != 0
        rows.append(_row(f"format:{name}->{label}", "format", deployed, changed, "yes" if behind else "no",
                         "the writer changed the format after the reader's revision" if behind else ""))
    return rows


def versions(state: LiveState, config: dict, *, root: Path = ROOT, main: str = "main", run: Callable | None = None,
             formats: dict | None = None, registries: list[dict] | None = None, now: datetime | None = None) -> dict:
    """Every tracked version and pin of the environment, each row with ``drift`` yes, no or unknown (fail closed: a
    revision the register does not hold is unknown, never no). Reads the register, local files and git only."""
    if run is None:
        import subprocess

        run = subprocess.run
    git = functools.partial(_git, run)
    head = git(root, "rev-parse", main)
    rows = []

    for name, function in sorted(state.lambdas.items()):  # main ahead of the deployed artifact's source revision
        record = state.artifacts.get(function.artifact) if function.artifact else None
        deployed = record.source_revision if record else None
        ahead = git(root, "rev-list", "--count", f"{deployed}..{main}") if deployed and head else None
        rows.append(_row(f"lambda:{name}", "lambda", deployed, head,
                         "unknown" if ahead is None else "yes" if int(ahead) else "no",
                         f"artifact {function.artifact or 'none'}" + (f", main is {ahead} commits ahead" if ahead else "")))
    try:
        scope = str(hub_value(config, "scope_ref"))
    except (LiveStateError, KeyError):
        scope = None
    published = state.bundle_heads.get(scope) if scope else None
    rows.append(_row(f"bundle-head:{scope}", "control", published.version if published else None,
                     drift="no" if published else "unknown", detail=published.bundle_digest if published else ""))

    def rules(ref: str, version: int) -> set:
        found = {item.control_rules_digest for item in state.signed_artifacts.values()
                 if item.control_bundle_ref == ref and item.control_rules_digest}
        if published and published.version == version and published.rules_digest:
            found.add(published.rules_digest)
        return found

    for use_case, pin in sorted(state.kit_pins.items()):
        checkout = git(root / pin.checkout, "rev-parse", "HEAD")
        rows.append(_row(f"kit-commit:{use_case}", "kit", pin.commit, checkout,
                         "unknown" if checkout is None else "no" if checkout == pin.commit else "yes",
                         f"sibling checkout {pin.checkout}"))
        kit_scope, _, kit_version = (pin.control_bundle_ref or "").partition("@")
        current = state.bundle_heads.get(kit_scope)
        if not kit_version.isdigit() or current is None:
            rows.append(_row(f"kit-hub:{use_case}", "kit", pin.control_bundle_ref, None, "unknown",
                             "no hub version in the kit manifest or no recorded head of its scope"))
            continue
        named, latest = rules(pin.control_bundle_ref, int(kit_version)), rules(f"{kit_scope}@{current.version}", current.version)
        same = int(kit_version) == current.version or (len(named) == 1 and named == latest)
        # T8.7: the limits leave the pin, so a head tighter than the image's copy is named here (the Gateway enforces it).
        image = max((item for item in state.signed_artifacts.values() if item.kind == "use-case-bundle"
                     and item.control_bundle_ref == pin.control_bundle_ref and item.model_request),
                    key=lambda item: item.recorded_at, default=None)
        tighter = sorted(name for name, value in (current.model_request or {}).items()
                         if image and name in image.model_request and value < image.model_request[name])
        rows.append(_row(f"kit-hub:{use_case}", "kit", pin.control_bundle_ref, f"{kit_scope}@{current.version}",
                         "yes" if tighter else "no" if same else "yes" if named and latest else "unknown",
                         f"the head's model request limits {tighter} are tighter than the kit image's: rebuild the "
                         "image on the head (use_case_kit.py use-case-bundle, then build_image)" if tighter else
                         "" if same else "the published head has other rules" if named and latest else
                         "the rules digest of one of the two versions is not recorded"))
    hub_file = ((config.get("np_acceptance") or {}).get("hub_file") or "")
    hub_number = re.search(r"-v(\d+)\.json$", hub_file)
    if hub_number and published and scope:  # np.toml's hub file against the published head (value owner hub-head-version)
        version = int(hub_number.group(1))
        named, latest = rules(f"{scope}@{version}", version), rules(f"{scope}@{published.version}", published.version)
        same = version == published.version or (len(named) == 1 and named == latest)
        rows.append(_row(f"hub-file:{scope}", "control", f"{scope}@{version}", f"{scope}@{published.version}",
                         "no" if same else "yes" if named and latest else "unknown",
                         "" if same else "the published head has other rules than np.toml's hub_file" if named and latest
                         else "a rules digest is not recorded: use_case_kit.py record-bundle-digests, then refresh"))
    for gateway, engine in sorted(state.policy_engines.items()):
        # The engine GetGateway names against the one the foundation stack deployed (its PolicyEngineArn output).
        foundation = state.stacks.get((config.get("stacks") or {}).get("gateway_foundation", ""))
        deployed = foundation.outputs.get("PolicyEngineArn") if foundation else None
        rows.append(_row(f"policy-engine:{gateway}", "policy", engine.engine_arn, deployed,
                         "unknown" if not (engine.engine_arn and deployed) else "no" if engine.engine_arn == deployed
                         else "yes", f"mode {engine.mode or '-'}" + ("" if deployed else ", no foundation PolicyEngineArn")))
        unknown = sorted(name for name, policy in engine.policies.items() if policy.owner_source == "unknown")
        rows.append(_row(f"policy-owners:{gateway}", "policy", engine.owners_status, 200,
                         "unknown" if unknown else "no",
                         f"{len(unknown)} owner(s) UNKNOWN: "
                         f"{engine.owners_detail or 'not in the Console policy sets'}; {', '.join(unknown)}"[:400]
                         if unknown else "owners from the Console policy sets"))
        owners: dict[str, collections.Counter] = {}
        for name, policy in sorted(engine.policies.items()):
            owners.setdefault(policy.owner, collections.Counter())[policy.status] += 1
            # A restored pause forbid is set LOG_ONLY on purpose (executor_routes: restore = LOG_ONLY, expiry past).
            restored = name.startswith("pause_") and policy.enforcement_mode == "LOG_ONLY"
            mismatch = not restored and \
                (engine.mode, policy.enforcement_mode) in {("ENFORCE", "LOG_ONLY"), ("LOG_ONLY", "ACTIVE")}
            stuck = policy.status == "CREATING" and policy.updated_at is not None and \
                state.refreshed_at is not None and state.refreshed_at - policy.updated_at > STUCK_CREATING
            failed = policy.status.endswith("_FAILED") or stuck
            rows.append(_row(f"policy:{name}", "policy", policy.enforcement_mode, engine.mode,
                             "yes" if mismatch or failed else "no",
                             f"WARN {policy.status}{' (stuck)' if stuck else ''}: {'; '.join(policy.status_reasons) or '-'}"
                             if failed else
                             f"{policy.status}, {policy.language or '-'}, {policy.owner} ({policy.owner_source}), "
                             f"updated {policy.updated_at.isoformat() if policy.updated_at else '-'}"))
        for owner, counts in sorted(owners.items()):
            rows.append(_row(f"policies:{gateway}:{owner}", "policy", sum(counts.values()),
                             detail=", ".join(f"{status} {count}" for status, count in sorted(counts.items()))))
    for name, deployment in sorted(state.appconfig.items()):
        compared = published.bundle_digest if name == "gateway-head" and published else None
        drift = "no" if name != "gateway-head" else "unknown" if not (compared and deployment.enforced_bundle_digest) \
            else "no" if compared == deployment.enforced_bundle_digest else "yes"
        rows.append(_row(f"appconfig:{name}", "appconfig", deployment.configuration_version, compared, drift,
                         f"deployment {deployment.deployment_number}, enforces {deployment.enforced_bundle_digest or '-'}"
                         if name == "gateway-head" else f"deployment {deployment.deployment_number}"))
    for name, candidate in sorted(state.sdk_candidates.items()):
        rows.append(_row(f"sdk-candidate:{name}", "sdk", candidate.release_version, detail=candidate.manifest_sha256))
    for wave, approved in sorted(state.approved_digests.items()):
        for step, value in sorted(approved.digests.items()):
            rows.append(_row(f"approved:{wave}:{step}", "change-set", value, detail=approved.path))
    for name, spec in sorted((format_readers() if formats is None else formats).items()):  # readers before writers
        rows += format_rows(state, name, spec, root=root, run=run, head=head)
    rows += policy_snapshot_rows(state, root / f"apps/console/infra/config/{state.environment}-policy-snapshot.json")
    rows += registry_rows(state, config)
    rows += lifecycle_rows(lifecycles() if registries is None else registries, root=root, run=run,
                           now=now or datetime.now(UTC))
    return {"environment": state.environment, "main": head, "refreshed_at": state.refreshed_at and
            state.refreshed_at.isoformat(), "rows": rows, "drift": [row["name"] for row in rows if row["drift"] == "yes"]}


def versions_text(report: dict) -> str:
    """The short text view: one line per row, drift first."""
    order = {"yes": 0, "unknown": 1, "no": 2}
    lines = [f"versions {report['environment']} (main {str(report['main'])[:12]}, refreshed {report['refreshed_at']})"]
    for row in sorted(report["rows"], key=lambda row: (order[row["drift"]], row["name"])):
        lines.append(f"{row['drift']:<8} {row['name']:<48} {str(row['version'])[:24]:<24} "
                     f"{str(row['compared_to'] or '')[:24]:<24} {row['detail']}")
    return "\n".join(lines) + "\n"


DATA_EVENTS_TEMPLATE = "apps/console/infra/templates/agentcore-data-events.yaml"
OBSERVABILITY_SOURCES = ("transaction-search", "invocation-logging", "data-events")


def observability_sources(client: Callable[[str], Any], config: dict, stacks: dict[str, StackRecord],
                          now: datetime) -> dict[str, ObservabilitySourceRecord]:
    """T-obs-1: Transaction Search (the segment destination and its indexing rules), Bedrock model invocation logging
    and the data-events trail's IsLogging, read-only. A failed read is ``unknown`` with the AWS error as the cause."""
    from botocore.exceptions import ClientError

    def read(name, call):
        try:
            state, cause, facts = call()
        except ClientError as error:
            return name, ObservabilitySourceRecord(observed_at=now, state="unknown", cause=str(error))
        return name, ObservabilitySourceRecord(observed_at=now, state=state, cause=cause, facts=facts)

    def transaction_search():
        xray = client("xray")
        destination = xray.get_trace_segment_destination()
        rules = {rule["Name"]: (rule.get("Rule") or {}).get("Probabilistic", {}).get("DesiredSamplingPercentage")
                 for rule in xray.get_indexing_rules().get("IndexingRules") or ()}
        facts = {"destination": destination.get("Destination"), "status": destination.get("Status"),
                 "indexing_rules": rules}
        on = facts["destination"] == "CloudWatchLogs" and facts["status"] == "ACTIVE"
        return ("on", "", facts) if on else (
            "off", f"segment destination {facts['destination']} is {facts['status']}, not CloudWatchLogs ACTIVE", facts)

    def invocation_logging():
        logging = client("bedrock").get_model_invocation_logging_configuration().get("loggingConfig") or {}
        facts = {"log_group": (logging.get("cloudWatchConfig") or {}).get("logGroupName"),
                 "bucket": (logging.get("s3Config") or {}).get("bucketName"),
                 "text_data": logging.get("textDataDeliveryEnabled")}
        if not (facts["log_group"] or facts["bucket"]):
            return "off", "no model invocation logging configuration in this Region", facts
        return "on", "", facts

    def data_events():
        names = [step["stack"] for step in config.get("stack_steps", {}).values()
                 if step.get("template") == DATA_EVENTS_TEMPLATE]
        trail = next((stacks[name].outputs.get("TrailArn") for name in names if name in stacks), None)
        if not trail:
            return "off", f"no data-events trail: stack {', '.join(names) or '(no np.toml step)'} is not deployed", {}
        logging = bool(client("cloudtrail").get_trail_status(Name=trail).get("IsLogging"))
        return ("on" if logging else "off"), "" if logging else f"trail {trail} IsLogging is false", {"trail": trail}

    return dict(read(name, call) for name, call in zip(OBSERVABILITY_SOURCES, (
        transaction_search, invocation_logging, data_events), strict=True))


def refresh(register: Register, session, config: dict, *, client_config=None,
            policy_owners: Callable[[str], tuple[int, Any]] | None = None) -> LiveState:
    """Rebuild every AWS-readable record of the environment from AWS (read-only) and write it atomically."""
    from botocore.exceptions import ClientError

    if client_config is None:
        from agentic_harness.shared.aws import RetryMode, sdk_config

        client_config = sdk_config(connect_timeout=5, read_timeout=30, mode=RetryMode.STANDARD, total_max_attempts=3)
    ownership = config["kms_inventory"]  # which keys AIGP owns; without it no key could block (fail closed)
    session.events.register("before-call", _refuse_writes)
    clients: dict[str, Any] = {}

    def client(name):
        clients.setdefault(name, session.client(name, config=client_config))
        return clients[name]

    previous, now = register.load(), register.clock()
    found: dict[str, dict] = {name: {} for name in ("stacks", "lambdas", "artifacts", "images", "cognito",
                                                     "kms_keys", "hookup_attempts", "ssm_parameters", "shared_identity",
                                                     "registries", "observability")}
    if "identity" in config:  # an environment that signs in through the shared pool
        found["shared_identity"]["pool"] = shared_pool(client("cognito-idp"), config, now)
    cfn = client("cloudformation")
    described: dict[str, dict] = {}  # DescribeStacks entries by name, for the tag and teardown inventories
    buckets: dict[str, str] = {}  # every S3 bucket the environment's stacks hold -> its stack (teardown inventory)
    tagged = bool(config.get("environment"))  # the tag inventory needs the aigp:environment value
    for name in [*environment_stacks(config), *(stage_stack_names(config) if tagged else ())]:
        try:
            (stack,) = cfn.describe_stacks(StackName=name)["Stacks"]
        except ClientError as error:  # a stack the batch has not made yet is simply absent
            if "does not exist" in str(error):
                continue
            raise
        described[name] = stack
        if name not in environment_stacks(config):
            continue  # a hook-up stage stack: only the inventories read it
        old = previous.stacks.get(name)
        record = stack_record(stack, now, template_sha256="0" * 64)
        if old is not None and (old.stack_id, old.last_updated) == (record.stack_id, record.last_updated):
            # Unchanged since a tool recorded it: keep the deployed template digest and Changes digest it recorded.
            record = record.model_copy(update={"template_sha256": old.template_sha256,
                                               "change_set_digest": old.change_set_digest})
        else:
            body = cfn.get_template(StackName=name, TemplateStage="Original")["TemplateBody"]
            record = record.model_copy(update={"template_sha256": _template_sha256(body)})
        found["stacks"][name] = record
        parameters = record.parameters
        match = re.fullmatch(r"lambda/([a-f0-9]{64})\.zip", parameters.get("LambdaArtifactKey", ""))
        if match and parameters.get("LambdaArtifactVersion"):
            known = previous.artifacts.get(CONSOLE_ARTIFACT)  # only deploy knows the bundle revision; keep it
            found["artifacts"][CONSOLE_ARTIFACT] = ArtifactRecord(
                observed_at=now, bucket=parameters["LambdaArtifactBucket"], key=parameters["LambdaArtifactKey"],
                version_id=parameters["LambdaArtifactVersion"], sha256=match[1],
                source_revision=known.source_revision if known and (known.key, known.version_id) == (
                    parameters["LambdaArtifactKey"], parameters["LambdaArtifactVersion"]) else None)
        resources = [item for page in cfn.get_paginator("list_stack_resources").paginate(StackName=name)
                     for item in page["StackResourceSummaries"] if item.get("PhysicalResourceId")]
        for item in resources:
            kind, logical, physical = item["ResourceType"], item["LogicalResourceId"], item["PhysicalResourceId"]
            if kind == "AWS::Lambda::Function":
                function = client("lambda").get_function_configuration(FunctionName=physical)
                found["lambdas"][function["FunctionName"]] = {
                    "observed_at": now, "function_arn": function["FunctionArn"], "stack": name,
                    "logical_id": logical, "code_sha256": function["CodeSha256"]}
            elif kind == "AWS::SSM::Parameter":
                found["ssm_parameters"][physical] = name
            elif kind == "AWS::S3::Bucket":
                buckets[physical] = name
            elif kind == "AWS::KMS::Key":
                key = client("kms").describe_key(KeyId=physical)["KeyMetadata"]
                found["kms_keys"][key["Arn"]] = KmsKeyRecord(
                    observed_at=now, arn=key["Arn"], stack=name, logical_id=logical,
                    purpose=key.get("Description") or logical, matrix_row=matrix_row(logical),
                    key_state=key.get("KeyState", "unknown"), state_source="describe-key" if "KeyState" in key else "none")
            elif kind == "AWS::AgentRegistry::Registry":  # the physical ID is the registry ARN
                registries = client("agent-registry-control")
                registry = registries.get_registry(registryId=physical)
                schema = (registry.get("customMetadataSchemaConfiguration") or {}).get("defaultSchema")
                tags = registries.list_tags_for_resource(resourceArn=registry["registryArn"]).get("tags") or {}
                found["registries"][registry["registryArn"]] = RegistryRecord(
                    observed_at=now, registry_id=registry["registryId"], registry_arn=registry["registryArn"],
                    name=registry["name"], status=registry["status"], stack=name, logical_id=logical,
                    stage=tags.get("aigp:stage"),
                    schema_sha256=hashlib.sha256(schema.encode()).hexdigest() if schema else None)
            elif kind in {"AWS::Cognito::UserPoolClient", "AWS::Cognito::UserPoolGroup",
                          "AWS::Cognito::UserPoolResourceServer"}:
                found["cognito"][f"{name}/{logical}"] = CognitoRecord(
                    observed_at=now, kind={"AWS::Cognito::UserPoolClient": "client", "AWS::Cognito::UserPoolGroup":
                                           "group"}.get(kind, "resource-server"),
                    physical_id=physical, stack=name, logical_id=logical)
            elif kind == "AWS::ECR::Repository":
                (repository,) = client("ecr").describe_repositories(repositoryNames=[physical])["repositories"]
                for page in client("ecr").get_paginator("describe_images").paginate(repositoryName=physical):
                    for image in page["imageDetails"]:
                        for tag in image.get("imageTags") or ():
                            found["images"][f"{physical}:{tag}"] = ImageRecord(
                                observed_at=now, repository=physical, repository_arn=repository["repositoryArn"],
                                repository_uri=repository["repositoryUri"], tag=tag, digest=image["imageDigest"],
                                pushed_at=image["imagePushedAt"])
            elif kind == "AWS::StepFunctions::StateMachine":
                states = client("stepfunctions")
                tables = [item["PhysicalResourceId"] for item in resources if item["ResourceType"] == "AWS::DynamoDB::Table"]
                for page in states.get_paginator("list_executions").paginate(stateMachineArn=physical):
                    for execution in page["executions"]:
                        body = json.loads(states.describe_execution(executionArn=execution["executionArn"]).get(
                            "input") or "{}")
                        if not {"use_case_ref", "stage", "attempt_seq"} <= set(body):
                            continue
                        ref = f"hookup:{body['use_case_ref']}:{body['stage']}:{body['attempt_seq']}"
                        found["hookup_attempts"][ref] = HookupAttemptRecord(
                            observed_at=now, hookup_ref=ref, use_case_ref=body["use_case_ref"], stage=body["stage"],
                            attempt_seq=body["attempt_seq"], kit_digest=body.get("kit_digest"),
                            execution_arn=execution["executionArn"], status=execution["status"],
                            receipt=attempt_receipt(client("dynamodb"), tables, body))
    artifacts = found["artifacts"]
    console = previous.artifacts.get(CONSOLE_ARTIFACT)
    stack_name = (config.get("stacks") or {}).get("console", "")
    ran = {item["code_sha256"] for item in found["lambdas"].values() if item["stack"] == stack_name}
    if console is not None and ran == {hex_to_code_sha256(console.sha256)}:
        # S25: a Console code roll (host.py roll-artifact) moved the code, not the stack's LambdaArtifactKey, so the
        # Console functions running its zip keep its record; the next `up` sets the parameter to it again.
        artifacts[CONSOLE_ARTIFACT] = console
    for name, record in previous.artifacts.items():
        # Only their writers record these: approved-configuration the pin (wiring_preflight control-delivery checks it
        # against AppConfig), Console `up` the component Lambda artifacts (DR24 A6) a roll may not have deployed yet.
        if name != CONSOLE_ARTIFACT:
            artifacts.setdefault(name, record)
    for record in found["lambdas"].values():
        record["artifact"] = next((name for name, item in artifacts.items()
                                   if hex_to_code_sha256(item.sha256) == record["code_sha256"]), None)
    heads: dict[str, BundleHeadRecord] = {}
    console = found["stacks"].get((config.get("stacks") or {}).get("console", ""))
    if console is not None and console.outputs.get("ConsoleStateTableName"):
        # The hub head as the table holds it (read-only; use_case_kit publish records the verified one the same way).
        scope = str(hub_value(config, "scope_ref"))
        item = client("dynamodb").get_item(TableName=console.outputs["ConsoleStateTableName"], ConsistentRead=True,
                                           Key={"pk": {"S": HEAD_KIND}, "sk": {"S": scope}}).get("Item")
        if item:
            head = json.loads(item["document"]["S"])
            heads[scope] = BundleHeadRecord(observed_at=now, scope_ref=scope, version=head["version"],
                                            bundle_ref=head["bundle_ref"], bundle_digest=head["bundle_digest"])
    found["use_cases"] = use_case_snapshot(client("dynamodb"), console, now) if console is not None else {}
    found.update(control_versions(client, config, found["stacks"], now, policy_owners),
                 **local_pins(config, now, records=found["use_cases"]))
    found["kms_keys"] = key_inventory(client("kms"), client("cloudtrail"), found["kms_keys"], now, ownership)
    for arn, key in found["kms_keys"].items():  # the keys policy_snapshot.py snapshots (same filter)
        if snapshotted_key(key):
            policy = json.loads(client("kms").get_key_policy(KeyId=arn, PolicyName="default")["Policy"])
            found["kms_keys"][arn] = key.model_copy(update={"policy_sha256": policy_digest(policy)})
    found["observability"] = observability_sources(client, config, found["stacks"], now)
    bootstrap = found["stacks"].get((config.get("stacks") or {}).get("bootstrap", ""))
    boundary_arn = bootstrap.outputs.get("BoundaryArn") if bootstrap else None
    boundary_version = (client("iam").get_policy(PolicyArn=boundary_arn)["Policy"]["DefaultVersionId"]
                        if boundary_arn else None)
    if tagged:
        found["tags"] = tag_inventory(client, config, now, described)
        pool = found["shared_identity"].get("pool")
        found["outside_stacks"] = outside_stack_inventory(client, config, now, pool_id=pool.pool_id if pool else None,
                                                          state={**found, "buckets": buckets}, stacks=described)
    identity = client("sts").get_caller_identity()

    def change(data):
        for name, records in found.items():
            data[name] = {key: item if isinstance(item, dict | str) else item.model_dump(mode="json")
                          for key, item in records.items()}
        # Requested attempts the flow has not started yet stay until an execution confirms or replaces them.
        for ref, attempt in previous.hookup_attempts.items():
            data["hookup_attempts"].setdefault(ref, attempt.model_dump(mode="json"))
            kept = data["hookup_attempts"][ref]
            kept["request"] = kept.get("request") or attempt.request  # its writer recorded it; AWS does not hold it
            learning = (attempt.receipt or {}).get("learning")  # hookup_learning.py wrote it; the table has none
            if learning is not None:
                kept["receipt"] = {**(kept.get("receipt") or {}), "learning": learning}
        data.setdefault("bundle_heads", {}).update({scope: head.model_dump(mode="json") for scope, head in heads.items()})
        data.update(account=identity["Account"], region=session.region_name, refreshed_at=now.isoformat(),
                    kms_inventory_at=now.isoformat(), boundary_version=boundary_version)
        if tagged:
            data["tag_inventory_at"] = now.isoformat()

    return register.update(change)


def refresh_as_caller(register: Register, session, config: dict) -> LiveState:
    """``refresh`` as the caller's own role, only the environment's live-check role in its account (never Admin)."""
    from agentic_harness.shared.aws import sdk_config

    role = config["live_runner"]["live_check_role"]
    identity = session.client("sts", config=sdk_config(connect_timeout=5, read_timeout=30)).get_caller_identity()
    if f":assumed-role/{role}/" not in identity["Arn"] or identity["Account"] != config["account"]:
        raise LiveStateError(f"refresh runs only as {role} in {config['account']}, not {identity['Arn']}")
    try:
        return refresh(register, session, config, policy_owners=console_policy_owners(config))
    finally:  # the guard covers the refresh only: aigp up/promote write later with this same session
        session.events.unregister("before-call", _refuse_writes)


def console_policy_owners(config: dict) -> Callable[[str], tuple[int, Any]] | None:
    """GET /v1/control/policies/owners as the controller test user (np_acceptance's Console client and sign-in); a
    failed sign-in answers status 0 with its reason, so refresh labels the owners name-prefix, never silently."""
    users = (config.get("np_acceptance") or {}).get("users") or {}
    if "controller" not in users:
        return None

    def call(url: str) -> tuple[int, Any]:
        try:
            spec = importlib.util.spec_from_file_location("aigp_np_acceptance", Path(__file__).with_name("np_acceptance.py"))
            acceptance = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = acceptance
            spec.loader.exec_module(acceptance)
            status, body, _ = acceptance.Console(url, acceptance.Tokens(users, url)).call(
                "controller", "GET", "/v1/control/policies/owners")
            return status, body
        except Exception as error:  # noqa: BLE001 - reported verbatim as the owners_detail, never swallowed
            return 0, f"{type(error).__name__}: {error}"
    return call


# --- command line ---------------------------------------------------------------------------------------

def environment_config(environment: str) -> dict:
    """One environment's data with its per-use-case values derived from [[use_cases]] (use_cases.py)."""
    spec = importlib.util.spec_from_file_location("aigp_console_use_cases", Path(__file__).with_name("use_cases.py"))
    use_cases = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = use_cases
    spec.loader.exec_module(use_cases)
    return use_cases.derive(environments().load(environment))


# --- snapshot: a redacted register copy, test input only (T2.3) ------------------------------------------------
SNAPSHOT = ROOT / "apps/console/api/tests/fixtures/np-register-snapshot.json"
_EMAIL = re.compile(r"([A-Za-z0-9._%+-]+?)(?:@|%40)[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
_PLACEHOLDER_EMAIL = re.compile(r"user-\d+@example\.com")
_EMAIL_DOMAIN = re.compile(r"(?:@|%40)[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")  # any local part
_SESSION = re.compile(r"(:assumed-role/[\w+=,.@-]+/)([\w+=,.@-]+)")
_ARN_ACCOUNT = re.compile(r"(arn:aws[a-z-]*:[a-z0-9-]*:[a-z0-9-]*:)(\d{12})(?=:)")
_TOOL_SESSIONS = re.compile(r"^(AWS|aigp-|botocore-session-)")  # sessions AIGP or AWS name, never a person's
# Fields that hold a person whatever the value's form (an email, a Cognito username or sub, a display name). Any
# other ``*_by`` field (created_by is free text: "owner script ...") counts only when its value is one token.
_ACTOR_FIELDS = frozenset({"prepared_by", "approved_by", "decided_by", "requested_by", "reviewed_by", "rejected_by",
                           "revoked_by", "submitted_by", "updated_by", "actor", "approver", "preparer", "requester",
                           "reviewer", "username", "user_email", "email"})


def _actors(node) -> set[str]:
    """The person identifiers in actor fields anywhere in the register's JSON form (not ARNs, not tool names)."""
    found = set()
    if isinstance(node, dict):
        for key, value in node.items():
            if (isinstance(value, str) and value and not value.startswith("arn:") and not _TOOL_SESSIONS.match(value)
                    and (key in _ACTOR_FIELDS or (key.endswith("_by") and " " not in value))):
                found.add(value)
            found |= _actors(value)
    elif isinstance(node, list):
        for value in node:
            found |= _actors(value)
    return found


def snapshot_kit_commit(use_case_id: str, snapshot: Path = SNAPSHOT) -> str:
    """The kit pin of a use case's approved record as the committed snapshot recorded it, for readers with no AWS
    (value_owners.roots, use_case_kit init; tools/land.sh reads the same key). No record there refuses (T8.5c)."""
    record = json.loads(snapshot.read_text(encoding="utf-8")).get("use_cases", {}).get(use_case_id)
    if record is None:
        raise Missing(f"the register snapshot has no approved {use_case_id} record: approve it, then live_state.py "
                      "refresh and snapshot --environment np")
    return record["kit_commit"]


def redacted(data: dict, accounts: set[str]) -> dict:
    """The register's JSON form with no person in it (owner rule), field-agnostic: each email (``@`` or ``%40``)
    becomes user-<n>@example.com, and each person's identifier (an email's local part, a human session name, an actor
    field's value) person-<n> wherever it appears; an ARN's account outside ``accounts`` (np.toml's) becomes the first
    of them. Deterministic and distinct per person, so a re-recording diffs cleanly and distinct actors stay distinct."""
    text = json.dumps(data, sort_keys=True)
    emails = sorted({match[0] for match in _EMAIL.finditer(text)})
    people = {match[1].split("+")[0] for match in _EMAIL.finditer(text)}
    people |= {match[2].split("-")[0] for match in _SESSION.finditer(text) if not _TOOL_SESSIONS.match(match[2])}
    actors = _actors(data)
    placeholders = {email: f"user-{index}@example.com" for index, email in enumerate(emails, 1)}
    text = _EMAIL.sub(lambda match: placeholders[match[0]], text)  # one pass: no email rewrites part of another
    text = _SESSION.sub(lambda match: match[0] if _TOOL_SESSIONS.match(match[2]) else match[1] + "person", text)
    people |= {actor for actor in actors if not _EMAIL.search(actor)}  # an email actor is already user-<n>
    for index, person in enumerate(sorted(people, key=lambda person: (-len(person), person)), 1):
        text = re.sub(rf"(?<![A-Za-z0-9]){re.escape(person)}(?![A-Za-z0-9])", f"person-{index}", text)
    fixture = sorted(accounts)[0]
    text = _ARN_ACCOUNT.sub(lambda match: match[0] if match[2] in accounts else match[1] + fixture, text)
    return json.loads(text)


def unredacted(data: dict) -> list[str]:
    """The email domains (``@`` or ``%40``, any local part) left once the user-<n>@example.com placeholders go."""
    text = _PLACEHOLDER_EMAIL.sub("", json.dumps(data, sort_keys=True, ensure_ascii=False))
    return _EMAIL_DOMAIN.findall(text)


def snapshot(register: Register, config: dict, out: Path = SNAPSHOT) -> Path:
    """Write the redacted register (``redacted``) as the rehearsal's test input; the next recording replaces it. Keys
    another workload owns in the shared account (``key_owner`` foreign) are not AIGP's input and stay out of it.
    Fails closed: if anything matching an email pattern survives redaction, nothing is written."""
    state = register.load()
    state = state.model_copy(update={"kms_keys": {arn: key for arn, key in state.kms_keys.items()
                                                  if key.owner != "foreign"}})
    data = redacted(state.model_dump(mode="json"), {config["account"]})
    if left := unredacted(data):
        raise LiveStateError(f"snapshot not written: {len(left)} email address(es) survived redaction")
    LiveState.model_validate(data)  # still a register the tools read
    out.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return out


def schema_text() -> str:
    return json.dumps(LiveState.model_json_schema(), indent=2, sort_keys=True) + "\n"


def main(argv=None, *, session_factory=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("schema", help="print the JSON Schema (the committed live-state.schema.json)")
    tags = commands.add_parser("stack-tags", help="print the tag policy's stack tags as a CloudFormation --tags file "
                                                  "(the first bootstrap in a new account: np-owner-bootstrap.md)")
    tags.add_argument("--environment", required=True)
    tags.add_argument("--capability", required=True)
    recording = commands.add_parser("snapshot", help="write the redacted register as the rehearsal's test input")
    recording.add_argument("--environment", required=True)
    recording.add_argument("--out", type=Path, default=SNAPSHOT)
    report = commands.add_parser("versions", help="every version and pin the environment depends on, with drift flags")
    report.add_argument("--environment", required=True)
    report.add_argument("--text", action="store_true", help="the short text view instead of JSON")
    for name in ("refresh", "discover-pool", "get", "require", "record-attempt"):
        command = commands.add_parser(name)
        command.add_argument("--environment", required=True)
        if name in {"get", "require"}:
            command.add_argument("path")
        if name == "require":
            command.add_argument("--max-age-hours", type=float, default=DEFAULT_MAX_AGE.total_seconds() / 3600)
        if name == "record-attempt":  # the Console's prepare answer (the browser hook-up script calls this)
            for flag in ("--hookup-ref", "--status"):
                command.add_argument(flag, required=True)
            command.add_argument("--execution-arn")
    args = parser.parse_args(argv)
    if args.command == "schema":
        print(schema_text(), end="")
        return 0
    if args.command == "stack-tags":
        print(json.dumps([{"Key": key, "Value": value} for key, value in
                          sorted(required_tags(args.environment, args.capability).items())]))
        return 0
    register = Register.for_environment(args.environment)
    try:
        if args.command == "refresh":
            config = environment_config(args.environment)
            if session_factory is None:
                import boto3

                session_factory = boto3.Session
            state = refresh_as_caller(register, session_factory(region_name=config["region"]), config)
            print(json.dumps({"path": str(register.path), "version": state.version,
                              **{name: len(getattr(state, name)) for name in COLLECTIONS},
                              "kms_inventory": {key.arn: f"{key.owner} {key.matrix_row} {key.key_state} "
                                                         f"{key.created_by or '-'}" for key in state.kms_keys.values()},
                              "unmapped_key_refusals": unmapped_key_refusals(state, register.clock()),
                              "key_warnings": key_warnings(state),
                              "tag_refusals": tag_refusals(state, register.clock()),
                              "tag_warnings": tag_warnings(state),
                              "outside_stacks": sorted(state.outside_stacks)},
                             indent=2, sort_keys=True))
        elif args.command == "snapshot":
            print(snapshot(register, environment_config(args.environment), args.out))
        elif args.command == "versions":
            found = versions(register.load(), environment_config(args.environment))
            print(versions_text(found) if args.text else json.dumps(found, indent=2), end="" if args.text else "\n")
        elif args.command == "discover-pool":
            # Owner bootstrap (np-owner-bootstrap.md): before aigp-np-bootstrap makes the live-check role, the owner
            # records the shared pool with read-only calls only; refresh re-checks it on every later run.
            config = environment_config(args.environment)
            if session_factory is None:
                import boto3

                session_factory = boto3.Session
            session = session_factory(region_name=config["region"])
            session.events.register("before-call", _refuse_writes)
            from agentic_harness.shared.aws import sdk_config

            cognito = session.client("cognito-idp", config=sdk_config(connect_timeout=5, read_timeout=30))
            record = shared_pool(cognito, config, register.clock())
            register.set("shared_identity.pool", record.model_dump(mode="json"))
            print(record.model_dump_json(indent=2, exclude={"do_not_delete"}))
        elif args.command in {"get", "require"}:
            value = register.get(args.path) if args.command == "get" else register.require(
                args.path, max_age=timedelta(hours=args.max_age_hours))
            print(value.model_dump_json(indent=2) if isinstance(value, BaseModel) else
                  value if isinstance(value, str) else json.dumps(value, indent=2, default=str))
        else:
            attempt = register.require(f"hookup_attempts.{args.hookup_ref}", max_age=None)
            register.set(f"hookup_attempts.{args.hookup_ref}", attempt.model_copy(update={
                "status": args.status, "execution_arn": args.execution_arn or attempt.execution_arn,
                "observed_at": register.clock()}))
    except LiveStateError as failure:
        print(f"STOP: {failure}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
