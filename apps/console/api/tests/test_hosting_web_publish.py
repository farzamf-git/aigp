"""T1.7: a Console UI change publishes as content (host.py web), with a receipt, a register record and a rollback."""

import importlib.util
import io
import json
import sys
import types
from pathlib import Path

import pytest

from apps.console.api.tests.aws_shapes import shaped

ROOT = Path(__file__).resolve().parents[4]
TOOLS = ROOT / "apps/console/infra/tools"


def load(name):
    spec = importlib.util.spec_from_file_location(f"web_publish_{name}", TOOLS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


host, build_bundle, live_state = load("host"), load("build_bundle"), load("live_state")


@shaped("s3")
class FakeS3:
    def __init__(self):
        self.objects, self.order = {}, []

    def put_object(self, *, Bucket, Key, Body, **_):
        self.objects[Key] = Body
        self.order.append(Key)

    def get_object(self, *, Bucket, Key):
        return {"Body": io.BytesIO(self.objects[Key])}


@shaped("cloudfront")
class FakeCloudFront:
    def __init__(self):
        self.paths = []

    def create_invalidation(self, *, DistributionId, InvalidationBatch):
        self.paths.append(InvalidationBatch["Paths"]["Items"])
        return {"Invalidation": {"Id": f"I{len(self.paths)}"}}


@pytest.fixture
def hosting(tmp_path, monkeypatch):
    bundle = tmp_path / "bundle"
    (bundle / "web/assets").mkdir(parents=True)
    (bundle / "runtime-config.json").write_text("{}")
    target = object.__new__(host.Hosting)
    target.bundle, target.s3, target.cloudfront = bundle, FakeS3(), FakeCloudFront()
    target.session = types.SimpleNamespace(client=lambda name: target.cloudfront)
    target.outputs = lambda: {"ConsoleWebBucketName": "web-bucket", "ConsoleDistributionId": "D1",
                              "ConsoleUrl": "https://console.example"}
    register = live_state.Register(tmp_path / "live-state.json", "np")
    target.web_register = lambda: register
    target.gaps = []
    tools = {"build_bundle": types.SimpleNamespace(web_contract_gaps=lambda: target.gaps), "live_state": live_state}
    monkeypatch.setattr(host, "sibling_tool", tools.__getitem__)

    def build(label):  # one web-only build: a hashed asset and the index.html that loads it
        (bundle / f"web/assets/{label}.js").write_text(label)
        (bundle / "web/index.html").write_text(f"<script src=/assets/{label}.js></script>")
        assets = {path.relative_to(bundle / "web").as_posix(): host.sha(path)
                  for path in (bundle / "web").rglob("*") if path.is_file()}
        target.check_bundle = lambda: {"source_revision": "a" * 40, "web_assets": assets}
        return host.web_release_digest(assets)

    target.build = build
    return target


def receipt(hosting):
    return json.loads((hosting.bundle / "web-publish-receipt.json").read_text())


def test_web_publishes_content_with_index_last_and_records_the_digest(hosting):
    first = hosting.build("one")
    hosting.web()
    assert hosting.s3.order[-1] == "index.html"
    assert f"releases/{first}/index.html" in hosting.s3.order
    assert hosting.s3.order.index("assets/one.js") < hosting.s3.order.index(f"releases/{first}/index.html")
    assert "/index.html" in hosting.cloudfront.paths[-1]
    assert hosting.web_record().digest == first
    second = hosting.build("two")
    hosting.web()
    assert receipt(hosting)["previous_digest"] == first and receipt(hosting)["digest"] == second
    assert receipt(hosting)["register_updated"] is True


def test_republishing_the_served_build_keeps_its_rollback_target(hosting):
    first = hosting.build("one")
    hosting.web()
    hosting.build("two")
    hosting.web()
    hosting.web()
    assert hosting.web_record().previous_digest == first


def test_rollback_serves_the_previous_index_again(hosting):
    first = hosting.build("one")
    hosting.web()
    old_index = hosting.s3.objects["index.html"]
    second = hosting.build("two")
    hosting.web()
    hosting.web_rollback()
    assert hosting.s3.objects["index.html"] == old_index
    assert hosting.web_record().digest == first and hosting.web_record().previous_digest == second
    assert receipt(hosting)["operation"] == "web-rollback"
    assert len(hosting.cloudfront.paths) == 3


def test_rollback_refuses_without_a_previous_release(hosting):
    hosting.build("one")
    hosting.web()
    with pytest.raises(ValueError, match="no previous web release"):
        hosting.web_rollback()


def test_rollback_refuses_a_release_copy_that_changed(hosting):
    first = hosting.build("one")
    hosting.web()
    hosting.build("two")
    hosting.web()
    hosting.s3.objects[f"releases/{first}/index.html"] = b"tampered"
    before = hosting.s3.objects["index.html"]
    with pytest.raises(ValueError, match="differs from the recorded digest"):
        hosting.web_rollback()
    assert hosting.s3.objects["index.html"] == before


def test_web_refuses_screens_the_api_does_not_serve_before_any_upload(hosting):
    hosting.build("one")
    hosting.gaps = ["apps/console/web/src/x.ts calls /v1/missing"]
    with pytest.raises(ValueError, match="/v1/missing"):
        hosting.web()
    assert not hosting.s3.order


def test_web_refuses_a_bundle_whose_backend_changed(hosting):
    def stale():
        raise host.StaleBundle("console-lambda: apps/console/api/x.py changed")

    hosting.check_bundle = stale
    with pytest.raises(host.StaleBundle):
        hosting.web()
    assert not hosting.s3.order


def test_contract_check_names_a_route_the_api_lacks(tmp_path):
    web = tmp_path / "apps/console/web/src"
    web.mkdir(parents=True)
    (web / "screen.tsx").write_text('api(`/v1/things/${encodeURIComponent(ref)}/parts?${query}`); api("/v1/gone/x");')
    (web / "screen.test.tsx").write_text('api("/v1/only/in/a/test");')
    gaps = build_bundle.web_contract_gaps(tmp_path, {"paths": {"/v1/things/{thing_ref}/parts": {}}})
    assert any("/v1/gone/x" in gap for gap in gaps)
    assert not any("things" in gap or "test" in gap for gap in gaps)


def test_the_current_screens_match_the_api_contract():
    assert not build_bundle.web_contract_gaps()


def test_web_refuses_an_invalidation_answer_without_an_id(hosting):
    hosting.build("one")
    hosting.cloudfront.create_invalidation = lambda **_: None
    with pytest.raises(ValueError, match="without an invalidation Id"):
        hosting.web()
    assert not (hosting.bundle / "web-publish-receipt.json").exists()
