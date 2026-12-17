# AIGP Release Controls

This directory is the checked-in control plane for publishing the three
coordinated AIGP distributions. Publication remains fail-closed until an
approved package repository and signer are configured.

Target (plan X-4, X-10): these controls publish the SDK itself. For use-case
releases, the full release chain (SBOM, SLSA provenance, Object Lock, release
attestation) runs in prod only; demo KMS-signs the kit and bundles and the
deployment gate verifies them. See the
[platform planes page](../../docs/platform-planes.html) and the
[implementation plan](../../docs/ROADMAP.md).

SDK 1.0.0 was published on 17 December 2026 from exact source
`0023fb1e45d3b6adc0033484a171095f4da1d184`.
The read-only verify step, run with the reader role, checked all six promoted
assets and package revisions. The generated [receipt](releases/1.0.0.json) and
[consumer attestation](attestations/1.0.0.json) bind that release and supply the
signed inputs required by the standard hosting builder. Its breaking changes and
migration table are in the [changelog](CHANGELOG.md).
Both publication switches are closed. Existing signed releases stay immutable;
consumer adoption and native acceptance require their own evidence.
SDK 0.4.4 (source `acc9e57dc60fddddb939038d064135c2c0416189`), its
[receipt](releases/0.4.4.json) and [consumer attestation](attestations/0.4.4.json)
remain immutable history.
The earlier [0.4.3 Gateway recovery correction](GATEWAY_RECOVERY_0_4_3.md)
and its [receipt](releases/0.4.3.json) and
[consumer attestation](attestations/0.4.3.json) remain immutable history.

## One release command (np pre-releases)

`tools/release.py` runs the ceremony below as one command for np pre-releases
(plan X-10). It refuses a dirty tree, a version that is not a `.devN`
pre-release newer than every receipt and record, and deployment outputs that do
not name the `[channels.np]` repository pair in `codeartifact-publication.toml`.
It verifies the built Console bundle with `host.py`'s own release verifier and
writes one record, `records/<version>.json`, that names the gate profile. Without
`--execute` it only prints the plan. The reviewed publication switches still
gate every publish.

```bash
uv run python tools/release.py cut --environment np --release-public-key build/release/release-public-key.der
uv run python tools/release.py cut --environment np --release-public-key build/release/release-public-key.der --execute
```

## Production release (plan X-4)

`--channel release` runs the same ceremony against the release repository pair
(`[channels.release]`): publish to staging, verify, promote all three packages
together, verify the release repository, then write the receipt, attestation and
record last (race fix E1). It refuses a version that is not final and any gate
profile but `production` (race fix E2). Images are signed by ECR managed signing
(`apps/console/infra/templates/ecr-signing-configuration.yaml`, AWS Signer, no
KMS key), never in the pipeline; every ECR repository must use `IMMUTABLE` tags
(`common.guard`). The gate step `fresh-clone` (F8.1, F8.5) clones HEAD, runs
`uv sync --frozen --all-packages --all-extras` and `tests/packaging` in the clone.

```bash
uv run python tools/release.py cut --channel release --environment np --release-public-key build/release/release-public-key.der
```

## Authoritative inputs

- `version.toml` is the only hand-edited release version.
- `dependency-compatibility.toml` records exact provider/runtime dependency
  versions owned by the coordinated AIGP release. Consumers must adopt
  these pins through an AIGP release rather than overriding them independently.
- `package-topology.toml` defines distribution ownership, import roots, and the
  publication kill switch. Its `source_inputs` are the explicit, reviewable
  inventory hashed for each distribution.
- `public-api-v1.json` is the reviewed baseline of explicit `__all__` exports.
- `deprecations.toml` records retired surfaces and the remaining compatibility
  families requiring review at the next major boundary.
- `MIGRATION_0_2.md` is the consumer migration guide for the `0.2` API.

The package `pyproject.toml` versions, exact internal dependency pins, each
top-level `_version.py`, and the compatibility file's `harness_release` are
derived metadata. Provider dependency pins remain explicitly reviewed inputs.
The workspace lock must record
the same version for all three editable projects. Check or render them with:

```bash
uv run --no-sync python -m agentic_harness_testing.publication versions --check
uv run --no-sync python -m agentic_harness_testing.publication versions --write
uv run --no-sync python -m agentic_harness_testing.publication receipts --check
uv lock
uv lock --check
```

Review public API changes before updating the baseline:

```bash
uv run --no-sync python -m agentic_harness_testing.publication api --check
uv run --no-sync python -m agentic_harness_testing.publication api --write
```

Removed exports are compatibility-breaking. Added exports are compatible, but
the checked-in baseline must still be updated deliberately so reviews show the
new supported surface.

## Artifact certification

The canonical CI packaging gate:

1. builds only the Runtime, Delivery, and Testing distributions;
2. inspects wheel ownership, metadata, exact internal pins, PEP 561 markers,
   and packaged schemas;
3. inspects each sdist for safe paths and source isolation;
4. rebuilds each wheel from its sdist;
5. installs each dependency-closed distribution chain in a clean environment;
6. repeats the Runtime, Delivery, and Testing install matrix with networking
   disabled after warming a dedicated resolver cache;
7. checks the public API baseline; and
8. emits `SHA256SUMS`, a CycloneDX artifact SBOM, a canonical release manifest,
   and a detached-signature request.

Run it locally with:

```bash
uv run --no-sync python -m agentic_harness_testing.packaging \
  --repository-root . \
  --output build/packaging/harness \
  --report build/packaging/harness-proof.json
```

