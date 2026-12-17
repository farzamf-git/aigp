# Enterprise Console validation matrix

The Console separates enterprise governance, agent composition, and production
execution. Visual affordances help an operator understand a decision; verified
identity, scoped authorization, immutable bindings, and durable evidence still
decide whether the API accepts it.

## Role and scope boundaries

The five personas are on `main`: Owner (platform) (`console-identity-admin`),
Control (`console-admin`), Build (`console-builder`), Execute
(`console-operator`, with the former observer and viewer reads merged in) and
Super user (`console-superuser`, every read plus the Owner's actions). The table
covers the three working personas; the Owner and the Super user are not in it. See [platform planes](../../../docs/platform-planes.html) and
[the plan](../../../docs/ROADMAP.md).

| Journey | Control | Build | Execute | Required proof |
| --- | --- | --- | --- | --- |
| Inspect authorized environments and applications | Yes | Yes | Yes | Only granted scopes appear; duplicate references are collapsed without combining distinct resources. |
| Set universal controls | Yes | No | No | Unauthorized direct API mutations return 403, independent of hidden navigation. |
| Inspect effective universal controls | Yes | Yes | Through certified deployment lineage | Builders receive the controls needed to compose; role grants do not expose another scope's manifests. |
| Edit composition and run CI | No | Yes | No | Both visual and edited-text submissions enforce the same control bindings and manifest validation. |
| Nominate a certified version | No | Yes | No | Nomination is durable intent, not authorization to prepare or execute a deployment. |
| Prepare, approve, and execute a plan | No | No | Yes | Candidate, target, exact plan digest, expiry, authenticated actor, and approval remain bound. |
| Inspect fleet, lineage, and releases | Yes within assigned scope | Releases within assigned scope | Yes within assigned scope | Lists and details have equivalent scope checks; source revision and candidate are traceable. |
| Archive unused candidate records from the working board | Yes | No | No | A reviewed dependency plan retains references required by production and audit history. |

The actual configured action grants remain authoritative. The user-facing role
names are an explanation of those grants, not a second identity system. A person
with explicitly combined assignments receives their union, while action-specific
scope checks continue to apply. Control is not an implicit execution
superuser.

Assignments do not combine permissions across workspaces. For example,
Control access to application A and Build access to application B does
not grant Control access to B. Navigation and direct bookmarks both check the
selected workspace before requesting its records.

## Behavioral checks

| Area | Positive journey | Negative or recovery journey | Evidence boundary |
| --- | --- | --- | --- |
| Navigation | Authorized role sees its working areas; direct authorized bookmarks load. | Unauthorized bookmarks show an access boundary and do not fetch privileged payloads. | Browser fixtures prove affordances; API tests prove authorization. |
| Scope selector | One option per safe reference with explicit resource kind and parent context. | Equal display names remain distinguishable; changing scope clears incompatible selections. | A displayed label does not merge application and environment permissions. |
| Control editor | Selecting a capability generates inspectable, editable manifest text; valid edits round-trip. | Invalid JSON, unknown fields, missing bindings, and weakened universal values are rejected before persistence. | Generated configuration is real Console manifest input, not evidence that its policy ran. |
| Build editor | A saved composition uses the effective universal control binding; graph selections generate editable code/config. | Manually removing or changing mandatory controls cannot evade the API gate; disconnected or invalid edges fail validation. | Build may nominate after certification; it cannot promote or execute. |
| Execution | Candidate setup, source, controls, target, review, approval, job events, and proof are connected. | Expired or changed plans cannot be approved; retries retain their idempotency binding. | A nominated candidate has no deployment effect until the reviewed execution path completes. |
| Fleet | Last verified releases identify who deployed what, where, and when. | Missing, expired, or unreported runtime observations show unknown/stale, never invented healthy status. | Deployment verification and current runtime health are separate observations. |
| Releases | SDK distribution versions and production agent versions have distinct records and lineage. | Empty production fleet stays empty; a certified but unexecuted version is not a production release. | The Console does not infer a running process merely from certification or CloudFormation success. |
| Right cabinet | Architecture and task-specific guidance open without losing editor context. | Keyboard focus, close/reopen, narrow screen, and stale/error state remain usable. | Guidance describes the shipped provider-neutral ports and the configured adopter. |
| Overview | Each stage displays at most two current records and exposes access to the complete authorized list. | Expired reviews are labeled expired; truncation does not delete referenced history. | Display limits and data retention are separate decisions. |

An in-flight command temporarily locks the workspace selector so its
acknowledgment cannot be associated with a different application. Navigation
remains available: if an operator opens Fleet while preparation or approval is
pending, the late response must not navigate back to Execute.

## Candidate retention

Retention must be decided from a consistent view of the relevant Console records.
The dry-run result should name every retained candidate and its blockers, and
every archivable candidate. A fresh dependency check is required when applying
the plan; a hash alone is insufficient if a new reference can appear between the
check and the archive.

Retain candidates referenced by nominations, deployment reviews (including
historical failed or expired reviews), promotions, production lineage, approvals
through their reviews, durable worker commands, active jobs, idempotency result
bindings, and evidence attributes. A candidate's own completed CI result and
creation evidence may accompany it into the archive: those originals and
idempotent lookup results must remain available. Records containing an
unrecognized reference shape require conservative retention or an explicit adopter decision. Do not
remove signatures, evidence, artifacts, queues, provider resources, or unrelated
identity state as a side effect of archiving candidate projections.

Reducing a column to two records is a presentation requirement. If more than two
records remain because they are referenced, the UI still shows two and explains
how to inspect the remaining history. Archiving does not sever that history to
meet a display count.

## Provider-neutral seams and truthful limits

Universal control selection describes enterprise requirements through existing
profile references and manifests. Adopters implement policy, CI, runtime,
deployment, health, and evidence ports; provider-specific identifiers remain
adapter-owned. The browser must not require AWS resource names to compose a
system.

Live validation proves only configured adapters and workloads. The reference
SSM/SQS workload is not proof that arbitrary Bedrock, AgentCore, MCP, or external
agent workloads ran. Fleet projections must preserve explicit unknown values
when no current runtime observation exists. Screen emulation does not establish
physical-device or all-browser coverage.

## Evidence sources

The local browser suites cover journeys, payloads, role visibility, scoped
bookmarks, stale responses, generated configuration, narrow layouts, and
accessibility checks. Their routed fixtures provide controlled browser evidence.
The API adversarial suite separately checks rejected direct requests, immutable
control bindings, retention dependencies, and conservative runtime projections.
Neither suite establishes a live provider outcome.

The native retention helper is read-only and binds its inspection to the
specified AWS account and existing application scope. Its output describes
live stored references and an archive preview; it does not apply cleanup.
Hosted validation and authenticated cleanup require their own recorded results.
