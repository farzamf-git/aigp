# Consumer budget and observation projections

These are read-only, scoped projections of owner evidence. Catalogue registration, deployment readiness, measured application health, budget accounting and provider billing remain separate. The generic Console does not discover consumer ledgers or issue business calls.

Target (plan CTL-7, EXE-7): budgets come at five levels, the same in demo and
prod with only the amounts differing: account, LoB (spoke), use case, agent and
single session, each with its own limit and breach action (warn, throttle,
refuse). The per-session limit is enforced at the Gateway per request. See the
[platform planes page](../../docs/platform-planes.html) and the [implementation plan](../../docs/ROADMAP.md).

## Budget snapshots

An approved consumer publishes `ConsumerObservation(event_type="budget")` into its configured exact `ConsumerProjectionBinding` partition. The envelope retains the application, environment, authority scope, resource, owner, approved source, release, evidence class, traffic class and original observation/expiry times. The publisher owns native key/account/policy verification and immutable, conditional publication.

`BudgetPayload` preserves the existing `limit`, `reserved`, `usage`, currency, budget identity, scope, period and supported/configured action fields. `usage` is the legacy name for the committed budget balance. It is not proof of measured usage or an invoice.

The optional detail fields are:

| Field | Meaning |
| --- | --- |
| `committed_balance` | Independently read ledger commitment; equals `usage` when supplied. |
| `remaining_balance` | Observed allowance, exactly `max(0, limit - reserved - committed_balance)`. |
| `uncertain_liability` | Independently classified uncertain portion of the commitment. |
| `priced_usage_estimate` | Commitment portion backed by priced metered events; still an estimate, not a reconciled invoice. |
| `ledger_ref`, `evidence_refs` | Exact owner ledger and immutable proof references. |
| `window_start`, `window_end` | The counter accounting window, which may finish after the read time. |
| `counter_ref`, `counter_version` | Optional paired identity/version read from the actual native counter. |

Detailed amounts require ledger, evidence and an advancing accounting window. Known uncertain and priced portions cannot exceed the committed amount. Unknown portions remain absent; the Console does not infer zero or infer that every committed dollar is measured usage. It never adds uncertain liability or priced estimates to the commitment again.

Different scope/window counters remain separate rows. Application and agent counters may cover the same spending. The Console does not sum them into an invoice or a second balance. A stable budget identity cannot change currency, scope, period or known ledger. Reusing a counter version with conflicting balances or regressing its version fails the scoped query closed.

`ConsumerFinOpsProvider` selects the latest retained snapshot for each budget identity, retaining its original expiry. Expired evidence remains stale; reading it does not refresh it. Legacy payload serialization omits absent detail fields, retaining existing immutable observation bytes. Existing generic factories and exact-partition IAM are used; this change grants no additional ledger access.

The owner must publish genuine budget rows separately from successful request receipts. A priced-usage projection does not create a budget snapshot. Conservative UNKNOWN settlement must retain the owner commitments without inventing a `UsageEvent`, a price, a refund or a reconciled failure.

## Scoped resource drilldown

For an allocated workspace, `/v1/operations/resources/{resource_ref}` first resolves its exact persisted `RegisteredService` in that workspace. It requires operational and Registry read access. Its stored `service.provider_binding_ref`, falling back only to the same record reference, selects the observation resource. Browser input cannot select a provider module, native account or another feed.

The service composition attaches the fixed `ConsumerTelemetryProvider` to the already approved `ConsumerProjectionReader`. The reader checks exact application/environment/scope, approved resource/source/operation, bounded pagination and retention before returning content. It does not scan native resources or credential stores.

Trace access additionally requires `observability:read` and `evidence:query` in that exact workspace. Health-derived log summaries additionally require `health:read`; a trace grant does not disclose health implicitly. Lack of these grants skips the trace provider, or omits health summaries, while the permitted catalogue metadata stays available.

The response displays the catalogue record identity and preserves the queried physical/logical observation identity in `telemetry_resource_ref` and evidence references. This mapping establishes neither native ownership nor readiness. All provider results are revalidated against the selected resource/application/environment, including model instances, time bounds and closed payload schemas. Invalid or unavailable feeds return no partial spans or private error payloads.

The allocated Operations dashboard lists up to 100 exact persisted service records when Registry read is granted, grouped by their existing capability domains. These instances explicitly retain `registered` and `platform-catalogue-registration-only`; their inventory, deployed fleet and health remain empty. Control-only fields are withheld without Control read. The same records can be selected in Observability or opened from the asset inspector's scoped link.

The consumer owns the finite mapping: publish verified native metadata through the normal registration/configuration journey with the correct `provider_binding_ref`. Do not seed a synthetic `ResourceInstance` to make a trace bookmark work. Infrastructure readiness needs an independently approved observation binding; a successful measured request can support a bounded application-health observation only according to the owner's verified health policy.

`ConsumerTelemetryProvider` exposes closed measured spans and generated health-status summaries. It does not expose request/response bodies, tokens, arbitrary raw logs, or claim that its client/Gateway spans form a complete end-to-end tree. Persisted onboarding lifecycle records retain their own lineage and outcomes.

## Validation status

The model, projection and scoped HTTP tests use controlled owner/native feed fixtures. They exercise unknown amounts, exact microcosts, conflicting versions/currencies/windows, stale evidence, action-specific grants, foreign resources, private payload rejection and registration-versus-readiness separation. They do not certify a deployed consumer, native business outcome, ledger refund or provider invoice.
