"""AWS refreshable process-wide STS sessions for long-running delivery jobs."""

from __future__ import annotations

import atexit
import os
import re
import threading
from collections.abc import Callable, MutableMapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

import boto3
from botocore.config import Config
from botocore.credentials import RefreshableCredentials
from botocore.exceptions import BotoCoreError, ClientError
from botocore.session import get_session

_ROLE_ARN = re.compile(r"^arn:[^:]+:iam::\d{12}:role/[A-Za-z0-9+=,.@_/-]{1,512}$")
_AWS_PROCESS_ENVIRONMENT: Final = (
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "AWS_REGION",
    "AWS_DEFAULT_REGION",
)
_MISSING: Final = object()


@dataclass(frozen=True, slots=True)
class AssumeRoleHop:
    """One explicit hop in a refreshable, least-privilege STS role chain."""

    role_arn: str
    session_name: str
    session_tags: tuple[tuple[str, str], ...] = ()
    source_identity: str | None = None
    duration_seconds: int | None = None


class RefreshableAssumedRoleProcess:
    """Keep SDK clients and child processes on one refreshing STS role."""

    def __init__(
        self,
        *,
        role_arn: str,
        region_name: str,
        session_name: str,
        session_tags: Sequence[tuple[str, str]] = (),
        source_identity: str | None = None,
        duration_seconds: int | None = None,
        environment: MutableMapping[str, str] | None = None,
        bootstrap_session: Any | None = None,
        poll_seconds: float = 60.0,
        default_session_setter: Callable[[Any], None] | None = None,
        default_session_getter: Callable[[], Any] | None = None,
    ) -> None:
        if _ROLE_ARN.fullmatch(role_arn) is None:
            raise ValueError("role_arn must be a valid IAM role ARN")
        if not 2 <= len(session_name) <= 64:
            raise ValueError("session_name must contain 2-64 characters")
        if duration_seconds is not None and not 900 <= duration_seconds <= 43_200:
            raise ValueError("duration_seconds must be between 900 and 43200")
        if poll_seconds <= 0:
            raise ValueError("poll_seconds must be positive")
        if len(session_tags) != len({key for key, _value in session_tags}):
            raise ValueError("session tag keys must be unique")

        self.role_arn = role_arn
        self.region_name = region_name
        self.session_name = session_name
        self.session_tags = tuple(session_tags)
        self.source_identity = source_identity
        self.duration_seconds = duration_seconds
        self.environment = os.environ if environment is None else environment
        self.bootstrap_session = bootstrap_session or boto3.Session()
        self.poll_seconds = poll_seconds
        self.default_session_setter = default_session_setter or self._set_default_session
        self.default_session_getter = default_session_getter or self._get_default_session
        self._stop = threading.Event()
        self._state_lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._credentials: RefreshableCredentials | None = None
        self._session: boto3.Session | None = None
        self._initial_environment: dict[str, str | object] | None = None
        self._installed_environment: dict[str, str] = {}
        self._initial_default_session: Any = _MISSING

    @staticmethod
    def _set_default_session(session: boto3.Session) -> None:
        boto3.DEFAULT_SESSION = session

    @staticmethod
    def _get_default_session() -> boto3.Session | None:
        return boto3.DEFAULT_SESSION

    def _capture_process_state(self) -> None:
        if self._initial_environment is not None:
            return
        self._initial_environment = {
            key: self.environment.get(key, _MISSING) for key in _AWS_PROCESS_ENVIRONMENT
        }
        self._initial_default_session = self.default_session_getter()

    def _restore_process_state(self) -> None:
        with self._state_lock:
            initial = self._initial_environment
            if initial is not None:
                for key, previous in initial.items():
                    installed = self._installed_environment.get(key)
                    if installed is None or self.environment.get(key) != installed:
                        continue
                    if previous is _MISSING:
                        self.environment.pop(key, None)
                    else:
                        self.environment[key] = str(previous)
            session = self._session
            if (
                self._initial_default_session is not _MISSING
                and session is not None
                and self.default_session_getter() is session
            ):
                self.default_session_setter(self._initial_default_session)
            self._initial_environment = None
            self._installed_environment.clear()
            self._initial_default_session = _MISSING

    def _sts(self):
        return self.bootstrap_session.client(
            "sts",
            region_name=self.region_name,
            config=Config(
                retries={"mode": "adaptive", "total_max_attempts": 8},
                connect_timeout=5,
                read_timeout=30,
                user_agent_appid="agentic-harness-refreshable-role/1.0",
            ),
        )

    def _refresh(self) -> dict[str, str]:
        request: dict[str, Any] = {
            "RoleArn": self.role_arn,
            "RoleSessionName": self.session_name,
            "Tags": [{"Key": key, "Value": value} for key, value in self.session_tags],
        }
        if self.source_identity:
            request["SourceIdentity"] = self.source_identity
        if self.duration_seconds is not None:
            request["DurationSeconds"] = self.duration_seconds
        try:
            response = self._sts().assume_role(**request)
        except (BotoCoreError, ClientError) as exc:
            code = (
                exc.response.get("Error", {}).get("Code", "ClientError")
                if isinstance(exc, ClientError)
                else type(exc).__name__
            )
            raise RuntimeError(f"could not refresh assumed role ({code})") from exc

        credentials = response.get("Credentials") or {}
        required = ("AccessKeyId", "SecretAccessKey", "SessionToken", "Expiration")
        if any(not credentials.get(name) for name in required):
            raise RuntimeError("assume-role response omitted temporary credentials")
        expiration = credentials["Expiration"]
        expiry_time = (
            expiration.astimezone(UTC).isoformat()
            if isinstance(expiration, datetime)
            else str(expiration)
        )
        metadata = {
            "access_key": str(credentials["AccessKeyId"]),
            "secret_key": str(credentials["SecretAccessKey"]),
            "token": str(credentials["SessionToken"]),
            "expiry_time": expiry_time,
        }
        installed = {
            "AWS_ACCESS_KEY_ID": metadata["access_key"],
            "AWS_SECRET_ACCESS_KEY": metadata["secret_key"],
            "AWS_SESSION_TOKEN": metadata["token"],
            "AWS_REGION": self.region_name,
            "AWS_DEFAULT_REGION": self.region_name,
        }
        with self._state_lock:
            if not self._stop.is_set():
                self.environment.update(installed)
                self._installed_environment = installed
        return metadata

    def activate(self) -> boto3.Session:
        """Install the refreshable session and start proactive refresh."""

        if self._session is not None:
            return self._session
        self._capture_process_state()
        try:
            credentials = RefreshableCredentials.create_from_metadata(
                metadata=self._refresh(),
                refresh_using=self._refresh,
                method="assume-role",
            )
            botocore_session = get_session()
            botocore_session._credentials = credentials
            botocore_session.set_config_variable("region", self.region_name)
            session = boto3.Session(botocore_session=botocore_session)
            self._credentials = credentials
            self._session = session
            self.default_session_setter(session)
            self._thread = threading.Thread(
                target=self._maintain,
                name="agentic-harness-role-refresh",
                daemon=True,
            )
            self._thread.start()
            atexit.register(self.close)
            return session
        except Exception:
            self._restore_process_state()
            self._credentials = None
            self._session = None
            raise

    def _maintain(self) -> None:
        while not self._stop.wait(self.poll_seconds):
            credentials = self._credentials
            if credentials is None:
                return
            try:
                credentials.get_frozen_credentials()
            except (BotoCoreError, ClientError, RuntimeError):
                # The active operation surfaces persistent refresh failures.
                # This daemon never logs credential-bearing state.
                continue

    def close(self) -> None:
        """Stop refresh and restore process state still owned by this helper."""

        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=min(self.poll_seconds, 1.0))
        self._thread = None
        self._restore_process_state()

    def __enter__(self) -> RefreshableAssumedRoleProcess:
        self.activate()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


