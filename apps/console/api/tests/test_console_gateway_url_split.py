"""AWS::LanguageExtensions resolves Fn::Select before conditions, so the Gateway URL split must work when empty."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
SUFFIX = "//none.none.none.none"


def gateway_parts(url: str) -> tuple[str, str]:
    host = (url + SUFFIX).split("//")[1].split(".")
    return host[0], host[3]


def test_template_uses_the_split_safe_suffix():
    # The Gateway policy's resource is in the Console API role's grants file (rendered at plan time, T3.1).
    text = (ROOT / "apps/console/infra/iam-catalog/grants/console.ConsoleApiRole.yaml").read_text()
    assert text.count('!Sub "${AigpAgentsGatewayUrl}' + SUFFIX + '"') == 2
    assert '!Split ["//", !Ref AigpAgentsGatewayUrl]' not in text


def test_split_gives_the_gateway_id_and_region_and_survives_an_empty_url():
    url = "https://aigp-np-gw-abc123.gateway.bedrock-agentcore.us-west-2.amazonaws.com/mcp"
    assert gateway_parts(url) == ("aigp-np-gw-abc123", "us-west-2")
    assert gateway_parts("") == ("none", "none")
