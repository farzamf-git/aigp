# Approved application adapter layers

An application adapter is executable trusted integration code. The enterprise
deployment configuration selects its exact distribution, version, package
digest, installed-tree digest and fixed factory. Browsers cannot choose a wheel,
path, dependency, import or Lambda layer.

`infra/tools/build_application_layer.py` builds portable application layers from
one to eight independently reviewed wheel files:

```text
python build_application_layer.py \
  --wheel /reviewed/application-1.0.0-py3-none-any.whl \
  --sha256 <exact-reviewed-wheel-sha256> \
  --output /new/application-layer.zip \
  --receipt /new/application-layer-receipt.json \
  --platform-site-packages /reviewed/platform-bundle
```

Repeated `--wheel` and `--sha256` arguments pair positionally. Outputs must be
new paths; the builder does not overwrite an existing layer or receipt.

The builder validates the immutable wheel SHA-256 before reading its members.
It checks declared METADATA name/version, matching filename and `.dist-info`,
portable `py3-none-any` tags and `Root-Is-Purelib: true`. Every installed member
must appear exactly once in RECORD with an independently checked SHA-256 and
size; RECORD itself retains its normal empty self-hash. It rejects symlinks,
special files, encrypted members, traversal, case collisions, file/directory
overlaps, native libraries, executable binary signatures, compiled bytecode,
`.pth` injection and installation schemes outside purelib.

Each wheel must have owned regular package or module roots. Multiple wheels
cannot overlap import roots, installed paths or normalized distribution names.
Standard-library, SDK, Console and known platform dependency roots are protected.
`--platform-site-packages` additionally protects the actual packaged platform's
import inventory, including dependencies not in the default protected set.
Use that inventory for production composition.

Installation is a closed extraction of verified bytes into the ZIP's top-level
`python/` directory, with fixed timestamps and regular nonexecutable file modes.
The builder does not run pip, install dependencies, compile Python, import
application code, execute scripts, make network calls or mutate AWS.
Application `.dist-info` remains intact. Declared `Requires-Dist` values are
recorded for review; they are not a dependency-resolution result. The platform
bundle must already provide compatible versions of every dependency needed by
the approved factory. SDK/provider/identity dependencies stay platform-owned.

The receipt records the resulting layer ZIP SHA-256 and one distribution entry
per wheel:

```text
distribution
version
package_artifact_digest   = sha256:<original immutable wheel bytes>
tree_digest              = installed-tree digest for ApprovedInstallation
import_roots
requires_dist
```

Tree digests use the existing SDK canonical encoder and the same RECORD-owned
inventory as `approved_adapters.installed_tree`. Generated installer metadata
and RECORD are omitted from that installed-tree digest; original wheel bytes
are still independently protected by `package_artifact_digest`.

Before approving runtime configuration, extract the layer into a controlled
directory and verify the resulting distribution with the real
`installed_tree` owner. That metadata/file inspection does not execute the
application. Use the receipt's exact digest fields in `ApprovedInstallation`;
the fixed factory remains independently selected by platform deployment policy.

`infra/templates/application-layer.yaml` publishes a private retained
Python 3.12 ARM64 layer from an exact S3 object version. Its content-addressed
key must be `approved-applications/layers/<layer-sha256>.zip`. The template
publishes no layer permissions to other accounts. Native publication must
read back `GetLayerVersion`'s code SHA-256 and verify it against the receipt;
template parameters and output labels alone are not content verification.

The existing Console template already attaches `AdoptionLayerArn` to both the
ARM64 API and worker. It does not grant the layer additional credentials.
Runtime import verification still pins installed distribution/version/tree,
checks every factory package origin before import, and fails on conflicting
already-loaded modules.
