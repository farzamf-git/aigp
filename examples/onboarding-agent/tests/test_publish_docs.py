"""tools/publish_docs.py: documents checked against the manifest, put under docs/ only as the live-check role,
unchanged objects not put again, and the pinned set recorded in the register (hermetic)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from botocore.exceptions import ClientError

TOOLS = Path(__file__).parents[1] / "tools"
spec = importlib.util.spec_from_file_location("publish_docs", TOOLS / "publish_docs.py")
tool = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = tool
spec.loader.exec_module(tool)

LIVE_CHECK = "arn:aws:sts::111122223333:assumed-role/aigp-np-live-check/me"
BUCKET = "onboarding-agent-source-111122223333"

# A stand-in for agentic-harness live_state.py with the names publish_docs uses (the real one is tested there).
STUB_REGISTER = """
import json
from pathlib import Path

class SourceDocumentsRecord(dict):
    pass

class Register:
    def __init__(self, path):
        self.path = path

    @classmethod
    def for_environment(cls, environment, root):
        return cls(Path(root) / "build" / "live" / environment / "live-state.json")

    def require(self, path):
        assert path == "stacks.onboarding-agent-source.outputs.SourceBucketName"
        return "BUCKET"

    def record(self, collection, key, model, **fields):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({collection: {key: fields}}))
""".replace("BUCKET", BUCKET)


@pytest.fixture
def harness(tmp_path):
    tools = tmp_path / "agentic-harness" / "apps" / "console" / "infra" / "tools"
    tools.mkdir(parents=True)
    (tools / "live_state.py").write_text(STUB_REGISTER)
    return tmp_path / "agentic-harness"


@pytest.fixture
def data(tmp_path):
    copy = tmp_path / "data"
    shutil.copytree(Path(__file__).parents[1] / "data", copy)
    return copy


class FakeS3:
    def __init__(self, extra=()):
        self.objects = {key: {"Metadata": {}, "VersionId": "old"} for key in extra}
        self.puts, self.deleted = [], []

    def list_objects_v2(self, *, Bucket, Prefix, MaxKeys):
        return {"Contents": [{"Key": key} for key in self.objects if key.startswith(Prefix)], "IsTruncated": False}

    def head_object(self, *, Bucket, Key):
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "404"}}, "HeadObject")
        return self.objects[Key]

    def delete_object(self, *, Bucket, Key):
        assert Bucket == BUCKET
        self.deleted.append(Key)
        del self.objects[Key]
        return {"DeleteMarker": True, "VersionId": f"marker-{len(self.deleted)}"}

    def put_object(self, *, Bucket, Key, Body, ContentType, Metadata):
        assert Bucket == BUCKET and Metadata["sha256"] == hashlib.sha256(Body).hexdigest()
        self.puts.append(Key)
        self.objects[Key] = {"Metadata": Metadata, "VersionId": f"v{len(self.puts)}"}
        return {"VersionId": f"v{len(self.puts)}"}


def session(arn, s3):
    clients = {"sts": SimpleNamespace(get_caller_identity=lambda: {"Arn": arn}), "s3": s3}
    return SimpleNamespace(client=lambda name, **_: clients[name])


def test_publish_puts_every_document_under_docs_and_records_the_pinned_set(harness, data):
    s3 = FakeS3()
    receipt = tool.publish(session=session(LIVE_CHECK, s3), environment="np", harness=harness, data=data)
    manifest = json.loads((data / "manifest.json").read_text())
    keys = sorted(item["key"] for item in manifest["documents"])
    manifest_sha = hashlib.sha256((data / "manifest.json").read_bytes()).hexdigest()
    assert s3.puts == [*keys, f"docs-manifests/{manifest_sha}.json"] and all(key.startswith("docs/") for key in keys)
    record = json.loads((harness / "build/live/np/live-state.json").read_text())["source_documents"][f"{BUCKET}/docs/"]
    assert record["manifest_sha256"] == manifest_sha and set(record["documents"]) == set(keys)
    assert {pin["sha256"] for pin in record["documents"].values()} == {item["sha256"] for item in manifest["documents"]}
    assert receipt["documents"] == 10
    tool.publish(session=session(LIVE_CHECK, s3), environment="np", harness=harness, data=data)
    assert len(s3.puts) == 11  # a second run puts nothing: every stored sha256 matches


def test_publish_refuses_admin_a_changed_document_an_unlisted_file_or_a_stale_key(harness, data):
    with pytest.raises(tool.PublishError, match="aigp-np-live-check"):
        tool.publish(session=session("arn:aws:sts::1:assumed-role/Admin/me", FakeS3()), environment="np",
                     harness=harness, data=data)
    s3 = FakeS3(extra=["docs/retired.md"])
    with pytest.raises(tool.PublishError, match="retired.md"):
        tool.publish(session=session(LIVE_CHECK, s3), environment="np", harness=harness, data=data)
    assert s3.puts == []
    (data / "docs" / "notes.md").write_text("not in the manifest")
    with pytest.raises(tool.PublishError, match="notes.md"):
        tool.documents(data)
    (data / "docs" / "notes.md").unlink()
    (data / "docs" / "support.md").write_text("changed")
    with pytest.raises(tool.PublishError, match="differs from the manifest"):
        tool.documents(data)


def test_a_removed_document_is_deleted_only_when_asked_only_under_docs_and_after_every_put(harness, data):
    s3 = FakeS3(extra=["docs/retired.md", "docs-manifests/old.json"])
    with pytest.raises(tool.PublishError, match="--delete-removed"):
        tool.publish(session=session(LIVE_CHECK, s3), environment="np", harness=harness, data=data)
    assert s3.puts == [] and s3.deleted == []
    receipt = tool.publish(session=session(LIVE_CHECK, s3), environment="np", harness=harness, data=data,
                           delete_removed_documents=True)
    assert s3.deleted == ["docs/retired.md"] and "docs-manifests/old.json" in s3.objects  # manifests never deleted
    assert receipt["removed"] == [{"key": "docs/retired.md", "delete_marker_version_id": "marker-1"}]
    assert len(s3.puts) == 11  # the listed documents and the manifest were put before the delete
    with pytest.raises(tool.PublishError, match="outside docs/"):
        tool.delete_removed(s3, BUCKET, ["docs-manifests/old.json"])
    s3.objects["docs/unversioned.md"] = {"Metadata": {}, "VersionId": "null"}
    with pytest.raises(tool.PublishError, match="no version id"):
        tool.delete_removed(s3, BUCKET, ["docs/unversioned.md"])
    assert s3.deleted == ["docs/retired.md"]


def test_publish_refuses_a_register_without_source_document_records(harness, data):
    path = harness / "apps/console/infra/tools/live_state.py"
    path.write_text(path.read_text().replace("SourceDocumentsRecord", "OtherRecord"))
    s3 = FakeS3()
    with pytest.raises(tool.PublishError, match="source_documents"):
        tool.publish(session=session(LIVE_CHECK, s3), environment="np", harness=harness, data=data)
    assert s3.puts == []


def test_every_manifest_key_is_under_the_prefix_the_aigp_data_source_reads():
    template = (Path(__file__).parents[1] / "kit/aigp/use-case-dedicated-services.yaml").read_text()
    assert f"InclusionPrefixes: [{tool.PREFIX}]" in template
    assert not tool.MANIFEST_PREFIX.startswith(tool.PREFIX)
    tool.documents()  # the committed data passes every check
