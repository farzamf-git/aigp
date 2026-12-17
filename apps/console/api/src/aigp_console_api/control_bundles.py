"""Signed hub bundle publisher with one commit point (race fixes T3, CB1, CB2, CB5).

Order: build the bundle on the current head, sign it, write the objects
create-only by content digest, then return the head CAS record that the caller
commits in the same ``commit_records`` transaction as the activation. A crash
after the S3 writes leaves only unreferenced content-addressed objects; the
DynamoDB head stays authoritative. Its Streams record is the outbox
(``providers/aws/control_bundle_outbox.py``); AppConfig holds only a cache.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
from datetime import datetime
from typing import Protocol

from pydantic import BaseModel, Field

from agentic_harness.core import ControlProfileManifest
from agentic_harness.core.bundle_guardrails import GuardrailSettings
from agentic_harness.core.clock import Clock, SystemClock
from agentic_harness.core.control_bundle import (
    BudgetRule,
    ControlBundle,
    GatewayBudget,
    ModelRequestLimits,
)
from agentic_harness.core.control_bundle_signing import (
    CATALOG_FILENAME,
    CONFIGURATION_FILENAME,
    CONTROL_BUNDLE_PAYLOAD_TYPE,
    POLICIES_FILENAME,
    compile_control_bundle,
)
from agentic_harness.core.control_catalog import CatalogLevel, ControlCatalog
from agentic_harness.core.gateway_policies import GatewayPolicy, GatewayPolicySet
from agentic_harness.shared.config.canonical import parse_finite_json
from agentic_harness.shared.config.compiled import MAX_ARTIFACT_BYTES, CompiledBundleExpectation
from agentic_harness.shared.config.signed import sign_envelope
from agentic_harness.shared.contracts import ImmutableSchema

HEAD_KIND = "control-bundle-head"
OBJECT_PREFIX = "control-bundles/"
SIGNING_KEY_ALIAS = "alias/aigp-control-bundle-signing"
RECEIPT_PREFIX = "control-bundle-receipt:"


# The exact S3 object version and digest of a bundle. No docstring: it would become a description in the
# AppConfig pointer schema baked into console.yaml (appconfig_pointer_schema).
class ObjectPin(ImmutableSchema):
    key: str = Field(pattern=r"^control-bundles/[0-9a-f]{64}\.json$")
    version_id: str = Field(min_length=1, max_length=1024)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class ControlBundleHead(ImmutableSchema):
    """The authoritative pointer to the current signed bundle of one scope."""

    scope_ref: str = Field(min_length=1, max_length=512)
    version: int = Field(ge=1)
    bundle_ref: str = Field(min_length=1, max_length=512)
    bundle_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    profile_ref: str = Field(min_length=1, max_length=512)
    activation_version: int = Field(ge=0)
    signing_key_arn: str = Field(min_length=1, max_length=2048)
    envelope: ObjectPin
    configuration: ObjectPin
    catalog: ObjectPin | None = None  # the CTL-3 ControlCatalog paired with this bundle
    policies: ObjectPin | None = None  # the CTL-5 GatewayPolicySet paired with this bundle
    # The bundle's CTL-9 Guardrails, read by the outbox. Left at the default it is not serialized
    # (the CTL-8 precedent), so heads without Guardrails keep their stored JSON.
    guardrails: GuardrailSettings = Field(default=GuardrailSettings(),
                                          exclude_if=lambda value: value == GuardrailSettings())
    # The bundle's budget rules and Gateway caps, copied for the outbox to resolve onto the Gateway head
    # (the Guardrails precedent); left unset they are not serialized, so older heads keep their JSON.
    budgets: tuple[BudgetRule, ...] = Field(default=(), exclude_if=lambda value: value == ())
    gateway_budget: GatewayBudget | None = Field(default=None, exclude_if=lambda value: value is None)
    model_request: ModelRequestLimits | None = Field(default=None, exclude_if=lambda value: value is None)
    expectation: CompiledBundleExpectation
    published_at: datetime


class GuardrailSwitchUnset(ValueError):
    """The hub head has no Guardrails on or off after the edition seed (T10.4): refused, never defaulted."""


def hub_switch(settings: GuardrailSettings) -> str:
    """The hub's Guardrails on or off from its head (the Console button owns it; hub-publish seeds it once)."""
    if settings.enabled is None:
        raise GuardrailSwitchUnset("The hub head has no Guardrails on or off; publish the next hub version")
    return "on" if settings.enabled else "off"


