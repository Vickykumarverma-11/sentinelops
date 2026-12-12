"""Errors raised while planning observable log specs (M8.2)."""


class LogPlanningError(Exception):
    """Raised when log specs cannot be planned from the given observable inputs.

    Planning rejects unsupported or inconsistent inputs; it never clamps or
    silently adjusts a rate, a count or a timestamp.
    """
