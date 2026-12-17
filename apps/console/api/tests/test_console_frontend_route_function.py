"""Execute the deployed route-function source without any provider request."""
import json
import subprocess
from pathlib import Path

import pytest
import yaml

TEMPLATE = Path(__file__).resolve().parents[2] / "infra/templates/console.yaml"
CODE = yaml.load(TEMPLATE.read_text(), Loader=yaml.BaseLoader)["Resources"][
    "ConsoleRouteFunction"
]["Properties"]["FunctionCode"]


def route(uri):
    request = {
        "uri": uri,
        "method": "GET",
        "querystring": {"code": {"value": "offline-code"}, "state": {"value": "offline-state"}},
        "headers": {"accept": {"value": "text/html"}},
        "cookies": {},
    }
    script = (
        "const vm = require('node:vm'); const source = JSON.parse(process.argv[1]); "
        "const request = JSON.parse(process.argv[2]); "
        "const result = vm.runInNewContext(source + '\\nhandler(event)', {event: {request}}); "
        "process.stdout.write(JSON.stringify(result));"
    )
    result = subprocess.run(
        ["node", "-e", script, json.dumps(CODE), json.dumps(request)],
        check=True, capture_output=True, text=True, timeout=10,
    )
    return request, json.loads(result.stdout)


@pytest.mark.parametrize("uri", ["/authenticate", "/authenticate/"])
def test_both_callback_spellings_return_index_and_preserve_the_callback_request(uri):
    before, after = route(uri)
    assert after == {**before, "uri": "/index.html"}


@pytest.mark.parametrize("uri", [
    "/v1/identity/discovery", "/v1/missing", "/assets/a.js", "/assets/missing.js", "/runtime-config.json",
    "/favicon.ico",
])
def test_files_and_api_errors_remain_with_their_original_origin(uri):
    before, after = route(uri)
    assert after == before


# Any path whose last segment has no '.' is the app shell, so new screens need no stack update.
@pytest.mark.parametrize("uri", [
    "/", "/dashboard", "/dashboard/", "/hitl", "/hitl/", "/controller/universal", "/build/onboard",
    "/build/onboard/", "/admin/users", "/missing-page", "/authenticate/child",
])
def test_extensionless_frontend_paths_return_index_and_preserve_the_request(uri):
    before, after = route(uri)
    assert after == {**before, "uri": "/index.html"}
