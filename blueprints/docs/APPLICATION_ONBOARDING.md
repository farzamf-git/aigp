# Use-case onboarding (today's "application onboarding"): contracts, configuration and installed SDK consumption

> **Target (plan BLD-1, BLD-3, EXE-1, CON-2).** "Application onboarding" is
> removed as a Console section. Its compose and validate steps move into
> Build › Onboard a build; its apply and bind steps move into Execute ›
> Deploy lifecycle. Build signs a hook-up kit (template, parameters, IAM and KMS
> policies, lint and guard results, digests) inside the package, and a
> deterministic per-stage hook-up flow on Step Functions applies it. One signed
> window covers approval, apply and read-back per stage: default 4 h in prod,
> 8 h in demo, and a failed step does not restart it. Demo signs with KMS on the
> same path as prod (no HMAC shortcut); only the SBOM, SLSA provenance, Object
> Lock and release attestation are prod-only. See the
> [platform planes page](../../docs/platform-planes.html) and the
> [implementation plan](../../docs/ROADMAP.md). The rest of
> this guide describes today's code.

AIGP is the platform owner. An application remains the owner of its business models, actual Settings loader, route/tool/agent validators and workload image. Applications publish approved source artifacts and compose installed AIGP SDKs; the Console neither imports their repositories nor accepts arbitrary Python factories, schema URLs or provider clients from a browser.

This guide describes the generic extension boundary shipped in this release. It does not imply that an application has been modified, deployed or accepted by a native provider. The hosted lifecycle deliberately returns `503` when a required trusted exporter/compiler/planner/authority/adapter is absent. A controlled adapter test is evidence of protocol behavior, never native application acceptance. See [ONBOARDING_ADAPTERS.md](ONBOARDING_ADAPTERS.md) for the common lifecycle, execution and provider extension contracts.

## Demo onboarding

Both hardening profiles in
[production/hardening.toml](../../production/hardening.toml) set one onboarding factory,
`AIGP_CONSOLE_ONBOARDING_FACTORY=aigp_console_api.providers.aws.platform_onboarding:configure`
(plan WP BLD-3), so a demo checks source provenance like production; the profiles differ
only by approval issuer. The older HMAC demo verifier (`aigp_console_api.onboarding.demo:install`,
`AIGP_CONSOLE_DEMO_SIGNING_KEY`) is no longer selected, still refuses to load in production
mode, and is deleted by SIM-2. See [production hardening](../../docs/production-hardening.md).

## Allocated scope and roles

Begin with the platform allocation policy. The platform issues a canonical `application:<id>`, `environment:<id>` and scope, assigning its owner, repository, data classification, security domain, enterprise/application baselines and source policy. Use those exact references in every request. Friendly environment names, account IDs submitted by a browser and an application's self-declared owner do not allocate authority.

All scoped reads need `onboarding:read` plus the domain read action. Draft writes need `onboarding:draft` and `contracts:draft` or `configuration:draft`. Contract validation needs `onboarding:validate` and `contracts:draft`; compilation needs `onboarding:validate` and `configuration:compile`. Source inventory import needs `onboarding:validate` and the separate `contracts:source_inventory` action, granted to an approved exporter/service identity. Publication additionally requires the exact contract action and common plan/approval/apply authority. A Builder's ability to save a draft does not grant promotion or execution. An Observer or Viewer cannot infer hidden source schemas, configurations or artifacts through a list endpoint.

The platform enforces these grants in the service, not only in navigation. The helper agent can propose/edit permitted drafts; it does not manufacture allocation, namespace ownership, source signatures, approvals, publication or execution grants.

Artifact bytes have separate recorded read authority. Every scoped download needs `onboarding:read` and all of its immutable inventory's `required_read_actions`. Compiler output requires `configuration:read`; the trusted source exporter must inventory source/schema artifacts with `contracts:read` (and any stricter classification action required by policy). Generic inventories default to `onboarding:artifact:read`; knowing an artifact reference never grants access to its payload.

## What an application supplies

An approved CI exporter installs the pinned Runtime/Delivery/Testing packages and lock. It exports a closed `ApplicationSchemaManifest` with these subjects:

