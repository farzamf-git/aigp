# AIGP roadmap

Status reviewed **Tuesday, 27 October 2026**. This is the current backlog for
reusable product work and explicitly scoped provider acceptance. Shipped
contracts remain with their capability owners; application business rules,
provider accounts and deployment decisions remain with the adopting application.

Source implementation, controlled validation, signed publication, native
deployment and ordinary business acceptance establish different facts. A missing
provider run does not automatically mean that an SDK mechanism is missing.

## Target plan

The R01-R16 backlog below is today's status. The target design and its work
order live in the [platform planes page](../../docs/platform-planes.html) and
the [implementation plan](../../docs/ROADMAP.md):

- **Milestones:** demo D0-D3 (every function and journey step the demo edition
  shows), then production readiness P0-P3 on the production profile.
- **Durable runs:** a Step Functions backend on the durable port with the
  Executor's retry, cancel and drain (EXE-9). Temporal stays on the roadmap as
  two options: Temporal Cloud or self-run Temporal (`temporal-production.yaml`),
  with `temporal-validation.yaml` as the test aid for both.
- **Retrieval and connectors:** retrieval (RAG) is one Gateway tool; MCP
  servers are shared (hub) or spoke-level Gateway targets.
- **Roadmap items beyond P3:** prod key ownership moves from Build to
  Execution (v14); AWS context for agents as a governed Gateway tool or MCP
  server (v24); CloudWatch Omni (v28); Control in its own AWS account (gap 29).

## Current release and operating checkpoint

| Surface | Recorded status | Remaining evidence |
| --- | --- | --- |
| SDK 0.4.1 | Published signed artifacts and consumer attestation; immutable | Preserve original bytes and provenance |
| SDK 0.4.2 | Signed packages published and promoted from exact ab44 source; independent reader verified all six assets and promoted revisions; GitHub v0.4.2 attachments published | Preserve the generated receipt/attestation and exact release attachment bytes; both publication switches are closed |
| SDK 0.4.3 | Signed packages published and promoted from exact `4b214ac1` source; independently verified published artifacts and recorded consumer installation, qualified receiver attachment and Console Layer 5 | Fresh scoped business acceptance; previous releases remain immutable |
| SDK 0.4.4 development | Cross-session recovery/preflight and permanent accounting-identity source fixes merged; all 13 local gates passed at recorded `a45b0ad7` main | Separately select and sign the next publication and retention adoption; this development version is not an existing installation target |
| FinOps 0.3.3 | Exact `a3f0c8ad` source with SDK publisher pin `4b214ac1`; signed source/package publication, tool installation and final 16-record source import independently verified | Fresh ordinary/canary business acceptance; unreleased consumer guards require their own new publication and adoption |
| FinOps 0.3.2 | Historical source/packages published from exact 43cfd4ac source with the actual SDK 0.4.2 attestation; GitHub v0.3.2 attachments published | Preserve immutable release history; the selected installation is now FinOps 0.3.3 |
| Hosted Console | SDK 0.4.3 / FinOps 0.3.3 installation, D279 configuration and Layer 5 verified. Separately approved baseline migration, final source import and original hold closure completed; private API `0.4.0+baseline.recovery.1` remains installed | Dispatch remains paused. Review future traffic authority and private recovery-package replacement/removal separately, then verify business readback |
| Production Temporal | Implementation complete; provisioning and operating acceptance owner-deferred | New operating decision, refreshed cost estimate and guarded native acceptance |
| Public release preparation | Licensing, portable guides, fetched-ref secret scan and visual review complete for the recorded source set | Selected public attachments/channel; enable and verify GitHub private reporting when eligible/public |

Record later release, deployment and acceptance results from their actual
receipts. Package, Console API, consumer and authority-reference versions remain
independent. [Release controls](../release/README.md) own exact signed artifacts; the
public release preparation row above owns publication scope, and
[SECURITY.md](../../SECURITY.md) names the GitHub maintainer/reporting channel. GitHub Actions remains
disabled; use the [local gate](../../docs/local-validation.md).

### Interrupted-work completion audit

The 26 October completion audit separates work already verified from the next
required result. Earlier source, UI and release checks remain scoped evidence;
repeat them when changed inputs or an unresolved finding justify it.

