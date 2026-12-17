"""DynamoDB Streams consumer on the control-bundle head item: the outbox (T3).

The head CAS is the only commit point; this consumer sends the published event
and moves the AppConfig head pointer (a cache). Any failure raises, so Lambda
retries the same Streams record in order (bounded in console.yaml, then the
record goes to the dead-letter queue) and the committed head never moves
back. Re-running a record is safe: the pointer and event carry the same head.

When the shared Gateway is hooked up, ``rebuild_gateway_head`` is the one writer of
the EXE-2 ``GatewayHead`` document. The head is derived state with three sources:
the Control heads (enforced bundle, Guardrails, budgets), the approved
configuration (per-client versions, spokes, budget subjects) and the hook-up
binding records. Every trigger rebuilds the WHOLE document from them and deploys it
only when it differs from the DEPLOYED head: a head Streams record, a succeeded hook-up run (EventBridge)
and a Console stack update (EventBridge: the outbox's approved configuration may
have moved). Each approved client gets its current per-client version first and
keeps its previous one (N and N-1). A client's binding is "verified" only while the
hook-up read-back's VERIFIED binding document names it (its client ID, or the use
case of its approved allocation); otherwise it is quarantined (fail closed). The
version folds in the head's bundle and catalog digests, so a new enforced
bundle or catalog advances every client.
Every head, hub or spoke, also re-resolves each client's Guardrails (CTL-9):
the hub's, then its spoke's additions, on or off by the hub head's switch (T10.4).
A hub head without the switch, or a resolution that fails, marks the client's Guardrails required with none
defined, so its model routes are refused while the stream keeps moving.
A spoke head keeps the enforced hub bundle of the current Gateway head.
A hub head also carries its budget rules and Gateway caps: each client gets the caps and
the rules that name its own account, LoB, use case or agent (Control owns every budget).
A client under a spoke with a published bundle gets the budgets and interceptor chain of
``spokes.resolve_effective`` over the enforced hub and that spoke (T10.5). A pair that does
not resolve quarantines that client only and logs the findings; it never falls back to the hub.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass

from agentic_harness.core.bundle_guardrails import GuardrailSettings, resolve_guardrails
from agentic_harness.core.control_bundle import BudgetLevel
from aigp_console_api.control_bundles import HEAD_KIND, ControlBundleHead, hub_switch
from aigp_console_api.providers.aws.override_reader import (
    HEAD_V1,
    HEAD_V2,
    ClientControl,
    EnforcedBundle,
    GatewayHead,
    HeadPin,
)

LOGGER = logging.getLogger(__name__)

# The handler's required settings, by OutboxConfig field; the gate checks console.yaml and np provide each, non-empty.
REQUIRED_ENVIRONMENT = {
    "hub_scope_ref": "AIGP_CONTROL_HUB_SCOPE_REF",
    "application_id": "AIGP_CONTROL_POINTER_APPLICATION",
    "environment_id": "AIGP_CONTROL_POINTER_ENVIRONMENT",
    "profile_id": "AIGP_CONTROL_POINTER_PROFILE",
    "strategy_id": "AIGP_CONTROL_POINTER_STRATEGY",
    "event_bus": "AIGP_CONSOLE_EVENT_BUS",
}


@dataclass(frozen=True)
class OutboxConfig:
    """The hub scope, AppConfig IDs and event bus the outbox publishes to."""
    hub_scope_ref: str
    application_id: str
    environment_id: str
    profile_id: str
    strategy_id: str
    event_bus: str
    gateway_head: tuple[str, str, str] | None = None  # AppConfig application, environment, profile
    # DR24 A5: v2 copies the pin into the head; v1 until every interceptor accepts v2 (console.yaml GatewayHeadSchema).
    head_schema: str = "v1"

    @classmethod
    def from_environment(cls, environ=None) -> OutboxConfig:
        """Read the config from the Lambda environment; refuse a missing variable."""
        environ = os.environ if environ is None else environ
        names = REQUIRED_ENVIRONMENT
        missing = [env for env in names.values() if not environ.get(env)]
        if missing:
            raise RuntimeError(f"Control bundle outbox is missing {', '.join(missing)}")
        gateway = tuple(environ.get(name, "") for name in GATEWAY_HEAD_ENV)
        if any(gateway) and not all(gateway):
            raise RuntimeError("The Gateway head needs its AppConfig application, environment and profile")
        schema = environ.get("AIGP_GATEWAY_HEAD_SCHEMA", "v1")
        if schema not in {"v1", "v2"}:
            raise RuntimeError("AIGP_GATEWAY_HEAD_SCHEMA must be v1 or v2")
        return cls(**{field: environ[env] for field, env in names.items()},
                   gateway_head=gateway if all(gateway) else None, head_schema=schema)


STATE_TABLE_ENV = "AIGP_CONSOLE_STATE_TABLE"  # the Console state table: the committed head items (T3), read by rebuild-head
BINDING_TABLE_ENV = "AIGP_HOOKUP_STATE_TABLE"  # the hook-up table holding each binding document (D6)
BINDING_PARTITION = "worker-documents"  # hookup_lambda's DynamoModelMap kind for leases and bindings
BINDING_PREFIX = "gateway-binding:"  # hookup_flow.binding_ref
BINDING_PAGES_MAX = 10


def binding_refs(dynamodb, table: str) -> dict[str, frozenset[str]]:
    """The ``client_ref`` of every hook-up binding document, by state (hookup_flow.read_back owns the state)."""
    refs, start = {"verified": set(), "quarantined": set()}, {}
    for _ in range(BINDING_PAGES_MAX):
        page = dynamodb.query(TableName=table, ConsistentRead=True,
                              KeyConditionExpression="pk = :pk AND begins_with(sk, :prefix)",
                              ExpressionAttributeValues={":pk": {"S": BINDING_PARTITION},
                                                         ":prefix": {"S": BINDING_PREFIX}}, **start)
        for item in page.get("Items", ()):
            attributes = json.loads(item["document"]["S"])["attributes"]
            # BindingState: any state but VERIFIED counts as quarantined (fail closed).
            refs["verified" if attributes.get("state") == "verified" else "quarantined"].add(attributes["client_ref"])
        if "LastEvaluatedKey" not in page:
            return {state: frozenset(found) for state, found in refs.items()}
        start = {"ExclusiveStartKey": page["LastEvaluatedKey"]}
    raise RuntimeError(f"{table} has more than {BINDING_PAGES_MAX} pages of Gateway bindings")


def approved_client_binding_refs() -> dict[str, frozenset[str]]:
    """The binding ``client_ref`` values that name each approved client: its client ID or its allocation's use case
    (the read-back's fallback when the stage stack has no GatewayClientRef output)."""
    from aigp_console_api.providers.aws.platform_onboarding import load_configuration

    gateway = load_configuration().shared_gateway
    # T8.3: keyed by binding; a client ID that sits in several bindings names none of them alone.
    return {} if gateway is None else {gateway.binding_key(client): frozenset(
        {client.allocation.use_case, *([client.client_id] if gateway.binding(client.client_id) else [])})
        for client in gateway.clients}


def verified_clients(refs: dict[str, frozenset[str]], names: dict[str, frozenset[str]]) -> frozenset[str]:
    """Clients a VERIFIED binding names and no other binding leaves quarantined.

    A client's bindings are one per stage (``gateway-binding:{use_case}:{stage}``) and a stage stack with no
    GatewayClientRef output names the use case, so one stage's VERIFIED document must not outvote another
    stage's failed read-back for the same client.
    """
    return frozenset(client for client, own in names.items()
                     if own & refs["verified"] and not own & refs["quarantined"])


GATEWAY_HEAD_ENV = ("AIGP_GATEWAY_APPCONFIG_APPLICATION", "AIGP_GATEWAY_HEAD_ENVIRONMENT",
                    "AIGP_GATEWAY_HEAD_PROFILE")


def enforced_bundle(head: ControlBundleHead) -> EnforcedBundle:
    """The bundle and catalog digests a hub head enforces (folded into each client version)."""
    return EnforcedBundle(bundle_digest=head.bundle_digest,
                          catalog_digest=None if head.catalog is None else "sha256:" + head.catalog.sha256)


# R13: the schema owns the cap (GatewayHead.clients max_length); read it so it is defined once.
GATEWAY_HEAD_CLIENTS_MAX = next(item.max_length for item in GatewayHead.model_fields["clients"].metadata
                                if getattr(item, "max_length", None) is not None)
# AppConfig hosted configuration store: 2 MB default quota (appconfig-creating-configuration-and-profile-quotas).
# Decimal MB, the smaller reading, so a document at the edge fails here and not at CreateHostedConfigurationVersion.
APPCONFIG_HOSTED_MAX_BYTES = 2_000_000


class GatewayHeadClientCapExceeded(RuntimeError):
    """More approved clients than one Gateway head holds (R13): nothing is deployed (fail closed)."""


class GatewayDocumentRejected(RuntimeError):
    """A Gateway head or overrides document that fails its schema or the AppConfig size limit: nothing is deployed."""


def gateway_document(document) -> bytes:
    """The exact bytes to deploy, after they parse back as the same schema and fit one hosted version."""
    from pydantic import ValidationError

    content = document.model_dump_json().encode()
    try:
        type(document).model_validate_json(content)
    except ValidationError as error:
        raise GatewayDocumentRejected(f"{type(document).__name__} fails its schema: {error}") from None
    if len(content) > APPCONFIG_HOSTED_MAX_BYTES:
        raise GatewayDocumentRejected(
            f"{type(document).__name__} is {len(content)} bytes; AppConfig hosts at most {APPCONFIG_HOSTED_MAX_BYTES}")
    return content


def advance_gateway_head(current: GatewayHead | None, versions: dict[str, str], enforced: EnforcedBundle, *,
                         head: ControlBundleHead | None = None, heads: tuple[ControlBundleHead, ...] = (),
                         hub_scope_ref: str | None = None,
                         spokes: dict[str, str] | None = None,
                         subjects: dict[str, dict[str, str]] | None = None,
                         verified: frozenset[str] = frozenset(), pin: HeadPin | None = None,
                         effective: dict | None = None, unresolved: frozenset[str] = frozenset()) -> GatewayHead:
    """Put each client's current version first, keep one previous version, re-resolve Guardrails and budgets.

    ``subjects`` maps each client to the identity each budget level names (account, lob, use_case, agent);
    ``verified`` holds the clients whose hook-up binding is VERIFIED (every other client is quarantined).
    ``heads`` are the Control heads of one stream batch, in commit order (a later head of a scope wins).
    ``pin`` is the approved configuration ``versions`` were computed from (DR24 A5: a v2 head carries it).
    ``effective`` and ``unresolved`` come from ``resolve_client_pairs`` (T10.5).
    """
    if len(versions) > GATEWAY_HEAD_CLIENTS_MAX:
        raise GatewayHeadClientCapExceeded(
            f"{len(versions)} approved clients exceed the Gateway head cap of {GATEWAY_HEAD_CLIENTS_MAX} (R13)")
    previous = current.clients if current else {}
    scopes = dict(current.guardrail_scopes) if current else {}
    rules, caps, limits = (current.budget_rules, current.gateway_budget, current.model_request) if current else ((), None, None)
    for item in (*heads, *(() if head is None else (head,))):
        scopes[item.scope_ref] = item.guardrails
        if item.scope_ref == hub_scope_ref:
            rules, caps, limits = item.budgets, item.gateway_budget, item.model_request
    hub = scopes.get(hub_scope_ref, GuardrailSettings())
    clients = {}
    for client_id, version in versions.items():
        prior = previous.get(client_id)
        held = prior.versions if prior else ()
        # The same N again (a rebuild, a spoke head) keeps its N-1: a rebuild is idempotent.
        kept = held[1:2] if held[:1] == (version,) else held[:1]
        spoke_ref = (spokes or {}).get(client_id)
        try:
            refs = resolve_guardrails(hub, scopes.get(spoke_ref) if spoke_ref != hub_scope_ref else None,
                                      default=hub_switch(hub))
        except ValueError:  # GuardrailSwitchUnset included
            refs = ()  # required with none defined: model routes refuse (fail closed)
        names = (subjects or {}).get(client_id, {})
        pair_rules, chain = (effective or {}).get(client_id, (rules, prior.interceptors if prior else ()))
        # A session rule caps each session of its agent.
        own = tuple(rule for rule in pair_rules if rule.scope_ref == names.get(
            BudgetLevel.AGENT if rule.level is BudgetLevel.SESSION else rule.level))
        bound = client_id in verified and client_id not in unresolved  # an unresolvable pair fails closed
        clients[client_id] = ClientControl(binding="verified" if bound else "quarantined",
                                           versions=(version, *kept), guardrails=refs or (),
                                           guardrails_required=refs is not None,
                                           interceptors=chain,
                                           budgets=own, gateway_budget=caps, model_request=limits)
    return GatewayHead(schema_version=HEAD_V1 if pin is None else HEAD_V2, approved_configuration=pin,
                       enforced=enforced, clients=clients, guardrail_scopes=scopes, budget_rules=rules,
                       gateway_budget=caps, model_request=limits)


BUNDLE_BUCKET_ENV = "AIGP_CONTROL_BUNDLE_BUCKET"  # the signed bundle objects each head pins (T10.5 reads spoke pairs)


def committed_control_pair(scope_ref: str):
    """The committed head's bundle and catalog of one scope, read back by its pins; None before its first publish."""
    import boto3

    from aigp_console_api.control_bundles import ControlBundlePublisher, S3CreateOnlyStore

    head = committed_hub_head(boto3.client("dynamodb"), os.environ[STATE_TABLE_ENV], scope_ref)
    if head is None:
        return None
    store = S3CreateOnlyStore(bucket=os.environ[BUNDLE_BUCKET_ENV], client=boto3.client("s3"))
    return ControlBundlePublisher(store=store, signer=None, environment="").read_pair(head)  # read only: no signer


def resolve_client_pairs(spokes: dict[str, str], *, hub_scope_ref: str, enforced: EnforcedBundle, control_pair):
    """Each spoke client's effective (budget rules, interceptor chain) and the clients whose pair does not resolve.

    A client under the hub itself, or under a spoke with no published bundle (it adds nothing), is in neither.
    """
    from agentic_harness.core.control_catalog import CatalogLevel, ControlCatalog
    from aigp_console_api.spokes import ContradictionRefused, resolve_effective

    def paired(found, level):
        bundle, catalog = found
        return bundle, catalog or ControlCatalog(bundle_ref=bundle.ref, bundle_digest=bundle.digest, level=level)

    wanted = sorted({ref for ref in spokes.values() if ref != hub_scope_ref})
    if not wanted:
        return {}, frozenset()
    hub = control_pair(hub_scope_ref)
    resolved, refused = {}, set()
    for ref in wanted:
        spoke = control_pair(ref)
        if spoke is None:
            continue
        try:
            if hub is None or hub[0].digest != enforced.bundle_digest:
                raise ValueError(f"the committed hub bundle is not the enforced {enforced.bundle_digest}")
            effective = resolve_effective(paired(hub, CatalogLevel.HUB), paired(spoke, CatalogLevel.SPOKE))
            resolved[ref] = (effective.bundle.budgets, _chain(hub[0], effective))
        except ValueError as error:  # ContradictionRefused, a stale hub_ref, or a pair that fails its schema
            refused.add(ref)
            findings = [item.model_dump(mode="json") for item in error.findings] \
                if isinstance(error, ContradictionRefused) else [{"path": "pair", "reason": str(error)}]
            LOGGER.warning("Spoke pair does not resolve; its clients are quarantined",
                           extra={"spoke_ref": ref, "hub_scope_ref": hub_scope_ref, "findings": findings})
    return ({client: resolved[ref] for client, ref in spokes.items() if ref in resolved},
            frozenset(client for client, ref in spokes.items() if ref in refused))


def _chain(hub_bundle, effective) -> tuple:
    """The effective interceptors as chain entries, each at the level that named it (the chain runs hub first).

    shortcut: a bundle InterceptorRef names no phase or mode, so each runs on the request in LOG_ONLY (shadow
    first); carry phase and mode in the bundle when a custom interceptor must deny.
    """
    from agentic_harness.core.control_catalog import CatalogLevel
    from aigp_console_api.providers.aws.custom_interceptors import ChainEntry, ChainPhase

    hub = {item.function_arn for item in hub_bundle.interceptors}
    return tuple(ChainEntry(**item.model_dump(), phase=ChainPhase.REQUEST,
                            level=CatalogLevel.HUB if item.function_arn in hub else CatalogLevel.SPOKE)
                 for item in effective.bundle.interceptors)


def _deploy(appconfig, *, application, environment, profile, strategy, content: bytes, description):
    version = appconfig.create_hosted_configuration_version(
        ApplicationId=application, ConfigurationProfileId=profile,
        Content=content, ContentType="application/json",
    )["VersionNumber"]
    appconfig.start_deployment(
        ApplicationId=application, EnvironmentId=environment, DeploymentStrategyId=strategy,
        ConfigurationProfileId=profile, ConfigurationVersion=str(version), Description=description[:1024],
    )


DEPLOYMENTS_PAGE = 50  # ListDeployments maximum; newest first
IN_PROGRESS = {"BAKING", "VALIDATING", "DEPLOYING", "ROLLING_BACK"}


class DeploymentInProgress(RuntimeError):
    """AppConfig refuses a second deployment to one environment while one runs: raise, so the trigger retries."""


def current_gateway_head(appconfig, *, application, environment, profile) -> GatewayHead | None:
    """The Gateway head the interceptors are served: the newest COMPLETE deployment of ``profile`` to ``environment``.

    Not the newest hosted version: a version whose StartDeployment then failed (a deployment in progress, a
    throttle, a timeout) would look current, so the retry would compare equal and never deploy it.
    """
    page = appconfig.list_deployments(ApplicationId=application, EnvironmentId=environment,
                                      MaxResults=DEPLOYMENTS_PAGE)
    for item in sorted(page.get("Items", ()), key=lambda found: found["DeploymentNumber"], reverse=True):
        if item["State"] in IN_PROGRESS:
            raise DeploymentInProgress(f"Deployment {item['DeploymentNumber']} to {environment} is {item['State']}")
        if item["State"] == "COMPLETE" and item.get("ConfigurationProfileId") == profile:
            content = appconfig.get_hosted_configuration_version(
                ApplicationId=application, ConfigurationProfileId=profile,
                VersionNumber=int(item["ConfigurationVersion"]))["Content"].read()
            return GatewayHead.model_validate_json(content)
        # ROLLED_BACK or REVERTED: the environment serves an older deployment
    if page.get("NextToken"):
        raise RuntimeError(f"No COMPLETE Gateway head deployment in the newest {DEPLOYMENTS_PAGE} of {environment}")
    return None


def approved_client_versions(enforced: EnforcedBundle) -> dict[str, str]:
    """Per-client versions through the interceptor's own function (``shared_gateway_configuration.client_versions``)."""
    from aigp_console_api.providers.aws.platform_onboarding import load_configuration
    from aigp_console_api.providers.aws.shared_gateway_configuration import client_versions

    gateway = load_configuration().shared_gateway
    if gateway is None:
        raise RuntimeError("The Gateway head is configured but the approved configuration has no shared Gateway")
    return client_versions(gateway, enforced)


def approved_configuration_pin() -> HeadPin:
    """The pin the outbox loads its approved configuration from (``host.py approved-configuration`` owns it); the
    outbox copies it into the Gateway head so the interceptors read pin and versions in one document (DR24 A5)."""
    from aigp_console_api.providers.aws.platform_onboarding import configured_reference

    reference = configured_reference()
    return HeadPin(key=reference.key, version=reference.version, sha256=reference.digest)


def approved_client_subjects() -> dict[str, dict[str, str]]:
    """The identity each budget level names for each approved client (budgets.five_level_policy's subjects)."""
    from aigp_console_api.providers.aws.platform_onboarding import load_configuration

    gateway = load_configuration().shared_gateway
    return {} if gateway is None else {gateway.binding_key(client): {
        "account": gateway.account_id, "lob": client.spoke_ref, "use_case": client.allocation.use_case,
        "agent": client.agent_ref} for client in gateway.clients}


def approved_client_spokes() -> dict[str, str]:
    """The spoke each approved client was hooked up under (gap 40)."""
    from aigp_console_api.providers.aws.platform_onboarding import load_configuration

    gateway = load_configuration().shared_gateway
    return {} if gateway is None else {gateway.binding_key(client): client.spoke_ref for client in gateway.clients}


def heads(event) -> list[ControlBundleHead]:
    """Return the bundle heads in a DynamoDB stream event's new images."""
    found = []
    for record in event.get("Records", ()):
        image = record.get("dynamodb", {}).get("NewImage", {})
        if record.get("eventName") in {"INSERT", "MODIFY"} and image.get("pk", {}).get("S") == HEAD_KIND:
            found.append(ControlBundleHead.model_validate_json(image["document"]["S"]))
    return found


def rebuild_gateway_head(*, config: OutboxConfig, appconfig, verified: frozenset[str],
                         heads: tuple[ControlBundleHead, ...] = (), description: str = "Gateway head rebuild",
                         client_versions=approved_client_versions, client_spokes=approved_client_spokes,
                         client_subjects=approved_client_subjects, approved_pin=approved_configuration_pin,
                         control_pair=committed_control_pair) -> bool:
    """Derive the whole Gateway head from its current sources and deploy it only when it changed (True).

    ``heads`` are the Control heads that just committed (one stream batch, in order), if any: one batch is one
    Gateway head version. The other Control scopes come from the current document, which only this function
    writes. Without a hub head, the current document's enforced bundle stays.
    """
    if config.gateway_head is None:
        return False
    application, environment, profile = config.gateway_head
    current = current_gateway_head(appconfig, application=application, environment=environment, profile=profile)
    hubs = [item for item in heads if item.scope_ref == config.hub_scope_ref]
    if hubs:
        enforced = enforced_bundle(hubs[-1])  # the newest hub head of the batch
    elif current is not None:
        enforced = current.enforced  # a spoke head or a non-head trigger does not change the enforced hub bundle
    elif heads:
        raise RuntimeError("A spoke head arrived before any hub head was enforced on the Gateway head")
    else:
        return False  # no hub head yet: the first one derives the document
    pin = approved_pin() if config.head_schema == "v2" else None
    versions = client_versions(enforced)
    if pin is not None and approved_pin() != pin:  # the pin reader polled a new pin mid-rebuild: raise, so the trigger retries
        raise RuntimeError("The approved configuration pin moved while the Gateway head was rebuilt")
    spokes = client_spokes()
    effective, unresolved = resolve_client_pairs(spokes, hub_scope_ref=config.hub_scope_ref, enforced=enforced,
                                                 control_pair=control_pair)
    rebuilt = advance_gateway_head(
        current, versions, enforced, heads=tuple(heads), hub_scope_ref=config.hub_scope_ref,
        spokes=spokes, subjects=client_subjects(),
        verified=verified, pin=pin, effective=effective, unresolved=unresolved)
    if rebuilt == current:
        LOGGER.info("Gateway head unchanged (%s)", description)
        return False
    _deploy(appconfig, application=application, environment=environment, profile=profile,
            strategy=config.strategy_id, content=gateway_document(rebuilt), description=description)
    LOGGER.info("Gateway head deployed (%s): %s", description, {
        client: (control.binding, control.versions[0]) for client, control in rebuilt.clients.items()})
    return True


PUT_EVENTS_MAX = 10  # PutEvents entries per call


def publish(head: ControlBundleHead, **kwargs) -> None:
    """Publish one bundle head."""
    publish_batch((head,), **kwargs)


def publish_batch(heads: tuple[ControlBundleHead, ...], *, config: OutboxConfig, appconfig, events,
                  client_versions=approved_client_versions, client_spokes=approved_client_spokes,
                  client_subjects=approved_client_subjects, verified: frozenset[str] = frozenset(),
                  approved_pin=approved_configuration_pin) -> None:
    """One stream batch: the newest hub head's pointer, ONE Gateway head rebuild, one event per head (in order)."""
    if not heads:
        return
    hubs = [item for item in heads if item.scope_ref == config.hub_scope_ref]
    if hubs:  # the pointer is a cache of the newest hub head; an older one in the same batch is superseded
        _deploy(appconfig, application=config.application_id, environment=config.environment_id,
                profile=config.profile_id, strategy=config.strategy_id, content=hubs[-1].model_dump_json().encode(),
                description=hubs[-1].bundle_ref)
    # A spoke head can change its clients' Guardrails too.
    rebuild_gateway_head(config=config, appconfig=appconfig, verified=verified, heads=tuple(heads),
                         description=", ".join(item.bundle_ref for item in heads),
                         client_versions=client_versions, client_spokes=client_spokes,
                         client_subjects=client_subjects, approved_pin=approved_pin)
    entries = [{"Source": "aigp.control", "DetailType": "control.bundle.published",
                "Detail": item.model_dump_json(), "EventBusName": config.event_bus} for item in heads]
    for start in range(0, len(entries), PUT_EVENTS_MAX):
        if events.put_events(Entries=entries[start:start + PUT_EVENTS_MAX]).get("FailedEntryCount"):
            raise RuntimeError("Control bundle event was not accepted")


# Sources that rebuild the Gateway head with no new Control head: a succeeded hook-up run (HookupBindingRefreshRule),
# a Console stack update (GatewayHeadRebuildRule), a new approved configuration pin (host.py approved-configuration)
# and the owner's rebuild after a dead letter (host.py rebuild-head, DR25).
PIN_SOURCE = "aigp.approved-configuration"
OPERATOR_SOURCE = "aigp.operator.rebuild-head"
REBUILD_SOURCES = {"aws.states": "hook-up binding refresh", "aws.cloudformation": "Console stack update",
                   PIN_SOURCE: "approved configuration pin", OPERATOR_SOURCE: "operator head rebuild"}


def committed_hub_head(dynamodb, table: str, scope_ref: str) -> ControlBundleHead | None:
    """The hub scope's committed head item (the T3 commit point), read consistently; None before the first publish."""
    item = dynamodb.get_item(TableName=table, ConsistentRead=True,
                             Key={"pk": {"S": HEAD_KIND}, "sk": {"S": scope_ref}}).get("Item")
    return ControlBundleHead.model_validate_json(item["document"]["S"]) if item else None


def handler(event, _context=None):
    """Lambda entry point: publish the heads in the stream event."""
    import boto3

    config = OutboxConfig.from_environment()
    appconfig, events = boto3.client("appconfig"), boto3.client("events")
    table = os.environ.get(BINDING_TABLE_ENV, "")
    # No hook-up table: no binding is verified (fail closed).
    refs = binding_refs(boto3.client("dynamodb"), table) if table else {"verified": frozenset(),
                                                                        "quarantined": frozenset()}
    verified = verified_clients(refs, approved_client_binding_refs()) if config.gateway_head else frozenset()
    if event.get("source") == PIN_SOURCE and config.gateway_head:
        from aigp_console_api.providers.aws.platform_onboarding import configured_reference

        # host.py approved-configuration names the pin it deployed; raise until this reader polled it (async retry).
        if configured_reference().digest != event.get("detail", {}).get("sha256"):
            raise RuntimeError("The outbox has not read the new approved configuration pin yet")
    if event.get("source") in REBUILD_SOURCES:
        committed = ()
        if event["source"] == OPERATOR_SOURCE:
            # The committed hub head, not the Gateway head's copy: a dead-lettered hub record left that copy behind.
            found = committed_hub_head(boto3.client("dynamodb"), os.environ[STATE_TABLE_ENV], config.hub_scope_ref)
            committed = (found,) if found else ()
        return {"deployed": rebuild_gateway_head(config=config, appconfig=appconfig, verified=verified,
                                                 heads=committed, description=REBUILD_SOURCES[event["source"]])}
    batch, failures = batch_heads(event)
    publish_batch(batch, config=config, appconfig=appconfig, events=events, verified=verified)
    return {"batchItemFailures": failures}


def batch_heads(event) -> tuple[tuple[ControlBundleHead, ...], list[dict[str, str]]]:
    """The heads of the records before the first bad one, and that record as the batch item failure.

    Lambda retries from the reported record (ReportBatchItemFailures). A bad FIRST record raises instead, so the
    function errors (ControlBundleOutboxErrorAlarm), the mapping bisects to it and, after its bounded retries, sends
    it to the dead-letter queue; it never holds the shard or the good records before it.
    """
    found = []
    for index, record in enumerate(event.get("Records", ())):
        try:
            found.extend(heads({"Records": [record]}))
        except Exception:
            if index == 0:
                raise
            LOGGER.exception("Bad stream record %s; the records before it are published", record.get("eventID"))
            return tuple(found), [{"itemIdentifier": record["dynamodb"]["SequenceNumber"]}]
    return tuple(found), []