class EditionValueUnset(RuntimeError):
    """The verified hub head carries no edition value a Console read needs (T10.4): refused, never defaulted."""


def hub_pair(environ):
    """The verified hub head's (bundle, catalog), read as the outbox reads the committed pair; None without a hub."""
    hub = environ.get("AIGP_GUARDRAILS", "").strip()  # the hub scope ref (console.yaml ControlHubScopeRef)
    if not hub:
        return None
    from aigp_console_api.providers.aws.control_bundle_outbox import committed_control_pair

    return committed_control_pair(hub)


def hub_edition_value(name: str, environ=None) -> str:
    """One edition switch (IamAnalysis, OnboardingWindowHours, AigpAgentsEvaluations) from the verified hub head's
    edition (T10.4: the head is the one owner, no Lambda env copy); EditionValueUnset if the head lacks it."""
    pair = hub_pair(os.environ if environ is None else environ)
    edition = pair[0].edition if pair else None
    value = edition.parameters.get(name) if edition else None
    if not value:
        raise EditionValueUnset(f"The verified hub head has no edition {name}; publish the next hub version")
    return value


class HeadMoved(Exception):
    """The scope's head is not the version the caller edited on (CON-4: Enforce on a moved head)."""


class BundleObjectStore(Protocol):
    """Create-only storage of bundle objects."""
    def put_create_only(self, key: str, content: bytes) -> str:
        """Write ``content`` only if ``key`` is absent; return the S3 VersionId."""

    def read(self, key: str) -> bytes:
        """Return the object's bytes (keys are content addresses, written create-only)."""


def _pin(store: BundleObjectStore, content: bytes) -> ObjectPin:
    digest = hashlib.sha256(content).hexdigest()
    key = f"{OBJECT_PREFIX}{digest}.json"
    return ObjectPin(key=key, version_id=store.put_create_only(key, content), sha256=digest)


def _read(store: BundleObjectStore, pin: ObjectPin) -> bytes:
    content = store.read(pin.key)
    if hashlib.sha256(content).hexdigest() != pin.sha256:
        raise RuntimeError("Control bundle object differs from its pinned digest")
    return content


