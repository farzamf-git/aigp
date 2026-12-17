"""G13: agents propose, deterministic checks gate. No agent result reaches an allow branch."""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AGENTS = "aigp_console_api.aigp_agents"
# Only these modules may import the agents: adapters that return a proposal, never a decision
# (the Assistant, X-6; the Build Review and IAM Review routes, BLD-4), and the bundle builder, which only generates the
# assistant's docs pack (aigp_agents.knowledge) into the Lambda package.
IMPORTERS = {"apps/console/api/src/aigp_console_api/assistant.py",
             "apps/console/api/src/aigp_console_api/build_review_routes.py",
             "apps/console/infra/tools/build_bundle.py"}
SKIP = {".venv", "node_modules", "__pycache__", "build", "dist"}


def sources():
    for base in ("apps", "sdk", "blueprints", "tools", "scripts", "infra"):
        for path in (ROOT / base).rglob("*.py"):
            relative = path.relative_to(ROOT)
            if not SKIP & set(relative.parts) and "tests" not in relative.parts:
                yield relative.as_posix(), ast.parse(path.read_text(encoding="utf-8"))


def imported(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            yield module
            yield from (f"{module}.{alias.name}" for alias in node.names)


def test_only_the_assistant_adapter_imports_the_agents():
    offenders = sorted(path for path, tree in sources()
                       if "/aigp_agents/" not in path and path not in IMPORTERS
                       and any(name == AGENTS or name.startswith(AGENTS + ".") for name in imported(tree)))
    assert offenders == []


def test_no_function_taking_a_proposal_returns_an_allow_decision():
    # Only the agents package and its allowlisted importers can see `Proposal` (test above).
    offenders = []
    for path, tree in sources():
        if "/aigp_agents/" not in path and path not in IMPORTERS:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            arguments = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
            takes = any(arg.annotation is not None and ast.unparse(arg.annotation).split(".")[-1] == "Proposal"
                        for arg in arguments)
            returns = ast.unparse(node.returns) if node.returns is not None else ""
            if takes and (returns == "bool" or any(word in returns for word in ("Decision", "Allow", "Verdict"))):
                offenders.append(f"{path}:{node.name}")
    assert offenders == []
