"""Version-aware S3 prompt store with lazy AWS SDK loading."""

from __future__ import annotations

from collections.abc import Callable

from agentic_harness.shared.prompts.stores.protocol import PromptStoreError


class S3PromptStore:
    """Read prompts from a versioned S3 bucket through an injected client."""

    def __init__(
        self,
        bucket: str,
        prefix: str = "prompts",
        *,
        client_factory: Callable[[], object] | None = None,
    ) -> None:
        self._bucket = bucket
        self._prefix = prefix
        self._client_factory = client_factory

    def _client(self) -> object:
        if self._client_factory is not None:
            return self._client_factory()
        try:
            import boto3
        except ImportError as exc:  # pragma: no cover - environment-dependent
            raise PromptStoreError(f"boto3 unavailable for S3 prompt store: {exc}") from exc
        return boto3.client("s3")

    def read(self, rel_path: str) -> tuple[str, str]:
        """Read one object and include its S3 VersionId in the source."""

        key = f"{self._prefix.strip('/')}/{rel_path}"
        body = None
        try:
            response = self._client().get_object(Bucket=self._bucket, Key=key)
            body = response["Body"]
            text = body.read().decode("utf-8").strip()
            version_id = response.get("VersionId", "null")
        except PromptStoreError:
            raise
        except Exception as exc:  # noqa: BLE001 - normalize provider failures.
            raise PromptStoreError(
                f"s3 prompt read failed for s3://{self._bucket}/{key}: {exc}"
            ) from exc
        finally:
            close = getattr(body, "close", None)
            if callable(close):
                close()
        return text, f"s3://{self._bucket}/{key}@{version_id}"


__all__ = ["S3PromptStore"]
