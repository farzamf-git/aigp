# Architecture

The declarative manifest under `certification/` fingerprints this package and
names local, architecture, and contract adapters. Its contract probe owns the
`aws -> config` proof for `AwsEnvironment`. The Testing capability executes these
adapters externally, so certification registration creates no AWS client and
adds no runtime dependency.

```text
agentic_harness.shared.config.AwsEnvironment
             │
             ▼
agentic_harness.shared.aws.client/resource
  ├── explicit service + Region/endpoint
  ├── standard retry by default
  └── adaptive cache key includes throttle scope
             │
             ▼
service-owning AIGP adapter
```

The package does not know model IDs, table names, bucket names, application
settings, or deployment topology.