| Workstream | Completed evidence | Next required result |
| --- | --- | --- |
| Guarded rollout | SDK 0.4.3 receiver attachment, Tool/Layer/Console installation, eight separately approved financial-record restorations, compatible binding2/baseline3 migration, final source16 import and original hold closure have independently verified receipts | Fresh scoped ordinary/canary acceptance and separately reviewed retention adoption. Financial TTL stays disabled; writer/source pauses and retained-role quarantines remain intact |
| FinOps and Console validation | Genuine five-role permissions (the Console roles before the 12 Dec five personas), artifact access, desktop/narrow screens, accessibility, dashboard/lifecycle interactions, persisted-state preservation and temporary-user cleanup verified | Successful ordinary business and canary journeys with authoritative cost/budget/health/trace evidence for the selected installed release |
| Source mechanisms | SDK hardening, transport-response preservation, accounting projections, scoped coordination and maintenance mechanisms implemented and released; unreleased source adds permanent accounting and replay-exclusion identities | R02 selected-endpoint logging coverage and separately reviewed R14 contract adoption and legacy migration below |
| Integration acceptance | Catalogue/API/Console and Development Kit implemented; selected synchronous framework adapters passed controlled checks; shared Gateway and identity configuration read back natively | Exact generated-source real CI/approval/activation and the separately selected provider acceptance gates in R01-R16 |
| Source and public preparation | Licensing, portable installation, notices, source/history secret gates, visual review and independent source-readiness review completed; expired SDK replay, mutable local recovery snapshots, cost-provider coverage and acceptance-window fixes merged in the corrected releases | The cross-session structural review now covers incomplete maintenance recovery, local parameter-constraint preflight and durable hosting preparation/error evidence. Public visibility/reporting/anonymous channel remain owner-selected launch work |

The receiver isolation and corrected receiver attachment stages released their
own signed holds. The final installation's expired original hold was later
closed through separately approved recovery, after compatible baseline
migration and complete final-source readback. Status is released at revision 2;
the physical fence is revision 12, epoch 6, unresolved false. The fresh recovery
permissions have expired and do not authorize traffic restoration, another
business attempt, retention writes or private-package removal. Preserve
retained uncertainty, writer/source pauses and quarantined roles. Do not repeat
a historical paid request to close its evidence gap. The
[27 October operating checkpoint](OPERATING_CHECKPOINT_2026_10_27.md) records
exact receipts and evidence limits.

## R01-R16: current work and next result

Named owners are capability roles. The table is the current status authority;
older problem statements and test totals remain in immutable review history.

