# Isolated native acceptance

`apps/console/infra/tools/native_acceptance.py` prepares two generic applications
with fixed approved identities: `application:validation-a` and
`application:validation-b`, each in `environment:validation`. Their authority is
their own `application-environment:validation-a/b` composite partition, with
`organisation:aigp-validation` and `security-domain:aigp-console`.

This is an adopter validation tool. It does not modify application repositories,
introduce business schemas, deploy the Console, or grant account-wide discovery.

## Stages and ownership

1. `prepare` creates a new private directory, run identifier, settings, ownership
   journal and disposable CloudFormation template. It does not make cloud calls.
2. Validate that exact template with `cfn-lint` and `cfn-guard`. `provision`
   additionally runs native template validation and a create-only change set,
   checks its exact seven resources and `describe-events` validation, then
   rechecks the unchanged plan before executing the authorized stack.
3. The stack contains two 128 MB, three-second synchronous Lambda functions,
   immutable qualified versions, a logging role limited to two owned log groups,
   and three-day log retention. There is no public endpoint, provisioned
   concurrency, VPC, gateway route or application workload.
4. Three suppressed-invitation Cognito identities get run-owned groups: one
   operator can allocate under the validation organisation and register in the
   two exact composites; each observer has read actions for only one composite.
   Existing authorization mappings are preserved. Existing all-plane
   administrator locators can enter the private actor map after current group
   verification; that lookup adds no permission or group membership.
5. `upload --source-revision <frozen-commit>` validates the closed approved
   configuration, writes it create-only to the independently verified private
   versioned manifest bucket, and checks exact version and byte readback.
   Root hosting consumes the resulting `platform-parameters.json` and
   `identity-parameters.json`; the validation tool never modifies hosting itself.
6. `synthetic` makes exactly three synchronous calls per qualified test function.
   It verifies exact fixed safe output. These probes are controlled synthetic
   traffic, never verified governed business traffic.
7. After hosting, `validate` uses the actual hosted Cognito OAuth flow, then
   performs allocation, registration input, preview, human approval, apply,
   durable polling and independent readback over HTTP for both applications.
   It checks application isolation, canonical/environment pivots, read-only
   observers, public counts, helper authority and private actor locator absence.
8. Validation deletes its ephemeral users and empty owned groups in `finally`.
   Cleanup cross-checks immutable subject and marker; a group acquired by any
   other consumer is preserved. Tokens and passwords are removed. The native
   stack remains visible for authorized UI review until explicit teardown.
   `delete-stack` requires the exact account, stack ARN, name and ownership tags.

All local settings, identities, tokens, profiles and journals use a private
0700 directory and 0600 regular files. Error reporting and exchange evidence
contain only role, method, path and status; no authorization headers, passwords,
OAuth token responses or arbitrary native error text are reflected.

## Acceptance limits

Eight per-application catalogue entries cover registry, contracts, gateway
binding intent, policy, FinOps binding intent, observability, existing identity,
and the generic runtime. Shared entries prove owned metadata registration and
independent readback. They do not prove native gateway enforcement, workload
identity delegation, actual ledger billing, policy decisions or ordinary traffic.

Native runtime observations independently check qualified version, code hash
and exact ownership tags. CloudWatch records carry their source, window,
statistic, period and coverage. Synthetic points may arrive after the next
complete five-minute boundary; an empty metric population remains unavailable.
Infrastructure readiness, admission and observed application health remain
separate: registration stays quarantined, business health unknown, and
`ordinary_traffic_verified` false.

Controlled tests exercise the actual HTTP registration workflow and security
boundaries. They are not substitutes for the recorded native acceptance run.
