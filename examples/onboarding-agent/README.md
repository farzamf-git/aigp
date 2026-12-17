# onboarding-agent

The onboarding agent, demo variant (AIGP plan BLD-5, spec section 5.6). A very small question-and-answer
agent that helps a new team onboard to AIGP, over about ten real documents. A use-case (Build) team owns
this repository. It uses only released AIGP parts and writes no AIGP code. Teams copy it as the
reference repository for the assistant pattern (gap 10).

## Run the gate

```bash
uv sync
uv run python tools/gate.py
```

The gate is the only CI: lint and every test, hermetic, with no network and no AWS calls. This
repository has no GitHub Actions workflows (owner rule).

## Build the Runtime image

```bash
uv run python tools/build_image.py build --environment <env> --sdk-release <release folder> --repository-uri <account>.dkr.ecr.<region>.amazonaws.com/aigp-<env>-onboarding-agent
uv run python tools/build_image.py push --environment <env> --repository-uri <same URI>
```

`<env>` is the agentic-harness environment (its `<env>.toml`, for example `np` or `dev1`); the repository must be
`aigp-<env>-*` and `push` runs only as `aigp-<env>-live-check`. The repository URI is the `RepositoryUri` output of
`aigp-<env>-ecr-onboarding-agent` (agentic-harness
`live_state.py get --environment <env> stacks.aigp-<env>-ecr-onboarding-agent.outputs.RepositoryUri`). No tag is typed:
`build` takes the next `dev-<n>` after the tags agentic-harness's live-state register holds for the repository (ECR
tags are immutable) and `push` pushes the tag `build` wrote. `push` records the image (tag, digest, push time) in that
register; the probe kit takes the latest one from there. `kit/manifest.yaml` names the repository only.

`build` makes the arm64 image with Docker (or Finch) and never pushes. It needs the signed bundle in
`build/bundle` and its expectation in `build/bundle.expected.json`; agentic-harness
`apps/console/infra/tools/probe_kit.py use-case-bundle` writes both from the verified, published Control bundle. The image installs
the AIGP SDK from the signed SDK release, not from git and with no agentic-harness checkout: `build` takes
`--sdk-release` (the release folder: its wheels and `publication/release-manifest.json` with its signature file),
checks the manifest against the signature's `payload_sha256` and each `aigp-agentic-harness` wheel against the
manifest's sha256, stops on a mismatch or a missing wheel, copies it to `build/sdk-wheels`, and names the release
version and source revision in `build/image.json`. Public dependencies keep the `uv.lock` versions and hashes. Dev and tests use the git pin at the
candidate's source revision. `push` runs only as `aigp-<env>-live-check`
and writes the ECR digest (the kit's `package_digest`) to `build/image.json` and the register. The np live batch
runs both.

## Pin the Control hub

The kit names one published hub head, `control_bundle_ref` (with its number as `approved_bundle_version`) in
`kit/manifest.yaml`. Set it to the head your environment published (agentic-harness `np_console.py hub-publish`
prints it as `bundle_ref`), then commit:

```bash
uv run python tools/pin_hub.py hub:<environment>@<version>
```

The pin's environment is the kit's environment, its one owner: `pin_hub.py` rewrites every `/aigp/<environment>/`
SSM name and every `aigp-<environment>-*` name in the manifest (`runtime_repository`, `stack_name`) to it. Pinning
`hub:np@74` changes no byte of np's manifest (`tests/test_kit_environment.py`). `kit/source-bucket.yaml` takes the
environment as `AigpEnvironmentName`, which agentic-harness `host.py` fills when it plans the template.

The kit digest covers the manifest, so the next `probe_kit.py use-case-bundle` and `build_image.py build` use the new
pin; `build` refuses a bundle for another head.

## Publish the Knowledge Base documents

```bash
uv run python tools/publish_docs.py --environment <env>
```

Build owns the documents; AIGP owns their ingestion. `publish_docs.py` checks each file in `data/docs` against
`data/manifest.json` (sha256, and the key `docs/<doc_id>.md` that `search_docs` turns back into the cited doc_id),
puts it under `docs/` of the Build source bucket (the one prefix the stage data sources read, AIGP
`use-case-dedicated-services.yaml` `InclusionPrefixes`), puts the manifest content-addressed under
`docs-manifests/<sha256>.json` and records the set, each object pinned by S3 version and sha256, in agentic-harness's
live-state register (`source_documents.<bucket>/docs/`). Unchanged objects are not put again. It runs only as
`aigp-<env>-live-check` and stops on a changed or unlisted document, or a key under `docs/` the manifest does not list;
`--delete-removed` deletes those keys instead (under `docs/` only, after every put, a delete marker on the versioned
bucket). Run it before each hook-up request whose kit changes the docs.

`kit/manifest.yaml` `docs_manifest` pins `data/manifest.json` (its sha256 and document count; `tests/test_kit.py`
fails when they differ), so a docs change is a new kit. agentic-harness `use_case_kit.py hookup-request` refuses a kit
whose docs set is not the one last published; the hook-up flow's Ingest state syncs the stage Knowledge Base when
the KB, its stack revision or that digest changed (a docs-only kit has a no-change change set and still ingests; a
deleted object leaves the index), and its doctor checks the index holds exactly the manifest's document count.

## Rules

- Every model call and every tool call goes through the AIGP Gateway (`aigp-np-gw`). Agent code has no
  Bedrock or Knowledge Base client and no literal model ID; a census test checks this.
- Model IDs come from the signed Control bundle only.
- The model request limits come from the bundle's `model_request` (Control owns them, next to the budgets): the
  number of documents (`top_k`) and their length, the history turns and their length, the request turn, the
  system prompt length, `max_tokens` and the temperature bound. The agent cuts each call to fit, so the Gateway's
  approved request schema never refuses it for size; a request turn still too long is refused before any model call.
- The model call names only this stage's alias of the primary route (the bundle's `stage_models`, picked by the
  Runtime's `AIGP_RESOURCE_PREFIX`; the hub catalog's `model_alias_pattern` makes it). Only that stage's
  `GatewayRule` matches the alias; it pins the real model on the primary target and applies the catalog fallback
  (rule R4), so nothing retries twice, no stage's rule routes another stage's traffic, and the reply carries no
  route indicator.
- A Runtime payload `fault: "primary_server_error"` (acceptance E5) requests the stage's drill alias; the Gateway's
  primary attempt fails and its fallback serves. Only the demo hardening profile puts a drill alias in the bundle;
  otherwise the reply is a `FaultInjectionRefused` refusal.
- Agent source stays at 300 lines or fewer (tests and kit inputs not counted).

## Layout

| Path | What |
|---|---|
| `src/onboarding_agent/agent.py` | The agent: `search_docs` and the model through the Gateway, citations, refusals passed through |
| `src/onboarding_agent/app.py` | Runtime entry point: the signed bundle (`load_compiled_configuration_directory`), AgentCore Memory |
| `evals/` | The 10-item eval set, its pass bar and the replay fixtures |
| `data/` | The ten source documents and their manifest (digest per document) |
| `kit/` | Kit inputs for the BLD-1 generator (an update of the probe-kit stack) |
| `Dockerfile` | The Runtime artifact |
| `tools/build_image.py` | Build (arm64) and push the Runtime image |
| `tools/pin_hub.py` | Set the kit's Control hub pin and, from it, the kit's environment names |
| `tools/publish_docs.py` | Publish `data/` to the source bucket `docs/` prefix and record it in the register |

The AIGP SDK is pinned by commit in `pyproject.toml` (a pre-release; the probe kit pins the same digest).
