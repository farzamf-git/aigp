"""Set the kit's Control hub pin, and with it the kit's environment, in kit/manifest.yaml.

    uv run python tools/pin_hub.py hub:dev1@1

The value is the hub head your environment published (agentic-harness `np_console.py hub-publish` prints it as
`bundle_ref`). It writes `control_bundle_ref` and `approved_bundle_version` together, and the environment in it
(`dev1`) is the one owner of every environment name the manifest holds: each `/aigp/<environment>/` SSM name and each
`aigp-<environment>-*` name (`runtime_repository`, `stack_name`) is rewritten from the old pin's environment to the new
one. np's names stay byte-identical under `hub:np@<n>`. The kit digest covers the manifest, so commit the change
before the next `probe_kit.py use-case-bundle`. The pin is data the hook-up checks against the published bundle,
never a code constant.
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

KIT_MANIFEST = Path(__file__).resolve().parents[1] / "kit" / "manifest.yaml"
# hub:<environment>@<head>: the environment name rule is agentic-harness environments.py NAME.
REF = re.compile(r"hub:([a-z][a-z0-9]{1,7})@([1-9][0-9]*)")
PINNED = re.compile(r'^control_bundle_ref: "hub:([a-z][a-z0-9]{1,7})@', re.MULTILINE)


def pin(ref: str, manifest: Path = KIT_MANIFEST) -> str:
    """Write ``ref`` as the manifest's control_bundle_ref, its head number as approved_bundle_version and its
    environment into every environment name the manifest holds."""
    found = REF.fullmatch(ref)
    if not found:
        raise ValueError(f"{ref!r} is not a hub head reference hub:<environment>@<version>, for example hub:dev1@1")
    text = manifest.read_text(encoding="utf-8")
    old = PINNED.search(text)
    if not old:
        raise ValueError(f"{manifest} has no control_bundle_ref line naming hub:<environment>@<version>")
    text = re.sub(rf"/aigp/{old[1]}/", f"/aigp/{found[1]}/", text)
    text = re.sub(rf"\baigp-{old[1]}-", f"aigp-{found[1]}-", text)
    lines = (("control_bundle_ref", f'"{ref}"'), ("approved_bundle_version", found[2]))
    for key, value in lines:  # the value only: a trailing comment stays, so re-pinning a head changes no byte
        text, count = re.subn(rf'^{key}: (?:"[^"]*"|[0-9]+)', f"{key}: {value}", text, count=1, flags=re.MULTILINE)
        if count != 1:
            raise ValueError(f"{manifest} has no {key} line")
    manifest.write_text(text, encoding="utf-8")
    return ref


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("ref", help="the published hub head, hub:<environment>@<version>")
    print(f"kit/manifest.yaml now pins {pin(parser.parse_args(argv).ref)}; commit it")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
