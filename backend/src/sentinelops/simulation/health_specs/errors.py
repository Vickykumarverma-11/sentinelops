"""Errors raised while planning observable health-check specs (M8.3)."""


class HealthPlanningError(Exception):
    """Raised when health-check specs cannot be planned from the observable inputs.

    Planning rejects unsupported or inconsistent inputs, including partial cache
    outages (health semantics for them are deferred). It never clamps or
    invents a status.
    """
