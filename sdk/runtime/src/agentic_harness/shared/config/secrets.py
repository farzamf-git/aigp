"""Resolve a secret from AWS Secrets Manager with an environment fallback.

``resolve_secret`` prefers Secrets Manager (when a ``secret_id`` is given) and
falls back to an environment variable on any failure — so a transient AWS issue
degrades to the env value rather than locking the process out with no
explanation. boto3 is imported lazily; a ``client_factory`` seam allows tests to
inject a fake client.
"""

from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)


def resolve_secret(
    secret_id: str | None,
    region: str,
    *,
    env_var: str | None = None,
    client_factory=None,
) -> str | None:
    """Return a secret value from Secrets Manager, else the ``env_var``, else None.

    Precedence: Secrets Manager (``secret_id``) over the environment variable.
    Any Secrets Manager error is logged and falls through to ``env_var``.
    ``client_factory`` is ``(region) -> secretsmanager client``; defaults to a
    lazily-built ``boto3.client("secretsmanager", region_name=region)``.
    """
    if secret_id:
        try:
            if client_factory is not None:
                client = client_factory(region)
            else:
                import boto3

                client = boto3.client("secretsmanager", region_name=region)
            resp = client.get_secret_value(SecretId=secret_id)
            secret = resp.get("SecretString")
            if secret:
                logger.info("Resolved secret from Secrets Manager")
                return secret
            logger.warning("Secrets Manager returned no SecretString for %s", secret_id)
        except Exception as e:  # noqa: BLE001 - fall back to env var on any error
            logger.warning("Failed to read secret from Secrets Manager (%s): %s", secret_id, e)

    if env_var:
        return os.environ.get(env_var)
    return None
