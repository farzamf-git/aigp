"""Pure platform-configuration preparation; no cloud credential or native call."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
from typing import Literal

from fastapi import HTTPException
from pydantic import Field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.onboarding.canonical import canonical_bytes, parse_finite_json
from aigp_console_api.onboarding.platform import profile_for
from aigp_console_api.onboarding_contracts import EnvironmentBinding
from aigp_console_api.providers.aws.platform_onboarding import MAX_BYTES, validate_configuration


class AllocatedBindingsSnapshot(ImmutableSchema):
    """Supplied allocated records, not a provider read or an authority grant."""

    schema_version: Literal["aigp.platform-registration.allocated-bindings.v1"]
    bindings: tuple[EnvironmentBinding, ...] = Field(min_length=1, max_length=128)

    @model_validator(mode="after")
    def unique_allocated_scopes(self):
        records = self.bindings
        if (len({record.ref for record in records}) != len(records)
                or len({record.scope_ref for record in records}) != len(records)
                or len({(record.application_ref, record.environment) for record in records}) != len(records)):
            raise ValueError("Allocated binding snapshots must have unique refs, scopes and application/environments")
        if any(record.ref != "environment-binding:" + hashlib.sha256(record.scope_ref.encode()).hexdigest()
               for record in records):
            raise ValueError("Allocated binding ref must match its canonical allocation scope")
        return self


def allocated_binding_compatibility(configuration, snapshot_path: Path):
    raw = snapshot_path.read_bytes()
    try:
        snapshot = AllocatedBindingsSnapshot.model_validate_json(canonical_bytes(
            parse_finite_json(raw, maximum_bytes=MAX_BYTES)))
    except Exception:
        raise ValueError("Allocated bindings snapshot violates its closed bounded schema") from None
    for binding in snapshot.bindings:
        try:
            profile_for(configuration, binding)
        except HTTPException as error:
            code = error.detail["code"] if isinstance(error.detail, dict) else "registration_profile_invalid"
            raise ValueError(f"Allocated binding {binding.ref} is incompatible with the candidate ({code})") from None
    return {
        "schema_version": snapshot.schema_version,
        "source": str(snapshot_path.resolve()), "sha256": hashlib.sha256(raw).hexdigest(),
        "size_bytes": len(raw), "bindings_checked": len(snapshot.bindings),
        "evidence_class": "offline-supplied-binding-snapshot",
        "coverage": "Only the supplied binding snapshots were checked. No live compatibility, "
                    "snapshot freshness, complete allocation coverage or migration authority is proved.",
        "provider_calls": 0,
    }


def prepare(*, source: Path, output: Path, bucket: str, allocated_bindings: Path | None = None):
    if not bucket or bucket != bucket.strip():
        raise ValueError("Use the exact independently verified private manifest bucket")
    try:
        configuration = validate_configuration(parse_finite_json(
            source.read_bytes(), maximum_bytes=MAX_BYTES))
    except Exception:
        raise ValueError("Approved platform configuration violates its closed versioned schema") from None
    content = canonical_bytes(configuration)
    if len(content) > MAX_BYTES:
        raise ValueError("Approved platform configuration exceeds the native adapter bound")
    compatibility = (allocated_binding_compatibility(configuration, allocated_bindings)
                     if allocated_bindings is not None else None)
    digest = hashlib.sha256(content).hexdigest()
    # Private actor locators cannot become public web/build artifacts.
    output.mkdir(parents=True, exist_ok=False, mode=0o700)
    path = output / "onboarding-configuration.json"
    with path.open("xb") as stream:
        stream.write(content)
    os.chmod(path, 0o600)
    receipt = {
        "schema_version": "aigp.platform-registration.preparation.v1",
        "source": str(source.resolve()), "configuration": str(path.resolve()),
        "sha256": digest, "size_bytes": len(content), "bucket": bucket,
        "key": f"approved-platform/onboarding/{digest}.json",
        "factory": "aigp_console_api.providers.aws.platform_onboarding:configure",
        "upload": "Create-only upload to the existing private versioned manifest bucket.",
        "version_id": None,
        "profiles": [{"application_ref": profile.allocation_policy.application_ref,
                      "environment": profile.allocation_policy.environment,
                      "scope_ref": profile.allocation_policy.scope_ref,
                      "services": len(profile.services)} for profile in configuration.profiles],
        "coverage": "Pure schema/canonical-byte preparation only; no cloud upload, grants, "
                    "allocation, registration, provider configuration or runtime validation.",
    }
    if compatibility is not None:
        receipt["allocated_bindings_compatibility"] = compatibility
    receipt_path = output / "preparation.json"
    with receipt_path.open("x") as stream:
        json.dump(receipt, stream, indent=2)
        stream.write("\n")
    os.chmod(receipt_path, 0o600)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--allocated-bindings", type=Path,
                        help="Optional closed snapshot of exact allocated EnvironmentBinding records; "
                             "checks offline compatibility before creating candidate files")
    args = parser.parse_args()
    receipt = prepare(source=args.source, output=args.output, bucket=args.bucket,
                      allocated_bindings=args.allocated_bindings)
    # Print only the receipt path and content coordinate, never private usernames.
    print(json.dumps({"receipt": str((args.output / "preparation.json").resolve()),
                      "key": receipt["key"], "sha256": receipt["sha256"]}))


if __name__ == "__main__":
    main()
