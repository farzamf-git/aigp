import importlib.util
import sys
from pathlib import Path

from apps.console.api.tests.aws_shapes import shaped

ROOT = Path(__file__).resolve().parents[4]
spec = importlib.util.spec_from_file_location("host_publish", ROOT / "apps/console/infra/tools/host.py")
host = importlib.util.module_from_spec(spec)
sys.modules["host_publish"] = host
spec.loader.exec_module(host)


class NotFound(Exception):
    pass


@shaped("ssm")
class FakeSsm:
    class exceptions:
        ParameterNotFound = NotFound

    def __init__(self, existing):
        self.values = dict(existing)

    def put_parameter(self, *, Name, Value, Type, Overwrite):
        assert Value, "SSM refuses empty values"
        self.values[Name] = Value

    def delete_parameter(self, *, Name):
        if Name not in self.values:
            raise NotFound(Name)
        del self.values[Name]


def test_empty_outputs_publish_no_parameter():
    hosting = object.__new__(host.Hosting) if hasattr(host, "Hosting") else None
    target = hosting or object.__new__(next(v for v in vars(host).values()
                                            if isinstance(v, type) and hasattr(v, "publish_outputs")))
    target.stack_outputs = lambda name: {"GatewayArn": "", "PolicyEngineArn": "arn:engine", "Stale": ""}
    ssm = FakeSsm({})
    type(target).publish_outputs(target, ssm, {"ssm_prefix": "/aigp/np/"}, "s")
    assert ssm.values == {"/aigp/np/s/PolicyEngineArn": "arn:engine"}
