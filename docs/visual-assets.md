# Visual-asset provenance

Review scope: the 279 tracked diagram and raw-icon files in the source reviewed
on 26 October 2026: 94 Draw.io files, 93 rendered SVGs, 65 PNG exports and 27 raw
SVG illustrations. Counts describe this review snapshot; new or modified assets
need their own provenance record.

## Diagram sources and exports

The diagram sources contain first-party topology, labels and symbolic style
references. Their exported SVG/PNG files are end-user diagram output. The
reviewed files do not bundle JGraph stencil definitions, application scripts or
font binaries. Naming a shape in a diagram style does not redistribute the
stencil implementation.

The [JGraph/drawio upstream terms](https://github.com/jgraph/drawio#license)
state that their restriction on specified software-asset uses does not apply to
end-user diagram output, including exported images and documents. They also
state that JGraph makes no copyright claim on diagrams created with the
software. These terms resolve the reviewed end-user-output question without
requiring reconstruction of historical exporter versions. They do not replace
third-party icon usage conditions or grant trademark rights.

### Architecture diagrams added on 12 November 2026

`docs/architecture/` holds the platform architecture diagrams: one `.drawio`
source and its SVG and PNG exports per diagram, with the doc that explains it.
They were drawn in draw.io Desktop 32.6.10 with `mxgraph.aws4` stencil names
and first-party labels, in the style of `blueprints/console/`. They bundle no
stencil definitions, scripts or font binaries. The end-user diagram output
terms above apply to them. On 13 November 2026 seven of them (binding-lifecycle,
client-versions, control-delivery, deploy-readiness, gateway-interceptors,
governed-call, overrides-pause) were edited and exported again with draw.io
Desktop 32.6.10, with the same stencils, labels and terms.

## Raw SVG illustrations

The raw SVG review identified 25 files that exactly match the official AWS
architecture-icon archive and two explicitly demo-drawn illustrations in the
Cache demo. Keep the AWS origin records and README files with those assets.
The Console's five files are a subset of the complete review.

AWS permits customers and partners to use its architecture assets to create
architecture diagrams and includes whitepapers, presentations, data sheets and
posters among its named formats. Preserve the separate
[AWS usage guidance](https://aws.amazon.com/architecture/icons/) and trademark
boundaries. Exact archive correspondence proves source identity; it does not
turn AWS material into an Apache-licensed repository contribution or establish
unrestricted standalone-icon redistribution.

## Other distributed frontend assets

Console runtime dependency notices and embedded Open Sans fonts have their own
records in [licensing and release checks](licensing.md). The diagram-output
review does not replace those records. Preserve applicable notices in the actual
frontend distribution. This evidence-based review does not guarantee legal
clearance for every possible redistribution or future use.
