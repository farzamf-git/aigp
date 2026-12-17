# AIGP user manual: from an empty AWS account to a running platform

This manual takes you from a fresh AWS account to a running AIGP: the Console, the
shared Gateway, one sample use case in dev, test and prod, and a green acceptance run.
Every command comes from the tools in this repository. Each step says what success
looks like and how long it takes. File references point at the code that does the work.

Examples use account `111122223333`, Region `us-west-2`, and `dev1` as the name of
your deployment. Replace them with your own values. The pool ID, domain and Gateway IDs
in this manual are placeholders.

## Contents

1. [What AIGP is](#1-what-aigp-is)
2. [Prerequisites](#2-prerequisites)
3. [Repository setup and the local gate](#3-repository-setup-and-the-local-gate)
4. [Create your environment config](#4-create-your-environment-config)
5. [Owner bootstrap](#5-owner-bootstrap)
6. [Deploy the Gateway foundation, the Console and the sibling stacks](#6-deploy-the-gateway-foundation-the-console-and-the-sibling-stacks)
7. [Sign in, create users and assign personas](#7-sign-in-create-users-and-assign-personas)
8. [Onboard the sample use case and promote it](#8-onboard-the-sample-use-case-and-promote-it)
9. [Run the acceptance suite and the hosted journey](#9-run-the-acceptance-suite-and-the-hosted-journey)
10. [Day-2 operations](#10-day-2-operations)
11. [Switch to the production profile](#11-switch-to-the-production-profile)
12. [Teardown and costs](#12-teardown-and-costs)
13. [Troubleshooting](#13-troubleshooting)

## Read this first: what the code supports today

Your deployment is a named environment, for example `dev1`. Its data file is
`apps/console/infra/config/dev1.toml`, a copy of
[`example.toml`](../apps/console/infra/config/example.toml) (section 4). Every tool takes
`--environment dev1` and loads that file. The tools derive every stack, role and resource name
from the name (`aigp-dev1-console`, `aigp-dev1-live-check`, `aigp-dev1-boundary`) and tag
everything `aigp:environment = dev1`. The live np environment is the file `np.toml`.

np is the reference environment: `apps/console/infra/config/np.toml` is the base every
environment inherits; copy `apps/console/infra/config/example.toml` to `<name>.toml` to make
yours.

In the commands below, set the name once per shell:

```sh
export AIGP_ENV=dev1
```

## 1. What AIGP is

AIGP is a governed platform for AI agents on AWS. Teams bring an agent. AIGP gives it a
controlled way to reach models and tools, a budget, an audit trail, and a reviewed path
from dev to prod.

**Planes.** The work is split three ways ([README](../README.md),
[platform planes](platform-planes.md)):

- **Control** sets the rules: which models, budgets, Guardrails and policies apply. Control
  publishes them as a signed "hub" bundle.
- **Build** packages an agent as a signed kit (templates, image, documents) and asks for it
  to be deployed.
- **Execution** deploys the kit through a reviewed hook-up flow, runs it, and can pause,
  restore or roll it back.

Every model, tool and agent-to-agent call goes through one shared **Gateway** (Amazon
Bedrock AgentCore Gateway with AIGP request and response interceptors). The interceptors
check identity, scope, budget and policy on each call.

**Personas.** Five Cognito groups give five menus in the Console
([roles.json](../apps/console/infra/config/roles.json),
[enterprise-console.md](../apps/console/docs/enterprise-console.md)):

| Persona | Group | Does |
|---|---|---|
| Control | `console-admin` | Publishes hub versions, approves releases and registry records |
| Build | `console-builder` | Builds kits, tries the agent (`build:test`), submits releases |
| Execute | `console-operator` | Prepares and approves hook-ups, pauses, restores, rolls back |
| Owner | `console-identity-admin` | Users, personas, scopes, settings |
| Super user | `console-superuser` | Every read, plus the Owner's actions |

**Profiles.** One file, [`production/hardening.toml`](../production/hardening.toml), holds
the active mode. The demo profile keeps every plane feature and relaxes ten listed items,
such as the policy engine in `LOG_ONLY` and one person allowed to approve their own request.
The production profile turns them back on ([production-hardening.md](production-hardening.md)).
This manual deploys the demo profile first; section 11 switches.

## 2. Prerequisites

Time: about 1 hour if you already have the tools.

### 2.1 AWS account and Region

1. One AWS account you control, for example `111122223333`. Treat it as production for
   safety: the tools refuse many destructive calls, but not all.
2. Region `us-west-2`. Your environment file sets `region = "us-west-2"`, and `host.py`
   takes its default Region from there.
3. Two identities:
   - an **owner** role with admin rights, used only for the one-time bootstrap (section 5);
   - the **live-check role** `aigp-$AIGP_ENV-live-check`, which the bootstrap creates. Every other
     step runs as this role. `host.py` refuses Admin for live steps
     ([np-owner-bootstrap.md](../apps/console/docs/np-owner-bootstrap.md)).
4. A source credential that renews itself: IAM Identity Center (`sso`) or a
   `credential_process` helper. Static keys are not supported as the source, and exported
   `AWS_SESSION_TOKEN` values fail the preflight with `credentials: expiry is unknown`.

### 2.2 Model access

The hub file pins the models ([`np-hub-v75.json`](../apps/console/infra/config/np-hub-v75.json),
`models`; your copy in step 4.3 keeps them):

- primary `us.anthropic.claude-haiku-5-5`
- fallback `us.anthropic.claude-opus-5-5`

Open the Amazon Bedrock console in `us-west-2`, go to **Model access**, and make sure your
account can invoke both. The batch step `np-inference-profiles` creates application
inference profiles that copy these system profiles.

### 2.3 Tools

| Tool | Version | Why |
|---|---|---|
| Python | 3.12 or newer | All tools ([installation.md](installation.md)) |
| uv | the hosted toolchain used 0.12.3; the preflight needs at least 0.4 | Frozen workspace |
| git | 2.30 or newer (preflight check) | Clean-checkout checks |
| Node.js and npm | 24 | Console web build and browser tests |
| Go | the version in the verifier's `go.mod` | Signature verifier (full gate only) |
| Gitleaks | 8.30.1 or newer | Secret scan in the gate |
| cfn-guard | 3.x | Template checks (`tools/check_cfn.py`) |
| AWS CLI | v2 | Owner bootstrap commands |
| Docker or Finch | any recent, arm64 builds | The sample agent's Runtime image |
| Google Chrome | current | `np_console.py` and `np_acceptance.py` sign in through Playwright |

Sources: [local-validation.md](local-validation.md), `np.toml` `[live_runner.tools]`,
[np-live-batch-1.md](runbooks/np-live-batch-1.md).

### 2.4 A Cognito user pool

AIGP signs users in through one Cognito pool, and the environment config refuses to create
its own (`CreateCognito = "false"`, `UseExternalIdentity = "true"`, checked in
`host.py environment_config`). In a fresh account you create that pool once, with a
stand-alone Console stack named `aigp-console-shared` (step 5.3). Its template creates the
pool, the five persona groups, the hosted UI domain `aigp-console-shared-111122223333` and
the pre-token claims function `aigp-console-shared-claims`
([`console.yaml`](../apps/console/infra/templates/console.yaml), `HasBuiltInCognito`).

### 2.5 Costs

The repository has no measured monthly bill for a whole environment. What it does hold:

- The AWS Budgets backstop in the hub file: `monthly_limit_usd = "200"`,
  `action_threshold_percent = 80`, deployed as one Budget Action in `MANUAL` mode
  (stack step `np-budget-backstop`).
- A per-request budget limit of 1 USD in np (implementation plan, decision log v33).
- Opus fallback calls cost more than Haiku calls, so budget holds are sized for the fallback
  price (implementation plan, model route).
- Agent Island network isolation, used only in production network mode, is estimated at
  about USD 670 per month per prod use case (implementation plan, item H9).

Main cost drivers: Bedrock model calls, AgentCore Runtime, Memory and Gateway, the
Knowledge Base with S3 Vectors, KMS keys (one per Gateway, Console and use case),
CloudWatch Logs and X-Ray. Check the AWS pricing pages for current rates and set your own
AWS Budget before you start.

## 3. Repository setup and the local gate

Time: 15 minutes to set up; the gate takes about 5 to 20 minutes depending on the mode.

1. Clone the repository and the sample kit side by side. The kit must sit at
   `../onboarding-agent` (`np.toml` `[use_cases.kit] local_path`):

   ```sh
   mkdir -p ~/aigp && cd ~/aigp
   git clone https://github.com/<your-org>/os-ai-platform.git
   git clone https://github.com/<your-org>/onboarding-agent.git
   cd os-ai-platform
   ```

2. Check out the kit at the commit the platform pins. The pin is the register snapshot's
   kit commit, the same value `tools/land.sh` reads:

   ```sh
   PIN=$(python3 -c 'import json; print(json.load(open("apps/console/api/tests/fixtures/np-register-snapshot.json"))["use_cases"]["probe"]["kit_commit"])')
   git -C ../onboarding-agent checkout "$PIN"
   ```

3. Install the frozen workspace:

   ```sh
   uv lock --check
   uv sync --frozen
   ```

   Success: no output from `uv lock --check`, and `uv sync` ends without errors.

4. Prepare the gate's caches once (npm, Playwright Chromium, Go modules):

   ```sh
   python3 tools/local_ci.py --prepare-dependencies --output "$HOME/aigp-validation/prepare-1"
   ```

5. Run the gate from a clean, committed checkout. Each run needs a new output folder:

   ```sh
   python3 tools/local_ci.py --output "$HOME/aigp-validation/run-1"
   ```

   For a change you are about to merge, run only what it can affect:

   ```sh
   python3 tools/local_ci.py --changed-since origin/main --output "$HOME/aigp-validation/run-2"
   ```

   Success: the runner exits 0 and writes its report into the output folder. In demo mode
   it skips `release-receipts`, `sdk-build`, `detached-signature-verifier` and
   `browser-desktop-and-narrow` (`skip_gate_steps`). `AIGP_FULL_TESTS=1` runs everything
   once without switching modes.

The gate never deploys, publishes or calls AWS ([local-validation.md](local-validation.md)).

## 4. Create your environment config

Time: 30 to 45 minutes of editing.

Your `dev1` deployment is the file `apps/console/infra/config/dev1.toml`. It starts as a
copy of `example.toml`, which inherits everything else from `np.toml` (`base = "np"`): the
stack steps, Gateway tables and live runner settings. Step names stay as they are
(`np-gw-key`, `np-bootstrap` and so on): the tools key approvals and receipts by step name.
The file name is the environment name: 2 to 8 lower-case letters and digits.

1. Create a branch for your environment:

   ```sh
   git checkout -b dev1-environment
   ```

2. Copy the template and replace every placeholder in it:

   ```sh
   cp apps/console/infra/config/example.toml apps/console/infra/config/$AIGP_ENV.toml
   ```

   The loader refuses the file until it sets every value `example.toml` sets. They are:

   | Key | Example value | Why |
   |---|---|---|
   | `account` | `"111122223333"` | Every live tool asserts the caller's account |
   | `region` | `"us-west-2"` | Default Region of every tool |
   | `[identity] ExternalIdentityRegion` | `"us-west-2"` | The pool's Region |
   | `[identity] ExternalLoginOrigin` | `"https://aigp-console-shared-111122223333.auth.us-west-2.amazoncognito.com"` | `live_state.py discover-pool` finds the pool by this hosted UI domain |
   | `[identity] OidcConnectSources` | `"https://cognito-idp.us-west-2.amazonaws.com https://aigp-console-shared-111122223333.auth.us-west-2.amazoncognito.com"` | Allowed sign-in origins |
   | `[bootstrap] SharedGatewayKeyArn` | the same ARN as `ReleaseSigningKeyArn` | A key the live-check role must never manage. np names its permanent shared Gateway's key; a fresh account has none, so use the release signing key (step 5.2). Never your `aigp-$AIGP_ENV-gw-key`: the live-check role needs grants on it |
   | `[bootstrap] ReleaseSigningKeyArn` | `"arn:aws:kms:us-west-2:111122223333:key/<key-id>"` | Your release signing key (step 5.2) |
   | `[bootstrap] ReleaseSigningKeyAlias` | `"alias/aigp-release-signing"` | The alias of that key; the boundary exempts it by alias |
   | `[release] public_key_spki_sha256` | 64 hex characters | The SPKI SHA-256 of that key's public key (step 5.2): the release trust anchor |
   | `[live_runner] evidence_bucket` | `"aigp-{environment}-evidence-111122223333"` | The bootstrap stack creates this bucket; `{environment}` becomes your name |
   | `[live_runner] dns_hosts` | the four `*.us-west-2.amazonaws.com` endpoints | The preflight resolves your Region's endpoints |
   | `[np_acceptance.users]` | `preparer`, `operator`, `builder`, `controller` usernames, for example `ops+dev1-preparer@example.com` | The scripted test users (section 7) |
   | `[stack_steps.np-provisioning.inputs_from] ApproverEmail` and `[stack_steps.np-budget-backstop.inputs_from] ApproverEmail` | `"value:ops@example.com"` | The Budget Action approver |
   | `[np_acceptance] hub_file` | `"apps/console/infra/config/{environment}-hub-v1.json"` | Your Control hub file, created in step 3 below |
   | `[[use_cases]] kit.repository` (optional) | your onboarding-agent clone URL | Where the doctor clones the kit when `local_path` is missing; to change it, copy the whole `[[use_cases]]` list from `np.toml` |

   Do not set `environment`, `CreateCognito`, `UseExternalIdentity`, `ssm_prefix`, `[stacks]`,
   `[gateway.*]` names or the other `[stack_steps.*]` values: they come from `np.toml`, and every
   `{environment}` in them becomes your name. `np.toml`'s `[edition_overrides]` (ENFORCE) is not
   inherited: your Gateway starts in the demo edition (`LOG_ONLY`) of `production/hardening.toml`
   until section 11.

3. Create your Control hub file. The stack steps read its models and Guardrail, and the first
   publish in a new environment is head `@1`, so it is a copy of the newest np hub file with
   `version` 1 and your scope:

   ```sh
   python3 -c 'import json, os; e = os.environ["AIGP_ENV"]; d = json.load(open("apps/console/infra/config/np-hub-v75.json")); d.update(version=1, scope_ref=f"hub:{e}", display_name=f"AIGP {e} hub", profile_id=f"{e}-hub"); json.dump(d, open(f"apps/console/infra/config/{e}-hub-v1.json", "w"), indent=2)'
   ```

4. Check the secret scan and the config tests before you commit:

   ```sh
   uv run --no-sync pytest -q apps/console/api/tests/test_np_bootstrap.py tests/unit/test_value_owners.py \
     apps/console/api/tests/test_budget_single_owner.py
   ```

   Success: both pass. Then load your file once:

   ```sh
   uv run --no-sync python -c 'import sys; sys.path.insert(0, "apps/console/infra/tools"); import environments; print(environments.load(sys.argv[1])["stacks"]["console"])' $AIGP_ENV
   ```

   Success: it prints `aigp-dev1-console`. A missing value fails with the list of keys your
   file does not set; a wrong key name in a table fails `environment_config` with a named
   error (for example `Environment identity can only set declared identity parameters`).

5. Commit both files. Every live step refuses a dirty checkout.

## 5. Owner bootstrap

Time: about 45 minutes for steps 5.5 to 5.8 (runbook clock time), plus about 30 minutes
for the shared pool and the signing key.

These steps need the owner role because they create the identities and boundaries that
everything else runs under. The live-check role cannot create itself
([np-owner-bootstrap.md](../apps/console/docs/np-owner-bootstrap.md)).

Set these once in your shell:

```sh
export AWS_REGION=us-west-2 ACCT=111122223333
export AWS_PROFILE=<owner-profile>
aws sts get-caller-identity   # check the account before every owner step
```

### 5.1 Why admin, step by step

| Step | Needs admin because |
|---|---|
| Release signing key | Creates a KMS key and its policy |
| Shared pool stack | Creates a Cognito pool, its groups and a Lambda trigger |
| `aigp-$AIGP_ENV-gw-key` | Creates the environment's one KMS key |
| `aigp-$AIGP_ENV-bootstrap` | Creates IAM roles, the permissions boundary `aigp-$AIGP_ENV-boundary`, the lease table and the evidence bucket |
| Termination protection and stack policy | Protects the bootstrap stack itself |
| Account settings (Transaction Search, analyzers) | Account-wide changes, recorded as `[[account_settings]]` rows |

### 5.2 Release signing key

The demo profile signs the SDK candidate with an asymmetric KMS key
(`sdk_release = "signed-candidate"`). Allowed algorithms are `ECDSA_SHA_256` and
`RSASSA_PSS_SHA_256` ([codeartifact-publication.toml](../blueprints/release/codeartifact-publication.toml)).

1. Create the key and its alias:

   ```sh
   KEY_ID=$(aws kms create-key --key-spec ECC_NIST_P256 --key-usage SIGN_VERIFY \
     --description "AIGP release signing" --query KeyMetadata.KeyId --output text)
   aws kms create-alias --alias-name alias/aigp-release-signing --target-key-id "$KEY_ID"
   ```

2. Save the public key where the doctor looks for it (`.local-secrets/` is git-ignored):

   ```sh
   mkdir -p .local-secrets
   aws kms get-public-key --key-id "$KEY_ID" --query PublicKey --output text | base64 --decode > .local-secrets/release-public-key.der
   openssl pkey -pubin -inform DER -in .local-secrets/release-public-key.der -out .local-secrets/release-public-key.pem
   ```

3. Pin its fingerprint in your environment file. `build_bundle.py` and `host.py configure`
   refuse any key whose SPKI SHA-256 differs from `[release] public_key_spki_sha256`:

   ```sh
   openssl pkey -pubin -inform DER -in .local-secrets/release-public-key.der -outform DER | shasum -a 256
   ```

   Put that hex value in `[release] public_key_spki_sha256` of
   `apps/console/infra/config/$AIGP_ENV.toml`, and the key ARN in `[bootstrap] ReleaseSigningKeyArn`.
   Commit.

Success: `aws kms describe-key --key-id alias/aigp-release-signing` shows `KeyUsage`
`SIGN_VERIFY` and `Enabled` true.

### 5.3 Build the signed SDK candidate and the Console bundle

The source is SDK **1.0.0** ([CHANGELOG](../blueprints/release/CHANGELOG.md)). The
maintainers' signed 1.0.0 packages live on their private CodeArtifact channel, so in your
account you cut and sign your own candidate from the same source. Hosting with
`sdk_release = "published"` needs your own publication; see
[blueprints/release/README.md](../blueprints/release/README.md).

1. Cut the signed candidate from your clean commit (it writes `build/packaging/harness`):

   ```sh
   HARNESS_RELEASE_SIGNING_KEY_ARN=arn:aws:kms:us-west-2:111122223333:key/$KEY_ID \
     uv run --no-sync python -m agentic_harness_testing.publication candidate --repository-root .
   ```

2. Build the bundle (`build/console`):

   ```sh
   uv run --no-sync python apps/console/infra/tools/build_bundle.py --environment $AIGP_ENV \
     --sdk-bundle build/packaging/harness --release-public-key .local-secrets/release-public-key.pem
   ```

Success: `build/console/bundle.json` exists, names your commit as `source_revision` and your
environment as `release_environment`.
Later rebuilds use `build_bundle.py --rebuild --environment $AIGP_ENV`, and `host.py up`, `round` and `stack-step`
run that rebuild themselves when the pin is stale (`host.rebuild_round`).
Time: about 10 to 20 minutes.

### 5.4 Create the shared Cognito pool

Deploy the stand-alone Console stack `aigp-console-shared` as the owner, with no
`--environment` (it is no environment's stack). Its template defaults to
`CreateCognito = "true"`, and its hosted UI domain is `aigp-console-shared-$ACCT`, the
`ExternalLoginOrigin` in your file ([Console README](../apps/console/README.md), Hosting):

```sh
H="uv run --no-sync python apps/console/infra/tools/host.py"
$H bootstrap --account $ACCT --region $AWS_REGION --stack aigp-console-shared
$H plan      --account $ACCT --region $AWS_REGION --stack aigp-console-shared
$H deploy    --account $ACCT --region $AWS_REGION --stack aigp-console-shared
```

Read the CloudFront URL from `build/console/outputs.json` (`ConsoleUrl`), then register
the callback and upload the UI:

```sh
$H plan      --account $ACCT --region $AWS_REGION --stack aigp-console-shared --callback-origin https://<distribution>.cloudfront.net
$H deploy    --account $ACCT --region $AWS_REGION --stack aigp-console-shared
$H configure --account $ACCT --region $AWS_REGION --stack aigp-console-shared
```

Success: `aws cognito-idp describe-user-pool-domain --domain aigp-console-shared-111122223333`
returns a pool ID such as `us-west-2_EXAMPLE`, and the pool lists the groups
`console-admin`, `console-builder`, `console-operator`, `console-identity-admin` and
`console-superuser`. Time: about 30 minutes.

Then commit a baseline of the pool, because the drift check and `discover-pool` compare
against it. `snapshot` finds the pool by your `ExternalLoginOrigin` domain and writes the
digests to your environment's `[live_runner] identity_snapshot`
(`apps/console/infra/config/$AIGP_ENV-identity-snapshot.json`). The full capture holds user
data, so it goes outside the repository:

```sh
uv run --no-sync python apps/console/infra/tools/identity_snapshot.py snapshot --environment $AIGP_ENV \
  --account $ACCT --full-output "$HOME/aigp-evidence/shared-identity-$(date +%Y%m%d)"
git add apps/console/infra/config/$AIGP_ENV-identity-snapshot.json
git commit -m "Shared identity snapshot for $AIGP_ENV"
```

### 5.5 The Gateway key

The key comes first: the bootstrap stack and every Gateway step read its output.

```sh
uv run --no-sync python apps/console/infra/tools/live_state.py stack-tags --environment $AIGP_ENV --capability gateway > build/$AIGP_ENV-gw-key-tags.json
aws cloudformation create-change-set --stack-name aigp-$AIGP_ENV-gw-key --change-set-name aigp-$AIGP_ENV-gw-key-1 \
  --change-set-type CREATE --template-body file://apps/console/infra/templates/np-gateway-key.yaml \
  --parameters ParameterKey=AigpEnvironmentName,ParameterValue=$AIGP_ENV \
    ParameterKey=GatewayName,ParameterValue=aigp-$AIGP_ENV-gw ParameterKey=EnableKeyRotation,ParameterValue=false \
  --tags file://build/$AIGP_ENV-gw-key-tags.json
aws cloudformation describe-change-set --stack-name aigp-$AIGP_ENV-gw-key --change-set-name aigp-$AIGP_ENV-gw-key-1
aws cloudformation execute-change-set --stack-name aigp-$AIGP_ENV-gw-key --change-set-name aigp-$AIGP_ENV-gw-key-1
aws cloudformation wait stack-create-complete --stack-name aigp-$AIGP_ENV-gw-key
```

The parameter values are the `[gateway.key]` table of `np.toml` with your name in it, and
`AigpEnvironmentName` is your environment name (`host.py` fills it itself on later changes). The bootstrap doc gives
this raw change-set path for the first bootstrap in a new account only; the key uses the same
pattern because the live-check role that `host.py` needs does not exist yet.
Success: `CREATE_COMPLETE` and a `GatewayKeyArn` output. Time: about 5 minutes.

### 5.6 The bootstrap stack

Follow [np-owner-bootstrap.md](../apps/console/docs/np-owner-bootstrap.md) steps 1 to 7.
In short:

1. Check the template locally:

   ```sh
   uvx cfn-lint apps/console/infra/templates/np-live-check-role.yaml
   cfn-guard validate -r apps/console/infra/guard/np-live-check-role.guard \
     -d apps/console/infra/templates/np-live-check-role.yaml
   uv run --no-sync pytest -q apps/console/api/tests/test_np_bootstrap.py
   ```

2. Record the pool in the live-state register and write the parameter file. Set
   `OPERATOR_ROLE_ARN` to the role that will assume the live-check role, and
   `NP_GATEWAY_KEY_ARN` to the `GatewayKeyArn` output of step 5.5:

   ```sh
   export NP_GATEWAY_KEY_ARN="$(aws cloudformation describe-stacks --stack-name aigp-$AIGP_ENV-gw-key \
     --query "Stacks[0].Outputs[?OutputKey=='GatewayKeyArn'].OutputValue" --output text)"
   uv run --no-sync python apps/console/infra/tools/live_state.py discover-pool --environment $AIGP_ENV
   export SHARED_USER_POOL_ID="$(uv run --no-sync python apps/console/infra/tools/live_state.py require --environment $AIGP_ENV shared_identity.pool.pool_id)"
   ```

   Then write the parameter file from your environment's `[bootstrap]` values:

   ```sh
   uv run --no-sync python -c 'import json, os, sys; sys.path.insert(0, "apps/console/infra/tools"); import environments; e = os.environ["AIGP_ENV"]; v = environments.load(e)["bootstrap"]; v |= {"AigpEnvironmentName": e, "SharedUserPoolId": os.environ["SHARED_USER_POOL_ID"], "OperatorPrincipalArn": os.environ["OPERATOR_ROLE_ARN"], "NpGatewayKeyArn": os.environ["NP_GATEWAY_KEY_ARN"]}; print(json.dumps([{"ParameterKey": k, "ParameterValue": x} for k, x in v.items()]))' > build/$AIGP_ENV-bootstrap-parameters.json
   ```

3. Create the change set (tags from the tag policy, never typed by hand), review it, then
   execute and protect the stack. Every change must be `Add`: the boundary, seven roles,
   the table, the bucket and its policy, and nothing else.

   ```sh
   uv run --no-sync python apps/console/infra/tools/live_state.py stack-tags --environment $AIGP_ENV --capability bootstrap > build/$AIGP_ENV-bootstrap-tags.json
   aws cloudformation create-change-set --stack-name aigp-$AIGP_ENV-bootstrap --change-set-name aigp-$AIGP_ENV-bootstrap-1 \
     --change-set-type CREATE --template-body file://apps/console/infra/templates/np-live-check-role.yaml \
     --parameters file://build/$AIGP_ENV-bootstrap-parameters.json --capabilities CAPABILITY_NAMED_IAM \
     --tags file://build/$AIGP_ENV-bootstrap-tags.json
   aws cloudformation describe-change-set --stack-name aigp-$AIGP_ENV-bootstrap --change-set-name aigp-$AIGP_ENV-bootstrap-1
   aws cloudformation execute-change-set --stack-name aigp-$AIGP_ENV-bootstrap --change-set-name aigp-$AIGP_ENV-bootstrap-1
   aws cloudformation wait stack-create-complete --stack-name aigp-$AIGP_ENV-bootstrap
   aws cloudformation update-termination-protection --stack-name aigp-$AIGP_ENV-bootstrap --enable-termination-protection
   aws cloudformation set-stack-policy --stack-name aigp-$AIGP_ENV-bootstrap \
     --stack-policy-body '{"Statement":[{"Effect":"Deny","Principal":"*","Action":["Update:Replace","Update:Delete"],"Resource":"*"},{"Effect":"Allow","Principal":"*","Action":"Update:Modify","Resource":"*"}]}'
   ```

4. Prove the deny. As `aigp-$AIGP_ENV-live-check`, simulate `cognito-idp:DeleteUserPool` on the
   pool ARN. Expected result: `explicitDeny`.

Success: outputs `LiveCheckRoleArn`, `BoundaryArn`, `IdentityServiceRoleArn`,
`PersonaRoleArns`, `LiveLeaseTableName` and `EvidenceBucketName`.

Later changes to these two owner stacks never use raw `aws cloudformation`. They are the
stack steps `np-gw-key` and `np-bootstrap` with `executor = "owner"`:
`host.py stack-step --owner --environment $AIGP_ENV ... --step np-bootstrap --inputs <file>`, then the same command
with `--approved-digest <digest>` (bootstrap doc, "Change the owner stacks").

### 5.7 The live-check profile

1. Write the AWS config file the tools read. Keep it under `.local-secrets/`; macOS cleans
   `/tmp`, and the doctor refuses a config under `/tmp`:

   ```sh
   uv run --no-sync python apps/console/infra/tools/np_console.py aws-config --environment $AIGP_ENV > .local-secrets/$AIGP_ENV-aws-config
   ```

2. Edit its `[default]` section to your renewing source credential (IAM Identity Center or a
   `credential_process` helper). Set `role_session_name = dev1-<your-alias>` if you like.

3. Use it for every later step:

   ```sh
   export AWS_CONFIG_FILE=.local-secrets/$AIGP_ENV-aws-config AWS_PROFILE=aigp-$AIGP_ENV-live-check
   uv run --no-sync python apps/console/infra/tools/live_runner.py preflight --environment $AIGP_ENV
   ```

Success: every preflight line says `PASS`: caller is the live-check role, account, Region,
credentials outlive the slot, disk, DNS, tool versions, clean checkout, and the identity
drift check.

The live-check session is a chained role session, so IAM caps it at 1 hour whatever
`MaxSessionDuration` says. botocore renews it through the profile.

### 5.8 Account settings (optional, owner)

Transaction Search (for `aws/spans` traces), IAM Access Analyzer analyzers and Bedrock
invocation logging are account-wide. The live runner refuses them until the matching
`[[account_settings]]` row of your environment (inherited from `np.toml`) has its `before` value and `approval` filled in.
Transaction Search is needed for the `fallback`, `policy-session` and `e2e-trace` checks;
without spans those checks report `UNKNOWN`.

## 6. Deploy the Gateway foundation, the Console and the sibling stacks

Time: 1.5 to 2 hours for the Gateway window and two Console passes; 1 to 1.5 hours for the
sibling stacks and the image (runbook section 6).

Run everything in this section as `aigp-$AIGP_ENV-live-check`:

```sh
export AWS_CONFIG_FILE=.local-secrets/$AIGP_ENV-aws-config AWS_PROFILE=aigp-$AIGP_ENV-live-check
ACCT=111122223333; REGION=us-west-2
H="uv run --no-sync python apps/console/infra/tools/host.py"
COMMON="--environment $AIGP_ENV --account $ACCT --region $REGION --stack aigp-$AIGP_ENV-console"
APPROVALS=build/live/batch-1/approved-digests.json
INPUTS=build/live/batch-1/stack-inputs.json
RECEIPT=build/live/batch-1/gateway-bootstrap-receipt.json
mkdir -p build/live/batch-1
```

### 6.1 How every deploy works: plan, STOP, approve, re-run

Every stack goes through a CloudFormation change set first. The tool prints the resources
and a `Changes` digest, then stops with exit code 2:

```text
STOP: aigp-dev1-console is not approved. Review the changes above; once the owner approves, run this and re-run:
  uv run --no-sync python apps/console/infra/tools/host.py approve --environment dev1 ... --step np-console --digest sha256:...
```

1. Read the printed changes. Look for `Remove` and replacements; a replacement not in the
   step's `allow_replacement` list is refused.
2. Run the printed `host.py approve` command. It writes the digest into
   `build/live/batch-1/approved-digests.json`. Never edit that file by hand; `approve`
   refuses a digest other than the latest plan's.
3. Re-run the same deploy command. The approved change set executes; an applied one comes
   back unchanged and is skipped.

`host.py` reads the complete change set, paging both the plain and the property-values
`DescribeChangeSet` calls and refusing when they disagree
(`describe_complete_change_set`, incident of 10 November in the bootstrap doc).

### 6.2 The order

The authoritative order is [`live-batches/batch-1.toml`](../apps/console/infra/config/live-batches/batch-1.toml).
The groups below follow it.

**A. Preflight and drift** (5 minutes)

```sh
uv run --no-sync python apps/console/infra/tools/live_runner.py preflight --environment $AIGP_ENV
uv run --no-sync python apps/console/infra/tools/identity_snapshot.py drift --environment $AIGP_ENV --account $ACCT --region $REGION
```

**B. Console, first pass** (`np-up-1`, 20 to 30 minutes). Plans `aigp-$AIGP_ENV-identity`,
`aigp-$AIGP_ENV-console-artifacts`, `aigp-$AIGP_ENV-console` and `aigp-$AIGP_ENV-console-reference`:

```sh
$H up $COMMON --approvals $APPROVALS
```

Approve each STOP and re-run. On the first pass `aigp-$AIGP_ENV-identity` comes back once more
with the CloudFront callback URL: a new digest to approve. Success: `aigp-$AIGP_ENV-console` is
`CREATE_COMPLETE` and the run ends with the post-deploy verify.

**C. Gateway parameters and the disabled foundation** (10 minutes)

```sh
$H gateway-parameters $COMMON
$H stack-step $COMMON --step np-gw-foundation-disabled --approvals $APPROVALS
```

**D. The 15-minute bootstrap window** (steps 6 to 8 of the runbook). Write the receipt
right before the window, then run the three steps back to back. Steps refuse to start after
the receipt deadline:

```sh
$H gateway-bootstrap-receipt $COMMON --bootstrap-receipt $RECEIPT
$H stack-step $COMMON --step np-gw-role-bootstrap      --approvals $APPROVALS --bootstrap-receipt $RECEIPT
$H stack-step $COMMON --step np-gw-foundation-bootstrap --approvals $APPROVALS --bootstrap-receipt $RECEIPT
$H stack-step $COMMON --step np-gw-role-pinned         --approvals $APPROVALS --bootstrap-receipt $RECEIPT
```

Each step stops for approval, so have the approve commands ready. If the window passes,
stop: a new bootstrap needs a new receipt and a new approval (runbook rollback table).
Success: Gateway `aigp-$AIGP_ENV-gw` exists with the policy engine in `LOG_ONLY`.

**E. Approved configuration, interceptors and the ledger** (20 to 30 minutes)

```sh
$H approved-configuration $COMMON --step np-approved-configuration --approvals $APPROVALS
uv run --no-sync python apps/console/infra/tools/live_state.py refresh --environment $AIGP_ENV
$H stack-inputs $COMMON --inputs $INPUTS --for-step np-gw-interceptors
$H stack-step $COMMON --step np-gw-interceptors --approvals $APPROVALS --inputs $INPUTS
$H stack-step $COMMON --step np-gw-foundation-ledger --approvals $APPROVALS --bootstrap-receipt $RECEIPT
```

Then the three ledger follow-ups in the batch file (`np-approved-configuration-ledger`,
`np-gw-interceptors-ledger`, `np-approved-configuration-pin`), each with the command line
shown there.

**F. Models and the final Gateway** (15 minutes)

```sh
$H stack-step $COMMON --step np-inference-profiles  --approvals $APPROVALS
$H stack-step $COMMON --step np-gw-role-final       --approvals $APPROVALS --bootstrap-receipt $RECEIPT
$H stack-step $COMMON --step np-gw-foundation-final --approvals $APPROVALS --bootstrap-receipt $RECEIPT
$H stack-step $COMMON --step np-agent-registry      --approvals $APPROVALS
```

At the final stage the Gateway admits by scope and `token_use = access`, with no client
list; Cedar authorizes each client.

**G. Console, second pass** (`np-up-2`, 15 minutes). It reads the Gateway URL, the policy
engine and the registry outputs:

```sh
$H up $COMMON --approvals $APPROVALS
```

**H. Sibling stacks** (30 to 45 minutes): `np-source-bucket`, `np-use-case-key-probe`,
`np-stage-service-role` (dev, then `-test` and `-prod`), `np-test-call`,
`np-ecr-repository`, `np-hookup`, `np-provisioning`, `np-gateway-operator`,
`np-budget-backstop`, `np-bedrock-invocation-logging` and `np-agentcore-data-events`.
Refresh their inputs first where the batch file does:

```sh
$H stack-inputs $COMMON --inputs $INPUTS --for-step np-test-call
$H stack-inputs $COMMON --inputs $INPUTS --for-step np-hookup
```

You can let one command drive the rest. `host.py round` runs `plan-deploy`, plans every
step left in order, prints one `PLANNED <n>. <step>: <changes>; digest sha256:...` line per
step, and stops once with every approve command. Run them, then run `round` again:

```sh
$H round $COMMON --inputs $INPUTS --bootstrap-receipt $RECEIPT
```

When nothing waits, `round` checks the rolled Lambdas' code and runs the verify and the smoke
once. Success: the smoke prints a line starting `SMOKE PASS`.

### 6.3 See what is left to deploy

```sh
$H plan-deploy $COMMON --inputs $INPUTS --bootstrap-receipt $RECEIPT
```

It is read-only: it fingerprints each step's template, parameters and artifact against
`build/live/stack-steps/<step>.json` and prints the steps still to run.

## 7. Sign in, create users and assign personas

Time: 20 minutes.

1. Create your owner user and put it in `console-identity-admin`. The pre-token trigger
   refuses a token ("Sign in could not be completed") unless the user has
   `custom:provider_tenant_id=aigp-console` and `custom:scope_refs` as a JSON list, and the
   tenant attribute is immutable. So set both at creation:

   ```sh
   aws cognito-idp admin-create-user --user-pool-id us-west-2_EXAMPLE --username you@example.com \
     --user-attributes Name=email,Value=you@example.com Name=email_verified,Value=true \
     Name=custom:provider_tenant_id,Value=aigp-console 'Name=custom:scope_refs,Value=[]'
   aws cognito-idp admin-add-user-to-group --user-pool-id us-west-2_EXAMPLE \
     --username you@example.com --group-name console-identity-admin
   ```

   A user created without the tenant cannot be repaired: delete and re-create it.

2. Open the Console URL:

   ```sh
   uv run --no-sync python apps/console/infra/tools/live_state.py get --environment $AIGP_ENV stacks.aigp-$AIGP_ENV-console.outputs.ConsoleUrl
   ```

   Sign in with the emailed temporary password and set a new one.

3. Create the four scripted test users in **Admin > Users > Create user**, one per
   persona, with the usernames you put in `np.toml` `[np_acceptance.users]`:

   | `np_acceptance.users` key | Group |
   |---|---|
   | `preparer` | `console-operator` |
   | `operator` | `console-operator` |
   | `builder` | `console-builder` |
   | `controller` | `console-admin` |

   Admin > Users sets the two custom attributes for you. Sign in once with each, from a
   private window, and set the password.

4. Save each password in its file under `.local-secrets/` (for example
   `.local-secrets/np-builder-password`). The tools read them from there and keep tokens in
   memory only.

Success: each user sees only its own persona menu. With the demo profile one operator may
approve its own request, and the approval records `off (demo)`. With the production profile
(section 11) the approver must be a second person, or the Console answers 403.

## 8. Onboard the sample use case and promote it

Time: 1 to 1.5 hours for the first dev hook-up, including the image; about 30 minutes per
promotion.

The sample use case is the onboarding agent: a small question-and-answer agent over about
ten documents, with a Runtime, Memory, a Knowledge Base, a Guardrail and two inference
targets on the Gateway (the onboarding-agent README).
Its id in `np.toml` is `probe`.

The kit commands in sections 8 and 9 need the environment-generic kit, onboarding-agent commit
`5b8d3e0a` (PRs #55 and #56). The public copy of AIGP ships that kit in
`examples/onboarding-agent/`. The commands below use it as its own repository next to this
one, so copy it out once:

```sh
cp -R examples/onboarding-agent ../onboarding-agent
(cd ../onboarding-agent && git init -q && git add -A && git commit -qm "Kit from examples/onboarding-agent")
```

### 8.1 Publish the Control hub

1. Publish your hub file (step 4.3) as the `controller` user. The run signs in through the
   hosted UI and writes the scope records:

   ```sh
   uv run --no-sync python apps/console/infra/tools/np_console.py hub-publish --environment $AIGP_ENV --hub-file apps/console/infra/config/$AIGP_ENV-hub-v1.json
   ```

   Expected: `version 1`, `bundle_ref hub:dev1@1`. The publish runs one canary
   Try-the-agent call; a `CANARY FLAG` line exits 1. The file's `version` must be the next head
   number and its name must match (`require_next_hub_version` in `use_case_kit.py`); a refusal
   names the number to use, for example `hub:dev1 head is @1, so this publish becomes @2`.
   A later rule change is a new file `$AIGP_ENV-hub-v<n>.json` with that number, and
   `[np_acceptance] hub_file` points at it.

2. Set the kit's pin to the head you published and commit it in the kit repository. The pin's
   environment is the kit's environment: `pin_hub.py` also rewrites every `/aigp/<env>/` SSM
   name and every `aigp-<env>-*` name in `kit/manifest.yaml` (the image repository
   `aigp-$AIGP_ENV-onboarding-agent` and the stack name) to `$AIGP_ENV`:

   ```sh
   (cd ../onboarding-agent && uv run python tools/pin_hub.py hub:$AIGP_ENV@1 && git commit -qam "Pin hub:$AIGP_ENV@1")
   ```

   Run step 8.3 before any `budget` check publishes a later version.

### 8.2 Build the bundle, the image and the documents

```sh
uv run --no-sync python apps/console/infra/tools/probe_kit.py use-case-bundle --environment $AIGP_ENV --region us-west-2 \
  --console-stack aigp-$AIGP_ENV-console --gateway-stack aigp-$AIGP_ENV-gw-foundation --scope-ref hub:$AIGP_ENV \
  --kit-dir ../onboarding-agent/kit --out ../onboarding-agent/build
uv run --frozen --project ../onboarding-agent python ../onboarding-agent/tools/build_image.py build \
  --environment $AIGP_ENV --repository-uri 111122223333.dkr.ecr.us-west-2.amazonaws.com/aigp-$AIGP_ENV-onboarding-agent \
  --sdk-release build/packaging/harness
uv run --frozen --project ../onboarding-agent python ../onboarding-agent/tools/build_image.py push \
  --environment $AIGP_ENV --repository-uri 111122223333.dkr.ecr.us-west-2.amazonaws.com/aigp-$AIGP_ENV-onboarding-agent
(cd ../onboarding-agent && uv run python tools/publish_docs.py --environment $AIGP_ENV)
```

`push` and `publish_docs.py` run only as `aigp-$AIGP_ENV-live-check`, and `build` refuses a
repository outside `aigp-$AIGP_ENV-*`.

Success: the bundle command prints one JSON line with `bundle_digest`;
`../onboarding-agent/build/image.json` holds `pushed: true` and the ECR `image_digest`;
`live_state.py get --environment $AIGP_ENV images` lists the image. `build` picks the next
`dev-<n>` tag itself (ECR tags are immutable). Time: 20 to 40 minutes, most of it the arm64
image build.

### 8.3 Hook up dev

1. Run the chain. It refreshes the register, checks the image, builds the use-case bundle,
   writes the hook-up request and sends it as the preparer:

   ```sh
   uv run --no-sync python apps/console/infra/tools/aigp_up.py up --environment $AIGP_ENV --stage dev
   ```

   It then waits for an approval (up to `[np_acceptance.deadlines_seconds] approval`, 3600 s).

2. In a second terminal, approve as the operator:

   ```sh
   uv run --no-sync python apps/console/infra/tools/np_console.py hookup-approve --environment $AIGP_ENV
   ```

   The flow creates the stack `aigp-hookup-use-case-probe-dev`, starts Knowledge Base
   ingestion (retries every 20 s, at most 15 minutes) and runs its doctor.

3. Approve the records Build submitted to the dev Agent Registry. Either through a release
   (builder submits, controller approves the evidence and the release):

   ```sh
   uv run --no-sync python apps/console/infra/tools/np_console.py release --environment $AIGP_ENV
   ```

   or directly, without a release:

   ```sh
   uv run --no-sync python apps/console/infra/tools/np_console.py approve-records --environment $AIGP_ENV
   ```

Success: `aigp_up.py` prints the final view with `"status": "SUCCEEDED"`. On failure it
prints `FAILED: <ref> ended <status>: <error>` and `next: aigp explain <ref>`.

### 8.4 Promote to test, then prod

The same kit digest moves through every stage (`aigp_up.py promote`):

```sh
uv run --no-sync python apps/console/infra/tools/aigp_up.py promote --environment $AIGP_ENV --to test
```

In the second terminal, approve the copied records, then the hook-up:

```sh
uv run --no-sync python apps/console/infra/tools/np_console.py approve-records --environment $AIGP_ENV --stage test
uv run --no-sync python apps/console/infra/tools/np_console.py hookup-approve --environment $AIGP_ENV
```

Repeat with `--to prod` and `--stage prod`.

Success: a `SUCCEEDED` view for each stage. `promote` refuses a stage the hub does not list
after the first, and refuses a request whose kit differs from the last succeeded attempt.

## 9. Run the acceptance suite and the hosted journey

Time: 1.5 to 2 hours for the full set, including up to 15 minutes of CloudTrail lag.

The checks call the sample agent from section 8: the kit in `examples/onboarding-agent/`,
copied to `../onboarding-agent`.

### 9.1 Acceptance checks through the agent

Each check runs the preflight and writes one receipt under
`build/live/batch-1/np-accept/<run>/<check>.json`:

```sh
NPA="uv run --no-sync python apps/console/infra/tools/np_acceptance.py --environment $AIGP_ENV"
$NPA try-agent --run dev1-r1
$NPA all --change promotion --run dev1-r1
$NPA milestone --run dev1-r1 --runs dev1-r1
```

| Check | Expects |
|---|---|
| `try-agent` | 200 and an answer as the builder |
| `fallback` | 200 from the secondary model when the primary fails inside the Gateway |
| `budget` | 403 `BUDGET_EXCEEDED` under a tiny expiring cap; always restored |
| `target-disabled`, `route-disable`, `credential-revoke` | `TARGET_DISABLED` or `POLICY_DENIED`; always restored |
| `guardrail` | 403 `GUARDRAIL_BLOCKED` on a prompt attack |
| `direct-bedrock` | `AccessDenied` for the Runtime role |
| `memory`, `kms`, `policy-session`, `e2e-trace`, `registry-gate`, `rollback`, `promotion` | See [runbook section 10](runbooks/np-live-batch-1.md#10-checks-through-the-probe-agent-np_acceptancepy-2026-11-11) |

`all --change <type>` runs only the checks that change type affects and reports the others
`NOT_APPLICABLE`. Only `--change promotion` runs every check. `milestone` exits 0 only when
the given runs are green. A missed data deadline is `UNKNOWN`, never a pass.

### 9.2 The hosted journey

The hosted suite creates temporary persona users, runs the browser specs against your
Console and deletes the users:

```sh
uv run python apps/console/infra/tools/validate_hosted.py --environment $AIGP_ENV --account 111122223333 \
  --outputs build/console/outputs.json \
  --owner-credentials "$HOME/aigp-private/owner-credentials.json" \
  --report "$HOME/aigp-private/hosted-test-report.json" \
  --user-registry --spec hosted-e2e/journey.spec.ts
```

Leave out `--spec` to run every spec in `apps/console/web/hosted-e2e/`. The journey takes its
hook-up request from the newest succeeded dev attempt in the register.
Success: `npm run test:hosted` passes and `temporary-account-cleanup.json` next to the report
lists every user as removed.

## 10. Day-2 operations

### 10.1 Check health first

Use the shell variables from section 6 (`H`, `COMMON`, `INPUTS`, `APPROVALS`, `RECEIPT`)
and section 9.1 (`NPA`).

```sh
uv run --no-sync python apps/console/infra/tools/aigp.py status --environment $AIGP_ENV
uv run --no-sync python apps/console/infra/tools/aigp.py doctor --environment $AIGP_ENV --use-case probe
$H smoke $COMMON
$H control-delivery $COMMON
```

`control-delivery` prints one `REPORT` line per hop (for example `5-gateway-head`,
`9-versions`, `11-dead-letters`, `12-console-siblings`) and exits 3 when a blocking family
fails. Time: 2 to 5 minutes.

### 10.2 Pause and restore

In the Console, Execute > Pause offers four actions: Pause (every route of the use case),
Disable route (one tool), Revoke credential, and a budget cap (`POST /v1/execute/pause`,
`kind` one of `pause`, `disable_route`, `revoke_credential`, `cap_budget`). Restore is
`POST /v1/execute/restore`. Both need `execute:resilience` in the use case's routing scope.

A pause writes a Cedar forbid on the shared policy engine and an override document. After a
restore the forbid can show `UPDATING` for about a minute (np, 11 December: `ACTIVE
LOG_ONLY` 54 s later). The pause view shows each target's engine status; wait for it to
settle before you call it failed.

To prove pause and restore end to end:

```sh
$NPA all --change pause --run dev1-pause-1
```

### 10.3 Rollback

| What | How |
|---|---|
| A use case to its previous kit | `POST /v1/execute/hookups/{ref}/rollback` with an `Idempotency-Key`; the operator approves. The server assigns the next attempt number. Prove it with `$NPA rollback --run <label>` |
| The Console web UI only | `$H web-rollback $COMMON` serves the previous `index.html` |
| `aigp-$AIGP_ENV-console`, `aigp-$AIGP_ENV-gw-interceptors`, `aigp-$AIGP_ENV-hookup`, `aigp-$AIGP_ENV-budget-backstop` | Execute the previous change set |
| Key, foundation, execution role, source bucket, bootstrap stack | Never delete. Fix forward with a new reviewed change set. On `UPDATE_ROLLBACK_FAILED`, run `ContinueUpdateRollback` with a listed skip |

Source: runbook section 5 and [enterprise-console.md](../apps/console/docs/enterprise-console.md).

### 10.4 Roll the sibling stacks after a Console deploy

`host.py up` deploys only the Console stack. It records the new component artifacts
(`artifacts.console-lambda`, `artifacts.gateway-interceptors`, `artifacts.hookup-task`) but
does not roll the stacks that run them: `np-gw-interceptors`, `np-hookup`, `np-test-call`,
`np-provisioning` and `np-gateway-operator`. After any Console deploy that changed shared
code, run:

```sh
$H roll-artifact $COMMON --inputs $INPUTS --approvals $APPROVALS --bootstrap-receipt $RECEIPT
```

It plans every stale stack in one pass and prints every approval line once
(`SECOND APPROVAL` names the steps planned only after the first apply). Approve and re-run.
It skips every stack whose artifact pin did not change, then checks each Lambda's
`CodeSha256`.

The skew check is hop `12-console-siblings` of `control-delivery`: it names each stale stack
and its roll. It reports in demo and blocks in production
([preflight-modes.yaml](../apps/console/infra/iam-catalog/preflight-modes.yaml),
`console_siblings`). Time: 15 to 30 minutes.

For web-only changes use `build_bundle.py --web-only`, then `$H web $COMMON`; it updates no
stack.

### 10.5 Logs and traces

| Where | What |
|---|---|
| Console, Observe > platform logs (`GET /v1/observe/platform/logs`) | Logs and traces across use cases in your `fleet:read` scope, up to 24 hours |
| `/aws/lambda/aigp-$AIGP_ENV-console-api`, `/aws/lambda/aigp-$AIGP_ENV-console-worker` | Console API and worker |
| `/aws/lambda/<console stack>-control-bundle-outbox` | The outbox that builds the Gateway head |
| `/aws/vendedlogs/bedrock-agentcore/` | Gateway and Runtime `APPLICATION_LOGS`, including policy decisions |
| `aws/spans` (Transaction Search) | Gateway and Runtime spans; the acceptance checks read them |
| `/aigp/` | Log groups AIGP names, such as the use cases' tool logs |

Those prefixes are `ConversationLogPrefixes` in `np.toml`. To explain a refusal code:

```sh
uv run --no-sync python apps/console/infra/tools/aigp.py explain TARGET_DISABLED
```

The full list is [error-table.md](error-table.md). AWS errors pass through unchanged, with
their request ID.

### 10.6 Rebuild the Gateway head

When the alarm `ControlBundleOutboxDeadLetterAlarm` fires or hop `11-dead-letters` fails,
read the outbox log for the cause, fix it, then:

```sh
$H rebuild-head $COMMON
$H control-delivery $COMMON
```

It prints `{"gateway_head": "deployed"}` or `{"gateway_head": "unchanged"}` and is safe to run
more than once (runbook, "Rebuild the Gateway head").

## 11. Switch to the production profile

Time: 30 minutes to switch and test; the redeploy is a full round (1 to 2 hours).

1. Switch and commit:

   ```sh
   production/switch.sh production
   git commit -am "Switch dev1 to the production profile"
   ```

2. Re-run the tests and the gate. Nothing is skipped now:

   ```sh
   uv run --no-sync pytest -q
   python3 tools/local_ci.py --output "$HOME/aigp-validation/prod-1"
   ```

3. Redeploy. `host.py` passes the profile's `infra` values (`Retain`, point-in-time recovery,
   versioning, 30-day logs, `HardeningMode = production`) to the Console stack. It refuses to
   lower `DataDeletionPolicy`, `NamedDataDeletionPolicy`, `PointInTimeRecovery` or
   `TableDeletionProtection` on an existing stack.

   ```sh
   $H round $COMMON --inputs $INPUTS --bootstrap-receipt $RECEIPT
   ```

4. Publish a new hub version (the next `$AIGP_ENV-hub-v<n>.json`, as in step 8.1). `hub-publish`
   signs the selected profile into the bundle's `edition`; stack steps and hook-up requests
   read the edition from the verified head only. Your file has no `[edition_overrides]`
   (section 4), so the production profile's own `policy_engine_mode = "ENFORCE"` now applies,
   and the ENFORCE readiness below must pass first.

What changes at run time ([production-hardening.md](production-hardening.md)):

| Value | Demo | Production |
|---|---|---|
| `policy_engine_mode` | `LOG_ONLY` | `ENFORCE` |
| `guardrails_default` | `off` | `on` |
| `iam_analysis` | `report` | `block` |
| `separation_of_duties` | `false` | `true`: you need a second operator and a second controller |
| `use_case_approvers` | `1` | `2` |
| `model_fault_injection` | `on` | `off`: a hub with a fallback drill is refused (`FallbackDrillRefused`) |
| `sdk_release` | `signed-candidate` | `published`: hosting needs a published SDK with receipt and attestation, and `build/release/codeartifact-outputs.json` |
| `onboarding_window_hours` | `8` | `4` |

Before `ENFORCE`, every Gateway target and every principal and action seen in the last 7 days
needs an `ACTIVE` permit, and the shadow deny metrics must sum to 0. Follow the runbook
section "Switch the np Gateway to ENFORCE (R12)". The open production items are listed in
[production-hardening.md, Remaining for production](production-hardening.md#remaining-for-production-as-of-14-dec).

## 12. Teardown and costs

Time: 30 to 60 minutes; KMS keys wait 30 days before deletion.

1. See the plan first. It is read-only:

   ```sh
   $H teardown-plan $COMMON
   $H teardown-plan $COMMON --use-case use-case:probe
   ```

2. Remove the use case: every stage stack, then its one key stack (30-day pending window).
   The key stack goes only when no stage stack is left:

   ```sh
   $H down $COMMON --use-case use-case:probe
   ```

3. Remove the stateless stacks (`aigp-$AIGP_ENV-console-reference`, `aigp-$AIGP_ENV-console`,
   `aigp-$AIGP_ENV-identity`, consumers first) and their SSM outputs:

   ```sh
   $H down $COMMON
   ```

   It writes `np-teardown-receipt.json` in the bundle folder.

4. What `down` never removes: `aigp-$AIGP_ENV-bootstrap`, the Gateway key, foundation and execution
   role, the source bucket and the Cognito pool. These are retained on purpose; removing
   them is a separate guarded owner step. Demo buckets with `Delete` must be emptied before
   their stack is deleted.

5. Undo the account settings you turned on, using each `[[account_settings]]` row's
   `x9_action`.

Costs stop when the stacks are gone, except for retained resources: KMS keys until deletion,
retained buckets and tables, and log groups until their retention ends.

## 13. Troubleshooting

Each entry gives the message you see, the cause and the fix. Most come from live runs in this
project.

### 13.1 Credentials expire or the source credential hangs (SSO or credential_process)

- **Message:** `credentials: expiry is unknown`.
  **Cause:** exported static or session keys. **Fix:** use the role profile from step 5.7.
- **Message:** a `CredentialTimeout` refusal naming the profile, or `credential_process is
  most likely waiting on its session: renew your SSO or credential_process session`.
  **Cause:** the source credential is waiting on a sign-in. On 18 November `host.py up`
  waited 51 minutes with no output for this reason; the check is now bounded by
  `credential_timeout_seconds` (60). **Fix:** renew your SSO or credential_process session
  (for example `aws sso login` for IAM Identity Center), then retry.
- **Optional hints:** `.local-secrets/credential-hints.toml` (git-ignored, np.toml
  `[live_runner.doctor] credential_hints`) names your own sign-in tool: `process` (the
  credential_process program), `renew` (the command the fix line suggests), `error_patterns`
  (error words that mean its session lapsed), and `session_file` plus `session_cookie` (a
  Netscape cookie file whose expiry must outlive the run; the doctor's `credential-session`
  check). Without the file only the generic checks above run.
- **Message:** an `aws-config` doctor line saying the file `is under /tmp, which the OS cleans`.
  **Fix:** keep the config in `.local-secrets/np-aws-config`.
- **Limit:** a chained live-check session lasts at most 1 hour; `AssumeRole` with
  `DurationSeconds` above 3600 fails. Use the profile so botocore renews it.

### 13.2 Stale register

- **Message:** `<path> was observed at <time>, more than 12:00:00 ago; run live_state.py refresh --environment $AIGP_ENV`.
  **Cause:** the live-state register (`build/live/np/live-state.json`) holds an old read.
  **Fix:**

  ```sh
  uv run --no-sync python apps/console/infra/tools/live_state.py refresh --environment $AIGP_ENV
  ```

  It sends only Describe, List and Get calls. Deploying commands refresh it themselves;
  read-only ones may reuse a refresh up to `register_reuse_minutes` (5) old.
- **Related:** `stack-step` refuses an inputs file whose code pin differs from the register.
  Run `host.py stack-inputs ... --for-step <step>` to refresh that step's inputs.

### 13.3 The stale-bundle refusal

- **Message:** `STOP: Bundle built from <a> is stale at <b>...; rebuild the bundle: ...`, or a
  `StaleSdkCandidate` error.
  **Cause:** a component's sources or the SDK changed since the bundle or the signed candidate
  was built. A candidate cut before an SDK merge ships the old SDK (13 November:
  `ensure_policies() got an unexpected keyword argument 'wait_seconds'`).
  **Fix:** commit or stash your changes and re-run; `up`, `round` and `stack-step` rebuild the
  candidate and bundle at HEAD themselves. By hand:
  `uv run --no-sync python apps/console/infra/tools/build_bundle.py --rebuild --environment $AIGP_ENV`.
- **Message:** `STOP: the round pin is stale and the checkout has changes, so no rebuild at HEAD`.
  **Fix:** commit or stash, then re-run.

### 13.4 Console `up` did not roll the siblings

- **Symptom:** after a Console deploy, the hook-up flow still runs old code. After PR #821
  `np-hookup` ran the old `StageApproval` validator for about 9 hours.
  **Cause:** `up` rolls only the Console stack.
  **Signal:** `control-delivery` hop `12-console-siblings` names each stale stack.
  **Fix:** `host.py roll-artifact` (section 10.4).
- **Message:** `Missing artifacts.gateway-interceptors`.
  **Cause:** a coded step ran before a Console `up` recorded the per-component artifacts.
  **Fix:** run Console `up` first, then the step.

### 13.5 The policy engine is `UPDATING` or stuck

- **Symptom:** after a restore, the answer still lists the target as blocking while the engine
  shows its forbid `UPDATING` towards `LOG_ONLY`.
  **Cause:** Cedar `UpdatePolicy` settles in about a minute. **Fix:** wait. The acceptance
  restore waits up to `policy_settle` (900 s) and fails early only on `ACTIVE` with mode
  `ACTIVE`.
- **Symptom:** every new temporal policy fails with "An internal error occurred during
  creation", even after undoing changes.
  **Cause:** on 15 November the attached engine reached a state that refused every new
  temporal policy; a fresh engine with the same rules worked. **Fix:** move to a new engine:
  set a new `PolicyEngineName` in `[gateway.foundation]`, deploy `np-gw-foundation-final`,
  then run `$H rotate-receipt-engine $COMMON --bootstrap-receipt $RECEIPT`
  (read-only on AWS) and deploy `np-gw-role-final` and `np-gw-foundation-final`. Without the
  rotation `np-gw-role-final` refuses with `Policy engine differs from receipt`.

### 13.6 AgentCore Policy throttling (5 TPS)

- **Message:** `POST /v1/execute/pause` answers 429 `ThrottlingException`.
  **Cause:** `GetPolicy` allows 5 transactions per second per account and is not adjustable;
  back-to-back pause and restore writes read one policy at a time. **What the code does:** the
  Console retries throttling only, at most 3 attempts with 1 s and 2 s backoff inside 6 s, and
  passes the last throttle through with the AWS request ID. Policies now converge from
  `ListPolicies` pages. **Fix:** space out pause and restore writes by a few seconds and retry
  the one request. Acceptance runs the read-only checks only after the mutating ones.
- **Related:** CloudTrail `LookupEvents` is held to 2 per second
  (`np_acceptance.lookup_events_tps`).

### 13.7 Release approve answers 409 from an old hook-up request

- **Symptom:** in the hosted journey, `evidence/approve` answers 200 and the candidate
  Approve answers 409.
  **Cause:** after a 200 evidence approve, a 409 is a moved bundle head, or the Agent Registry
  refusing records that are no longer `PENDING_APPROVAL` because they belong to an older kit's
  request (for example attempt `probe-dev-45`).
- **Message from `validate_hosted.py`:** `<request> holds kit <a>, not the approved record's pin
  <b>: prepare and run a dev hook-up of the pinned kit first`.
  **Fix:** run a new dev hook-up of the pinned kit (`aigp_up.py up --stage dev`, section 8.3),
  then the release or the journey again. `AIGP_CONSOLE_HOOKUP_REQUEST_FILE` overrides the
  request only when you mean to.

### 13.8 Other errors seen live

| Message | Cause | Fix |
|---|---|---|
| "Sign in could not be completed" | The user lacks `custom:provider_tenant_id` or `custom:scope_refs` | Delete and re-create the user with both (section 7) |
| 409 `client_version_mismatch` for 1 to 3 minutes | A configuration-only change before the v2 Gateway head | Wait; with `GatewayHeadSchema = "v2"` it no longer happens |
| 503 `control_state_stale` | The Gateway head's pin differs from the interceptor's loaded configuration | Fails closed until the next call builds the right host; check hop `9-versions` |
| 409 `GATEWAY_OVERRIDES_SCHEMA_V1` on a budget cap | The Console still writes v1 overrides | Set `GatewayOverridesSchema = "v2"` after the interceptors read v2 (runbook 11a) |
| A template over 51,200 bytes refused | `--template-body` limit | Use `--template-url` (S3); `host.py` owner steps do this for you |
| `NoSuchEntity` or `AccessDenied` from `hookup_learning.py start` | The `aigp-$AIGP_ENV-access-analyzer` role does not exist yet | Expected until that role is deployed; the error passes through unchanged |

### 13.9 When something fails twice

Stop retrying. Read the receipt under `build/live/`, the stack events and the log group for
the failing request ID. Never retry a failed apply blindly, and never widen a role to get
past a denial: fix the cause, then plan again.
