"""Exact AgentCore Gateway Cedar action rendering."""


def gateway_http_action(
    target_name: str,
    *,
    method: str,
    path: str,
) -> str:
    """Return the exact Cedar action for a path-based Gateway target."""

    if not target_name or '"' in target_name:
        raise ValueError("target_name must be a non-empty safe Gateway target name")
    normalized_method = method.strip().upper()
    if not normalized_method or not normalized_method.isalpha():
        raise ValueError("method must contain only alphabetic characters")
    normalized_path = path.strip()
    if not normalized_path.startswith("/") or '"' in normalized_path:
        raise ValueError("path must be an absolute safe Gateway target path")
    return f"{target_name}___{normalized_method}:{normalized_path}"


def gateway_runtime_action(
    target_name: str,
    *,
    method: str = "POST",
    path: str = "/invocations",
) -> str:
    """Return the exact Cedar action for an AgentCore Runtime target."""

    return gateway_http_action(target_name, method=method, path=path)