class RefreshableAssumedRoleSession(RefreshableAssumedRoleProcess):
    """Create a refreshable explicit SDK session without changing process state."""

    def __init__(
        self,
        *,
        role_arn: str,
        region_name: str,
        session_name: str,
        session_tags: Sequence[tuple[str, str]] = (),
        source_identity: str | None = None,
        duration_seconds: int | None = None,
        bootstrap_session: Any | None = None,
        poll_seconds: float = 60.0,
    ) -> None:
        super().__init__(
            role_arn=role_arn,
            region_name=region_name,
            session_name=session_name,
            session_tags=session_tags,
            source_identity=source_identity,
            duration_seconds=duration_seconds,
            environment={},
            bootstrap_session=bootstrap_session,
            poll_seconds=poll_seconds,
            default_session_setter=lambda _session: None,
            default_session_getter=lambda: None,
        )


class RefreshableAssumedRoleChain:
    """Activate explicit STS hops in order and close them in reverse order.

    Each hop receives the previous hop's refreshable SDK session as its
    bootstrap identity. No credentials or default SDK session are installed in
    process state. This makes a constrained bridge role reusable when an
    enterprise login session may call ``AssumeRole`` but is not itself allowed
    to set ``SourceIdentity`` or session tags on the final workload role.
    """

    def __init__(
        self,
        *,
        hops: Sequence[AssumeRoleHop],
        region_name: str,
        bootstrap_session: Any | None = None,
        process_factory: Callable[..., RefreshableAssumedRoleSession] = (
            RefreshableAssumedRoleSession
        ),
    ) -> None:
        if not hops:
            raise ValueError("at least one assume-role hop is required")
        self.hops = tuple(hops)
        self.region_name = region_name
        self.bootstrap_session = bootstrap_session or boto3.Session()
        self.process_factory = process_factory
        self._processes: list[RefreshableAssumedRoleSession] = []
        self._session: Any | None = None

    def activate(self) -> Any:
        """Return the final refreshable SDK session in the role chain."""

        if self._session is not None:
            return self._session
        bootstrap = self.bootstrap_session
        try:
            for hop in self.hops:
                process = self.process_factory(
                    role_arn=hop.role_arn,
                    region_name=self.region_name,
                    session_name=hop.session_name,
                    session_tags=hop.session_tags,
                    source_identity=hop.source_identity,
                    duration_seconds=hop.duration_seconds,
                    bootstrap_session=bootstrap,
                )
                self._processes.append(process)
                bootstrap = process.activate()
        except Exception:
            self.close()
            raise
        self._session = bootstrap
        return bootstrap

    def close(self) -> None:
        """Close every activated hop once, from the final role back to the first."""

        processes, self._processes = self._processes, []
        self._session = None
        for process in reversed(processes):
            process.close()

    def __enter__(self) -> RefreshableAssumedRoleChain:
        self.activate()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


__all__ = [
    "AssumeRoleHop",
    "RefreshableAssumedRoleChain",
    "RefreshableAssumedRoleProcess",
    "RefreshableAssumedRoleSession",
]
