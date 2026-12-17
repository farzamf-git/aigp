"""Skip the test files the active hardening profile lists (production/hardening.toml).

The production profile skips nothing. AIGP_FULL_TESTS=1 runs everything for one run.
"""

import contextlib
import faulthandler
import importlib.util
import os
import socket
import sys
import threading
import time
import tomllib
from pathlib import Path

import pytest

HARDENING = Path(__file__).parent / "production/hardening.toml"


def skipped_tests() -> tuple[str, ...]:
    if os.getenv("AIGP_FULL_TESTS") == "1" or not HARDENING.is_file():
        return ()
    config = tomllib.loads(HARDENING.read_text(encoding="utf-8"))
    return tuple(config["profiles"][config["mode"]]["skip_tests"])


def pytest_collection_modifyitems(config, items):
    skipped = skipped_tests()
    marker = pytest.mark.skip(reason="skipped by the hardening profile; see docs/production-hardening.md")
    root = str(config.rootpath) + os.sep
    for item in items:
        if skipped and str(item.path).removeprefix(root).startswith(skipped):
            item.add_marker(marker)


def pytest_configure(config):
    # Every pytest run, not only the gate's: no operator profile, SSO or credential_process (ada) is ever reached.
    path = Path(__file__).parent / "tools/cloud_identity.py"
    spec = importlib.util.spec_from_file_location("aigp_cloud_identity", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.seal(os.environ, os.devnull)
    # S4: the Console API has no auth-mode default (auth.console_auth_mode); local tests run as development.
    os.environ.setdefault("AIGP_CONSOLE_AUTH_MODE", "development")
    config.addinivalue_line("markers", "finding(id): the test covers a plan section 12 or 3.4 finding ID (G18)")
    config.addinivalue_line("markers", "allow_network: the test may open an IP socket (local servers only)")


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item, nextitem):
    """Per-test timeout (AIGP_TEST_TIMEOUT_SECONDS, set by tools/local_ci.py): dump every thread, exit 1.

    Monotonic time, so a sleeping laptop never counts towards the limit.
    """
    limit = float(os.getenv("AIGP_TEST_TIMEOUT_SECONDS") or 0)
    if limit <= 0:
        yield
        return
    done = threading.Event()
    capture = item.config.pluginmanager.getplugin("capturemanager")

    def watch():
        deadline = time.monotonic() + limit
        while not done.wait(1):
            if time.monotonic() >= deadline:
                with capture.global_and_fixture_disabled() if capture else contextlib.nullcontext():
                    sys.stderr.write(f"\nTIMEOUT {item.nodeid}: over {limit:g}s; thread stacks:\n")
                    sys.stderr.flush()
                    faulthandler.dump_traceback(file=sys.stderr, all_threads=True)
                os._exit(1)

    threading.Thread(target=watch, name="aigp-test-timeout", daemon=True).start()
    try:
        yield
    finally:
        done.set()


class NetworkDenied(RuntimeError):
    """A unit test tried to reach the network without the allow_network marker (F9.2)."""


@pytest.fixture(autouse=True)
def _deny_network(request, monkeypatch):
    """F9.2: unit tests never open IP connections; mark the few local-socket tests allow_network."""
    if request.node.get_closest_marker("allow_network"):
        return
    real_connect, real_connect_ex = socket.socket.connect, socket.socket.connect_ex

    def refuse(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            raise NetworkDenied(f"network access to {address!r} in a unit test; mark it allow_network")
        return None

    def connect(sock, address):
        refuse(sock, address)
        return real_connect(sock, address)

    def connect_ex(sock, address):
        refuse(sock, address)
        return real_connect_ex(sock, address)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)


LIVE_REGISTERS = Path(__file__).parent / "build/live"  # np.toml [live_runner] receipts_dir


@pytest.fixture(autouse=True)
def _keep_the_live_register():
    """np 2026-11-13: a test wrote fake stack outputs into the checkout's live-state register, and host.py then read
    them against live AWS. Tests use a tmp_path register (host.live = lambda config=None: register)."""
    def stamps():
        return {path: path.stat().st_mtime_ns for path in LIVE_REGISTERS.glob("*/live-state.json")}

    before = stamps()
    yield
    changed = sorted(str(path) for path, stamp in stamps().items() if before.get(path) != stamp)
    assert not changed, f"the test wrote the checkout's live-state register {changed}; give it a tmp_path register"
