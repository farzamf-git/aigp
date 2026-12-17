"""Build the Runtime image (arm64) and push it to an environment's ECR repository (np live batch 1, runbook step 15).

``build`` runs ``docker build --platform linux/arm64`` (Finch if Docker is missing) on this repository and
never pushes. ``push`` runs as ``aigp-<environment>-live-check`` only (Admin refused): ECR login, push, then the digest
ECR reports, which is the kit's ``package_digest``, recorded in agentic-harness's live-state register
(``apps/console/infra/tools/live_state.py`` of the sibling checkout, ``--environment``): the probe kit takes its
image from there, never from a tag written in the kit. Both write ``build/image.json``. Fail closed: a missing
signed bundle, an SDK wheel whose sha256 differs from the release manifest, a non-arm64 image or a repository
outside ``aigp-<environment>-*`` stops the command. Without ``--tag``, build takes the next ``dev-<n>`` after the
register's tags for the repository (ECR tags are immutable) and push takes the tag build wrote, so no tag is typed by
hand.

The image installs the SDK from the signed SDK release or candidate AIGP publishes (the SDK the Console runs), not
from git and not from an agentic-harness checkout: ``build`` takes ``--sdk-release`` (a folder with the wheels and
``publication/release-manifest.json`` and its signature file), checks the manifest against the signature's
``payload_sha256`` and each ``aigp-agentic-harness`` wheel against the manifest, copies it to ``build/sdk-wheels`` for
the Dockerfile, and names the release (version and source revision) in ``build/image.json``.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import importlib.util
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RECEIPT = ROOT / "build" / "image.json"
# The Dockerfile copies these in. agentic-harness `apps/console/infra/tools/probe_kit.py use-case-bundle` writes them
# from the verified, published Control bundle head (runbook np-live-batch-1 section 9).
BUNDLE = ROOT / "build" / "bundle"
EXPECTATION = ROOT / "build" / "bundle.expected.json"
KIT_MANIFEST = ROOT / "kit" / "manifest.yaml"
REPOSITORY = (r"^(?P<registry>[0-9]{{12}}\.dkr\.ecr\.(?P<region>[a-z0-9-]+)\.amazonaws\.com)"
              r"/(?P<name>aigp-{}-[a-z0-9-]+)$")  # {} is the environment name
# The agentic-harness environment name rule (environments.py NAME); every aigp-<environment>-* name derives from it.
ENVIRONMENT = re.compile(r"[a-z][a-z0-9]{1,7}")
# A signed SDK release folder (AIGP's build/packaging/harness): the wheels, and these two files.
SDK_MANIFEST = Path("publication/release-manifest.json")
SDK_SIGNATURE = Path("publication/release-manifest.signature.json")
SDK_CONTEXT = ROOT / "build" / "sdk-wheels"
SDK_PACKAGE = "aigp-agentic-harness"
# The live-state register of the sibling agentic-harness checkout (stdlib and pydantic only, loaded by path).
HARNESS = ROOT.parent / "agentic-harness"
LIVE_STATE = Path("apps/console/infra/tools/live_state.py")
TAG = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


class BuildError(RuntimeError):
    """The image cannot be built or pushed as asked; nothing further runs."""


def engine(which=shutil.which) -> str:
    for name in ("docker", "finch"):
        if which(name):
            return name
    raise BuildError("neither docker nor finch is installed")


def live_check_role(environment: str) -> str:
    """The one role that may push and publish for ``environment`` (agentic-harness ``live_runner.live_check_role``)."""
    if not ENVIRONMENT.fullmatch(environment):
        raise BuildError(f"{environment!r} is not an environment name (2 to 8 lowercase letters and digits)")
    return f"aigp-{environment}-live-check"


def parse(repository_uri: str, tag: str, environment: str) -> re.Match:
    live_check_role(environment)  # refuses a malformed environment name before it goes into the pattern
    match = re.fullmatch(REPOSITORY.format(environment), repository_uri)
    if not match:
        raise BuildError(f"{repository_uri!r} is not an aigp-{environment}-* ECR repository URI")
    if not TAG.fullmatch(tag):
        raise BuildError(f"{tag!r} is not an image tag")
    return match


def stage_sdk(release: Path) -> dict:
    """Copy the release's runtime SDK wheel into the build context after checking the manifest and the wheel's
    sha256 (fail closed); returns the release the image names."""
    # shortcut: the manifest is bound to its signature file by payload_sha256, but the ECDSA signature itself is not
    # verified here (no crypto dependency or release public key in this repo); verify it once the kit carries the key.
    try:
        manifest_bytes = (release / SDK_MANIFEST).read_bytes()
        signature = json.loads((release / SDK_SIGNATURE).read_text())
        manifest = json.loads(manifest_bytes)
    except (OSError, ValueError) as failure:
        raise BuildError(f"the SDK release manifest in {release} is unreadable: {failure}") from failure
    if signature.get("payload_sha256") != hashlib.sha256(manifest_bytes).hexdigest():
        raise BuildError(f"{release / SDK_SIGNATURE} signs another manifest than {release / SDK_MANIFEST}")
    provenance = (manifest.get("evidence") or {}).get("source_provenance") or {}
    revision = str(provenance.get("revision"))
    if provenance.get("clean") is not True or not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise BuildError(f"{release / SDK_MANIFEST} is not a clean build of one source revision")
    assets = [item for item in manifest.get("artifacts", [])
              if item.get("distribution") == SDK_PACKAGE and item.get("kind") == "wheel"]
    if not assets:
        raise BuildError(f"{release / SDK_MANIFEST} lists no {SDK_PACKAGE} wheel")
    if SDK_CONTEXT.exists():
        shutil.rmtree(SDK_CONTEXT)
    SDK_CONTEXT.mkdir(parents=True)
    for asset in assets:
        name = Path(asset["filename"]).name
        source = release / name
        if not source.is_file():
            raise BuildError(f"the SDK wheel {source} is missing")
        found = hashlib.sha256(source.read_bytes()).hexdigest()
        if found != asset.get("sha256"):
            raise BuildError(f"{name} sha256 {found} does not match the release manifest {asset.get('sha256')}")
        shutil.copyfile(source, SDK_CONTEXT / name)
    return {"version": manifest.get("release_version"), "revision": revision,
            "wheels": sorted(Path(asset["filename"]).name for asset in assets)}


def check_bundle_ref() -> str:
    """The baked bundle must be the one the kit names: dev-7 shipped a stale hub:np@7 bundle (max_tokens 600) under a
    kit naming hub:np@10, and Haiku 5.5's thinking used the 600 tokens before the JSON answer closed."""
    found = re.search(r'^control_bundle_ref:\s*"([^"]+)"', KIT_MANIFEST.read_text(), re.MULTILINE)
    try:
        baked = json.loads(EXPECTATION.read_text())["subject"]["compilation_ref"]
    except (OSError, ValueError, KeyError, TypeError) as failure:
        raise BuildError(f"the bundle expectation {EXPECTATION} names no subject.compilation_ref") from failure
    if not found or baked != found[1]:
        raise BuildError(f"the bundle in {BUNDLE} is {baked}, but the kit names "
                         f"{found[1] if found else 'no control_bundle_ref'}: regenerate it with probe_kit.py "
                         "use-case-bundle")
    return baked