| Input | Required evidence |
| --- | --- |
| Application/environment/scope | Match the allocated binding and approved source policy. |
| Source | Repository ref, exact revision, verified source artifact, source policy and exact SDK release. |
| Schema inventory | Immutable schema refs, schema digest, source subject/path, package distribution/version, schema mode and classification. Root Settings descriptor must exactly match its descriptor in the inventory. |
| Validator inventory | Input/output schema refs **and exact digests**, actual implementation/package/lock digests, adapter/boundary modes and source/model CI attestation refs. |
| Owner consumer mappings | Fixed AIGP owner, installed owner schema ref, approved application JSON pointer where applicable, actual consumer/validator ref and change effect. Mapping a schema does not prove a hook is invoked. |
| Wiring template/source map | Scoped verified artifact refs. The approved template contains real application boundary wiring and is bound to the same source subject. AIGP does not invent application imports. |
| Required gates | Owner-approved tests/evaluations, Settings consumption, boundary validation and runtime binding checks. |
| Package integrity | Installed package digests, not only user-entered version labels. |

The manifest contains no credentials or executable factory instruction. Source paths are provenance labels. Its fixed trusted exporter identity, signature verification roots, builder identity, repository URI/ref/revision, build type, exact external parameters and SDK release come from platform policy outside the manifest. The exporter must prove the actual application Settings model and custom invariants, the installed boundary consumers and generated wiring against those exact sources.

A generic CI integration uploads artifacts through its approved scoped artifact provider and submits their references. The inventory-import endpoint does not upload, execute or import code. The server verifies scoped artifact sizes/hashes and a DSSE-wrapped in-toto Statement v1 with SLSA provenance v1. It authenticates the original statement bytes and payload type **before parsing**. A `keyid` hint or payload's declared builder is not a trust root. The signature provider must perform real current cryptographic verification/revocation and return independently trusted signer identities; the service verifies the signer/builder pair, artifact bytes, repository revision and exact build inputs. Unknown external parameters are rejected.

## HTTP authoring flow

All scoped paths have this prefix:

```text
/v1/onboarding/applications/{application_ref}/environments/{environment}
```

Mutations use a printable-ASCII `Idempotency-Key` of 1–128 characters and this closed envelope:

```json
{
  "schema_version": "aigp.onboarding.v1",
  "expected_revision": 0,
  "subject_ref": null,
  "payload": {}
}
```

Create uses revision `0` and no subject. Update/validate/compile supplies the exact current record ref/revision. Approval and application address a plan in the URL, but their CAS subject is its **plan status record**, with the reviewed status revision. Replaying the same accepted command returns its original detached response; use GET to observe today's state. A reused key with different actor/scope/action/content conflicts.

1. `GET /schema-inventory` exposes all 29 installed AIGP owner configuration schemas and real installed package provenance. These are configuration schemas, not application contract input/output models.
2. `POST /source-model-inventories` imports `SourceInventoryImportPayload {schema_manifest: ArtifactRef, source_model_attestation: ArtifactRef}` through the trusted source-verification resolver. `GET /source-model-inventories` lists approved records; `GET /source-model-inventories/{inventory_ref}` reads the exact external manifest. Ingestion stores metadata and immutable schema indexes; same manifest revision with different bytes or a reused schema ref with different source descriptor conflicts. A new source/schema version uses new immutable refs.
3. `GET /configuration/authoring-choices` supplies `installed_owner_schemas`, approved application schemas, owner rule sets, non-secret parent profiles, approved target/source choices and required inputs. It checks the allocated scope. Without the approved resolver it returns `adapter_status: application_adapter_unconfigured`, empty external choices and the missing prerequisites; it does not invent a target or parent profile.
4. `POST /contract-drafts` saves `ContractDraftValues`. `PUT /contract-drafts/{draft_ref}` updates it. `GET /contract-drafts` and exact-ref GET expose scoped persisted intent. Select approved input **validation** and output **serialization** schemas. Configuration schemas cannot be published as interface boundaries.
5. `POST /contract-drafts/{draft_ref}/validate` persists a `ContractValidationRecord`. It validates the installed SDK Interface/Component definition, exact schema equality and directional baseline checks. `publication_ready` remains false: source/model CI, namespace policy and a reviewed publication plan are still required.
6. `POST /configuration-drafts` saves `ConfigurationDraftValues`; PUT/GET/list support exact revision authoring. Partial valid intent is permitted, including omitted required values. Unknown owner fields, unselected owner values and credential values are rejected. Raw invalid editor text is local editor state; it is never persisted as a safe draft.
7. `POST /configuration-drafts/{draft_ref}/compile` receives `ConfigurationCompilePayload {source_subject_ref,parent_read_set_refs,target_binding_ref}`. The trusted resolver supplies current allocated source/parents/targets/rules/consumer mappings. Compilation re-resolves them before its conditional commit. It emits a new immutable compilation record; `GET /configuration-compilations/{compilation_ref}` reads it.
8. Common `/plans`, `/plans/{plan_ref}/approval`, `/plans/{plan_ref}/apply`, `/operations/{operation_ref}` and events/reconcile routes provide reviewed publication, registration, activation and retirement. Catalogue writes run through the common journal and current effect grants with independent read-back. Publishing a schema does not approve Registry use or activate traffic.

