from .base import LinkedInAdapter, LinkedInError  # noqa: F401


def make_adapter(cfg: dict, conn, clock):
    """Pick the LinkedIn adapter from config.yaml (linkedin.adapter)."""
    kind = cfg["linkedin"]["adapter"]
    if kind == "mock":
        from .mock import MockLinkedIn
        return MockLinkedIn(cfg["storage"]["mock_state_path"], clock)
    if kind == "unipile":
        from .unipile import UnipileLinkedIn
        return UnipileLinkedIn(cfg, conn, clock)
    raise ValueError(f"unknown adapter {kind}")
