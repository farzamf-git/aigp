# SDK 0.4.3 Gateway recovery correction

The coordinated Runtime, Delivery and Testing version is published from exact
source `4b214ac1a9f6ae1c6f68f8a24a76f6878c4be83d`. An independent reader
verified all six promoted artifacts and revisions; the release has its own
signed publisher attestation. The source and controlled checks establish the
corrections below. Exact consumer adoption, hosted rollout and native business
acceptance remain separate pending results.

An exact Gateway request cannot be admitted again at or after its original
correlation deadline, even when its immutable recovery journal remains stored
and reconciliation has not yet run. Both the normal replay lookup and the
conditional-write conflict path enforce that original deadline. The expired
record remains available to conservative reconciliation; rejection does not
release its money, renew its expiry or create a successful business result.

The local correlation adapter also owns independent copies of inserted and
returned documents. Mutating an input or a returned lookup, lease, settled
record or expired-record enumeration cannot rewrite the stored reservation
amounts, identities or epoch used for recovery. This matches the isolation
already supplied by native DynamoDB serialization.

This patch retains the existing request deadline and native storage horizon.
The separate SDK storage-retention port and aligned consumer recovery horizon
remain the scoped R14 backlog in the [roadmap](../docs/ROADMAP.md). Stored
evidence does not extend mutation authority.

Existing signed 0.4.1 and 0.4.2 artifacts, receipts and attestations retain their
original bytes and provenance. Use the ordinary [release controls](README.md)
and the independently verified signed 0.4.3 artifacts. An earlier 0.4.2 bundle
cannot deliver these source corrections.
