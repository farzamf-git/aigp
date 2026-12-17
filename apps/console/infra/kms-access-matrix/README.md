# KMS access matrix (F1.1)

One file per customer managed key in `apps/console/infra/templates/`, named
`<template>.<LogicalId>.yaml`. Each row is one key-policy statement: the
principal, the path kind (who reaches the key and how), the operations, the
encryption-context or source conditions, and the evidence (a documentation link
or a CloudTrail observation). `tests/unit/test_kms_access_matrix.py` renders
every key policy from these rows and fails if a template's policy differs or if a
key has no file. Add a row here before the live check that needs it.

A key created outside these templates and passed in as a parameter has no key
policy here to render. Its identity-policy rows live under `external/` (for
example `external/platform-encryption.yaml`) and are tested by the template that
grants them.

A key shared by every CD stage (the use-case key, `use-case-key.UseCaseKey.yaml`) lists the stages and each
stage's prefix parameter under `stages`; a row with `per_stage: true` renders one statement per stage (Sid plus
the stage name, `${StageResourcePrefix}` replaced by that stage's parameter), so each stage's grants come from
the same row.

A role whose policies are rendered (`tools/iam_render.py`, T3.2) takes each KMS statement's Action and Condition from
its row here: the grant names the file (`KeyRow`) and the row carries the grant's Sid as `role_sid`, so one row owns
the key use on both sides. `test_kms_access_matrix.py` simulates every caller of a resource on a template key against
its rendered role and its row.
