# Bounded immutable hosting templates

The Console hosting tool derives exact application permissions from the approved
platform configuration before preparing a deployment. A larger permission
inventory can exceed CloudFormation's inline template limit even when every
permission remains narrow. Template transport must not change that inventory or
the deployment guards.

Canonical JSON templates of at most 51,200 UTF-8 bytes use `TemplateBody`.
Templates above that limit, up to 1,048,576 bytes, use the existing retained
Console manifest bucket. Larger templates fail before any object publication
or CloudFormation validation. A first deployment that has no existing manifest
bucket cannot use this fallback; it requires a separately reviewed bootstrap
or smaller deployment composition.

The hosting tool reads the owned bucket and CMK from the existing Console stack
and physical resource inventory. It publishes
`hosting-templates/<sha256>.json` through the existing conditional upload
helper, using `IfNoneMatch`, `ExpectedBucketOwner`, an explicit SHA256 checksum,
and the exact owned CMK. It never creates a separate artifact store, changes
the bucket's encryption, or overwrites a conflicting object.

Before preparing a change set, the tool reads the returned S3 version and
requires:

- A nonempty version distinct from the unversioned `null` value.
- Exact bounded byte count, SHA256 checksum and content hash.
- KMS encryption under the independently selected owned key.
- The expected bucket owner on each S3 request.

On a conditional-create collision, the tool obtains the existing version from
one object response, then verifies that exact version. It does not combine a
latest-body read with a later latest-version head. A changed latest object
cannot redirect the template selected for the operation; different bytes or
metadata stop planning.

Both `ValidateTemplate` and `CreateChangeSet` receive the same HTTPS regional
S3 `TemplateURL` with a percent-encoded `versionId`. The existing deployment
receipt and preparation journal bind the transport method, content digest,
byte count, bucket, key, version, URL, owned CMK and successful exact readback.
The guarded execution repeats the owned-resource and exact-version readback
before executing the unchanged reviewed change set. Missing or changed
transport evidence, destructive effects, actor/account mismatch, or an expired
receipt stop execution.

These checks add no application IAM permissions and do not weaken inherited
controls, approval, source binding, Lambda size limits or replacement/deletion
guards. Native CloudFormation template fetching and its caller/service-role
S3/KMS access still need to pass the actual validation and deployment gates.
Controlled transport tests are not evidence that a hosted Console or provider
effect has been deployed.

Primary AWS references fetched on October 25, 2026:

- CloudFormation `CreateChangeSet` documents exclusive `TemplateBody` /
  `TemplateURL` selection, HTTPS S3 URLs, the 51,200-byte inline limit and
  1 MB object limit:
  `https://docs.aws.amazon.com/AWSCloudFormation/latest/APIReference/API_CreateChangeSet.html`
- CloudFormation limits:
  `https://docs.aws.amazon.com/AWSCloudFormation/latest/UserGuide/cloudformation-limits.html`

The installed native SDK also declares a 5,120-character `TemplateURL` bound
for both validation and change-set preparation. The tool enforces this bound
and counts template size as UTF-8 bytes, including multibyte text.
