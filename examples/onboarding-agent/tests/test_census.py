"""R2, R3 and R11: no direct Bedrock or KB client, no literal model ID, at most 300 lines of agent source."""

import ast
import re
from pathlib import Path

SOURCE = sorted((Path(__file__).parents[1] / "src/onboarding_agent").glob("*.py"))
DIRECT = {"bedrock-runtime", "bedrock-agent-runtime", "bedrock"}
MODEL_ID = re.compile(r"\b(?:[a-z]{2}\.)?(?:anthropic|amazon|meta|mistral|cohere|ai21)\.[a-z0-9-]+")


def test_agent_code_has_no_direct_model_or_knowledge_base_client():
    for path in SOURCE:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) in {
                    "client", "resource"}:
                names = {arg.value for arg in node.args if isinstance(arg, ast.Constant)}
                assert not names & DIRECT, f"{path.name}:{node.lineno} builds a direct {names & DIRECT} client"


def test_agent_code_has_no_literal_model_id():
    for path in SOURCE:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                assert not MODEL_ID.search(node.value), f"{path.name}:{node.lineno} has a literal model ID"


def test_census_patterns_catch_what_they_guard():
    assert MODEL_ID.search("us.anthropic.claude-haiku-5-5") and MODEL_ID.search("amazon.titan-embed-text-v2:0")
    tree = ast.parse('boto3.client("bedrock-runtime")')
    assert any(isinstance(node, ast.Call) for node in ast.walk(tree))


def test_agent_source_is_300_lines_or_fewer():
    assert sum(len(path.read_text(encoding="utf-8").splitlines()) for path in SOURCE) <= 300
