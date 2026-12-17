from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_runtime_does_not_import_console() -> None:
    runtime = ROOT / "sdk" / "runtime" / "src"
    for path in runtime.rglob("*.py"):
        assert "aigp_console_api" not in path.read_text()


def test_web_does_not_import_aws_sdk() -> None:
    web = ROOT / "apps" / "console" / "web"
    if not web.exists():
        return
    forbidden = ("@aws-sdk/", "aws-sdk", "boto3", "botocore")
    for path in web.rglob("*"):
        if any(
            part in {"node_modules", "dist", "test-results", "playwright-report"}
            for part in path.parts
        ):
            continue
        if path.is_file() and path.suffix in {".ts", ".tsx", ".js", ".jsx", ".json"}:
            text = path.read_text()
            assert not any(item in text for item in forbidden)


def test_console_is_consumer_neutral() -> None:
    console = ROOT / "apps" / "console"
    forbidden = (
        "mort" + "gage",
        "loan application",
        "borrower",
        "underwriting",
    )
    for path in console.rglob("*"):
        if any(
            part in {"node_modules", "dist", "test-results", "playwright-report", "__pycache__"}
            for part in path.parts
        ):
            continue
        if path.is_file() and path.suffix in {".py", ".ts", ".tsx", ".md", ".yaml", ".json"}:
            text = path.read_text().lower()
            assert not any(item in text for item in forbidden)
