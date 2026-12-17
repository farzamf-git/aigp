# Closed shared Gateway bootstrap

> **Superseded (plan EXE-3):** the E1 flow (`onboarding/e1_flow.py`) runs these
> steps in the one setup order (execution role, Gateway, shared MCP targets,
> baseline policies, interceptors), adopts what already verifies with zero create
> calls, passes outputs as typed state and signs a platform-facts receipt. This
> page stays as the reference for the three stage rules that
> `tools/shared_gateway_bootstrap.py` still validates; do not run it by hand.

The foundation and dedicated execution-role templates break the native Gateway
ARN/role/interceptor cycle in three reviewed transitions. These are operator
deployment stages, not application onboarding stages. No application-specific
source or consumer permission is introduced by this sequence.

> **Target design (plan X-2, EXE-1):** the new demo uses its own AIGP demo
> Gateway `aigp-np-gw` (policy engine `LOG_ONLY` in demo, `ENFORCE` in prod);
> the existing `aigp-shared-gateway` used in the examples below keeps serving
> the older demos and is not touched. See [platform planes](../../../docs/platform-planes.html) and [the plan](../../../docs/ROADMAP.md).

| Stage | Gateway clients | Role trust | Invocation grants | Gateway encryption |
| --- | --- | --- | --- | --- |
| Foundation disabled | No Gateway | No role required | None | Routing table and policy engine use the platform CMK |
| Bootstrap | One reserved, unissued client identifier | Same account, reviewed Gateway name prefix, UTC expiration | No target/Lambda effects; exact engine read plus bounded create-time CMK access | Platform CMK supplied at creation |
| Pinned | Reserved identifier remains | Exact independently observed Gateway ARN | No Lambda invocation; exact Gateway CMK context only | Same platform CMK; foundation remains closed |
| Final | Explicit approved workload clients | Same exact Gateway ARN | Only the two immutable interceptor Lambda versions; during a code roll also the two versions the Gateway calls now (`Previous*InterceptorLambdaArn`, from the live-state register), until the next final | Platform CMK |

All Gateway stages use the existing policy engine in `ENFORCE`. Neither template
creates a Gateway target or a Cedar policy. Zero policies means no implicit
permission to invoke a tool. Final activation still requires the existing
reviewed onboarding, route, target and policy mechanisms before an application
can use a governed route.

## Evidence and bounded authority

The execution role trusts `bedrock-agentcore.amazonaws.com` with
`aws:SourceAccount` and the documented
`gateway/${GatewayName}-*` bootstrap ARN prefix. This is a temporary prefix
inside one account and region, not an exact identity: another actor authorized
to create a Gateway with the same prefix could match it during the bootstrap
window. Bootstrap has no target effects or Lambda grants, admits no existing
client, and has no published approved configuration. Pinning removes that
prefix trust.

`BootstrapExpiresAt` rejects new role assumptions after its UTC deadline. It
does not revoke already issued temporary credentials. The role's session
duration setting is one hour; service-managed session behavior must be checked
in native evidence. Its bootstrap permissions remain effect-free independently
of that deadline. Its four bootstrap Gateway KMS permissions independently
require `aws:CurrentTime` before the same deadline, so those identity-policy
permissions stop allowing requests after that time, including for already
assumed sessions. This deadline does not expire previously created KMS grants:
their separate authority must be inspected in the native grant inventory and
constrained to the exact new Gateway before proceeding.
Normal cryptographic requests permit only the exact platform key through
AgentCore, under the reviewed Gateway-name/account/region encryption-context
prefix. A separate create-time key-validation statement permits only
`kms:GenerateDataKey`, with the global `aws:PrincipalAccount`
set to the platform account, and only for the service-generated
`GenesisMCPTargetTargetEncryption` role-session suffix. It retains the same
UTC deadline and exact key; it permits neither decryption nor grant creation.
The role is assigned exclusively to AgentCore, so the session-suffix condition
does not grant authority to a different role or caller.
New grants require
`EncryptionContextSubset` and nonempty `Decrypt`/`GenerateDataKey` operations.
Pinning removes these four temporary statements. CloudFormation can check the
timestamp shape, but cannot
compare it with the current clock: the read-only validator enforces freshness
and the maximum 15-minute interval before the operator changes AWS.