def next_tag(live, repository: str) -> str:
    """``dev-<n+1>`` after the highest ``dev-<n>`` the register holds for ``repository`` (ECR tags are immutable)."""
    seqs = [int(found[1]) for image in live.load().images.values() if image.repository == repository
            and (found := re.fullmatch(r"dev-([0-9]+)", image.tag))]
    return f"dev-{max(seqs, default=0) + 1}"


def build(repository_uri: str, tag: str, *, sdk_release: Path, environment: str, run=subprocess.run,
          which=shutil.which) -> dict:
    parse(repository_uri, tag, environment)
    if not BUNDLE.is_dir() or not EXPECTATION.is_file():
        raise BuildError(f"the signed bundle is missing: put it in {BUNDLE} and its expectation in {EXPECTATION}")
    check_bundle_ref()
    sdk = stage_sdk(sdk_release)
    tool, image = engine(which), f"{repository_uri}:{tag}"
    # One single-arch manifest (no attestation index), so the pushed digest is the image the Runtime runs.
    single = ["--provenance=false"] if tool == "docker" else []
    run([tool, "build", "--platform", "linux/arm64", *single, "-t", image, str(ROOT)], check=True)
    inspected = run([tool, "image", "inspect", image, "--format", "{{.Architecture}} {{.Id}}"], check=True,
                    capture_output=True, text=True).stdout.split()
    if len(inspected) != 2 or inspected[0] != "arm64":
        raise BuildError(f"{image} is not an arm64 image: {inspected}")
    return write({"image": image, "architecture": "arm64", "image_id": inspected[1], "engine": tool, "pushed": False,
                  "sdk_wheels": sdk.pop("wheels"), "sdk_release": sdk})


