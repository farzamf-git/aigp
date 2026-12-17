"""Owned EC2 bootstrap; publish readiness only after real denied/allowed probes."""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import time
from pathlib import Path

import boto3
from certificates import SERVER_NAME
from probe import exercise, negative_probes
from temporalio.api.workflowservice.v1 import GetSystemInfoRequest
from temporalio.client import Client

ROOT = Path("/opt/aigp-temporal-validation")
STATE = Path("/var/lib/aigp-temporal-validation")


def unit(name, command, *, after="network-online.target"):
    text = f"""[Unit]
Description=AIGP isolated validation {name}
After={after}
Wants=network-online.target
[Service]
Type=simple
WorkingDirectory={ROOT}
Environment=PYTHONPATH={ROOT}/python
ExecStart={command}
Restart=on-failure
RestartSec=3
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=strict
ProtectHome=yes
ReadWritePaths={STATE}
UMask=0077
[Install]
WantedBy=multi-user.target
"""
    (Path("/etc/systemd/system") / (name + ".service")).write_text(text)


async def await_backend():
    for _ in range(60):
        try:
            client = await Client.connect("127.0.0.1:7233", namespace="aigp-validation-a")
            await client.workflow_service.get_system_info(GetSystemInfoRequest())
            return
        except Exception:
            await asyncio.sleep(1)
    raise RuntimeError("Owned Temporal loopback service unavailable")


def main():
    os.umask(0o077)
    config = json.loads((ROOT / "host_config.json").read_text())
    if (
        not isinstance(config["region"], str)
        or re.fullmatch(r"[a-z]{2}(?:-[a-z]+)+-\d+", config["region"]) is None
        or len(config["validation_id"]) != 32
    ):
        raise ValueError("Unexpected validation configuration")
    STATE.mkdir(mode=0o700, exist_ok=True)
    materials = STATE / "material"
    materials.mkdir(mode=0o700, exist_ok=True)
    secrets = boto3.client("secretsmanager", region_name=config["region"])
    for filename, reference in config["material_refs"].items():
        if "/" in filename or not filename.endswith(".pem"):
            raise ValueError("Invalid validation material name")
        response = secrets.get_secret_value(
            SecretId=reference["secret_arn"], VersionId=reference["version_id"],
        )
        if (response.get("ARN"), response.get("VersionId")) != (
            reference["secret_arn"], reference["version_id"],
        ):
            raise ValueError("Validation material version mismatch")
        value = response.get("SecretString")
        if not isinstance(value, str):
            raise ValueError("Validation material is not recorded")
        (materials / filename).write_text(value)
    proxy_config = {
        "server_key": str(materials / "server-key.pem"),
        "server_certificate": str(materials / "server.pem"),
        "client_ca": str(materials / "ca.pem"),
    }
    (STATE / "proxy.json").write_text(json.dumps(proxy_config))
    unit("aigp-validation-temporal", (
        f"{ROOT}/temporal server start-dev --headless --ip 127.0.0.1 --port 7233 "
        f"--db-filename {STATE}/temporal.sqlite --namespace aigp-validation-a --namespace aigp-validation-b"
    ))
    unit("aigp-validation-proxy",
         f"/usr/bin/python3.11 {ROOT}/proxy.py --config {STATE}/proxy.json",
         after="aigp-validation-temporal.service")
    for suffix in ("a", "b"):
        namespace = "aigp-validation-" + suffix
        worker_config = {
            "namespace": namespace, "build_id": config["validation_id"],
            "server_name": SERVER_NAME, "server_ca": str(materials / "ca.pem"),
            "client_certificate": str(materials / (suffix + "-worker.pem")),
            "client_key": str(materials / (suffix + "-worker-key.pem")),
        }
        (STATE / (suffix + "-worker.json")).write_text(json.dumps(worker_config))
        unit("aigp-validation-worker-" + suffix,
             f"/usr/bin/python3.11 {ROOT}/worker.py --config {STATE}/{suffix}-worker.json",
             after="aigp-validation-proxy.service")
    subprocess.run(["systemctl", "daemon-reload"], check=True)
    subprocess.run(["systemctl", "enable", "--now", "aigp-validation-temporal"], check=True)
    asyncio.run(await_backend())
    subprocess.run(["systemctl", "enable", "--now", "aigp-validation-proxy"], check=True)
    time.sleep(1)
    negatives = negative_probes("127.0.0.1:443", materials)
    subprocess.run(["systemctl", "enable", "--now", "aigp-validation-worker-a",
                    "aigp-validation-worker-b"], check=True)
    workflows = asyncio.run(exercise(
        "127.0.0.1:443", materials, config["validation_id"], configure_routing=True,
    ))
    readiness = {
        "validation_id": config["validation_id"],
        "coverage": "nonproduction-sqlite-temporal-native-validation-only",
        "negative_probes": negatives, "workflows": workflows,
    }
    (STATE / "readiness.json").write_text(json.dumps(readiness, indent=2) + "\n")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        # Do not publish partial readiness or native errors/secret values.
        (STATE / "readiness.json").unlink(missing_ok=True)
        raise SystemExit("Owned validation bootstrap failed; keep TLS ingress closed") from None
