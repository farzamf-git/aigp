# AIGP Foundations

AIGP Foundations provides composable Python SDKs for governed agentic
applications, with a Console for reviewing configuration, building releases
and executing approved changes.

Applications choose capabilities, wire their own adapters and retain ownership
of business rules and infrastructure. The SDK supplies typed contracts,
identity and policy boundaries, budget enforcement, evidence and delivery
mechanics. Registration, installation and a passing local demo each establish
different facts; none alone establishes successful provider execution.

## Start here

Demo mode is on ([production/hardening.toml](production/hardening.toml)): lighter tests,
gate, contribution rules and demo-stack retention, with every plane feature
kept. [Production hardening](docs/production-hardening.md) explains what
changes and how to switch.

np is the reference environment: `apps/console/infra/config/np.toml` is the base every
environment inherits; copy `apps/console/infra/config/example.toml` to `<name>.toml` to make
yours.


- [Installation and local quickstart](docs/installation.md)
- [Architecture and ownership](blueprints/docs/ARCHITECTURE.md)
- [Architecture source map](docs/architecture-source-map.md)
- [Platform planes: personas, journeys and architecture](docs/platform-planes.html) (text version: [platform-planes.md](docs/platform-planes.md))
- [Implementation plan: demo first, then production](docs/ROADMAP.md)
- [Capability adoption](blueprints/docs/ADOPTION.md)
- [Use-case onboarding today](blueprints/docs/APPLICATION_ONBOARDING.md) (target: Builder › Onboard a build, then Executor › Deploy lifecycle)
- [Console](apps/console/README.md)
- [Roadmap and remaining acceptance gates](blueprints/docs/ROADMAP.md)
- [Contributing](CONTRIBUTING.md) and [license guidance](docs/licensing.md)
- [Security policy and vulnerability reporting](SECURITY.md)
- [Support scope](SUPPORT.md)

## Packages and source boundaries

The coordinated SDK **0.4.2** signed packages were published and promoted from
source `ab44bd6e3b26694f7e6874b3a1e9d591dde0752d`, with Apache license metadata
and files in the package artifacts. The GitHub release **v0.4.2** includes the
verified packages, signed manifest, receipt and consumer attestation. Existing
signed **0.4.1** artifacts remain immutable.

Coordinated SDK **0.4.3** is published from exact source
`4b214ac1a9f6ae1c6f68f8a24a76f6878c4be83d` for the
[Gateway recovery correction](blueprints/release/GATEWAY_RECOVERY_0_4_3.md).
Its original dispatch deadline and stored recovery evidence are preserved.
An independent reader verified all six promoted assets and revisions. Its
signed receipt and consumer attestation are checked in; both publication
switches are closed. Consumer rollout remains pending.

SDK **1.0.0** (compatibility facades removed; see the
[changelog](blueprints/release/CHANGELOG.md)) was published to the private
CodeArtifact channel on 17 December 2026. SDK **0.4.4** was published on
27 October 2026. The development version on `main` is the
one in [`blueprints/release/version.toml`](blueprints/release/version.toml),
the single version source. Source quickstarts use its frozen workspace; consumers of published 0.4.3 must retain
their exact matching artifacts and dependency closure.

FinOps consumer **0.3.2** source and package artifacts are also published, from
`43cfd4ac27cef69bae843093314e3976775b05cb`. Both GitHub repositories remain
private at the 26 October 2026 checkpoint. Corrected FinOps **0.3.3** source is
merged at `a3f0c8ad0fdaec467e3221f93505cd7b1f4dd24c`, pins the exact SDK
0.4.3 publisher source, and passed 342 installed tests. Its signed source and
package publication and private release attachments were independently
verified. Hosted rollout and native business acceptance remain pending.

Console API, consumer and SDK versions are independent. Schema, builder and
publisher authority references have their own approved versions; an SDK patch
does not migrate them. Use the exact signed artifacts and trust policy described
in the [release guide](blueprints/release/README.md).

| Distribution | Import namespace | Responsibility |
| --- | --- | --- |
| `aigp-agentic-harness` | `agentic_harness` | Core composition, Shared, Governance, Execution and Control Plane capabilities |
| `aigp-agentic-harness-delivery` | `agentic_harness_delivery` | Deployment, IAM, CI, CD and onboarding client |
| `aigp-agentic-harness-testing` | `agentic_harness_testing` | Local certification, evidence and explicit live probes |

