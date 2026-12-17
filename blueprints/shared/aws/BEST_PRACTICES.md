# Best Practices

- Keep certification registration credential-free and deterministic.
- Prove client construction with injected fakes locally before any optional
  live AWS probe.
- Let AWS Foundation's contract probe own the `aws -> config` edge; do not
  reverse it in Config.
- Keep `agentic_harness_testing` out of runtime package imports.
- Reuse clients, but do not share adaptive retry buckets across independently
  throttled resources.
- Pass `AwsEnvironment` so custom endpoints remain available to local/private tests.
- Keep resource names and model identifiers out of this package.
- Inject fake clients into service adapters for deterministic tests.
- Use IAM roles and the AWS credential chain; never place credentials in YAML.