Pagination uses `{items,next_cursor}` with an opaque scoped cursor and a stable page size `1..100`; it does not scan the whole platform to filter after authorization.

## Owner inheritance and dependency closure

The compiler uses the actual installed owner models and capability graph, including required capabilities and dependencies. Selected schemas must cover exactly that closure. Each owner supplies its published `OwnerRuleSet` and exact parent profile, with explicit field operations: locked values, allowed subsets, required unions, maximum/minimum limits, required `true`, declared posture strength, retention minimum **and maximum**, or source-owned application values. Unreviewed fields remain locked; omission differs from `null`, `[]` and a model default. Numeric or boolean coercion cannot weaken authority.

There is no general dictionary merge for IAM, Registry admission, policy/Cedar or identity controls. Fields requiring owner proof block on change until their owner adapter supplies that proof. Application Settings mappings write only approved owner fields; application-specific section extensions remain intact and must pass the actual full Settings validator. Verified output slots must match selected owner/scope/account/region/type and their evidence. Unresolved output slots produce `planning`, with no runnable Settings artifact. Missing baselines, consumer mappings, Settings validation or approved wiring template produce `blocked`. Secret policies contain provider references and version/refresh/retention policy, never secret values. Historical single-key codec use requires a pinned retained key.

The input digest covers the draft revision, source/SDK/adopter/compiler, selected schemas, parents/rules/read set, Settings/mappings, contracts, output slots/resolutions, secrets, runtime plan, CI requirements, source map and template digest. A runtime binding or source-map change therefore creates a new compilation, even if the business Settings JSON is unchanged. Eligibility and fresh admission are separate current observations; an immutable compilation is not overwritten to look fresh.

## Installed SDK startup consumer

Install the published coordinated AIGP packages; an application does not import Console internals. Delivery exposes `agentic_harness_delivery.onboarding.OnboardingClient`, using a host-supplied authenticated transport. It supplies exact wire envelopes, paths, keys, scoped pagination and operation handles. Business payload validation stays with the server and existing application/SDK models; the client does not copy a parallel business schema. It never automatically retries a mutation with a different key.

Runtime exposes `agentic_harness.shared.config.load_compiled_configuration` and its directory equivalent. A trusted deployment/launch binding supplies `CompiledBundleExpectation`, including the independently approved bundle digest and exact application/environment/scope/source/SDK/adopter/compiler/compilation/target subject. **Do not construct that expected digest from the downloaded manifest itself.** The loader verifies every declared artifact size/hash, disallows missing/extra files and directory escape, and checks that the effective Settings subject exactly matches the approved bundle.

```python
from agentic_harness.shared.config import load_compiled_configuration_directory

loaded = load_compiled_configuration_directory(
    bundle_directory,
    expected=approved_launch_binding.compiled_bundle_expectation,
    settings_validator=Settings.model_validate,
    binding_validator=validate_current_runtime_admission_and_secret_policies,
)
settings = loaded.settings
```