Canonical Python implementations live under `sdk/`. The composition core
declares profiles and checks adoption; capability owners expose their own APIs.
Consumer applications wire the concrete implementations. The SDK never imports
an application's source tree or becomes a general service locator.

`blueprints/` contains capability documentation, architecture and
certification manifests. `apps/console/` composes the SDK into Control, Build and
Execute workspaces and scoped operations views, gated by five personas:
Control (`console-admin`), Build (`console-builder`), Execute
(`console-operator`), Owner (`console-identity-admin`) and Super user
(`console-superuser`, every read plus Owner administration). The Console's provider ports
and approved adapter registry separate generic lifecycle rules from native
service behavior.

The machine-readable product identity is
[package-topology.toml](blueprints/release/package-topology.toml):
`aigp_foundations` in Python/configuration, `example-org` as the repository
organization, and `aigp` as the distribution prefix.

## Try it locally

With Python 3.12 or newer and `uv` installed, from this checkout:

```sh
uv sync --frozen
```

The root `dev` dependency group pulls in every workspace member with all its
extras, so this installs the same set as `uv sync --all-packages --all-extras`.
Then run the local gate (see [Validate changes](#validate-changes)). Local checks
do not provision infrastructure or certify a cloud deployment.

## Target design

The target is set out in the [platform planes page](docs/platform-planes.html)
and the [implementation plan](docs/ROADMAP.md): demo
milestones D0 to D3 first, then production P0 to P3.

- **Five personas:** Control (`console-admin`), Build (`console-builder`),
  Execute (`console-operator`), Owner (`console-identity-admin`) and Super user
  (`console-superuser`). Each one has its own menu; the Super user sees every
  menu, read only, plus Owner administration.
- **Planes:** Build, Control and Execution, plus the Observability view for
  Execute. Control runs at the hub (the enterprise). Each spoke is one line of
  business, and a spoke can add to the hub's controls but never weaken them.
- **Gateway only:** every model, tool and agent-to-agent call goes through the
  shared Gateway, in demo and in production. The only exception is the AIGP
  agents in the demo, which call read-only tools directly.
- **Demo vs production:** the demo is identical to production apart from ten
  approved relaxations (plan section 5.8; the tenth is `separation_of_duties`, owner 12 Dec). Any other demo shortcut is a defect.

## Review and execute

Control owns reusable versioned profiles and inherited constraints. Build
binds source, schemas, configuration and required tests to an immutable
candidate. Execute requires an exact reviewed plan, current authorization,
bounded effects and independent read-back.

Use-case onboarding today uses approved manifests and installed adapters. Browser
input supplies intent and references, never executable factories, signing
authority or provider credentials. Missing trusted integrations fail closed.
Operations views distinguish configured catalogue records from observed
resources, health, usage and budget balances.

Identity, financial settlement and business acceptance have separate evidence.
An uncertain outcome retains its fence and accounting obligations. A terminal
nonacceptance decision can close a workflow without refunding native charges or
claiming business success. See the [coordination protocol](blueprints/docs/acceptance-coordination.md).

Optional Temporal adapters, operations surfaces and a self-run production
Temporal template exist in the code. Production provisioning and operating
acceptance remain owner-deferred following the reviewed cost decision; SDK
installation does not authorize them.

Target (plan EXE-9): the durable backend is AWS Step Functions. Temporal Cloud
and self-run Temporal both stay on the roadmap. See the
[platform planes page](docs/platform-planes.html) and the
[implementation plan](docs/ROADMAP.md).

## Validate changes

GitHub Actions is disabled. Prepare the local tools and frozen dependencies
described in [local validation](docs/local-validation.md), then run the complete
gate from a clean committed checkout:

```sh
python3 tools/local_ci.py --output ../aigp-validation
```

The full gate also requires Gitleaks for the secret scan. It covers SDK/API
tests, repository architecture, package builds, the Go signature verifier,
web tests/build and desktop/narrow browser journeys.

For each merge, `python3 tools/local_ci.py --changed-since origin/main` runs
only the checks the change can affect, and records what it did not run. Run
the full gate before a live batch step, a release or a wave of held PRs, and
once a day while merges are active. See
[affected-only mode](docs/local-validation.md#affected-only-mode-per-merge).
Native deployment and authenticated hosted acceptance remain separate checks.

## License

Repository contributions are distributed under the
[Apache License, Version 2.0](LICENSE). Preserve the accompanying [NOTICE](NOTICE).
Third-party dependencies and separately licensed material retain their own
licenses; this repository's license does not replace those terms.
