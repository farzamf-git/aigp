# The Runtime artifact: its digest is the kit's package_digest. The signed bundle and its expectation
# are copied in at build time (see app.py); OTel comes from the AWS distro (traceparent forwarded).
FROM public.ecr.aws/docker/library/python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:0.12.3 /uv /bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
# The AIGP SDK is the signed release wheel (sha256-checked by tools/build_image.py), never the git pin: public
# dependencies come from PyPI at the uv.lock versions and hashes, the SDK from the local wheel with no index.
COPY build/sdk-wheels ./sdk-wheels
RUN uv venv /app/.venv \
    && uv export --frozen --no-dev --no-emit-package aigp-agentic-harness --format requirements.txt -o /tmp/deps.txt \
    && uv pip install --require-hashes -r /tmp/deps.txt \
    && uv pip install --no-deps --no-index ./sdk-wheels/*.whl \
    && uv pip install "aws-opentelemetry-distro>=0.19.0" \
    && uv pip check
COPY src ./src
COPY build/bundle ./bundle
COPY build/bundle.expected.json ./bundle.expected.json
ENV PYTHONPATH=/app/src
EXPOSE 8080
USER 1000
CMD ["/app/.venv/bin/opentelemetry-instrument", "/app/.venv/bin/python", "-m", "onboarding_agent.app"]
