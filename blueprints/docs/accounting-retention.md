# Persistent accounting and request identity

Accounting storage version 1 writes `storage_retention_version: 1` and no
physical DynamoDB `ttl`. The retained records include reservations, Gateway
correlations, native routes, client RPC aliases, runtime sessions, usage-record
deduplication markers and usage outbox facts. Paid-attempt consumers must adopt
the same permanent claim contract independently.

Logical deadlines remain separate. Gateway `expires_at_epoch`, reservation
deadlines, runtime timeouts, lease ownership, authentication expiry and evidence
freshness still control admission and settlement. Keeping an expired record
readable does not renew any permission, establish business acceptance or allow
another dispatch. Exact identifiers and conditional claims remain reserved
permanently, including after settlement or operation closure.
Client RPC identifiers must therefore remain unique to their logical attempts;
an elapsed deadline does not make an old identifier available for reuse.

Readers accept the legacy record form where supported. Console legacy aliases
still require their original bounded, unexpired TTL; native routes retain their
existing logical read checks. New Console aliases and routes require the
version-1 marker and reject a simultaneous physical TTL, unknown versions,
booleans and fractional numbers. A duplicate alias claim does not rewrite a
legacy record into the new format.

Financial and routing table templates keep TTL disabled. Observation history
retains its separately approved bounded storage policy and freshness checks.
Successful usage delivery acknowledges the outbox record without scheduling
its deletion: delivery does not prove that every accounting, Core or maintenance
dependency has closed.

This source contract does not migrate existing Items, re-enable production TTL,
remove an obligation or provide a cleanup endpoint. Existing financial TTL
attributes require independently reviewed migration and current-contract
adoption before any table expiry change. Published SDK 0.4.3, FinOps 0.3.3 and
their recorded deployment targets remain unchanged.

Permanent identity and accounting evidence consume storage over time. A future
bounded payload archival design must prove exact archived evidence and retain
the immutable replay-exclusion tombstone. Closing an operation must never
release its paid-attempt identity for reuse.
