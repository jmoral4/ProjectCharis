class StoreError(Exception):
    """An actionable error safe to display without private diagnostics."""


class CapacityExceeded(StoreError):
    """Normal writes would consume storage reserved for recovery."""
