# AIGP IAM, KMS and token model

Status: proposal (owner instruction 2026-11-10). Phase 1 is an inventory with a gate. It does not change any template.

## Problem

The live np batches keep finding missing or ad-hoc permissions one at a time: ConsoleApiRole hook-up rights, the `kms:*` scope of the live-check role, KMS grants without a matrix row (B6), deploy-role Lambda grants, and the budget PassRole. The cause is in the structure. IAM is hand-written inline in 13 templates and 2 deploy-time synthesizers. Nothing links a statement to the reason it exists or to the persona it serves. Nothing makes a role's KMS use agree with the key's matrix.

## Model

There is one catalog per concern. Each catalog lives in the module the implementation plan already names. Templates are checked against the catalog. They do not define permissions themselves.

| Concern | Module (owner of the schema) | AIGP catalog (owner of the facts) | Gate |
|---|---|---|---|
| IAM roles and permissions | agentic-iam, `blueprints/delivery/iam`. Reusable `harness.*` requirements live in `manifests/harness-permissions.yaml`. | `apps/console/infra/iam-catalog/aigp-iam.yaml`: one entry per role with `part`, `personas` and a list of requirement refs. `aigp.<part>.*` requirements hold what no reusable ref covers. `synthesized:` lists IAM that deploy tools add. | `tests/unit/test_aigp_iam_catalog.py` |
| KMS keys | the KMS access matrix, `apps/console/infra/kms-access-matrix` | One file per key: rows with principal (role logical id), path kind, operations, conditions and evidence. `external/` holds passed-in keys. `references/parameters.yaml` maps each key parameter to its matrix key. | the same test, plus `test_kms_access_matrix.py`, which renders key policies |
| Tokens | agentic-identity, `blueprints/shared/identity/manifests/token-kinds.yaml` | `apps/console/infra/token-catalog/aigp-tokens.yaml` | `tests/unit/test_token_catalog.py` |

**AIGP parts:** control, build, execution (Gateway, interceptors, Runtime, Temporal), console, observability, live-check (bootstrap).

**Personas.** `apps/console/infra/config/roles.json` (`personas`) owns the persona to Console group map. The IAM
catalog, the token catalog and the Console menu adapter (`personas.ts`) are tested equal to it
(`tests/unit/test_persona_map.py`). The catalog name of the Admin persona is `identity-admin` (owner decision B,
2026-11-11). The Console API role `admin` is a different thing: it is the Controller (console-admin).

| Persona (catalog name) | Console group | np IAM role |
|---|---|---|
| Admin (`identity-admin`) | console-identity-admin | none |
| Controller | console-admin | aigp-np-persona-control and -controller-flow |
| Builder | console-builder | aigp-np-persona-build |
| Executor 1 and Executor 2 | console-operator | aigp-np-persona-executor-1 and -2 |
| Super user | console-superuser | none |

**IAM rule.** Every Allow action of every template role must trace to a requirement ref of that role. The gate expands both branches of every `Fn::If` and includes attached `AWS::IAM::Policy`, `RolePolicy` and `ManagedPolicy` resources. It also checks the other direction: a requirement ref that a role never uses fails. Wildcard actions, Allow with `NotAction`, and a role without permissions are reported. Action literals in the deploy-time synthesizers must also trace to the catalog.

**KMS rule.** Every `kms:*` action a role holds on a key must match a matrix row that names that role and covers the action. This prevents the B6 class, where a role uses a key that the matrix does not list. Each matrix row that names a role must also be used by that role. A key resource of `*` or `key/*`, or a key without a matrix file, is a finding. Key policies are already rendered from the same rows. Phase 2 also renders the IAM-side `kms:*` statements from these rows, so the key policy and the role policy cannot disagree. Keys stay at a minimum: the matrix adds rows, never keys.

## Tokens

- **Outbound credentials use Token Vault only.** Every OAuth token or API key that an AIGP component or agent uses to call a tool or API comes from an AgentCore Identity credential provider (OAuth2 or API key). It is reached through a workload identity or Gateway outbound auth (`OAUTH`, with `TOKEN_EXCHANGE` for on-behalf-of). It is never stored in env, SSM, Secrets Manager or code. AWS targets keep `GATEWAY_IAM_ROLE` (SigV4, no token).
- **Every other token is in the identity catalog.** The kinds are: user access token, machine access token, machine client credential, workload access token, outbound OAuth token, outbound API key, signing key and opaque reference. For each token the catalog records its kind, part, personas, issuer, allowed clients or audience, scopes and lifetime, and who mints, forwards and validates it. Values are references, never literals.
- **Gate.** The gate fails if a template or Console source mints, accepts, forwards or stores a token surface that is not in the catalog. It also fails if an authorizer's allowed clients or scopes differ from the catalog, or if a catalog surface points at nothing.

## Ratchet

Known gaps are pinned in `iam-catalog/findings-baseline.yaml` and `token-catalog/findings-baseline.yaml`. A new gap fails the gate, and so does a closed gap until its baseline line is removed.

**Resource types.** Each granted action must name an ARN of every resource type that the Service Authorization Reference marks required for it (for example, `appconfig:CreateHostedConfigurationVersion` needs the application and the configuration profile). The pinned slice is `iam-catalog/service-reference.json`; refresh it with `uv run python apps/console/infra/tools/resource_types.py --refresh`; the slice is generated, and entries for services the service reference index does not list (agent-registry) live in `iam-catalog/service-reference-overlay.json`, which the refresh merges in. Reviewed exceptions are in `iam-catalog/resource-type-exceptions.yaml`; a stale exception fails the gate (`tests/unit/test_iam_resource_types.py`). The live deploy preflight also simulates each of these ARNs, for the deploying role, the Gateway role and the Lambda run-time roles of the template.

## Migration order (keeps live np change sets no-op where possible)

1. **Phase 1 (this PR).** Add the catalog, matrix references, token catalog, gates and baselines. No template changes, so every np change set stays empty.
2. **Matrix and catalog rows only.** Add the missing KMS rows (KMS-1, KMS-2, KMS-5) and give the passed-in keys matrix files (KMS-3). Identity-policy rows do not render into key policies, so the change sets stay empty.
3. **Render with equality.** A renderer emits each role's `Policies` from the catalog. A test asserts that each template equals the rendered output, the same pattern as the key-policy render. Because the rendered output is the current template, the change sets stay empty.
4. **Tighten per stack.** Make one reviewed change set at a time, in this order:
   - console
   - hook-up and test call
   - interceptors (AIGP-owned only)
   - stage
   - aigp-np-bootstrap last, as an owner-deployed change set (IAM-1, IAM-2, KMS-4)

   Never touch aigp-shared-* stacks. Each fix removes its baseline line in the same PR.
5. **Tokens.**
   - Add AllowedScopes and token_use to the Runtime authorizer (TOK-3).
   - Declare scopes per shared MCP target (TOK-4).
   - Bind Console tokens to a persona at the Gateway (TOK-7).
   - Move the machine client secret and the Temporal token into Token Vault credential providers (TOK-1, TOK-2).
   - Remove the raw env-key fallbacks (TOK-5, TOK-6).

## Open questions

1. Observer and Viewer have no np persona role. Do they need one for live checks?