The bootstrap receipt is a closed JSON object:

```json
{
  "schema_version": "aigp.gateway-bootstrap.v1",
  "account_id": "123456789012",
  "region": "us-west-2",
  "gateway_name": "aigp-shared-gateway",
  "policy_engine_arn": "arn:aws:bedrock-agentcore:us-west-2:123456789012:policy-engine/observed_engine-id",
  "source_revision": "0000000000000000000000000000000000000000",
  "observed_at": "2026-10-25T12:00:00Z",
  "expires_at": "2026-10-25T12:10:00Z",
  "target_count": 0,
  "permit_policy_count": 0,
  "approved_configuration_present": false,
  "bootstrap_client_id": "reservedunissuedbootstrap",
  "existing_client_ids": ["actualproductionclient", "actualvalidationclient"],
  "evidence_refs": [
    "retained-evidence:native-target-inventory",
    "retained-evidence:native-policy-inventory",
    "retained-evidence:approved-configuration-absence"
  ]
}
```

These values are illustrative and cannot authorize a real deployment. The
operator records actual account/region, the committed source revision, native
policy/target reads, the absence of a published usable approved configuration,
and **all** existing production and validation clients from the AIGP-owned
identity directory. The reserved identifier must be absent from that inventory;
do not issue a client secret or token for it. AWS documentation describes
AllowedClients as token claim matching but does not establish whether Gateway
creation also checks client existence. Native creation must verify that behavior;
do not replace the reserved identifier with a working consumer client if it is
rejected.

The receipt digest is SHA256 of canonical sorted-key UTF-8 JSON with compact
separators. It binds retained evidence and parameters; it is not a signature,
platform admission, proof of the evidence's contents, or permission to deploy.
The validator does not contact AWS. An authorized operator must independently
review the evidence before using its result.

The Gateway templates take no `SourceRevision` (T1.3): nothing read it, and a
new commit only moved the step fingerprints. The bootstrap receipt is frozen
history; its `source_revision` is reported as `original_bootstrap_source_revision`.
A pinned or final transition at a later commit needs no source override and no
new receipt. All account, key, Gateway, client and qualified-version fences still apply.

## Exact deployment sequence

1. Commit and review both templates and guards. Obtain native account, policy
   engine ARN, platform CMK ARN and AIGP-owned Cognito pool. Confirm no targets,
   no permit policies, and no usable approved configuration. Create a fresh
   closed receipt and its digest; record the change-set/plan evidence. The
   deployment operator's `iam:PassRole` must be scoped to the resulting dedicated
   role and intended AgentCore service. The Gateway execution role cannot
   change its own trust or create Gateways, targets or policies.

2. Create `shared-gateway-execution-role.yaml` using:

   | Parameter | Bootstrap value |
   | --- | --- |
   | `Stage` | `bootstrap` |
   | `GatewayName` | Receipt's exact reviewed name |
   | `PolicyEngineArn` | Receipt's native engine ARN |
   | `PlatformEncryptionKeyArn` | Exact platform CMK |
   | `BootstrapReceiptDigest` | `sha256:` digest |
   | `BootstrapExpiresAt` | Receipt's UTC deadline |
   | `ExactGatewayArn` | Empty |
   | `RequestInterceptorLambdaArn`, `ResponseInterceptorLambdaArn` | Empty |

   Creating this role alone enables no invocation. Read its
   `GatewayExecutionRoleArn` output.

