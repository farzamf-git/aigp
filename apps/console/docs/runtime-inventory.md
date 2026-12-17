# Enterprise runtime inventory

Fleet separates verified deployment history from current runtime observations.
A successful deployment proves a reviewed release reached its registered target;
it does not prove an agent is still running.

An adopter can publish `RuntimeObservation` records through its existing worker
or supply validated read snapshots in the adoption bundle's
`runtime_observations` collection. This is an optional Console port. It does not
change any AIGP SDK contract or select a runtime service.

Each record names the exact candidate, target, application and environment, an
optional exact deployment review, its
observed agents, owner, location, source, evidence, observation time and expiry.
The runtime status is `running`, `stopped`, or `unknown`. Fleet joins only an
exact match to a verified deployment and uses the newest matching observation.
Expired, future, or pre-deployment observations produce `unknown`; unrelated candidate or scope
observations never attach to that deployment. The original setup and source
revision come from the certified composition snapshot.

In the AWS reference hosting adapter, the API may read the
`runtime-observations` DynamoDB partition. Only the adopter worker may write
it. Supplying adoption read snapshots does not write that partition or grant
the browser a telemetry publishing endpoint. Other adopters can implement the
same projection with their own storage.

The supplied SSM/SQS reference adoption publishes deployment verification, not
agent runtime observations. Its Fleet status remains `reference-deployed` and
runtime telemetry remains `unknown`. Expired health checks are marked `stale`.
