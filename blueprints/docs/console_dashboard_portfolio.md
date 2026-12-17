# Dashboard portfolios and asset groups

Dashboards have a read-only use-case selection independent of the workspace used
for Control, Build and Execute. They default to all assigned use cases while
leaving the dashboard choice unopened. The selector can retain a subset or an
explicitly empty selection. Selection is stored in the URL and supports bookmarks
and browser history.

Target (plan OBS-1): the Execute persona (which holds the former observer
views) gets high-level views at three
scopes (use case, LoB/spoke, organisation) that click through to CloudWatch,
X-Ray and AgentCore Observability. See the [platform planes page](../../docs/platform-planes.html) and the [implementation plan](../../docs/ROADMAP.md).

## Authority and requests

Only descriptors returned by the authorized scopes API become query targets.
Composite allocations use their exact authority reference; legacy reads require
the same read action on both application and environment. Metadata visibility and
Build access do not grant operational reads.

The Console uses the existing per-workspace insights and operations endpoints,
with four concurrent reads at most. Request cache keys include the current actor
and grants. Response ownership is checked before display, including nested asset
instances, runtime authority, ledger events, budgets, routes and attention items.
A failed observation remains visible as unavailable and is excluded from its
counts and charts; independently available evidence can remain visible.
Resource cabinets and navigation retain the originating workspace.

Assets can group by architecture, use case/environment, project, type or purpose.
Application-wide baselines have a distinct label from environment-specific
inventory. Counts follow active filters. Inspector identity and exports qualify resource
references by workspace; matching raw references in different workspaces are not
merged or guessed. Registration, configured requirements, provider inventory and
deployment records keep their separate meanings.

An unqualified bookmark resolves only after every selected workspace has returned
successfully, and only when the raw reference is unique across that full
portfolio. Search and display filters cannot make an ambiguous reference unique.
An explicitly qualified bookmark can resolve its own available workspace while
others are loading or unavailable.

The existing use-case search, environment and observation filters remain
available. Details retain accountable owner, release, SDK, runtime, certified
configuration and deployment lineage. Fleet inventory consumes the selected
snapshots, so it does not issue an unscoped inventory request.

## Charts and evidence

Cost bars show exact owner-ledger amounts for recorded UTC days. An event needs
ledger identity, attribution and a window contained in that day. Currencies and
accounting classes remain separate. Duplicate event identities are excluded.
Cross-day events are not spread across dates; unknown or missing amounts are not
zero. The source table retains decimal precision even when the amount cannot be
accurately represented by the chart.

Runtime lines show measured invocation counts, errors and provider duration
statistics for their original binding, source and measurement period. Missing
periods remain gaps. Provider invocations are not labelled as verified end-user
requests. Period p95 values are not recombined into an application percentile.

Charts expose coverage, exclusions and source records. With no approved feed they
show an explicit empty state. Asset count bars describe returned inventory, not
runtime health. The Console retains its existing Cloudscape palette and
accessible, horizontally scrolling evidence tables on narrow screens.

Recent activity remains grouped by workspace. Application-scoped tasks retain
their recorded scope; an environment-only task needs an exact deployment-review
join before attribution. Retention management still applies to its authorized
catalogue and exact reviewed plan; the dashboard filter does not narrow that
operation.

This change introduces no consumer-specific fields or provider discovery.
Consumers continue to publish scoped observations through existing AIGP contracts.
The SDK release and enterprise control boundaries are unchanged. Validation runs
locally; GitHub Actions remain disabled.