3. Prepare foundation parameters and run the paired validator before applying
   the foundation change set:

   | Parameter | Foundation bootstrap value |
   | --- | --- |
   | `UserPoolId` | AIGP-owned pool |
   | `PlatformEncryptionKeyArn`, `GatewayName` | Same reviewed values as the role |
   | `EnableGateway` | `true` |
   | `GatewayStage` | `bootstrap` |
   | `GatewayExecutionRoleArn` | Dedicated role output |
   | `BootstrapClientId` | Reserved, unissued identifier |
   | `BootstrapReceiptDigest` | Same digest |
   | `ApprovedClientIds`, `PinnedGatewayArn` | Empty |
   | Both interceptor ARN parameters | Empty |

   Parameter files for the validator are JSON mappings from parameter names to
   values, not CloudFormation's list-of-ParameterKey/ParameterValue envelope.

   ```sh
   python apps/console/infra/tools/shared_gateway_bootstrap.py \
     --role-parameters reviewed-role-parameters.json \
     --gateway-parameters reviewed-foundation-parameters.json \
     --receipt retained-bootstrap-receipt.json
   ```

   Apply `shared-services.yaml` only after validation and review. Read the
   actual `GatewayArn`, `GatewayId` and `GatewayUrl` outputs, and independently
   retain `GetGateway`, target-list and policy-list evidence. Confirm native
   state has the reserved client, no interceptors, zero targets, and `ENFORCE`
   with zero permit policies. Verify `kmsKeyArn` is the exact platform CMK
   at creation. Retain before/after CMK grant inventory: new Gateway grants must
   constrain the exact observed ARN and contain only approved operations. An
   unexpected sibling-context grant fails bootstrap review.

4. Pin the execution role: set `Stage=pinned` and `ExactGatewayArn` to that
   independently observed native ARN, preserving the original receipt digest,
   deadline and source lineage. Keep both interceptor parameters empty. Validate
   the role/foundation pair again. Apply the role change before configuring
   consumers. Exact ARN must match the reviewed account, region and name. This
   phase grants only exact-engine evaluation and narrowly scoped CMK access;
   it grants no Lambda invocation.

   The platform CMK policy must independently permit the dedicated role/service
   path. In every stage, `GetPolicyEngine` also needs caller-context
   `kms:Decrypt` on the exact engine CMK, constrained by its exact
   `aws:bedrock-agentcore-policy:policy-engine-arn` encryption context. This
   caller-role path does not assume a forward-access `kms:ViaService` value.
   This engine-read permission creates no grant, encrypts no data, and grants no target
   invocation. The engine's existing service grants do not replace this caller
   identity permission. The native October 25 bootstrap failure confirmed that
   distinction through a denied caller-context KMS read; role assumption had
   succeeded. Gateway permissions after pinning constrain `kms:ViaService`, the exact
   `aws:bedrock-agentcore-gateway:arn` encryption context and CreateGrant
   operations. The existing CMK-encrypted policy engine has a separate AgentCore
   service-grant/key-policy path and encryption context; this role template does
   not rewrite the engine's key policy.

5. Deploy the separately reviewed interceptor template using the exact role,
   Gateway ARN, the artifact pin and the foundation's `approved-configuration`
   AppConfig profile IDs. The approved configuration itself is not a stack
   input: `host.py approved-configuration` deploys its pin to that profile and
   the functions read it at run time (DR24 A1). Obtain immutable, numeric
   request/response Lambda version ARNs; a version's `Description` is its
   `CodeSha256`, so a new version comes only with new code (DR24 A2).
   This deployment must not create a permit policy to bypass a native canary.

6. Set the role's `Stage=final`, retain the same `ExactGatewayArn`, and populate
   its two qualified interceptor ARNs. Set foundation `GatewayStage=final`,
   `PinnedGatewayArn` to the same ARN, and the identical interceptor versions;
   clear `BootstrapClientId` and explicitly supply approved workload clients
   excluding the reserved identity. Keep receipt provenance on both stacks.
   Validate the paired parameters. Apply the final role and foundation change
   sets. The Gateway update preserves its creation-time CMK and adds interceptors; native
   readback must confirm exact versions, encryption and admission.

7. Publish usable platform configuration only after these independent native
   reads pass. Add approved application routes/targets and policy through
   existing control-plane review and admission. Verify real denial, scoped
   positive invocation, unchanged payload, evidence correlation and
   cross-application separation. CloudFormation success and this validator's
   `native_acceptance=false` output are not live acceptance.

