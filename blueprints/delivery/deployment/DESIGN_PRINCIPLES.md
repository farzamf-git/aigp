# Design Principles

## 1. Intent before mechanism

Applications declare immutable resource intent. Planning and policy checks
happen before an AWS adapter is selected.

## 2. Consumer owns concrete topology

AIGP is reusable because it contains no Consumer names or deployment
inventory. A full-adoption application is an example consumer, not a special
case in the
library.

## 3. Dependencies are data

Resource relationships drive deployment and teardown order. Missing references
and cycles fail locally.

## 4. Destructive authority is explicit

An exact plan, digest, principal context, policy decision, ownership proof, and
appropriate profile are required boundaries. Hard teardown is distinct from
ordinary cleanup.

No resource may bypass the approved plan after execution begins.

## 5. Peer capabilities integrate through ports

Identity, Policies, Observability, Health, Config, CD, and IAM implementations
remain outside this package. Structural protocols preserve modularity and avoid
reverse dependencies.

## 6. Evidence is end-to-end and privacy-safe

Every governed action can be joined by plan digest, trace, opaque principal,
workload, and resource reference without leaking credentials or business data.

## 7. Data before keys

Consumers are drained before producers; retained data and asynchronous deletion
finish before KMS lifecycle changes. Legal retention wins over teardown.

Managed-service child deletion and provider-reported absence are dependency
barriers, not advisory warnings.

Provider adapters normalize asynchronous state into
`ABSENT`/`CREATING`/`READY`/`DELETING`/`FAILED`; the shared lifecycle engine
owns bounded backoff, terminal failure handling, request-ID evidence, and
verified absence.

## 8. AWS imports are lazy

Importing contracts, planners, profiles, or engines never authenticates or
touches AWS. Provider access occurs inside an explicitly executed adapter.

## 9. Compatibility does not define architecture

Legacy flat imports remain to prevent unnecessary breakage. The canonical model
is ownership-based inventory, planning, lifecycle, cleanup adapters, and
application composition.

## 10. Local and production behavior are visibly different

Local profiles allow no-op integration adapters for fast tests. Governed
profiles reject them before mutation, preventing accidental production use.

## 11. Approved bytes equal executed bytes

Nested metadata is recursively frozen and limited to strict JSON values.
Canonical hashing never falls back to `default=str`.

## 12. One controller per lifecycle surface

Deployment owns Memory/Gateway/Registry cleanup and coordinates Runtime owner
lifecycle through immutable platform/compute/cutover contracts. Consumer's
Runtime adapter owns provisioning; its promotion adapter owns named endpoints.
Capacity providers are optional Runtime-owner resources with governed
inventory, drain, ordering, and teardown. Unsupported AgentCore services are
explicit, tested gaps rather than implicit best effort.

## 13. Preparation cannot approve execution

Read-only inventory and digest creation are separate from mutation. Approval is
external and binds the real authenticated principal, change, account,
environment, application, digest, and exact ordered resources.
