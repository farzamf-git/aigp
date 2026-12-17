# Reviewed embedded-asset notices

`assets.json` binds separately sourced attribution to the actual installed
dependency file and its embedded payloads. The notice collector verifies those
bytes before adding the unmodified license document to the public collection.
This inventory is release evidence, not authority to change an asset's license.

The Open Sans notice is the original `OFL.txt` from upstream revision
`bd7e37632246368c60fdcbd374dbf9bad11969b6`. The eight fonts embedded in
`@cloudscape-design/global-styles` identify Open Sans 3.000 and the same 2020
Open Sans Project Authors attribution in their own name tables. Preserve that
notice alongside the vendor's original documents; do not substitute the
vendor document's separate Noto attribution for it.

Regenerate only after reviewing updated source, payload hashes and license
terms. See the repository [license guide](../../../../docs/licensing.md).
