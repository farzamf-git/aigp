"""Resolve the ambient AWS credential surface into an :class:`AwsEnvironment`.

``resolve_aws_environment`` probes, in order: explicit env-var access keys, a
named profile, then the default credential chain — recording whether usable
credentials were found so a caller can degrade gracefully rather than failing on
first AWS use. The standard ``AWS_REGION`` / ``AWS_DEFAULT_REGION`` env vars
override the passed region. boto3 is imported lazily; nothing here runs at import.

Sensitive values come only from the environment / credential chain, never from
YAML — the ``region`` (and any non-sensitive extras) are passed in by the caller.
"""

from __future__ import annotations

import logging
import os

from agentic_harness.shared.config.base import AwsEnvironment

logger = logging.getLogger(__name__)


def resolve_aws_environment(
    region: str = "us-east-1",
    *,
    account_id: str | None = None,
    endpoint_url: str | None = None,
) -> AwsEnvironment:
    """Build an :class:`AwsEnvironment`, probing for usable AWS credentials.

    Precedence for credentials: ``AWS_ACCESS_KEY_ID``/``AWS_SECRET_ACCESS_KEY``
    env vars, then ``AWS_PROFILE``, then the default credential chain. The region
    is overridden by ``AWS_REGION``/``AWS_DEFAULT_REGION`` when present.
    """
    access_key = os.environ.get("AWS_ACCESS_KEY_ID")
    secret_key = os.environ.get("AWS_SECRET_ACCESS_KEY")
    session_token = os.environ.get("AWS_SESSION_TOKEN")
    profile = os.environ.get("AWS_PROFILE")
    env_region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION")
    if env_region:
        region = env_region

    credentials_available = False
    if access_key and secret_key:
        credentials_available = True
        logger.info("AWS credentials found via environment variables")
    elif profile:
        try:
            import boto3

            session = boto3.Session(profile_name=profile)
            if session.get_credentials() is not None:
                credentials_available = True
                logger.info("AWS credentials found via profile: %s", profile)
        except Exception as e:  # noqa: BLE001 - probe must not raise
            logger.warning("AWS profile '%s' not usable: %s", profile, e)
    else:
        try:
            import boto3

            session = boto3.Session(region_name=region)
            creds = session.get_credentials()
            if creds is not None:
                frozen = creds.get_frozen_credentials()
                if frozen.access_key:
                    credentials_available = True
                    logger.info("AWS credentials found via default credential chain")
        except Exception as e:  # noqa: BLE001 - probe must not raise
            logger.info("No AWS credentials available: %s", e)

    if not credentials_available:
        logger.warning(
            "AWS credentials not available. Set AWS_ACCESS_KEY_ID/AWS_SECRET_ACCESS_KEY "
            "or AWS_PROFILE."
        )

    return AwsEnvironment(
        region=region,
        account_id=account_id,
        endpoint_url=endpoint_url,
        profile=profile,
        access_key_id=access_key,
        secret_access_key=secret_key,
        session_token=session_token,
        credentials_available=credentials_available,
    )
