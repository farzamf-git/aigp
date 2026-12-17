# AIGP production workflow service

Status: implementation retained; AWS provisioning deferred by the owner on
2026-10-23 after the monthly-cost review. No production resources, image uploads
or material secrets are created by this implementation. Native AWS application
acceptance, failover and restore tests remain deferred.

This is an owner-local AWS hosting adapter for the optional Temporal backend.
It does not add a Temporal requirement to AIGP runtime contracts or the
application onboarding protocol. Existing approved Temporal services remain
valid alternatives. This service is separate from isolated validation hosting.

> **Target design (plan EXE-9):** this self-run stack is roadmap option 2 and is
> not provisioned; Temporal Cloud is option 1, and the plan uses a Step Functions
> durable backend. "Application onboarding" becomes use-case onboarding (Builder
> onboards a build, Executor runs the deploy lifecycle). See [platform planes](../../../../docs/platform-planes.html) and [the plan](../../../../docs/ROADMAP.md).

The deployment starts with zero server tasks. A reviewed schema task prepares
the two PostgreSQL databases. Two server tasks then form a private cluster.
A short-lived client certificate initializes exact application namespaces,
and its grant is removed before the service can pass acceptance.

## Deployment and trust boundaries

| Boundary | Implementation |
| --- | --- |
| Hosting | Dedicated `10.80.0.0/16` VPC, two private application subnets and two NAT gateways across AZs. |
| Availability | Two Fargate tasks, each 2 vCPU / 4 GB, running native frontend, history, matching, worker and private internal frontend services. Co-location is a small initial deployment, not a claim of capacity for arbitrary enterprise workloads. |
| Client endpoint | Internal TCP NLB on 7233. TLS passes through to Temporal; there is no public proxy, plaintext backend, SSH, public task IP or ECS Execute Command. |
| Client authority | Verified certificate chain plus exact SHA-256 leaf fingerprint → current namespace role. CN, JWT, wildcard namespace, absent/expired grant and unverified certificate never grant authority. Native Temporal default authorizer enforces its API method metadata. |
| Peer authority | Separate private internode CA, mandatory client certificates and hostname verification. Internode ports admit only the server SG. Native internal frontend supports privileged system workers without granting external clients blanket administration. |
| Storage | PostgreSQL 17.6, Multi-AZ `db.t4g.medium`, 100 GB gp3, TLS with hostname verification against the bundled AWS RDS CA, KMS encryption, 14-day PITR, retention and deletion protection. |
| Runtime database user | `aigp_runtime`: connect, schema usage, row DML and sequences. No database/role/schema creation, superuser or replication. Schema-version and migration-history tables are read-only. |
| Migration identity | RDS-managed `aigp_migration` administrator secret read only by the one-shot schema role. Its exact version is pinned before execution. |
| Material access | Separate server, schema and namespace task roles. Every requested secret supplies exact ARN + version ID + stage; startup verifies the provider returned those identities. IAM permits only approved secret ARNs and stage labels. |
| Supply chain | `go.temporal.io/server v1.32.1`, own module sums, exact Python pins, reviewed custom ECR image digest and exact repository ARN. No source template, runtime or SDK decides the AWS hosting provider. |
| Evidence | Encrypted retained logs, Container Insights, database storage/CPU and unhealthy-target alarms. Native workflow history and application telemetry remain separate from infrastructure health. |

The default authorizer's namespace `writer` role allows native non-admin
mutations in that namespace. It does **not** implement AIGP business permissions,
workflow-specific permissions, queue-level permissions or human approval.
Use-case worker credentials belong to the exact application namespace and must
be retained inside the application boundary. The Console service uses a reader
credential for observation and scoped operation profiles for mutations; AIGP
authorization, policy, audit and human approval remain mandatory before those
operations. A namespace role alone is not enterprise policy certification.

The pinned server classifies `RegisterNamespace` as namespace administration.
Bootstrap therefore receives only exact reviewed namespace admin grants, never
system administration. Foreign namespace registration and cluster-level
`ListNamespaces` remain denied even while bootstrap is active.

## Files and operations

- `templates/temporal-production.yaml` provisions the infrastructure.
- `server/` compiles the pinned Temporal server and certificate claim mapper.
- `entrypoint.py` reads approved immutable secret references, validates material,
  creates mode-0600 task-local files and starts the server. It never migrates.
- `bootstrap.py schema` prepares/migrates both databases with the pinned
  `temporal-sql-tool`, under a database advisory lock.
- `bootstrap.py namespaces` registers an explicit bounded namespace list.
  Existing namespaces must have the same stack owner tag.
- `certificates.py` prepares private material locally. Its issuer keys and
  aggregate client bundle are marked **not uploadable**. Upload only a particular
  approved client credential into its own exact secret.
- `guard/temporal-production.guard` and focused infrastructure tests enforce the
  deployment boundaries.

Example local material preparation:

```sh
python apps/console/infra/temporal_production/certificates.py \
  --namespaces-json '["aigp-application-a","aigp-application-b"]' \
  --output /absolute/private/new-material-directory
```