class ControlBundlePublisher:
    """Signs and publishes control bundles and moves the scope's head."""
    def __init__(self, *, store: BundleObjectStore, signer, environment: str,
                 clock: Clock | None = None, lookups=None) -> None:
        self._store, self._signer, self._environment = store, signer, environment
        self._clock = clock or SystemClock()
        self._lookups = lookups  # a CatalogLookupPort; a catalog is never published without it

    @property
    def lookups(self):
        """The read-only CatalogLookupPort (the ARN check route reuses it); None without one."""
        return self._lookups

    def head_record(self, state, *, manifest: ControlProfileManifest, activation_version: int,
                    catalog: ControlCatalog | None = None,
                    policies: tuple[GatewayPolicy, ...] | None = None,
                    rules: ControlBundle | None = None, hub_ref: str | None = None,
                    hub: tuple[ControlBundle, ControlCatalog] | None = None,
                    expected_version: int | None = None,
                    guardrails: GuardrailSettings | None = None):
        """Publish objects for the next head version and return its CAS commit records.

        ``expected_version`` is the head version the caller edited on (0: no head yet);
        a moved head raises ``HeadMoved`` before any write, and the CAS below covers later moves.

        A supplied catalog is re-bound to the new bundle (ref, digest, ARNs) and
        published with it under the same signed manifest and head, only after
        ``assert_enforceable`` passes on the bound pair. A carried catalog is
        re-bound and re-checked the same way (T10.6). ``rules`` supplies the
        bundle's rule fields; its identity fields are replaced here. Gateway
        policies are re-bound the same way. For both, ``None`` carries the
        head's current one forward, so a profile activation or a policy publish
        never drops a published catalog or policy set. Guardrails (CTL-9) are
        bundle fields and carry forward the same way.
        A spoke bundle names the hub bundle it was resolved on in ``hub_ref`` (CTL-2).
        With the loaded ``hub`` pair, the deterministic contradiction check and the
        spoke catalog validation both pass before any object is written (L5, I6).
        """
        scope_ref = manifest.scope_ref
        current = state.control_bundle_heads.get(scope_ref)
        if expected_version is not None and (current.version if current else 0) != expected_version:
            raise HeadMoved(scope_ref)
        if guardrails is None:
            guardrails = current.guardrails if current else GuardrailSettings()
        # Replaced here; Guardrails come only from the Guardrail route (CTL-9), never from ``rules``.
        identity = {"bundle_id", "version", "base_version", "scope_ref", "mode", "catalog_arns", "hub_ref",
                    "guardrails"}
        if hub is not None:
            hub_ref = hub[0].ref
        if rules is None and current is not None:  # a Guardrail, policy or profile publish keeps the rules
            rules = self.read_pair(current)[0]
        carried = catalog is None and current is not None and current.catalog is not None
        if carried:  # re-checked below like a new one: lookups or rules may have changed since (T10.6)
            catalog = ControlCatalog.model_validate(parse_finite_json(
                _read(self._store, current.catalog), maximum_bytes=MAX_ARTIFACT_BYTES))
        bundle = ControlBundle(
            **(rules.model_dump(exclude=identity) if rules else {}),
            bundle_id=scope_ref, version=current.version + 1 if current else 1,
            base_version=current.version if current else None, scope_ref=scope_ref, mode=manifest.mode,
            hub_ref=hub_ref,
            catalog_arns=catalog.named_arns() if catalog else (),
            guardrails=guardrails.guardrails,  # the on or off switch is on the head (ControlBundle v1 is frozen)
        )
        if bundle.edition is not None and guardrails.enabled is None:  # T10.4: the edition seeds the hub switch once
            seed = bundle.edition.parameters.get("GuardrailsDefault")
            if seed not in {"on", "off"}:
                raise GuardrailSwitchUnset("The edition seeds no GuardrailsDefault (on or off) for the hub head")
            guardrails = guardrails.model_copy(update={"enabled": seed == "on"})
        if catalog is not None:
            catalog = ControlCatalog.model_validate(
                {**catalog.model_dump(), "bundle_ref": bundle.ref, "bundle_digest": bundle.digest})
        if catalog is not None:  # every publish checks the catalog it activates, carried or new (fail closed)
            if self._lookups is None:
                raise RuntimeError("Publishing a Control catalog requires the read-only catalog lookups")
            from aigp_console_api.catalog_validation import assert_enforceable
            assert_enforceable(bundle, catalog, lookups=self._lookups, hub=hub)  # raises CatalogRefused
        if hub is not None:
            from aigp_console_api.catalog_validation import CatalogRefused
            from aigp_console_api.spokes import contradiction_findings

            spoke_catalog = catalog or ControlCatalog(
                bundle_ref=bundle.ref, bundle_digest=bundle.digest, level=CatalogLevel.SPOKE)
            findings = contradiction_findings(hub, (bundle, spoke_catalog))
            if findings:  # the gate; the X-12 Contradiction Check agent only advises
                raise CatalogRefused(findings)
        current_set = state.gateway_policy_sets.get(scope_ref)
        if policies is None and current_set is not None:
            policies = current_set.policies
        policy_set = None if policies is None else GatewayPolicySet(
            bundle_ref=bundle.ref, bundle_digest=bundle.digest, policies=policies)
        manifest_bytes, files, expectation = compile_control_bundle(
            bundle, environment=self._environment, source_ref=manifest.ref, catalog=catalog,
            policies=policy_set,
        )
        envelope = sign_envelope(manifest_bytes, payload_type=CONTROL_BUNDLE_PAYLOAD_TYPE, signer=self._signer)
        pins = {name: _pin(self._store, data) for name, data in files.items()}
        head = ControlBundleHead(
            scope_ref=scope_ref, version=bundle.version, bundle_ref=bundle.ref, bundle_digest=bundle.digest,
            profile_ref=manifest.ref, activation_version=activation_version,
            signing_key_arn=self._signer.key_id,
            configuration=pins[CONFIGURATION_FILENAME], catalog=pins.get(CATALOG_FILENAME),
            policies=pins.get(POLICIES_FILENAME), guardrails=guardrails,
            budgets=bundle.budgets, gateway_budget=bundle.gateway_budget, model_request=bundle.model_request,
            envelope=_pin(self._store, envelope),  # written last: the head names it only after every file exists
            expectation=expectation, published_at=self._clock.now(),
        )
        return ("control_bundle_heads", scope_ref, head, current.version if current else None)

    def receipt_record(self, state, head: ControlBundleHead, *, approver: str, reason: str | None = None):
        """The publish's evidence receipt (T10.8): signed-head facts, stored create-only next to the head in S3
        and indexed in the state DB; commit it with the head record (before the head moves)."""
        from aigp_console_api.contracts import EvidenceProjection

        before = state.control_bundle_heads.get(head.scope_ref)
        body = {"scope_ref": head.scope_ref, "version": head.version, "approver": approver, "reason": reason,
                "before_digest": before.bundle_digest if before else None, "after_digest": head.bundle_digest,
                # head_record raises CatalogRefused unless assert_enforceable passed on this catalog
                "catalog_sha256": head.catalog.sha256 if head.catalog else None,
                "catalog_checked": head.catalog is not None,
                "signing_key_arn": head.signing_key_arn, "published_at": head.published_at.isoformat()}
        pin = _pin(self._store, json.dumps(body, sort_keys=True, separators=(",", ":")).encode())
        receipt = EvidenceProjection(
            evidence_ref=f"{RECEIPT_PREFIX}{head.scope_ref}:v{head.version}", journey_ref="control-bundle-publish",
            category="control-bundle-publish", outcome="passed", producer="control:bundle-publisher",
            observed_at=head.published_at, attributes={**body, "receipt": pin.model_dump()})
        return ("evidence", receipt.evidence_ref, receipt, None)

    def pin_evidence(self, body: dict) -> ObjectPin:
        """Store an evidence body create-only in the bundle bucket, content-addressed like the publish receipts."""
        return _pin(self._store, json.dumps(body, sort_keys=True, separators=(",", ":")).encode())

    def read_pair(self, head: ControlBundleHead) -> tuple[ControlBundle, ControlCatalog | None]:
        """Read a published bundle and its catalog back by their head pins (CTL-2 resolves spokes on them)."""

        def read(pin: ObjectPin) -> bytes:
            content = self._store.read(pin.key)  # the sha256 pin checks it; no GetObjectVersion grant needed
            if hashlib.sha256(content).hexdigest() != pin.sha256:
                raise RuntimeError("Control bundle object differs from its head pin")
            return content
        bundle = ControlBundle.model_validate(json.loads(read(head.configuration))["settings"])
        catalog = ControlCatalog.model_validate_json(read(head.catalog)) if head.catalog else None
        if (bundle.ref, bundle.digest) != (head.bundle_ref, head.bundle_digest):
            raise RuntimeError("Control bundle differs from its head")
        return bundle, catalog


