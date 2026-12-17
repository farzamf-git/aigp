"""Provider-neutral errors for AWS cost-management adapters."""


class AWSFinOpsAdapterError(RuntimeError):
    """An AWS adapter failed with an operation and actionable provider code."""

    def __init__(self, operation: str, code: str, message: str) -> None:
        super().__init__(f"{operation} failed ({code}): {message}")
        self.operation = operation
        self.code = code


def provider_error(operation: str, error: BaseException) -> AWSFinOpsAdapterError:
    """Translate a botocore-shaped exception without importing botocore eagerly."""

    response = getattr(error, "response", None)
    details = response.get("Error", {}) if isinstance(response, dict) else {}
    code = str(details.get("Code") or type(error).__name__)
    message = str(details.get("Message") or error)
    return AWSFinOpsAdapterError(operation, code, message)
