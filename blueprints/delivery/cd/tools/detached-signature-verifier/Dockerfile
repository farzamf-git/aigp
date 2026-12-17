FROM --platform=$BUILDPLATFORM public.ecr.aws/docker/library/golang:1.23.12-bookworm AS verifier-build

ARG GOPROXY=https://proxy.golang.org,direct
ARG TARGETARCH
ENV GOPROXY=${GOPROXY}
WORKDIR /src
COPY blueprints/delivery/cd/tools/detached-signature-verifier/go.mod blueprints/delivery/cd/tools/detached-signature-verifier/go.sum ./
RUN go mod download
COPY blueprints/delivery/cd/tools/detached-signature-verifier/main.go ./
RUN CGO_ENABLED=0 GOOS=linux GOARCH="${TARGETARCH}" \
    go build -trimpath -ldflags="-s -w" -o /out/notation-go-detached-verifier .

FROM --platform=$BUILDPLATFORM public.ecr.aws/docker/library/golang:1.23.12-bookworm AS plugin-build

ARG AWS_SIGNER_PLUGIN_VERSION=v1.0.2292
ARG GOPROXY=https://proxy.golang.org,direct
ARG TARGETARCH
ENV GOPROXY=${GOPROXY}
RUN git clone --branch "${AWS_SIGNER_PLUGIN_VERSION}" --depth 1 \
      https://github.com/aws/aws-signer-notation-plugin.git /src/plugin
WORKDIR /src/plugin
RUN CGO_ENABLED=0 GOOS=linux GOARCH="${TARGETARCH}" \
    go build -trimpath -ldflags="-s -w" -o /out/aws-signer ./cmd

FROM public.ecr.aws/codebuild/amazonlinux-x86_64-standard:5.0

ARG AWS_SIGNER_ROOT_SHA256
ARG TRUSTED_SIGNING_PROFILE_ARN

RUN test -n "${AWS_SIGNER_ROOT_SHA256}" \
    && test -n "${TRUSTED_SIGNING_PROFILE_ARN}" \
    && mkdir -p /opt/aigp/bin /opt/aigp/notation /opt/notation/plugins

COPY --from=verifier-build /out/notation-go-detached-verifier \
  /opt/aigp/bin/notation-go-detached-verifier
COPY --from=plugin-build /out/aws-signer /opt/notation/plugins/aws-signer

RUN curl -fsSL \
      https://d2hvyiie56hcat.cloudfront.net/aws-signer-notation-root.cert \
      -o /opt/aigp/notation/aws-signer-notation-root.cert \
    && echo "${AWS_SIGNER_ROOT_SHA256}  /opt/aigp/notation/aws-signer-notation-root.cert" \
      | sha256sum --check --strict \
    && printf '%s\n' \
      '{' \
      '  "version": "1.0",' \
      '  "trustPolicies": [' \
      '    {' \
      '      "name": "application-release",' \
      '      "registryScopes": ["agentic/release"],' \
      '      "signatureVerification": {"level": "strict"},' \
      '      "trustStores": ["signingAuthority:aws-signer-ts"],' \
      "      \"trustedIdentities\": [\"${TRUSTED_SIGNING_PROFILE_ARN}\"]" \
      '    }' \
      '  ]' \
      '}' \
      > /opt/aigp/notation/trust-policy.json \
    && chmod 0755 \
      /opt/aigp/bin/notation-go-detached-verifier \
      /opt/notation/plugins/aws-signer \
    && chmod 0444 \
      /opt/aigp/notation/aws-signer-notation-root.cert \
      /opt/aigp/notation/trust-policy.json
