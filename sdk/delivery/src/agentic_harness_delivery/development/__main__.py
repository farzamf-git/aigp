"""Local developer loop using the exact same bounded generator as the Console."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import tempfile
from pathlib import Path

from .generator import GenerationSpec, LockedAsset, canonical, generate, safe_path


def write_bundle(destination: Path, bundle) -> None:
    """Publish into a new directory only; no symlink traversal or overwrite."""
    destination = destination.absolute()
    if destination.exists() or destination.is_symlink():
        raise ValueError("Choose a new project directory; existing projects are never overwritten")
    parent = destination.parent
    if not parent.is_dir() or parent.is_symlink() or parent.resolve() != parent:
        raise ValueError("Project parent must be an existing real directory")
    temporary = Path(tempfile.mkdtemp(prefix="aigp-project-", dir=parent))
    try:
        for file in bundle.files:
            relative = safe_path(file.path)
            target = temporary / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("x", encoding="utf-8", newline="") as stream:
                stream.write(file.content)
        (temporary / "aigp-generation.json").write_bytes(canonical({
            "renderer_ref": bundle.renderer_ref, "input_digest": bundle.input_digest,
            "bundle_digest": bundle.bundle_digest, "file_digests": bundle.file_digests,
        }) + b"\n")
        # rename cannot replace an occupied directory on POSIX. Metadata and files
        # become visible together; no shell/plugin is run.
        os.rename(temporary, destination)
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Generate an editable AIGP application project; no deployment or admission.")
    parser.add_argument("--request", type=Path, required=True, help="Typed aigp.development.request.v1 JSON")
    parser.add_argument("--assets", type=Path, required=True, help="Exact approved LockedAsset JSON array")
    parser.add_argument("--output", type=Path, help="A new application-owned directory; omit for preview")
    options = parser.parse_args(argv)
    if options.request.stat().st_size > 262_144 or options.assets.stat().st_size > 2_097_152:
        parser.error("Input exceeds the bounded generation budget")
    spec = GenerationSpec.model_validate_json(options.request.read_bytes())
    values = json.loads(options.assets.read_bytes())
    assets = tuple(LockedAsset.model_validate(value) for value in values)
    bundle = generate(spec, assets)
    if options.output:
        write_bundle(options.output, bundle)
    print(canonical(bundle.model_dump(mode="json")).decode())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
