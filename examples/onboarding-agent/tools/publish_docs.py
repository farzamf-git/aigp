"""Publish the Knowledge Base documents (data/docs and data/manifest.json) to the Build source bucket.

Build owns the documents; AIGP owns when they are ingested. This tool checks every document against
``data/manifest.json`` (sha256, and the key ``docs/<doc_id>.md`` that search_docs turns back into a doc_id), puts each
one under ``docs/`` of the Build source bucket (kit/source-bucket.yaml, versioned, SSE-KMS aws/s3), the prefix the stage
data sources read (AIGP use-case-dedicated-services.yaml ``InclusionPrefixes``), puts the manifest content-addressed
under ``docs-manifests/<sha256>.json`` (outside that prefix, never ingested) and records the set, every object pinned
by S3 version and sha256, in agentic-harness's live-state register (``source_documents.<bucket>/docs/``). An object
whose stored sha256 already matches is not put again. kit/manifest.yaml ``docs_manifest`` pins the manifest's sha256 and
document count, so a docs change is a new kit: the AIGP hook-up flow's Ingest state syncs the stage Knowledge Base
(even when the change set has no changes) and its doctor checks the index holds exactly the manifest's documents.

A document removed from the manifest (DR26) is deleted only with ``--delete-removed``: only keys under ``docs/``, only
ones the manifest no longer lists, only on the versioned bucket (the delete leaves a marker; the version stays
recoverable), after every listed document is put. The next ingestion job drops it from the index (an S3 sync removes
deleted objects). The live-check role's DeleteObject grant is ``docs/*`` only (agentic-harness IAM catalog).

Runs only as ``aigp-<environment>-live-check`` (Admin refused). Fail closed: a document that differs from the
manifest, a file in data/docs the manifest does not list, a key under ``docs/`` the manifest does not list (without
``--delete-removed``), a truncated listing, or a register without ``source_documents`` records stops it before
anything is put.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from botocore.exceptions import ClientError

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_image import HARNESS, live_check_role, live_register  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
PREFIX = "docs/"
MANIFEST_PREFIX = "docs-manifests/"
SOURCE_STACK = "onboarding-agent-source"  # kit/source-bucket.yaml's stack (agentic-harness np.toml np-source-bucket)


class PublishError(RuntimeError):
    """The documents cannot be published as asked; nothing further is put."""


def sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def documents(data: Path = DATA) -> tuple[bytes, dict[str, bytes]]:
    """The manifest bytes and every document by its S3 key, each checked against the manifest."""
    manifest_bytes = (data / "manifest.json").read_bytes()
    files = {}
    for item in json.loads(manifest_bytes)["documents"]:
        key = item["key"]
        if key != f"{PREFIX}{item['doc_id']}.md":
            raise PublishError(f"{key} is not {PREFIX}{item['doc_id']}.md (search_docs reads the doc_id from the key)")
        body = (data / key).read_bytes()
        if sha256(body) != item["sha256"]:
            raise PublishError(f"{key} sha256 {sha256(body)} differs from the manifest {item['sha256']}")
        files[key] = body
    on_disk = {f"{PREFIX}{path.name}" for path in (data / "docs").iterdir() if path.is_file()}
    if on_disk != set(files):
        raise PublishError(f"data/docs and the manifest differ: {sorted(on_disk ^ set(files))}")
    return manifest_bytes, files


def put(s3, bucket: str, key: str, body: bytes, content_type: str) -> str:
    """The version id of ``key`` holding ``body``: the current one when its stored sha256 matches, else a new put."""
    digest = sha256(body)
    try:
        current = s3.head_object(Bucket=bucket, Key=key)
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") not in {"404", "NoSuchKey", "NotFound"}:
            raise
        current = None
    if current and current.get("Metadata", {}).get("sha256") == digest and current.get("VersionId"):
        return current["VersionId"]
    version = s3.put_object(Bucket=bucket, Key=key, Body=body, ContentType=content_type,
                            Metadata={"sha256": digest}).get("VersionId")
    if not version:
        raise PublishError(f"s3://{bucket}/{key} has no version id; the source bucket must be versioned")
    return version


def delete_removed(s3, bucket: str, keys: list[str]) -> list[dict]:
    """Delete markers for documents the manifest no longer lists; refuses a key outside docs/ or an unversioned one."""
    for key in keys:
        if not key.startswith(PREFIX):
            raise PublishError(f"s3://{bucket}/{key} is outside {PREFIX}; only removed documents are deleted")
        if s3.head_object(Bucket=bucket, Key=key).get("VersionId") in (None, "", "null"):
            raise PublishError(f"s3://{bucket}/{key} has no version id; refusing a delete that could not be undone")
    removed = []
    for key in keys:
        marker = s3.delete_object(Bucket=bucket, Key=key)
        if not marker.get("DeleteMarker"):
            raise PublishError(f"s3://{bucket}/{key} was deleted without a delete marker; check bucket versioning")
        removed.append({"key": key, "delete_marker_version_id": marker.get("VersionId")})
    return removed


def publish(*, session, environment: str, harness: Path = HARNESS, data: Path = DATA,
            delete_removed_documents: bool = False) -> dict:
    manifest_bytes, files = documents(data)
    live_state, live = live_register(environment, harness)
    if not hasattr(live_state, "SourceDocumentsRecord"):
        raise PublishError(f"the register in {harness} has no source_documents records; update agentic-harness")
    caller = session.client("sts").get_caller_identity()["Arn"]
    if f":assumed-role/{live_check_role(environment)}/" not in caller:
        raise PublishError(f"publish runs only as {live_check_role(environment)}, not {caller}")
    bucket = live.require(f"stacks.{SOURCE_STACK}.outputs.SourceBucketName")
    s3 = session.client("s3")
    listed = s3.list_objects_v2(Bucket=bucket, Prefix=PREFIX, MaxKeys=1000)
    if listed.get("IsTruncated"):
        raise PublishError(f"s3://{bucket}/{PREFIX} lists more than one page; refusing to diff a partial listing")
    stale = sorted({item["Key"] for item in listed.get("Contents") or ()} - set(files))
    if stale and not delete_removed_documents:
        raise PublishError(f"s3://{bucket}/{PREFIX} holds keys the manifest does not list: {stale[:20]} "
                           "(rerun with --delete-removed to delete them)")
    pins = {key: {"version_id": put(s3, bucket, key, body, "text/markdown"), "sha256": sha256(body)}
            for key, body in sorted(files.items())}
    removed = delete_removed(s3, bucket, stale)
    manifest_sha256 = sha256(manifest_bytes)
    manifest_key = f"{MANIFEST_PREFIX}{manifest_sha256}.json"
    manifest_version = put(s3, bucket, manifest_key, manifest_bytes, "application/json")
    live.record("source_documents", f"{bucket}/{PREFIX}", live_state.SourceDocumentsRecord, bucket=bucket,
                prefix=PREFIX, manifest_key=manifest_key, manifest_version_id=manifest_version,
                manifest_sha256=manifest_sha256, documents=pins)
    receipt = {"bucket": bucket, "prefix": PREFIX, "manifest_key": manifest_key, "manifest_sha256": manifest_sha256,
               "documents": len(pins), "removed": removed, "caller_arn": caller}
    print(json.dumps(receipt, sort_keys=True))
    return receipt


def main(argv=None, *, session_factory=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--environment", required=True,
                        help="the agentic-harness environment (its <name>.toml) whose live-state register records the "
                             "documents")
    parser.add_argument("--harness", type=Path, default=HARNESS, help="the agentic-harness checkout")
    parser.add_argument("--delete-removed", action="store_true",
                        help="delete keys under docs/ the manifest no longer lists (versioned: a delete marker)")
    args = parser.parse_args(argv)
    if session_factory is None:
        import boto3

        session_factory = boto3.Session
    try:
        publish(session=session_factory(), environment=args.environment, harness=args.harness,
                delete_removed_documents=args.delete_removed)
    except (RuntimeError, OSError, KeyError, ValueError) as failure:  # PublishError, the register's LiveStateError
        print(f"STOP: {failure}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