If bootstrap expires before native Gateway creation, stop and review new
evidence/deadline. If the Gateway already exists, tighten to its exact ARN and
repair while remaining closed; do not return an existing Gateway to prefix
trust. Retained resources require an explicit owned teardown plan rather than
implicit stack deletion.

An October 25 native finalization failed with `KMS key cannot be updated for an
existing gateway`. The Gateway had been created with service-default encryption.
Although the CloudFormation reference marks `KmsKeyArn` as updateable without
interruption and the SDK exposes it on `UpdateGateway`, those schemas did not
establish that the actual transition would succeed. This blueprint supplies the
same CMK in bootstrap and final stages.

Recovery requires a separately reviewed owned recreation while closed: remove
only the exact old Gateway targets and permit policies, remove its logical
resource with retention, explicitly delete the retained native Gateway, verify
its absence, then issue a fresh zero-target/zero-permit bootstrap receipt.
Preserve the shared engine, routing table, clients and records. Recreate with
the CMK, pin its new ARN, rebuild exact ARN-bound interceptor configuration and
permissions, then recreate only reviewed routes/policies and publish their
independently verified configuration. Old ARN receipts, targets, interceptor
pins and usable configurations cannot authorize the replacement Gateway.

Native CMK-at-creation validation on October 25 also denied `GenerateDataKey`
for the execution-role session `GenesisMCPTargetTargetEncryption` (CloudTrail
event `db9fc052-50b8-42f6-b2a7-5dbe9922981f`). That denied event withheld its
request parameters. A successful, same-second creator request used the exact
key with `numberOfBytes=32` and no encryption context. This evidence supports
the narrowly isolated key-validation path; it does not prove the
denied request's complete context. A second creation attempt at 11:54:07 UTC
still failed with that exact role-session check while retaining
`kms:ViaService`, before the deadline and after its new policy was read back.
This supports testing a direct service-role preflight separately from a
forward-access session. A third attempt at 12:02:37 UTC also failed while using
`kms:CallerAccount` and requiring absent encryption-context keys. Its denied
request parameters remained unavailable, while the exact role principal ID
confirmed the service-session suffix. The validation statement therefore uses
the documented global `aws:PrincipalAccount` rather than assuming a KMS-specific
caller or encryption-context predicate. That temporary key-validation exception
granted no `Decrypt` or `CreateGrant` and was subsequently replaced by the
mandatory observed encryption-context conditions described below. No
contextless data-key exception remains in the current blueprint.

The fourth creation reached the policy-engine check after key validation passed.
Native CloudTrail recorded an underlying `kms:Decrypt` denial for
`GenesisPolicyEngineCheck` (event `6246aa9c-197a-4962-86a1-ce8448c4d46e`) with
no identity-policy permission. This engine-read statement retains the exact
CMK and engine encryption context while allowing the direct caller path without
`kms:ViaService`. It cannot decrypt Gateway, log, database or other engine
ciphertext. A subsequent role request recorded `DryRunOperationException` with
the exact engine context (event `975bc6d6-bbfb-4c95-aede-60fda6208f5f`): its
permission check would have succeeded. This proves that check, not a complete
Gateway deployment or application transaction.

That subsequent creation exposed the actual Gateway encryption context in a
successful role `GenerateDataKey` call at 12:25:12 UTC (event
`f1615c5f-bd5c-4e1b-9dae-ea841a17b5e0`). Its required identity keys were
`accountId` and `gatewayId`, accompanied by `uniqueRequestId` and
`aws-crypto-public-key`; the documented `aws:bedrock-agentcore-gateway:arn`
key was absent. The same role/session then received an underlying `Decrypt`
denial (event `dce1e132-6554-45d9-8dbf-00cfe128850d`), with its request
parameters withheld. The observed direct-role context is therefore supported
as a separate data permission:

- Bootstrap requires the exact CMK, global principal account and context
  `accountId`, a context `gatewayId` under the reviewed name prefix, the
  observed `GenesisMCPTargetTargetEncryption` session and the receipt deadline.
  Both `Decrypt` and `GenerateDataKey` require that context; neither permits
  absent identifiers, foreign accounts or keys. The deadline remains at most
  15 minutes and also restricts already-assumed sessions.