def live_register(environment: str, harness: Path = HARNESS):
    """The environment's live-state register; missing before the push, so a push is never left unrecorded."""
    path = harness / LIVE_STATE
    if not path.is_file():
        raise BuildError(f"the live-state register tool {path} is missing; check out agentic-harness next to this one")
    spec = importlib.util.spec_from_file_location("aigp_console_live_state", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # pydantic resolves annotations through sys.modules
    spec.loader.exec_module(module)
    return module, module.Register.for_environment(environment, harness)


def push(repository_uri: str, tag: str, *, session, environment: str, harness: Path = HARNESS, run=subprocess.run,
         which=shutil.which) -> dict:
    match = parse(repository_uri, tag, environment)
    live_state, live = live_register(environment, harness)
    caller, role = session.client("sts").get_caller_identity()["Arn"], live_check_role(environment)
    if f":assumed-role/{role}/" not in caller:
        raise BuildError(f"push runs only as {role}, not {caller}")
    ecr = session.client("ecr", region_name=match["region"])
    token = ecr.get_authorization_token()["authorizationData"][0]["authorizationToken"]
    user, password = base64.b64decode(token).decode().split(":", 1)
    tool, image = engine(which), f"{repository_uri}:{tag}"
    run([tool, "login", "--username", user, "--password-stdin", match["registry"]], input=password, text=True,
        check=True, capture_output=True)
    run([tool, "push", image], check=True)
    found = ecr.describe_images(repositoryName=match["name"], imageIds=[{"imageTag": tag}])["imageDetails"]
    if len(found) != 1 or not re.fullmatch(r"sha256:[a-f0-9]{64}", found[0].get("imageDigest", "")):
        raise BuildError(f"ECR does not report one digest for {image}: {found}")
    (repository,) = ecr.describe_repositories(repositoryNames=[match["name"]])["repositories"]
    live.record("images", f"{match['name']}:{tag}", live_state.ImageRecord, repository=match["name"],
                repository_arn=repository["repositoryArn"], repository_uri=repository["repositoryUri"], tag=tag,
                digest=found[0]["imageDigest"], pushed_at=found[0]["imagePushedAt"])
    return write({"image": image, "image_digest": found[0]["imageDigest"], "caller_arn": caller, "engine": tool,
                  "pushed": True})


def built_tag(repository_uri: str) -> str:
    """The tag of the image ``build`` made (build/image.json), so push sends exactly that image."""
    try:
        receipt = json.loads(RECEIPT.read_text())
    except (OSError, ValueError) as failure:
        raise BuildError(f"no built image to push ({RECEIPT}: {failure}); run build first or pass --tag") from failure
    repository, _, tag = str(receipt.get("image", "")).rpartition(":")
    if receipt.get("pushed") is not False or repository != repository_uri:
        raise BuildError(f"{RECEIPT} is not an unpushed build of {repository_uri}; run build first or pass --tag")
    return tag


def write(receipt: dict) -> dict:
    RECEIPT.parent.mkdir(parents=True, exist_ok=True)
    RECEIPT.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n")
    print(json.dumps(receipt, sort_keys=True))
    return receipt


def main(argv=None, *, session_factory=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("build", "push"))
    parser.add_argument("--repository-uri", required=True)
    parser.add_argument("--tag", help="build: default the next dev-<n> after the register's; push: default the "
                                       "tag build wrote to build/image.json")
    parser.add_argument("--environment", required=True,
                        help="the agentic-harness environment (its <name>.toml) whose live-state register records the "
                             "image; the repository must be aigp-<name>-*")
    parser.add_argument("--harness", type=Path, default=HARNESS, help="the agentic-harness checkout")
    parser.add_argument("--sdk-release", type=Path,
                        help="build: the signed SDK release folder (its wheels and publication/release-manifest.json)")
    args = parser.parse_args(argv)
    try:
        if args.command == "build":
            tag = args.tag or next_tag(live_register(args.environment, args.harness)[1],
                                       parse(args.repository_uri, "dev-0", args.environment)["name"])
            if args.sdk_release is None:
                raise BuildError("build needs --sdk-release: the signed SDK release folder")
            build(args.repository_uri, tag, sdk_release=args.sdk_release, environment=args.environment)
        else:
            if session_factory is None:
                import boto3

                session_factory = boto3.Session
            push(args.repository_uri, args.tag or built_tag(args.repository_uri), session=session_factory(),
                 environment=args.environment, harness=args.harness)
    except (RuntimeError, subprocess.CalledProcessError) as failure:  # BuildError, and the register's LiveStateError
        print(f"STOP: {failure}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
