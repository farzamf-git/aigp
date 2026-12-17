# Build dependency sums are checked before compiling the pinned native server.
FROM --platform=$BUILDPLATFORM golang:1.26.8-bookworm@sha256:dc9ad6c05acc7a88e5b71bde60a5fe3bd4b9f0db209011711b464107438a8107 AS build
ARG TARGETOS
ARG TARGETARCH
WORKDIR /src
COPY server/go.mod server/go.sum ./
RUN go mod download
COPY server/ ./
RUN CGO_ENABLED=0 GOOS=${TARGETOS} GOARCH=${TARGETARCH} go build -mod=readonly -trimpath -o /out/aigp-temporal . \
 && CGO_ENABLED=0 GOOS=${TARGETOS} GOARCH=${TARGETARCH} go build -mod=readonly -trimpath -o /out/temporal-sql-tool go.temporal.io/server/cmd/tools/sql \
 && cp -a "$(go env GOMODCACHE)/go.temporal.io/server@v1.32.1/schema" /out/schema

FROM python:3.12.12-slim-bookworm@sha256:593bd06efe90efa80dc4eee3948be7c0fde4134606dd40d8dd8dbcade98e669c
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --uid 10001 --create-home aigp \
 && mkdir -p /run/aigp /opt/aigp \
 && chown 10001:10001 /run/aigp
WORKDIR /opt/aigp
COPY requirements.txt ./
RUN pip install --no-cache-dir --requirement requirements.txt
COPY --from=build /out/aigp-temporal /out/temporal-sql-tool /usr/local/bin/
COPY --from=build /out/schema /opt/aigp/schema
COPY rds-ca.pem /opt/aigp/rds-ca.pem
COPY entrypoint.py bootstrap.py /opt/aigp/
USER 10001:10001
EXPOSE 7233
ENTRYPOINT ["python", "/opt/aigp/entrypoint.py"]
