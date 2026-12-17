# Installation and local quickstart

## From a source checkout

Use Python 3.12 or newer and `uv`. The workspace lock supplies the coordinated
Runtime, Delivery, Testing and Console dependencies:

The current source targets unreleased SDK **0.4.4**. This local development
path does not replace the immutable published **0.4.3** artifacts or authorize
a consumer deployment.

```sh
uv lock --check
uv sync --all-packages --all-extras --frozen
```

## In a consumer application

The examples below target the published SDK **0.4.3** patch. Obtain the exact
signed artifacts, receipt and consumer attestation from the approved release
channel. The GitHub **v0.4.3** release records those files; repository access is
required while it remains private. Earlier signed artifacts retain their
original provenance. FinOps consumer 0.3.3 source and packages are published;
its native rollout and business acceptance remain separate pending work.

Install the Runtime SDK once. Add Delivery and Testing when the application
needs those capabilities. Obtain the exact coordinated wheels from an approved
release channel and verify their release receipt against an independently
trusted public key before installation. A digest copied from the downloaded
artifact is not an independent trust anchor.

For example, after downloading and verifying the Runtime wheel:

```sh
python3 -m venv .venv
uv pip install --python .venv/bin/python \
  ./verified-release/aigp_agentic_harness-0.4.3-py3-none-any.whl
```

The command may resolve third-party dependencies from the configured index.
For an offline deployment, prepare an approved dependency wheelhouse first and
use `--no-index --find-links ./approved-wheelhouse`. This guide does not assume
an anonymous package registry or supply registry credentials.

A minimal composition declaration:

```python
from agentic_harness import CORE_PROFILE, HarnessApplication, HarnessComposition

application = HarnessApplication(application="example-agent", profile=CORE_PROFILE)
composition = HarnessComposition(application)
application.require_ready()
```

`require_ready()` checks that selected capability imports are installed.
Configuration, adapter wiring, tests and live certification are later adoption
stages. Import feature settings and services from their owning capability;
the composition core does not re-export all feature APIs.

Select provider extras and profiles intentionally. The
[adoption guide](../blueprints/docs/ADOPTION.md) explains dependency closure and
application-owned integration registration. The
[release trust guide](../blueprints/release/CONSUMER_TRUST.md) explains artifact
verification and installed package provenance.

## Console and contribution tools

The Console requires the workspace's API dependencies plus Node/npm for the
frontend. Browser tests also need the documented browser installation; the
detached-signature verifier requires Go. Follow
[local validation](local-validation.md) for the complete frozen toolchain.

The [Console guide](../apps/console/README.md) covers local and hosted
composition. Local development authentication is for local development only.
Hosted composition requires an approved issuer/client, server-owned grants,
artifact trust, provider ports and independent read-back. Installing the SDK
does not grant cloud access or authorize deployment.

The self-run production Temporal template (`temporal-production.yaml`) exists in
the code. Its provisioning and production operating acceptance remain
owner-deferred. Selecting an optional adapter does not provision or certify a
Temporal service.

Target (plan EXE-9): the durable backend is AWS Step Functions behind the
existing durable port. Temporal Cloud and self-run Temporal
(`temporal-production.yaml`) both stay on the roadmap. See
[platform planes](platform-planes.html) and
[the plan](ROADMAP.md).
