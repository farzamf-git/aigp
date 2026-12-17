# Asset ownership and platform inventory

The catalogue distinguishes platform infrastructure, application definitions,
shared services, reference examples and validation registrations. Each attributed
record carries a project, layer, purpose, ownership source and recorded tags.
These fields are presentation metadata; they never confer access, certify a
release or establish runtime health.

The approved AWS onboarding configuration can compose a bounded
`resource_inventory` and `application_ownership` map into the reference adopter.
The inventory uses the same immutable bucket/key/version/SHA-256 binding as the
other approved platform configuration. Each provider inventory entry requires
an attributed ownership record and a dated, expiring infrastructure snapshot.
It cannot contain runtime observations or billing claims. Operational reads
remain filtered by the existing exact application/environment authority.
Owner configuration remains subject to Control read permission.

The catalogue presents provider inventory, configured requirements, catalogue
registrations and deployment history separately. Project, layer, purpose and
record-kind filters apply to the table, relationships and exports. An expired
inventory snapshot cannot remain ready. Configuration readiness does not assert
healthy application traffic.

`apps/console/infra/tools/asset_inventory.py` previews exact CloudFormation
stack/resource identities and native tags. Supply independently verified stack
ARNs and an AWS account in its closed operator configuration. Apply requires
the reviewed plan digest, rechecks identity/inventory/current tags and journals
each additive tag change. AWS tagging has no atomic compare-and-swap; a
concurrent tag change stops reconciliation and requires a new review. The tool
does not delete resources or read secret values.

Reconcile stack tags through a reviewed CloudFormation change set first. Then
create a fresh native-tag preview to cover services without stack-tag
propagation. Preserve unrelated and AWS-reserved tags. Untaggable child
resources retain their stack provenance in the full resource footprint.
Shared identity resources retain their actual owner; AIGP identity clients and
groups do not make the underlying enterprise identity provider AIGP-owned.

Catalogue cleanup requires record-level source and dependency evidence. Names
and tag prefixes alone are insufficient to delete infrastructure. Retain
immutable lineage and audit proof when retiring unused projections. An
unrelated project outside the displayed catalogue is not an implicit cleanup
target.
