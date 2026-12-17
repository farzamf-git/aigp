"""AWS provider adapters for hosted AIGP Console deployments."""

from aigp_console_api.providers.aws.state import dynamo_console_state

__all__ = ["dynamo_console_state"]
