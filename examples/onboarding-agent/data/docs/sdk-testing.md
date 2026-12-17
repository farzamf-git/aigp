# AIGP AIGP Testing SDK

Install only in test and certification environments:

```bash
uv add --dev "aigp-agentic-harness-testing==<approved-version>"
```

It contains reusable local-first:

- an embedded canonical capability catalog and dependency-closed certification
  plans that work without an AIGP source checkout;
- safe evidence workspaces and JSON schemas;
- provider-neutral context-compilation evidence evaluation plus a strict AWS
  Transaction Search adapter that coalesces only equivalent OTLP/X-Ray span
  representations;
- bounded retry, budget, replay, and lifecycle controls;
- provider-live requirement planning; and
- artifact-only wheel and sdist build/install certification;
- centralized version and public API compatibility checks; and
- package SBOM, digest manifest, and detached-signature generation interfaces.

The wheel also carries the reviewed public-API snapshot. Consumer CI can load
its machine-readable module allowlist and reject imports that depend on
unreviewed ownership modules, even when no AIGP source checkout is present.

```python
from agentic_harness_testing import (
    CapabilityManifest,
    load_harness_catalog,
    packaged_harness_catalog_fingerprint,
)

# A consumer repository has no blueprints/ source tree, so the loader uses the
# exact catalog carried by the installed Testing SDK release.
catalog = load_harness_catalog(application_repository_root)
catalog_digest = packaged_harness_catalog_fingerprint()
```

AIGP source checkouts remain strict: when a `blueprints/` tree is present,
missing manifests fail instead of silently falling back. Package builds copy
the authoritative manifest bytes directly into wheels and sdists, so there is
no separately maintained catalog copy.

Consumer applications keep domain scenarios, fixtures, expected business
outcomes, and deployed-topology assertions in their own testing package.

Release maintainers use
`agentic_harness_testing.publication.ManifestSigner` to connect an approved
external signer without embedding credentials or provider assumptions in the
Testing SDK. The full release workflow is documented in
`blueprints/release/README.md`.