## Signed candidate boundary

The Testing distribution owns candidate construction. The Delivery CLI never
imports Testing or rebuilds a candidate. Candidate generation:

1. requires a clean Git worktree and captures the exact 40-character source
   revision plus repository identity;
2. builds and certifies all three coordinated distributions;
3. emits the exact six wheel/sdist records, `SHA256SUMS`, CycloneDX SBOM,
   canonical release manifest, and signature request;
4. signs the canonical manifest digest with the configured asymmetric AWS KMS
   key;
5. immediately verifies that signature and every local asset; and
6. writes the signed candidate manifest consumed by Delivery.

```bash
export AWS_REGION=us-west-2
export HARNESS_RELEASE_SIGNING_KEY_ARN=arn:aws:kms:...:key/...

uv run --no-sync python -m agentic_harness_testing.publication candidate \
  --repository-root .
```

The concrete boto3 KMS adapter lives under the explicit
`agentic_harness_delivery.cd.integrations.aws` ownership boundary. Provider-
neutral CD modules remain free of boto3/botocore imports. The key must be an
enabled asymmetric `SIGN_VERIFY` KMS key supporting one algorithm allowed by
`codeartifact-publication.toml`.

Publication and promotion require both reviewed `publication_enabled` switches
to agree in `package-topology.toml` and `codeartifact-publication.toml`. Read
their actual values for the selected release; a documentation statement or
existing deployment does not change these controls. Every staging publish,
exact-revision promotion and read-only release verification revalidates the
signed manifest, hash list, SBOM, candidate bytes, trusted KMS key and algorithm
before touching CodeArtifact:

Close both switches after terminal release verification, then generate the
receipt and consumer attestation from that actual evidence. Keep existing
release archives immutable. The private release channel requires authenticated
reader access; there is no documented anonymous public package channel.

The non-mutating packaging certification remains valid while the reviewed
switches are open. Loading the delivery policy rejects mismatched switches, and
only the explicit publish and promote commands can mutate CodeArtifact.

```bash
uv run --no-sync python -m agentic_harness_delivery.cli.manage_harness_packages \
  --repository-root . publish \
  --artifacts build/packaging/harness
uv run --no-sync python -m agentic_harness_delivery.cli.manage_harness_packages \
  --repository-root . promote
uv run --no-sync python -m agentic_harness_delivery.cli.manage_harness_packages \
  --repository-root . verify
```

There is no unsigned-success fallback and no overwrite path for an existing
signature or release package version.

Candidate rollover treats the checked-in candidate plus its detached signature
archive as the immutable recovery source. If mutable build evidence has been
pruned, rollover resumes only when the archived candidate is byte-identical and
the archived signature matches the digest recorded by that candidate. Missing,
unbound, or differing archive evidence fails closed instead of requiring an
operator to reconstruct ignored build files.

The signed manifest also binds each distribution to a deterministic digest of
every declared package source input. Once a receipt exists for the canonical
version, `receipts --check` rejects any change to those inputs until
`version.toml` is advanced. CI runs this gate before tests, so released package
versions cannot be silently rebuilt from different source.

After release verification succeeds and both publication switches are closed,
generate—not manually transcribe—the non-secret receipt:

```bash
uv run --no-sync python -m agentic_harness_testing.publication receipts --write \
  --verification-evidence build/release/promotions/<version>-verify.json
uv run --no-sync python -m agentic_harness_testing.publication receipts --check
```

The command requires exact agreement between the KMS-signed candidate and the
terminal release-repository verification evidence. It projects only package
revisions, artifact digests, signed source fingerprints, and non-secret
supply-chain digests into `releases/<version>.json`; AWS account identifiers,
repository names/endpoints, role ARNs, signing-key ARNs, and credentials are
never copied. Existing differing receipts are immutable and cannot be
overwritten.

Receipt schema 3 binds the exact clean Git source repository and revision to the
signed manifest and the exact CodeArtifact package revisions observed after
promotion. Historical schema-2 receipts remain verifiable when their source
binding was signed by the product release process.

Generate the matching consumer attestation after the receipt. It carries the
canonical signed manifest, detached signature bytes, exact release revisions,
asset hashes, and a second KMS-signed post-promotion binding over those
revisions and the exact source provenance. The attestation publishes the
SHA-256 fingerprint of the KMS public key's DER SubjectPublicKeyInfo, while
deliberately omitting the KMS key ARN:

```bash
uv run --no-sync python -m agentic_harness_testing.publication attestation \
  --write \
  --repository-root . \
  --receipt blueprints/release/releases/<version>.json \
  --manifest build/packaging/harness/publication/release-manifest.json \
  --signature build/packaging/harness/publication/release-manifest.signature.json \
  --output blueprints/release/attestations/<version>.json
```

Each consumer pins an approved public-key fingerprint, supplies its
independently authorized KMS alias or key ARN, verifies both detached
signatures, and compares the attested package revisions with live CodeArtifact
before executing AIGP code. The alias therefore cannot be silently
repointed to a different key. The attestation is portable evidence, not another
Python distribution; the product remains exactly three coordinated packages.

## Independent private consumers

Package consumption does not reuse publisher or promoter trust. The stack
provides separate operator, exact GitHub OIDC, and attributed Consumer
CodeBuild reader paths backed by one release-only managed policy. See
[Private Consumer Trust](CONSUMER_TRUST.md) for the exact claims, session
attribution, deployment parameters, and negative-test matrix.
