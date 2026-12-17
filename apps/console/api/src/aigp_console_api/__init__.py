"""AIGP Console composition API."""

__all__ = ["create_app"]


def __getattr__(name):
    # Keep identity-provider triggers lightweight; loading a provider module must
    # not initialize the web application or its environment-owned projections.
    if name == "create_app":
        from aigp_console_api.main import create_app
        return create_app
    raise AttributeError(name)
