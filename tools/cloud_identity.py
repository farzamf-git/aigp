"""Seal the cloud identity of controlled tests (tools/local_ci.py steps and every pytest run, conftest.py).

Standard library only, like tools/local_ci.py.
"""

from __future__ import annotations

from collections.abc import MutableMapping


def seal(environment: MutableMapping[str, str], empty_config: str) -> None:
    """Controlled tests never inherit an operator's cloud identity or hosted target."""
    for name in tuple(environment):
        if name.startswith("AWS_") or name.startswith("AIGP_CONSOLE_"):
            del environment[name]
    environment.update(
        {
            "AWS_CONFIG_FILE": empty_config,
            "AWS_SHARED_CREDENTIALS_FILE": empty_config,
            "BOTO_CONFIG": empty_config,
            "AWS_EC2_METADATA_DISABLED": "true",
            # Static fake keys end the boto3 chain before any profile, SSO or credential_process.
            "AWS_ACCESS_KEY_ID": "aigp-gate-fake-access-key",
            "AWS_SECRET_ACCESS_KEY": "aigp-gate-fake-secret-key",
        }
    )