Both callbacks are mandatory. The actual Settings callback validates the full application model/custom invariants; the binding callback checks its current approved runtime admission and retained secret-reference policy. Callback errors fail startup; the loader does not fall back to ambient YAML or environment overrides. Generated Python is verified as an artifact, never executed by the loader. Application CI must test that real tools/routes/agent handoffs call `BoundInterfaceContract`/`BoundAgentContract` or their explicit phase consumers, including invalid input and invalid provider output. A manifest cannot prove that behavior by itself.

A workload's loaded-configuration report must be independently joined to its approved image/release/identity and expected digests before dashboards treat it as evidence. The generic loader alone is not a signed observation publisher or fleet admission authority.

## Limits and compatibility claims

The finite parser rejects duplicate keys, NaN/Infinity, exponent overflow, invalid UTF-8/unpaired surrogates and excess nesting. HTTP mutations are bounded to 512 KiB and depth64; owner configuration is bounded to64,000 bytes. Initial schema support is bounded to1 MiB/depth32/256 local refs. Source manifests may describe up to256 schemas, but the initial atomic ingestion/index protocol accepts at most98 schema entries (inventory+command complete the100-write transaction); larger valid inventories require an approved protocol adapter/version, never truncation.

The supported schema adapter uses root-local `#/$defs/...` references. External network/file refs, unresolved/cyclic graphs, embedded `$id`/dialect changes, anchor/dynamic/recursive refs and `$ref` constraint siblings require a reviewed adapter. In JSON Schema2020-12 siblings are active constraints; dropping them would be wrong, so this adapter rejects unsupported forms. Union/custom-validator changes cannot be declared compatible by its conservative comparator. Input comparison tests old accepted inputs against the new contract; output comparison tests new produced outputs against old consumers. Even identical schema JSON does not prove identical custom validator or orchestration behavior: source-bound consumer CI remains required.

Artifact canonicalization is explicitly `aigp-json-v1`, shared by the installed Runtime SDK and Console. It uses Python Unicode key ordering and Python finite JSON number formatting, UTF-8 and preserved list order (actual sets are normalized). It is **not RFC8785/JCS**, which specifies UTF-16 property ordering and ECMAScript number serialization. Clients verify received exact-byte digests and submit intent; they must not recompute authoritative digests with `JSON.stringify`. DSSE signature verification uses the received statement's original bytes and payload type, never the AIGP encoder.

## Host integration still required

The application/platform integration registers these trusted ports, using its existing identity and provider systems:

- Source verifier policy resolver + real cryptographic verifier, scoped artifact writer and source/model exporter.
- Authoring choices and exact schema resolver for approved application sources/current owner parents/targets.
- Compilation input resolver, actual Settings/custom-invariant validator and source-bound wiring template registry.
- Common validation hook joining a ready compilation to an `EffectiveBindingSnapshot`; planners for the supported tagged subjects.
- Namespace ownership/publication resolver and registered catalogue adapter. Alias/lifecycle methods require their separate grants/CAS and must be wrapped by the host's approved effect adapter; the initial built-in adapter handles immutable version publication only.
- Current execution authority issuer, scoped read-set resolver, provider effect ports and independent fresh acceptance checks, including admission, identity, governed routes, FinOps, observability and durable runtime requirements.
- Loaded-configuration/image/identity observation publisher for truthful fleet joins.

These are owner extension boundaries, not caller-selected factories. None is silently replaced by a fake success adapter. This release adds the AIGP capability to accept those integrations; it does not claim to configure an enterprise IdP, grant workload access, alter an application, run its native traffic or complete its onboarding without that evidence.

## Primary specifications used in the review

- JSON Schema2020-12 Core: https://json-schema.org/draft/2020-12/json-schema-core
- OpenAPI3.1.1: https://spec.openapis.org/oas/v3.1.1.html
- SLSA verification expectations: https://slsa.dev/spec/v1.2/verifying-artifacts
- in-toto Statement v1: https://github.com/in-toto/attestation/blob/main/spec/v1/statement.md
- DSSE protocol and pre-authentication encoding: https://github.com/secure-systems-lab/dsse/blob/master/protocol.md
- RFC8785 canonical JSON: https://www.rfc-editor.org/rfc/rfc8785