class S3CreateOnlyStore:
    """S3 ``IfNoneMatch`` create-only writes on a versioned bucket."""

    def __init__(self, *, bucket: str, client) -> None:
        self._bucket, self._client = bucket, client

    def put_create_only(self, key: str, content: bytes) -> str:
        """Write the object only if the key is absent; return its VersionId."""
        from botocore.exceptions import ClientError

        checksum = base64.b64encode(hashlib.sha256(content).digest()).decode()
        try:
            response = self._client.put_object(
                Bucket=self._bucket, Key=key, Body=content, IfNoneMatch="*",
                ChecksumSHA256=checksum, ContentType="application/json",
            )
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") not in {"PreconditionFailed", "ConditionalRequestConflict"}:
                raise
            # Content-addressed key: an existing object is reused only if its bytes match exactly.
            response = self._client.get_object(Bucket=self._bucket, Key=key)
            if response["Body"].read(len(content) + 1) != content:
                raise RuntimeError("Control bundle object differs from its content address") from error
        version_id = response.get("VersionId")
        if not version_id or version_id == "null":
            raise RuntimeError("Control bundle bucket must be versioned")
        return version_id

    def read(self, key: str) -> bytes:
        """Read the object's current bytes."""
        return self._client.get_object(Bucket=self._bucket, Key=key)["Body"].read()


