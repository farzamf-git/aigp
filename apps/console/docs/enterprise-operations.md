# Enterprise operating evidence

The Console's Assets, Access, Attention and FinOps views use one scoped
`GET /v1/operations/insights?application_ref=…&environment=…` projection. The
application selector identifies an authority workspace. An allocated application
uses its exact composite scope; its canonical application and environment labels
are separate coordinates, not grants.

This is a read model over AIGP owners and approved adapters. It does not replace
the registry, identity provider, policy engine, ledger, observability backend or
application deployment owner.

## Authority and field visibility

An operational reader needs one current Fleet or Execute action covering the
selected workspace. A Control reader can inspect Access without receiving
operational asset rows, attention counts, balances or native metric payloads.
Different actions and unrelated scope grants cannot be combined to authorize a
selected pair.

Allocated workspace resolution reads only its exact private binding partition,
then checks the current principal's security domain. Registry entries additionally
require `registry:read` in the exact composite scope. Native infrastructure and
metrics require both `health:read` and `observability:read` before provider calls.
The Console never discovers arbitrary cloud resources from submitted ARNs or
resource tags.

Allocation publishes only the exact workspace's display name, use-case reference
and owner reference alongside its binding. Catalogue readers do not need access
to the organisation directory, source repository or classification records to
display those labels. The labels are declarations and confer no permission,
admission or health.

Owner configuration requires Control read authority before data leaves the API,
including operational dashboards, resource cabinets, asset exports and helper
context. Environment-bound configuration requires the same action in its
environment. Application-wide controls retain their application-wide ownership.
Control-only responses cannot query operational FinOps adapters. Group directory
reads remain restricted to the selected application's assigned groups.

Asset counts describe only returned authorized rows. Truncation and adapter
availability remain explicit. A relationship must join two visible assets and
come from a registered system edge or an approved registry owner. Dotted names,
owner labels, parent names and topology edges do not establish permissions.

## Separate states

The asset projection preserves registration, admission, deployment,
infrastructure readiness and observed application health separately. Scoped
platform catalogue entries are metadata registrations. Allocation remains
quarantined; recording an approved service binding is not a native gateway route,
runtime deployment, verified budget enforcement or ordinary traffic acceptance.

Infrastructure evidence can confirm an exact approved, qualified Lambda version,
configuration digest, code hash and ownership binding. `ready` is infrastructure
readiness. Its `ordinary_traffic_verified` field is always false. A stale or
mismatched native observation cannot set current readiness or application health.
Measured CloudWatch populations carry their interval, statistic, unit and
coverage. Per-period p95 values must not be summed or presented as an end-to-end
application p95.

Missing runtime evidence and stale health are attention items when supported by
an actual deployment or observation. A pending human review does not become a
business approval. An environment-only review shared by multiple applications
cannot be arbitrarily assigned to a single application.

## Approved registry adapter

Set `AIGP_CONSOLE_ASSET_CATALOGUE_FACTORY=module:function` only through approved
deployment configuration. The factory returns an `AssetCatalogueProvider` with:

```python
def query(*, application_ref: str, environment: str, limit: int) -> AssetCatalogueEvidence:
    ...
```

The result contains exact scoped `EnterpriseAsset` rows and
`EnterpriseAssetEdge` relationships, a source and an explicit truncation flag.
Rows, instance coordinates, authority scopes and relation endpoints are checked
before projection. Invalid or foreign adapter results produce an unavailable
adapter status without leaking partial rows or hidden counts.

An adapter can register agents, model aliases, tools, knowledge and data
bindings, contracts, shared services and runtime inventory. The Console does
not infer a model alias from a route name, a parent from a dotted asset name,
an assessed risk from a label or active admission from catalogue presence.
Risk requires its assessment source and time.

## Approved FinOps adapter

Set `AIGP_CONSOLE_FINOPS_FACTORY=module:function` only through approved deployment
configuration. The factory returns a read-only `FinOpsEvidenceProvider`:

```python
def query(*, application_ref: str, environment: str, limit: int) -> FinOpsEvidence:
    ...
```

The adapter obtains actual scoped ledger observations and budgets independently
from a trusted FinOps owner. It must not return aggregate account invoices as an
application's cost or use client labels to invent attribution. Each evidence row
binds its application and environment, source, currency, interval and freshness.
Native queries are bounded. The request cannot choose an import or provider.
An authorized allocated workspace can query its approved ledger while its
runtime inventory is empty, for example to show actual reservations. This
query does not create runtime presence or an observed balance.

The categories `reservation`, `priced-usage`, `shared-infrastructure`, `billed`
and `unclassified` are distinct. Missing evidence has a null amount and
`unavailable` status. Legacy amounts without accounting classification remain
`unclassified`; they are never silently treated as an invoice.

Only distinct fresh owner-ledger events in one category and currency establish
an additive category amount. Duplicate event identities fail closed. Individual
unclassified or unkeyed values remain visible with a `not-additive` summary.
Shared infrastructure requires an approved attribution rule. Overlapping budget
scopes and separate accounting categories are never added into one total.
Decimals serialize as strings to preserve accounting precision.

Reviewed limits are `configured-only` until a real ledger supplies balances.
They have null usage and reservations and offer no unsupported breach action.
An observed budget carries its own freshness. Notify, reject, throttle and model
fallback appear only when the selected adapter actually supports the action.
This read model does not mutate a budget, silently substitute a model or execute
an enforcement action.

## Acceptance boundary

Controlled tests cover exact scope pairs, composite versus canonical grants,
cross-domain denial, private owner fields, helper context and counts, native
adapter rejection, decimal accounting, duplicated ledger identities, missing
observations, stale infrastructure and parent/child relationships.

Live registration validates native persistence and authorization. Live runtime
readiness validates the actual approved infrastructure and measured provider
window. Full application acceptance additionally requires consumer-owned source,
contract/configuration validation, native delivery and boundary effects,
independent read-back, governed traffic and attributed usage evidence. Those
ports remain closed if they are unconfigured.