- Pinned/final require the exact CMK, principal/context account and exact
  Gateway ID extracted from the independently observed `ExactGatewayArn`.
  CloudFormation's ARN parameter pattern and operator validation reject
  malformed or foreign ARNs before the suffix is extracted. Later service
  session names are not assumed from the bootstrap request.
- The documented ARN context plus forward-access `kms:ViaService` data path
  remains for that explicitly documented service variant. Its constrained
  grant path also remains; no unobserved direct-role `CreateGrant` permission
  was added.

The primary Gateway encryption page fetched that day (SHA256
`bdf3bae8ac53bde42f0bdd6749f9089e85889fc352b3f40b9b3174996be7ce04`)
still documented only the ARN context and `kms:ViaService`. The independently
read CloudTrail events demonstrate a different context for this creation
path. Supporting the observed account/ID variant does not establish native
Decrypt acceptance: that remains a required subsequent readback and live
validation gate. Neither local condition tests nor the engine dry-run check
may be reported as full provider acceptance.

## Observed native target encryption

The October 25 native target attempt demonstrated a second direct execution-role
data path. Successful `GenerateDataKey` events
`c40e5d52-adde-48aa-b97c-926c6c43547f` at 12:51:50 UTC and
`b26ab87f-e364-44fb-bf07-49ca8b73deff` at 12:51:51 UTC used the exact platform
CMK and encryption context `aws:bedrock-agentcore-gateway:arn` equal to the
independently observed Gateway ARN, plus an AWS cryptographic public key. That
target context contained no `accountId`, `gatewayId` or target-name field.
The native `GenesisEndpointEncryption` role session was direct rather than
forward access through `kms:ViaService`.

Pinned/final roles therefore allow `Decrypt` and `GenerateDataKey` on the exact
approved key with the exact global principal account and exact observed Gateway
ARN context. The dedicated role's trust remains bound to that native Gateway
and account. Session names are diagnostic observations, not permanent policy
contracts. Bootstrap has no corresponding target-data permission. The
documented forward-access context/grant paths and the separately observed
Gateway-creation `accountId`/`gatewayId` path remain constrained independently.
No contextless permission, new grant permission, arbitrary key or invocation
right is introduced.

Failed `Decrypt` events from the target attempt withheld request parameters;
the successful data-key event exposes the context, while native retry and
read-back must still verify decryption and target readiness. These observations
do not certify an application or prove ordinary request accounting.

## Primary references and local validation

Verified primary documentation was fetched directly and retained with hashes
and excerpts under `implementation/2026-10-25/shared-gateway-bootstrap` in the
task workspace:

- AWS AgentCore Gateway prerequisites and role trust:
  `https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway-prerequisites-permissions.html`
- Native policy permissions:
  `https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy-permissions.html`
- Gateway encryption and context/grant restrictions:
  `https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway-encryption.html`
- Separate policy-engine encryption:
  `https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy-encryption.html`

The encryption recovery additionally uses these primary references, retained
with hashes and excerpts in `implementation/2026-10-25/shared-gateway-kms-recovery`:

- KMS encryption-context/grant-condition applicability:
  `https://docs.aws.amazon.com/kms/latest/developerguide/conditions-kms.html`
- CloudFormation Gateway schema (not proof of native update acceptance):
  `https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-resource-bedrockagentcore-gateway.html`
- IAM role principal identifiers and condition-key availability:
  `https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_policies_condition-keys.html`

Focused tests evaluate actual CloudFormation stage branches and prove closed
bootstrap, exact pinning, final version grants, deadline and receipt lineage
rejection. Both templates also require CloudFormation lint and their guard
rules. Empty defaults on conditionally absent ARN parameters can produce
`W1030` lint warnings; CloudFormation Rules require nonempty values exactly in
the applicable stages, and the branch tests cover that behavior. Do not suppress
real template errors or substitute those source checks for native acceptance.
