# Isolated native Temporal validation

This optional AWS fixture proves the installed AIGP Temporal read adapter against
real workflows, activities, worker polls, queries and history in two separate
generic application namespaces. It does not deploy application business source,
certify an application, establish production readiness or operate a durable
enterprise Temporal service.

> **Target design (plan EXE-9):** Temporal Cloud and self-run Temporal are both
> roadmap options; the plan uses a Step Functions durable backend. This fixture
> stays as a test aid for both options. See [platform planes](../../../docs/platform-planes.html) and [the plan](../../../docs/ROADMAP.md).

The official Temporal development CLI documentation explicitly excludes
production use. This fixture therefore has one development SQLite server on one
encrypted EC2 disk. Production requires a reviewed Temporal Cloud or production
self-hosted deployment, durable databases, availability, backup, certificate
rotation, capacity and separate operational ownership.

## Boundaries and cost

One `t3.medium` instance is the maximum compute allocation, with IMDSv2, encrypted
20 GiB gp3 storage, SSM management and no SSH. The plaintext development server
and HTTP endpoints remain on loopback; the web UI is disabled. No NAT gateway,
load balancer, database, identity provider or unrelated stack is created.

The external endpoint is **publicly reachable over mandatory mTLS**, not a private
network endpoint. A protobuf-aware edge accepts only issued reader/worker
certificate identities. Each identity is restricted to its exact namespace and
a method allowlist. Readers cannot start, signal, cancel, terminate, poll or
administer workflows. Workers cannot register namespaces or alter deployment
routing. Metadata queries expose only the fixture's approved `aigp_status`
query. Page sizes and messages are bounded; upstream errors and authorization
metadata are not reflected.

Certificate material lasts 48 hours. The issuer key is discarded after issuance,
so additional grants require a new reviewed fixture. Read credentials and worker
credentials are separate, and every secret read pins an exact VersionId.
Compute keeps accruing charges until the stack is removed; certificate expiry
does not stop the instance. The validation disk is intentionally deleted on
teardown after evidence is exported.

## Prepare, review, deploy

Use `infra/temporal_validation/prepare.py --output <new-private-directory>` to
issue local certificates and prepare Linux runtime bytes. The CLI release comes
from the official Temporal repository, with the source URL and SHA-256 fixed in
`manifest.json`. Python SDK, gRPC and AWS SDK versions are explicit; the preparer
generates and enforces a Linux wheel hash lock. No application or AIGP source
implementation is copied into the fixture.

Compare the workstation clock with an authenticated AWS response `Date` before
issuance. If they differ, supply that timezone-aware AWS time through
`--issued-at`; the private preparation receipt records its clock source.
Validate certificate validity against the actual host clock before ingress.
Certificate issuer libraries stay on the owner workstation and are not
required by the minimal deployed server/worker bundle.

Create new validation-owned Secrets Manager records for the material files,
tagged with the prepared validation ID. Save only their exact `secret_arn` and
`version_id` references in a private JSON object keyed by the material filename.
Run the preparer again with `--references <references.json>` to seal a new bundle.
Upload those bytes under the receipt's content-addressed S3 key in a protected
versioned platform source bucket; retain the object VersionId and SHA-256.
Private key files must never enter the repository or a browser response.

Review `infra/templates/temporal-validation.yaml` through cfn-lint, the dedicated
`infra/guard/temporal-validation.guard` rules and a native change set. Supply the
exact existing VPC/subnet, discovered AMI, prepared validation ID, short-lived
version-specific S3 bundle URL, bundle digest and owned secret ARNs. Initial
`ExposeIngress=false` is mandatory. Do not update a shared stack or create new
Cognito resources.

The bootstrap verifies bundle bytes, reads pinned secret versions, starts the
loopback server and authenticated edge, then tests rejected anonymous TLS,
reader writes and another namespace. It starts separate versioned workers and
real workflows, and independently reads their status and history. Only a
complete result creates `/var/lib/aigp-temporal-validation/readiness.json`.
Inspect that exact instance through SSM, exporting its validation-only readiness
receipt before reviewing an update with `ExposeIngress=true`.

The optional `infra/temporal_validation/manage.py` owner tool provides
`prepare-native`, `inspect-plan`, `apply`, `readiness`, `plan-ingress`,
`teardown-plan` and `teardown`. It asserts the approved AWS account before native
operations, rejects plan changes outside its small resource set, and requires
live tagged stack/readiness reads before opening ingress. `apply` runs only a
reviewed addition change set; removal is a separately scoped teardown action.
Its private receipt records created secret versions and artifact coordinates,
never secret values. Do not invoke mutation actions until the relevant reviewed
plan is approved for this validation fixture.

After ingress opens, repeat these probes from an independent client and register
the exact executions with AIGP. Console profiles use only the per-namespace
reader certificate, private key and server CA secret VersionIds. Use the
instance's observed public DNS address on port443 and verified certificate
server name `aigp-temporal-validation.internal`.

## Generic coordinates and recorded evidence

The fixture has canonical applications `application:validation-a` and
`application:validation-b`, exact scopes `application-environment:validation-a`
and `application-environment:validation-b`, and `environment:validation`.
Native namespaces and task queues are `aigp-validation-a` and
`aigp-validation-b`; the workflow type is `AIGPValidationWorkflow`.

Workflow execution performs one real generic activity, waits for an authorized
signal and returns an independently checked scope digest when finished.
Workflow IDs include the immutable validation ID. The public metadata query
reports STARTING, WAITING or COMPLETE. A waiting fixture workflow is not a
business approval, and an observed poller is not independent compute or
application release certification.

Preserve the native server version, exact workflow/run IDs, events, real query
state, relevant task queue response, denied-method results, image/AMI and bundle
digests, secret versions and owning stack/resource IDs. Report local controlled
tests, cloud-native validation and hosted API observations separately.

## Teardown

First remove the optional approved connection artifact from the Console or mark
the validation source unavailable, so stale credentials do not appear connected.
Export immutable evidence. Refresh account and stack tags and compare the
validation ID plus all resources against the creation receipt. Remove only this
owned stack, then schedule deletion of exactly the created secret ARNs and
remove only the created bundle object version if retention does not require it.
Verify the instance, security group and role are gone.

Preserve shared Cognito, platform registry/state, Console infrastructure, other
applications, shared source buckets and required audit evidence. An unowned
resource, changed tag or foreign attachment blocks teardown until reviewed.
