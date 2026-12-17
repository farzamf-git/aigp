# Governed delivery verifier image

This private, digest-pinned CodeBuild image packages the production detached
signature verifier required by the consumer adoption of the `agentic-cd`
capability.

It verifies the exact Notary v1 payload and JWS envelope with `notation-go`,
pins the AWS Signer profile in a strict trust policy, uses the official AWS
Signer Notation plugin for trusted-identity and `GetRevocationStatus` checks,
and independently binds the signature's signing-job and profile-version
attributes to the release evidence.

The image is built only after `example-agent-cicd-prerequisites` creates the
retained signing profile. Build arguments must include the exact profile ARN
and the reviewed SHA-256 of the AWS-published Signer root certificate. Push the
image to a private ECR repository and pass its immutable digest URI and the
three in-image file paths/checksums to `example_application.scripts.tools.deploy_cicd`.

On an ARM development laptop, BuildKit runs the Go build stages on the native
architecture and cross-compiles the verifier and plugin for the target
architecture. The final CodeBuild image remains `linux/amd64`; this avoids
running the Go compiler under emulation.

```bash
docker buildx build \
  --platform linux/amd64 \
  --load \
  --build-arg AWS_SIGNER_ROOT_SHA256="$AWS_SIGNER_ROOT_SHA256" \
  --build-arg TRUSTED_SIGNING_PROFILE_ARN="$TRUSTED_SIGNING_PROFILE_ARN" \
  -f blueprints/delivery/cd/tools/detached-signature-verifier/Dockerfile \
  -t agentic-cd-verifier:local .
```

Before publishing, run the verifier against an AWS Signer envelope and again
with a modified payload. The valid envelope must return `verified=true` with
`revocation_status=VALID`; the modified payload must fail.
