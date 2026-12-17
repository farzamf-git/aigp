# Licensing and release checks

The repository includes the unmodified Apache License 2.0 text in
[LICENSE](../LICENSE), plus [NOTICE](../NOTICE). This records the project's
selected license without assigning a new copyright owner or relicensing
third-party dependencies.

## Distribution and contributions

Apache 2.0 section 4 requires a license copy, notices for modified files,
retention of applicable source notices, and preservation of applicable NOTICE
attribution in redistributions. Section 5 addresses intended contributions;
section 6 does not grant general trademark rights. Read the full license rather
than treating this summary as replacement terms.

For a release:

- Include LICENSE and applicable NOTICE material in source distributions and
  package artifacts; inspect the built archives rather than assuming metadata
  includes them.
- Preserve third-party licenses and required notices for bundled code, fonts,
  icons, generated assets and redistributed dependency artifacts. Record
  provenance and modifications.
- Check each package's license metadata against the actual files. A repository
  license addition does not change already published immutable artifacts.
- Confirm the contributor has authority to submit the material. Do not infer
  ownership from a commit author, organization name or generated header.
- Keep a record of release-specific third-party review. A dependency lock or
  signature proves selected bytes, not permission to redistribute them.

This guide does not claim that every dependency or historical release has
completed that review. Separately licensed material retains its own terms.

## Frontend distribution

The Console's checked-in [runtime notices](../apps/console/web/public/third-party-licenses/NOTICES.txt)
and [provenance index](../apps/console/web/public/third-party-licenses/index.json)
preserve upstream documents from the exact npm lock. The index records each
package version, registry/integrity reference, document digest and byte range;
the document bytes are retained without normalization. Vite copies both files
from `public/` into the deployable site. Publish them with the site's other
objects and preserve them in any redistributed frontend archive.

From `apps/console/web`, after installing the locked dependencies:

```sh
npm run licenses:check
# After a reviewed dependency or attribution change:
npm run licenses:generate
```

The production build checks the committed collection. Missing license text,
changed installed versions, stale output or changed reviewed embedded fonts
stop the check; generation is an explicit action whose diff needs review.
The collection covers all 74 current locked runtime entries, including
Cloudscape's own NOTICE and third-party documents. It does not assert that
every entry is imported by the final bundle. Development dependencies and
uninstalled platform-specific build tools are separate from this runtime
distribution; their absence is not evidence that their binaries were shipped.

Cloudscape's global styles embed eight Open Sans 3.000 fonts. Their binary
metadata identifies the Open Sans Project Authors and the SIL Open Font
License. The separately retained [Open Sans OFL file](../apps/console/web/third-party/open-sans/OFL.txt)
comes from the pinned upstream revision in the [asset inventory](../apps/console/web/third-party/assets.json).
It supplements the unmodified Cloudscape third-party document, which includes
Noto attribution, and is included in the public notice collection.

The [AWS icon provenance](../apps/console/web/public/architecture-icons/origin.json)
records exact matches for five SVGs from the official 2026-07-31 archive.
AWS's [architecture-icon page](https://aws.amazon.com/architecture/icons/)
permits architecture-diagram use and names other presentation formats.
These assets retain separate AWS usage conditions; they are not relicensed
under this repository's Apache license. The permission source does not
establish unrestricted standalone-icon redistribution or trademark rights.
Retain the icon README/provenance when packaging the diagramming surfaces.
The [complete visual inventory](visual-assets.md) separately covers all tracked
diagram sources, exports and raw SVGs reviewed for this preparation. It records
25 exact official AWS raw SVG matches across the repository, plus two explicitly
demo-drawn illustrations. First-party diagram sources use symbolic shape styles;
no JGraph stencil code, scripts or fonts are bundled by those files. The upstream
JGraph terms expressly exclude end-user diagram output from their stated
software-asset restriction. This resolves the reviewed output-versus-library
question; an unknown historical exporter version is not an additional release
blocker. AWS usage conditions and third-party trademark rights remain separate.
This review records evidence and applicable source terms, not a legal guarantee.

## Official references

- [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0)
- [Apache licensing guidance](https://www.apache.org/dev/licensing-howto.html)
- [Apache license FAQ](https://www.apache.org/foundation/license-faq.html)

Apache's project guidance explains notice handling; it does not make this an
Apache Software Foundation project or supply rights to third-party material.
