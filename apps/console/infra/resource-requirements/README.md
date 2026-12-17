# Resource requirements

One file per CloudFormation resource type used by `apps/console/infra/templates/*.yaml` and the onboarding-agent
kit (`kit/*.yaml`), named `AWS.<Service>.<Type>.yaml`, holding the type's non-IAM facts only. The typed getter is
`apps/console/infra/tools/resource_requirements.py`; the file shape is its `Requirements` model.

- `key_property`, `async_states`, `fixed_names`, `compatibility`, `limits`: see the module docstring.
- `transform` types (`AWS::Serverless::*`) list the registry types they expand to.

No IAM action lives here (owner decision 2026-11-11; `tests/unit/test_deploy_coverage.py` fails on one):

- deploy-time permissions (registry handlers and overlays, each type with its AWS doc page): the IAM module,
  `blueprints/delivery/iam/manifests/deploy-time/`;
- run-time permissions: the IAM module's `run_time_permissions` (`harness-permissions.yaml`);
- key actions and the condition keys the key calls carry (`conditions`): the KMS module,
  `apps/console/infra/kms-access-matrix/references/resource-type-key-actions.yaml`.

`apps/console/infra/tools/permissions.py` reads them (the deploy coverage gate, the np rehearsal fakes and
`deploy_preflight.py`). Refresh the registry permissions before a live run that adds a resource type:
`AWS_CONFIG_FILE=.local-secrets/np-aws-config uv run python apps/console/infra/tools/permissions.py refresh` (write that
file with `apps/console/infra/tools/np_console.py aws-config`; runbook np-live-batch-1 section 9).
