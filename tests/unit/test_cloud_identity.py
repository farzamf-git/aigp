"""Every pytest run, not only the gate's, starts with the sealed cloud identity (conftest.py, tools/cloud_identity.py)."""

import os

import boto3


def test_no_operator_profile_or_credential_process_is_reachable():
    assert not {name for name in os.environ if name in {"AWS_PROFILE", "AWS_DEFAULT_PROFILE", "AWS_SESSION_TOKEN"}}
    assert os.environ["AWS_CONFIG_FILE"] == os.environ["AWS_SHARED_CREDENTIALS_FILE"] == os.devnull
    credentials = boto3.Session().get_credentials()
    assert (credentials.method, credentials.access_key) == ("env", "aigp-gate-fake-access-key")
