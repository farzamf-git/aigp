"""Two independently configured validation worker identities and task queues."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from temporalio.client import Client
from temporalio.common import VersioningBehavior, WorkerDeploymentVersion
from temporalio.service import TLSConfig
from temporalio.worker import Worker, WorkerDeploymentConfig
from workflow import AIGPValidationWorkflow, validation_step


async def run(config):
    client = await Client.connect(
        config.get("address", "127.0.0.1:443"), namespace=config["namespace"],
        identity=config["namespace"] + "-validation-worker",
        tls=TLSConfig(
            server_root_ca_cert=Path(config["server_ca"]).read_bytes(),
            domain=config["server_name"], client_cert=Path(config["client_certificate"]).read_bytes(),
            client_private_key=Path(config["client_key"]).read_bytes(),
        ),
    )
    worker = Worker(
        client, task_queue=config["namespace"], workflows=[AIGPValidationWorkflow],
        activities=[validation_step], max_concurrent_workflow_task_polls=2,
        max_concurrent_activity_task_polls=2, max_cached_workflows=10,
        deployment_config=WorkerDeploymentConfig(
            version=WorkerDeploymentVersion(deployment_name=config["namespace"], build_id=config["build_id"]),
            use_worker_versioning=True, default_versioning_behavior=VersioningBehavior.PINNED,
        ),
    )
    await worker.run()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    args = parser.parse_args()
    asyncio.run(run(json.loads(Path(args.config).read_text())))


if __name__ == "__main__":
    main()
