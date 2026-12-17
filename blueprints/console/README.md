# AIGP Console

The AIGP Console provides one lightweight operator experience across three
strict planes:

- **Control** versions, simulates, activates, and audits governance profiles.
- **Build** composes single- and multi-agent systems, validates them locally or
  in a sandbox, and ends at a CI-certified candidate.
- **Execute** owns CD, releases, live journeys, health, resilience, HITL, and
  evidence.

The Console is a product application over the public Runtime, Delivery, and
Testing SDKs. It does not move capability logic into the UI and it does not
expose a generic AWS proxy.

Five personas are on `main`: Owner (platform) (`console-identity-admin`),
Control (`console-admin`), Build (`console-builder`), Execute
(`console-operator`, which also holds the observability views and human
review) and Super user (`console-superuser`). The side navigation groups
sections by owning persona. Build › Onboard a build and Execute › Deploy
lifecycle replace "application onboarding". Target (plan CON-2, CON-1, OBS-1):
the four planes (Control, Build, Execution, Observability) with a per-persona
Assistant. See the [platform planes page](../../docs/platform-planes.html) and the [implementation plan](../../docs/ROADMAP.md).

## Components

- [`apps/console/api`](../../apps/console/api): FastAPI composition API.
- [`apps/console/web`](../../apps/console/web): React console.
- [`apps/console/infra`](../../apps/console/infra): AWS-hosted reference.
- [`ARCHITECTURE.md`](ARCHITECTURE.md): topology and request flows.
- [`architecture.drawio`](architecture.drawio): editable AWS architecture.
- [`architecture.svg`](architecture.svg): rendered architecture.
- [`BOUNDARIES.md`](BOUNDARIES.md): ownership and trust boundaries.
- [`BEST_PRACTICES.md`](BEST_PRACTICES.md): secure adoption guidance.
- [`DESIGN_PRINCIPLES.md`](DESIGN_PRINCIPLES.md): product rules.

## Local development

```bash
uv sync --all-packages
uv run aigp-console-api

cd apps/console/web
npm install
npm run dev
```

Development headers are accepted only when `AIGP_CONSOLE_AUTH_MODE=development`.
The hosted template sets `oidc` and normalizes API Gateway-verified claims
through the Identity capability. Those development headers are intentionally not
advertised by the OpenAPI contract. The CloudFront deployment is same-origin;
additional CORS origins must be explicitly configured with
`AIGP_CONSOLE_CORS_ORIGINS`.

## Contract and verification commands

```bash
uv run aigp-console-openapi
uv run pytest -q apps/console/api/tests tests/architecture/test_console_boundaries.py

cd apps/console/web
npm run build
npm test
```

Hosted CI and promotion requests are asynchronous. The API publishes bounded
facts to EventBridge, SQS retains them, and an adopter-owned worker maps them
to the existing CI/CD implementation. The API never manufactures a successful
hosted release or deployment.

Production packaging must build and import-test the API artifact in a Linux
`arm64` environment matching the CloudFormation function architecture. The
declared `ConsoleWebBucketName` output is the release automation boundary for
publishing the compiled web assets; consumers should not reconstruct physical
bucket names.

Applications extend the Console with a dependency-free Lambda layer containing
a `module:function` projection factory. AIGP validates the returned dictionaries
against its own contracts, so neither repository imports the other.
