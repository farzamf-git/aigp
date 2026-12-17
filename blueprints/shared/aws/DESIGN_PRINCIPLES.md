# Design Principles

1. AWS environment and retry scope are explicit.
2. Generic clients use standard retry; adaptive retry requires a throttling-resource key.
3. Importing the package never contacts AWS.
4. Service behavior remains in the service-owning capability.
5. Applications may wrap the API to supply their configured environment.
