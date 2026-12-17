"""AppConfig writer for the EXE-2 Gateway overrides document (plan WP CON-5, DR20).

The Executor's Pause, Disable route and Revoke credential land in the Console's
override records first (CAS); this publisher then deploys every unexpired
override as one ``GatewayOverrides`` document, the profile the shared Gateway's
interceptors read. Publishing the whole set from the records makes a replay
converge on the same document.

Concurrency (DR20): several Console API instances can publish at once. Each attempt
reads the newest hosted version BEFORE it reads the records, then creates the next
version only if it is still the newest (``LatestVersionNumber``; AppConfig answers
ConflictException otherwise) and re-reads on a conflict. So the newest hosted version
always holds every record committed before it. Deployments are serialised per
environment (AppConfig runs one at a time): wait, bounded, while one is in progress,
then deploy the newest hosted version unless one at least as new is already started.
A bound that runs out raises a typed, retryable conflict; nothing is guessed.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Mapping

from aigp_console_api.providers.aws.control_bundle_outbox import (
    DEPLOYMENTS_PAGE,
    IN_PROGRESS,
    DeploymentInProgress,
    gateway_document,
)
from aigp_console_api.providers.aws.override_reader import GatewayOverrides

OVERRIDES_ENV = ("AIGP_GATEWAY_APPCONFIG_APPLICATION", "AIGP_GATEWAY_OVERRIDES_ENVIRONMENT",
                 "AIGP_GATEWAY_OVERRIDES_PROFILE", "AIGP_GATEWAY_OVERRIDES_STRATEGY")
CONFLICT_ATTEMPTS = 3  # create or start attempts after another writer moved the document
IDLE_POLLS, IDLE_POLL_SECONDS = 5, 1.0  # a zero-bake deployment finishes in seconds
HOSTED_PAGES_MAX = 40  # ListHostedConfigurationVersions pages of 50; more fails closed
STARTED = IN_PROGRESS | {"COMPLETE"}  # ROLLED_BACK and REVERTED do not serve their version


class OverridesConflict(RuntimeError):
    """Another writer kept moving the overrides document past the bound: retry with the same key (409)."""


def _conflict(error) -> bool:
    return getattr(error, "response", {}).get("Error", {}).get("Code") == "ConflictException"


class AppConfigOverridesPublisher:
    def __init__(self, appconfig, *, application: str, environment: str, profile: str, strategy: str,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self._appconfig, self._sleep = appconfig, sleep
        self._application, self._environment, self._profile, self._strategy = (
            application, environment, profile, strategy)

    def publish(self, documents: Callable[[], GatewayOverrides], *, description: str) -> int:
        """Host and deploy ``documents()`` (re-read on every attempt); the hosted version deployed or superseded."""
        for _ in range(CONFLICT_ATTEMPTS):
            self._wait_idle()
            latest = self._latest_version()  # before the records: a record committed later moves the precondition
            content = gateway_document(documents())
            try:
                version = self._appconfig.create_hosted_configuration_version(
                    ApplicationId=self._application, ConfigurationProfileId=self._profile, Content=content,
                    ContentType="application/json", LatestVersionNumber=latest,
                    Description=description[:1024])["VersionNumber"]
            except Exception as error:
                if not _conflict(error):
                    raise
                continue  # another writer hosted a version first: re-read it and the records
            self._deploy_newest(version, description)
            return version
        raise OverridesConflict(f"The overrides document moved {CONFLICT_ATTEMPTS} times; retry")

    def _deploy_newest(self, version: int, description: str) -> None:
        for _ in range(CONFLICT_ATTEMPTS):
            started = self._wait_idle()
            # A newer hosted version read the records after ours was hosted, so it holds ours too.
            version = max(version, self._latest_version())
            if started is not None and started >= version:
                return  # another writer started it (or a newer one); deploying ours would roll it back
            try:
                self._appconfig.start_deployment(
                    ApplicationId=self._application, EnvironmentId=self._environment,
                    DeploymentStrategyId=self._strategy, ConfigurationProfileId=self._profile,
                    ConfigurationVersion=str(version), Description=description[:1024])
            except Exception as error:
                if not _conflict(error):
                    raise
                continue  # a deployment started between the read and ours: wait and re-read
            if self._latest_version() == version:
                return
            # a newer version was hosted meanwhile: deploy it once ours finishes
        raise OverridesConflict(f"The overrides environment {self._environment} stayed contended; retry")

    def _wait_idle(self) -> int | None:
        """The version of the newest started deployment once none is in progress (bounded polls)."""
        for poll in range(IDLE_POLLS):
            items = sorted(self._appconfig.list_deployments(
                ApplicationId=self._application, EnvironmentId=self._environment,
                MaxResults=DEPLOYMENTS_PAGE).get("Items", ()), key=lambda item: item["DeploymentNumber"], reverse=True)
            if not items or items[0]["State"] not in IN_PROGRESS:
                return next((int(item["ConfigurationVersion"]) for item in items if item["State"] in STARTED
                             and item.get("ConfigurationProfileId") == self._profile), None)
            if poll < IDLE_POLLS - 1:
                self._sleep(IDLE_POLL_SECONDS)
        raise DeploymentInProgress(f"A deployment to {self._environment} stayed in progress")

    def _latest_version(self) -> int:
        # shortcut: ListHostedConfigurationVersions documents no order, so every page is read (bounded); upgrade
        # to one page if AWS documents newest-first.
        newest, start = None, {}
        for _ in range(HOSTED_PAGES_MAX):
            page = self._appconfig.list_hosted_configuration_versions(
                ApplicationId=self._application, ConfigurationProfileId=self._profile, MaxResults=50, **start)
            for item in page.get("Items", ()):
                newest = max(newest or 0, item["VersionNumber"])
            if not page.get("NextToken"):
                break
            start = {"NextToken": page["NextToken"]}
        else:
            raise RuntimeError(f"{self._profile} has more than {HOSTED_PAGES_MAX} pages of hosted versions")
        if newest is None:  # the foundation stack hosts the first document; without it there is no precondition
            raise RuntimeError(f"{self._profile} has no hosted version; the foundation stack creates the first")
        return newest


def overrides_publisher_from_environment(environ: Mapping[str, str] | None = None, *, client_factory=None):
    """None when no overrides profile is declared; a partial declaration fails closed."""
    environ = os.environ if environ is None else environ
    values = [environ.get(name, "") for name in OVERRIDES_ENV]
    if not any(values):
        return None
    if not all(values):
        raise RuntimeError("The Gateway overrides publisher needs " + ", ".join(OVERRIDES_ENV))
    if client_factory is None:
        import boto3

        from agentic_harness.shared.aws import sdk_config

        # One attempt per call: publish bounds its own conflict retries, and the same key retries the rest.
        client_factory = lambda: boto3.client(  # noqa: E731
            "appconfig", config=sdk_config(connect_timeout=2, read_timeout=5, total_max_attempts=1))
    application, environment, profile, strategy = values
    return AppConfigOverridesPublisher(client_factory(), application=application, environment=environment,
                                       profile=profile, strategy=strategy)


__all__ = ["OVERRIDES_ENV", "AppConfigOverridesPublisher", "OverridesConflict",
           "overrides_publisher_from_environment"]
