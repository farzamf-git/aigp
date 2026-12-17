"""Locate the packaged managed RAG CloudFormation template."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from importlib.resources import as_file, files
from pathlib import Path


@contextmanager
def managed_rag_template_path() -> Iterator[Path]:
    """Yield the packaged application-neutral managed RAG template."""

    resource = files("agentic_harness_delivery").joinpath("templates/managed-rag.yaml")
    if not resource.is_file():
        for candidate in Path(__file__).resolve().parents:
            checkout = candidate / "infra/cloudformation/rag/managed-knowledge-base.yaml"
            if checkout.is_file():
                resource = checkout
                break
        else:
            raise RuntimeError("the managed RAG CloudFormation template is unavailable")
    with as_file(resource) as path:
        yield path