This command has no AWS side effects and prints only file digests/upload policy.
Issued client/server certificates expire in seven days. The bootstrap
certificate expires in fifteen minutes; issue or refresh it immediately before
the namespace phase, **after** slow database provisioning. Issuer private keys
remain in the protected owner directory, or replace this preparation adapter
with the enterprise PKI issuer. They never enter an ECS task or material secret.

## Guarded deployment flow

1. Confirm account, Region, CIDR non-overlap, AZ capacity, available pinned RDS
   version/class, quotas and the reviewed monthly estimate. Validate the template
   with `cfn-lint`, guard and a nonexecuted CloudFormation change set. Check exact
   image digest/repository, private material ownership and secret references.
2. Upload the approved server material, runtime database credential and client
   policy to exact Secrets Manager ARNs with their KMS key and immutable
   `aigp-<sha256>` stages. Pin both version ID and stage in the template parameters.
   Never upload issuer private keys. Secret values are not template parameters.
3. Create the stack with `DesiredCount=0`. This creates retained state and network
   resources. Record the exact RDS-managed migration-secret version.
4. Review the schema task reference and run it once on private subnets with only
   `BootstrapSecurityGroupId`. Require `schema-ready` receipt and exit code zero.
   Migration stdout/stderr is captured and sanitized; no secrets appear in the
   receipt. A failure leaves server desired count zero.
5. Issue the bounded bootstrap certificate and update the immutable certificate
   policy version to include its fingerprint for at most thirty minutes. Set
   `DesiredCount=2` and require both native servers and database to be healthy.
6. Run the separate namespace task with its own namespace role/client secret,
   exact reviewed namespace list and the same stack owner ref. Existing foreign
   namespaces cause failure; they are never silently adopted.
7. Publish `certificate-policy-final` without any bootstrap grant, update the
   version/stage, and complete a rolling task replacement. Require both tasks to
   report the final approved version. Retire the bootstrap credential secret
   version after its receipt is recorded.
8. Attach the exported private client SG/subnets to the Console. Publish approved
   Temporal connection profiles through the existing owner adapter with the
   endpoint, TLS server name, exact namespace, queue, credential refs, access
   mode and deployment evidence. Do not embed credential values into the UI.
9. Run native acceptance: no certificate, wrong CA, unknown same-CN certificate,
   expired/revoked bootstrap, cross-namespace reader/worker access, reader write,
   foreign namespace adoption and unapproved operation must fail. Verify real
   workflow start/poll/query/history, approved human operations, audit and
   dashboard freshness. Verify a task replacement, AZ task loss recovery and
   restore to an isolated database before asserting production acceptance.

The NLB TCP health check confirms a socket; it does not prove a successful
application workflow. Infrastructure alarms and logs also do not prove trace
ingestion or governed application onboarding. Register production fleet assets
with their AIGP ownership/version/group tags only after matching provider
observations. Keep `aigp:production-ready=pending-acceptance` until the final
checks succeed.

## Operating and retirement requirements

Rotate server and application certificates **before seven days** with an
overlap: issue new leaf certificates, add their exact grants, approve new
immutable secret versions, update clients, roll servers, validate, then remove
old grants. Revoke compromised fingerprints by publishing a reviewed policy
version and replacing both tasks. A running task does not read a changed secret
stage implicitly. Expiry remains a fail-closed backstop.

Database schema upgrades run with desired count adjusted according to the
upstream compatibility plan, never automatically in server startup. Record the
before/after schema versions and tested rollback/restore plan; schema downgrade
is not assumed safe. The initial shard count is 128 and must remain stable
across restarts. Capacity expansion, detailed SLO metrics collection,
notification/SIEM destinations and retention settings require explicit workload
measurements and enterprise operating decisions.

Retirement drains application workers and outstanding workflows first. Revoke
client grants and stop server tasks, preserve receipts and backups, then remove
the load balancer's deletion protection with explicit owner review. The database,
KMS key and logs are retained by CloudFormation; delete them only under an
approved retention/restore plan. This deployment never deletes a shared COA or
validation resource.

## Primary implementation references

- Pinned server module and API:
  `https://github.com/temporalio/temporal/tree/v1.32.1/temporal`
- Native TLS, persistence and internal frontend configuration:
  `https://github.com/temporalio/temporal/blob/v1.32.1/common/config/config.go`
- Claims, API authorizer and roles:
  `https://github.com/temporalio/temporal/tree/v1.32.1/common/authorization`
- Pinned SQL schema command flags:
  `https://github.com/temporalio/temporal/blob/v1.32.1/tools/sql/main.go`
- AWS RDS trusted regional CA bundle:
  `https://truststore.pki.rds.amazonaws.com/us-west-2/us-west-2-bundle.pem`
- AWS Secrets Manager version/stage access:
  `https://docs.aws.amazon.com/secretsmanager/latest/apireference/API_GetSecretValue.html`

Local Go tests prove the actual pinned mapper/default-authorizer seam.
Local infrastructure and bootstrap tests are controlled checks. Neither is a
claim that AWS resources have been provisioned, provider restoration has passed,
or a production application has been accepted.