class AliasKmsSigner:
    """Resolve the signing alias to its exact key ARN on first use (no AWS call at import)."""

    algorithm = "ECDSA_SHA_256"

    def __init__(self, *, alias: str, region_name: str) -> None:
        self._alias, self._region, self._signer = alias, region_name, None

    def _resolved(self):
        if self._signer is None:
            from agentic_harness_delivery.cd.integrations.aws.kms_signing import (
                AwsKmsManifestSigner,
                _kms_client,
            )

            client = _kms_client(self._region)
            key_arn = client.describe_key(KeyId=self._alias)["KeyMetadata"]["Arn"]
            self._signer = AwsKmsManifestSigner(key_arn=key_arn, region_name=self._region, client=client)
        return self._signer

    @property
    def key_id(self) -> str:
        """The resolved KMS key ID."""
        return self._resolved().key_id

    def sign(self, payload: bytes) -> bytes:
        """Sign the payload with the key behind the alias."""
        return self._resolved().sign(payload)


def publisher_from_environment(environ=None, record_keys=frozenset) -> ControlBundlePublisher | None:
    """Hosted Consoles must publish; local development state publishes no bundle."""
    environ = os.environ if environ is None else environ
    bucket = environ.get("AIGP_CONTROL_BUNDLE_BUCKET")
    if not bucket:
        if environ.get("AIGP_CONSOLE_STATE_TABLE"):
            raise RuntimeError("Hosted Console requires AIGP_CONTROL_BUNDLE_BUCKET")
        return None
    region = environ.get("AWS_REGION", "")
    # The API stage is the environment; it is already in the bounded Lambda environment.
    stage = environ.get("AIGP_CONSOLE_API_BASE_PATH", "").strip("/")
    if not region or not stage:
        raise RuntimeError("Control bundle publishing requires AWS_REGION and the API stage")
    import boto3

    from agentic_harness.control_plane.registry.providers.aws.control import (
        AgentRegistryControlPlane,
    )
    from agentic_harness.shared.aws import sdk_config
    from aigp_console_api.providers.aws.catalog_lookups import AwsCatalogLookups, catalog_key_arns

    client = boto3.client("s3", region_name=region, config=sdk_config(connect_timeout=3, read_timeout=5))
    return ControlBundlePublisher(
        store=S3CreateOnlyStore(bucket=bucket, client=client),
        signer=AliasKmsSigner(alias=SIGNING_KEY_ALIAS, region_name=region),
        environment=f"environment:{stage}",
        # Registry record ARNs in a catalog are read with GetRegistryRecord (AgentRegistryRecords policy).
        lookups=AwsCatalogLookups(registry=AgentRegistryControlPlane(region), key_arns=lambda: catalog_key_arns(environ) | record_keys()),
    )


def appconfig_pointer_schema() -> str:
    """JSON Schema draft-04 (the AppConfig inline validator version) for the head pointer."""
    return appconfig_schema(ControlBundleHead)


def appconfig_schema(model: type[BaseModel]) -> str:
    """JSON Schema draft-04 (the AppConfig inline validator version) of a reader's pydantic ``model``."""
    schema = model.model_json_schema(ref_template="#/definitions/{model}")
    schema["definitions"] = schema.pop("$defs", {})
    schema["$schema"] = "http://json-schema.org/draft-04/schema#"
    return json.dumps(_draft_04(schema), sort_keys=True, separators=(",", ":"))


def _draft_04(node):
    """Pydantic writes draft 2020-12 numeric bounds; draft-04 has a number bound plus a boolean flag.
    np 2026-11-12: AppConfig refused StartDeployment ("Could not build JSON schema") on exclusiveMinimum 0.0."""
    if isinstance(node, list):
        return [_draft_04(item) for item in node]
    if not isinstance(node, dict):
        return node
    out = {key: _draft_04(value) for key, value in node.items()}
    for bound, flag in (("exclusiveMinimum", "minimum"), ("exclusiveMaximum", "maximum")):
        if isinstance(out.get(bound), (int, float)) and not isinstance(out[bound], bool):
            out[flag], out[bound] = out[bound], True
    return out


__all__ = [
    "HEAD_KIND",
    "RECEIPT_PREFIX",
    "SIGNING_KEY_ALIAS",
    "AliasKmsSigner",
    "BundleObjectStore",
    "ControlBundleHead",
    "ControlBundlePublisher",
    "EditionValueUnset",
    "EditionValueUnset",
    "GuardrailSwitchUnset",
    "ObjectPin",
    "S3CreateOnlyStore",
    "appconfig_pointer_schema",
    "appconfig_schema",
    "hub_edition_value",
    "hub_edition_value",
    "hub_switch",
    "publisher_from_environment",
]