| ID | Current status | Concrete next result | Owner |
| --- | --- | --- | --- |
| R01 | Runtime lifecycle/capacity-provider preflight released in 0.4.0; local validation passed | Certify the selected Runtime Instances capacity-provider configuration natively | Runtime / Delivery |
| R02 | Endpoint-specific logging recipe documented; read-only configured-route checkpoint recorded. FinOps selects a non-LLM tool, not an inference endpoint; inference delivery coverage remains unverified | Select the exact inference endpoint/API/model and privacy policy, then measure independently admitted request delivery using the [logging recipe](../execution/inference/LOGGING_ACCEPTANCE.md) | Observability / Inference |
| R03 | Native OBO mechanisms exist; selected downstream-provider certification remains open | Verify approved provider registration, audience/scopes, actor rules, Token Vault exchange and end-to-end OBO; workload M2M credentials alone do not establish delegation | Identity / adopting application |
| R04 | KMS-backed Private Key JWT configuration released in 0.4.0; local validation passed | Verify the selected downstream server's actual registration, signing settings and token exchange | Identity |
| R05 | Transport validation released in 0.4.0; response-preservation patch published in 0.4.1 | Verify the selected deployed transport preserves the actual delivered business result and request correlation | Gateway / Contracts |
| R06 | Console asset views implemented; shared Gateway binding has native read-back | Complete native Agent Registry certification and independently observe application assets; retire/escalate the reviewed unused provider-stuck target | Registry / Gateway / Operations |
| R07 | AIGP identity, five-role (today's roles) permission/artifact checks and persisted-state immutability natively verified; temporary-user cleanup complete | Verify ordinary-route enforcement and workload isolation against the selected Gateway | Identity / Gateway / Policies |
| R08 | Priced native settlement observed; fresh consumer acceptance remains pending | Deliver the scoped business response, verify reservation/denial and reconcile measured usage while preserving historical UNKNOWN obligations | FinOps / adopting application |
| R09 | Hosted identity/workspace/lifecycle checks passed; authoritative feeds incomplete | Deliver budget/usage/health projections and ingress-to-tool traces through approved CloudWatch readers; absent observations remain unavailable | Operations / Observability / FinOps |
| R10 | Durable-workflow workspace and production service implementation complete; controlled checks passed | **Owner-deferred:** provision and certify production worker/routing/replay/recovery/access only after the operating decision below | Durable Execution / Operations |
| R11 | Governed readiness/approval/lineage flow implemented; real adapter acceptance pending | Prove an exact generated bundle through approved plan and independent first-consumer activation | Build / Delivery / Onboarding |
| R12 | Alias/routing/release primitives and Console views implemented | Join the selected provider route, evaluation and actual running release with independently observed versions | Routing / Inference / Evaluation |
| R13 | Typed catalogue, API and Console implemented; controlled checks passed | Validate hosted trusted verifier, independent publisher/reviewer workflow and generated-source real CI | Registry / Build / Delivery |
| R14 | Scoped coordination and protected maintenance implemented; linked operation retains terminal nonacceptance. Reviewed migration resolved the installed profile/allocation mismatch and the original installation hold is closed. Permanent accounting identities are implemented in merged unreleased SDK and consumer source | Adopt matching signed retention contracts and independently review legacy migration before any expiry change or fresh acceptance; recovery does not establish business acceptance | Onboarding / FinOps / Gateway / Operations |
| R15 | Optional integration catalogue backlog | Add provider-owned channel/knowledge/data connectors with declared identity, purpose, entitlement and evidence contracts | Identity / Context / RAG / Gateway (target: retrieval as a Gateway tool) |
| R16 | Optional Development Kit released in 0.4.0; synchronous Strands/LangGraph adapters passed controlled checks | Validate generated source through real CI; add separate streaming/cancellation/durable adapter conformance when selected | Build / Core / Orchestration / Testing |

## Finite remaining implementation and operating decisions

**R14 recovery retention.** The unreleased storage version 1 retains accounting
facts and permanent replay-exclusion identities without physical TTL. Native
correlations, reservations, client aliases, routes, paid-attempt journals,
runtime usage markers and outbox facts keep their logical deadlines and original
amounts. Observation history remains a separate bounded policy. A terminal
operation does not make an old paid-attempt identifier reusable.

The source changes do not migrate existing records or re-enable production
expiry. Adoption requires matching signed SDK and consumer contracts plus
end-to-end read-only recovery evidence. A future bounded payload archival design
must retain permanent tombstones and prove exact archived evidence. See the
[accounting retention contract](accounting-retention.md).
See [coordination contracts](acceptance-coordination.md) and the
[adopter integration](../../apps/console/docs/onboarding-adopter-integration.md).

**R10 production Temporal.** Provisioning was deferred by the owner on
23 October 2026 after the reviewed **$355.14/month** public on-demand base estimate
in `us-west-2` (730 hours and one average NLB LCU). Refresh that base plus logs,
KMS, secrets, image/storage/traffic and consumer-worker costs before a new
operating decision. Retain the two-AZ private server/Multi-AZ PostgreSQL,
mandatory mTLS, certificate-bound namespace authority and bootstrap controls.
[Production hosting source](../../apps/console/infra/temporal_production/README.md)
is complete; provider failover, restoration and application acceptance remain
deferred. Temporal is optional and does not block another approved adapter.
Target (plan EXE-9, v27): this self-run stack is option 2; Temporal Cloud is
option 1. Both stay on the roadmap behind the durable port, and the plan's
Step Functions backend serves demo and prod meanwhile.

**R06 provider cleanup.** The recorded unused target is provider-stuck and
excluded from approved routes, policies and consumer admission. Its owner must
complete reviewed retirement or provider escalation while preserving the healthy
shared parent and failure evidence. This cleanup is distinct from registry and
ordinary-route acceptance.

**R13/R16 generated-source acceptance.** Prove the exact rendered bundle, source
inventory, dependency closure, real CI result, nomination, approval and observed
activation. Optional publisher, connector and framework work retains its declared
scope. See [governed marketplace](GOVERNED_MARKETPLACE.md),
[onboarding adapters](ONBOARDING_ADAPTERS.md) and
[application onboarding](APPLICATION_ONBOARDING.md).

## Acceptance and preserved history

The original unlinked `36f...` operation remains quarantined with its UNKNOWN
accounting and global fence. The separately linked `6abf1c17` operation closed as
`acceptance_not_established` without passed verification, refund or replay.
Its terminal disposition does not supply missing historical request lineage or
certify a delivered business response. Historical conservative commitments of
**$0.160005** and separately linked modeled usage of **$0.010005** retain their
recorded scopes; overlapping budget constraints are not additive costs or final
AWS invoice amounts.

Fresh acceptance needs exact source/release/configuration, current authority and
plan, ordinary/controlled classification, independent business read-back and
accounting proof. A catalogue entry is configured intent until observed. One
FinOps consumer's production/canary scopes do not establish multi-application,
another provider/framework, OBO, model inference or production Temporal
acceptance. Keep observed health, usage estimates, committed balances and native
billing evidence distinct.

The full original R01-R16 problem statements and deployment chronology are
preserved at the immutable
ab44 roadmap checkpoint (private history).
Past evidence remains historical; current owner guides are:

- [Runtime configuration](../execution/agentcore_runtime/README.md),
  [Identity](../shared/identity/README.md),
  [Gateway](../control_plane/gateway/README.md) and
  [Observability](../shared/observability/README.md).
- [Native acceptance](../../apps/console/docs/native-acceptance.md),
  [approved native adapters](../../apps/console/docs/approved-native-application-adapters.md)
  and [platform registration](../../apps/console/docs/platform-registration.md).
- [Enterprise operations](../../apps/console/docs/enterprise-operations.md) and
  [consumer budget/observability](consumer-budget-observability.md).
- Immutable [0.4.0 receipt](../release/releases/0.4.0.json),
  [0.4.1 receipt](../release/releases/0.4.1.json) and
  [0.4.1 consumer attestation](../release/attestations/0.4.1.json).
- [0.4.2 receipt](../release/releases/0.4.2.json) and
  [0.4.2 consumer attestation](../release/attestations/0.4.2.json), generated from
  native publication, exact promotion and independent reader verification on
  26 October 2026. Neither receipt updates a consumer deployment.

Close each table item with its exact owner evidence. Completed source/publication
checks can close independently of the named provider gates; deferred or optional
work does not create an open-ended publication blocker.
