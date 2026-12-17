"""Diagnostic-tool errors (AI_INVESTIGATOR.md §5.3, §7.3).

Two kinds of failure are kept apart because the investigator treats them
differently:

- ``DiagnosticInputError``: the request is well-formed but not valid for *this*
  incident and topology (wrong incident, unknown service, time range outside
  the window, metric not reported by the service). §5.3 records such a call as
  a rejected trace step that counts against the budget.
- Any other ``DiagnosticError`` (``TopologyMismatchError``): the context handed
  to the tool is inconsistent. That is a programming error, not a model error.

Malformed requests (wrong types, extra fields, bad pagination, an end before a
start, unknown metric names) never reach a tool: the request models reject them
with a Pydantic ``ValidationError``. Passing anything but the allow-listed
context types raises ``TypeError`` (DOMAIN_MODEL.md §6.2, T8).

Messages name only identifiers the caller already supplied or can see in the
incident; they never carry evidence content.
"""

from sentinelops.domain.errors import DomainError


class DiagnosticError(DomainError):
    """Base class for diagnostic-tool failures."""


class DiagnosticInputError(DiagnosticError):
    """The request is valid in shape but not for this incident and topology."""


class IncidentMismatchError(DiagnosticInputError):
    """The request names a different incident than the evidence store holds."""

    def __init__(self, requested: str, actual: str) -> None:
        self.requested = requested
        self.actual = actual
        super().__init__(f"Request is for incident {requested}, but the store holds {actual}")


class UnknownServiceError(DiagnosticInputError):
    """The requested service is not part of the topology."""

    def __init__(self, service_id: str) -> None:
        self.service_id = service_id
        super().__init__(f"Service does not exist in topology: {service_id}")


class TimeRangeOutsideWindowError(DiagnosticInputError):
    """The requested time range is not inside the incident window."""

    def __init__(self, message: str) -> None:
        super().__init__(message)


class MetricNotApplicableError(DiagnosticInputError):
    """A requested metric is not one the service reports (ADR-013 D10, D17)."""

    def __init__(self, service_id: str, metric_names: tuple[str, ...]) -> None:
        self.service_id = service_id
        self.metric_names = metric_names
        super().__init__(f"Metrics not reported by service '{service_id}': {list(metric_names)}")


class TopologyMismatchError(DiagnosticError):
    """The topology does not describe the services the evidence store refers to."""
