# Private Consumer Trust

The CodeArtifact lifecycle exposes three independent read paths. None can
publish to staging or copy versions into release. Consumer identity is always
an explicit deployment input; the reusable stack has no application-specific
consumer or repository default.

1. `ReaderRole` is the operator/bootstrap path and retains the existing exact
   IAM principal, source identity, and `harness-operation=read` session tag.
2. `GitHubActionsReaderRole` is a web-identity path for one explicitly
   configured private consumer repository.
3. `ConsumerCodeBuildReaderRole` is an optional attributed path created only
   after the adopter supplies the exact CodeBuild service-role ARNs.

All three roles attach the same `ReleaseReaderManagedPolicy`. That policy can
obtain a CodeArtifact bearer token, resolve and read only `harness-release`,
inspect only the three coordinated `aigp-agentic-harness*` packages, and verify
their KMS-signed release manifest. It has no staging read, publish, promotion,
KMS signing, IAM mutation, or repository administration permission.

Consumers keep a reviewed copy of the versioned file from
`blueprints/release/attestations/`. Before application tests or deployment, they
pin the attested SHA-256 fingerprint of the KMS public key's DER
SubjectPublicKeyInfo, resolve the independently configured
`alias/aigp-agentic-harness-<environment>-release-signing`, and require that
alias to expose the pinned key. They verify both the candidate-manifest
signature and the post-promotion release-binding signature, compare the signed
asset hashes with their lock, and compare each declared release revision and
asset inventory with the live release repository. A lock hash alone is not a
publisher attestation, a mutable alias alone is not a trust root, and a valid
candidate signature alone does not prove the consumer resolved the promoted
CodeArtifact revisions.

## GitHub Actions boundary

The stack creates the account-level
`https://token.actions.githubusercontent.com` IAM OIDC provider when
`GitHubOidcProviderArn` is empty. If an account already owns that provider,
pass its exact ARN instead.

The role trust uses `StringEquals`, not a repository wildcard. The
`GitHubSubjectPrefix` parameter accepts either GitHub's name-based subject
prefix or its stronger immutable owner/repository-ID form:

- audience: `sts.amazonaws.com`;
- immutable subject prefix:
  `repo:<owner>@<owner-id>/<repository>@<repository-id>`;
- branch suffix: `:ref:refs/heads/main`;
- pull-request suffix: `:pull_request`.

Read the repository's configured prefix from GitHub's OIDC customization API;
do not infer numeric IDs or silently fall back to the mutable name form.

GitHub workflows must request only `id-token: write` and `contents: read`, then
assume the `GitHubActionsReaderRoleArn` output. Environments, tags, other
branches, and other repositories do not match this trust policy.

The `pull_request` subject intentionally covers every pull request targeting
this repository. Keep package authentication in a dedicated preflight job that
does not execute unreviewed repository scripts before role assumption. If
repository forking is enabled, add GitHub environment protection or remove the
pull-request subject when that access is not required.

## Consumer CodeBuild boundary

CodeBuild projects use their IAM service-role credentials when they assume the
consumer role. AIGP stack therefore cannot safely guess or wildcard
those callers. Deploy the consumer delivery stack first, collect the exact
service-role ARNs for every build that resolves AIGP distributions, and
update `ConsumerCodeBuildPrincipalArns`.

The caller must request:

```text
SourceIdentity = application-codebuild-package-reader
session tags:
  harness-operation = read
  harness-consumer  = example-agent
transitive tag keys:
  harness-operation
  harness-consumer
```

The CodeBuild service role also needs a caller-side policy allowing
`sts:AssumeRole` on the exact `ConsumerCodeBuildReaderRoleArn`. The trust policy
separately grants `sts:SetSourceIdentity` and `sts:TagSession` only when the
source identity, both tag values, and the complete tag-key set match. Missing,
wrong, or additional tags fail closed.

## Deployment parameters

The current package lifecycle can be updated without changing publisher or
promoter trust:

```bash
uv run --no-sync agentic-harness-codeartifact \
  --region us-west-2 \
  --environment prod \
  --stack-name aigp-agentic-harness-packages \
  --domain-name aigp-agentic-harness \
  --staging-repository harness-staging \
  --release-repository harness-release \
  --publisher-principal-arn arn:aws:iam::123456789012:role/PackagePublisher \
  --promoter-principal-arn arn:aws:iam::123456789012:role/PackagePromoter \
  --reader-principal-arn arn:aws:iam::123456789012:role/PackageReader \
  --consumer-name example-agent \
  --github-repository example-org/example-agent \
  --github-subject-prefix repo:example-org@12345/example-agent@67890 \
  --github-main-branch main
```

Omit `--github-oidc-provider-arn` in this account until the provider is created
by the stack. Repeat the following argument only after each real consumer
CodeBuild service-role ARN is known:

```text
--consumer-codebuild-principal-arn arn:aws:iam::123456789012:role/<exact-role-name>
```

An empty CodeBuild principal list deliberately omits the CodeBuild reader role.
It does not fall back to `ReaderRole`, an account root, or a name wildcard.

## Validation

Before deployment:

1. run `cfn-lint` and CloudFormation `validate-template`;
2. run the focused CodeArtifact unit tests;
3. validate the rendered identity and trust policies with IAM Access Analyzer;
4. create and inspect a CloudFormation change set.

After deployment:

1. prove the exact GitHub `main` and pull-request subjects can assume the
   GitHub role;
2. prove a wrong repository, branch, audience, and tag subject are denied;
3. prove every named CodeBuild role succeeds only with the required source
   identity and tags;
4. prove missing, wrong, or additional CodeBuild tags and every unlisted role
   are denied;
5. verify all consumer sessions can read release packages and cannot publish,
   promote, sign, or read staging.
