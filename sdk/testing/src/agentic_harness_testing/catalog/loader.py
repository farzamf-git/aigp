"""Deterministic file and document loading for capability manifests."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from agentic_harness_testing.catalog.errors import ManifestDecodeError
from agentic_harness_testing.catalog.validation import validate_catalog
from agentic_harness_testing.contracts import CapabilityCatalog, CapabilityManifest

type ManifestDocument = Mapping[str, Any]
type ManifestDecoder = Callable[[Path, bytes], ManifestDocument]


def decode_json(path: Path, content: bytes) -> ManifestDocument:
    """Decode one UTF-8 JSON manifest."""

    try:
        document = json.loads(content)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ManifestDecodeError(f"cannot decode {path}: {error}") from error
    if not isinstance(document, dict):
        raise ManifestDecodeError(f"manifest {path} must contain an object")
    return document


class FileManifestLoader:
    """Load strict manifests without importing provider or application code."""

    def __init__(
        self,
        *,
        decoders: Mapping[str, ManifestDecoder] | None = None,
        catalog_owners: Mapping[str, str] | None = None,
    ) -> None:
        configured = {".json": decode_json}
        if decoders:
            configured.update(
                {_normalize_suffix(suffix): decoder for suffix, decoder in decoders.items()}
            )
        self._decoders = configured
        self._catalog_owners = dict(catalog_owners) if catalog_owners is not None else None

    def load(self, paths: Sequence[Path]) -> CapabilityCatalog:
        """Load paths in stable order and validate the resulting catalog."""

        manifests: list[CapabilityManifest] = []
        for path in sorted((Path(path) for path in paths), key=lambda item: item.as_posix()):
            suffix = path.suffix.lower()
            decoder = self._decoders.get(suffix)
            if decoder is None:
                supported = ", ".join(sorted(self._decoders))
                raise ManifestDecodeError(
                    f"no decoder configured for {path} ({suffix or 'no suffix'}); "
                    f"supported suffixes: {supported}"
                )
            try:
                content = path.read_bytes()
            except OSError as error:
                raise ManifestDecodeError(f"cannot read {path}: {error}") from error
            try:
                document = decoder(path, content)
            except ManifestDecodeError:
                raise
            except Exception as error:
                raise ManifestDecodeError(f"cannot decode {path}: {error}") from error
            manifests.append(_parse_manifest(document, source=path.as_posix()))
        return self.load_manifests(manifests)

    def load_documents(
        self,
        documents: Iterable[ManifestDocument],
    ) -> CapabilityCatalog:
        """Load already-decoded documents, useful for embedded or remote stores."""

        manifests = [
            _parse_manifest(document, source=f"document[{index}]")
            for index, document in enumerate(documents)
        ]
        return self.load_manifests(manifests)

    def load_manifests(
        self,
        manifests: Iterable[CapabilityManifest],
    ) -> CapabilityCatalog:
        """Build a deterministically ordered, globally validated catalog."""

        ordered = tuple(sorted(manifests, key=lambda item: item.capability))
        try:
            catalog = CapabilityCatalog(manifests=ordered)
        except ValidationError as error:
            raise ManifestDecodeError(f"invalid capability catalog: {error}") from error
        return validate_catalog(catalog, catalog_owners=self._catalog_owners)


def _parse_manifest(document: ManifestDocument, *, source: str) -> CapabilityManifest:
    try:
        return CapabilityManifest.model_validate(document)
    except ValidationError as error:
        raise ManifestDecodeError(f"invalid manifest {source}: {error}") from error


def _normalize_suffix(suffix: str) -> str:
    normalized = suffix.lower()
    return normalized if normalized.startswith(".") else f".{normalized}"
