"""Root cause of an incident (DOMAIN_MODEL.md §5.4, ADR-005).

``RootCause`` is a frozen ``(category, component_id)`` value object, used both
for ground truth and for an investigator's claim (ADR-005). The categories are
closed and name a mechanism, never a symptom; there is no ``unknown`` or
``abstain`` member (abstention is an investigation outcome, §5.8).

``validate_root_cause_component`` checks a root cause against a topology using
the §5.4 table, written literally in ``_KIND_BY_CATEGORY`` and
``_SERVICE_BY_CATEGORY``:

| Category                         | Permitted component        |
|----------------------------------|----------------------------|
| ``database_connection_exhaustion`` | a service of kind ``database``    |
| ``redis_outage``                 | a service of kind ``cache``       |
| ``payment_service_failure``      | the service ``payment-service``   |
| ``application_latency_regression`` | a service of kind ``application`` |

The values equal the simulation's ``FaultCategory`` (a test enforces it); the
domain cannot import that enum (DOMAIN_MODEL.md §2.2), so it is declared here.
"""

from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Strict

from sentinelops.domain.enums import ServiceKind
from sentinelops.domain.errors import (
    IncompatibleRootCauseComponentError,
    UnknownRootCauseComponentError,
)
from sentinelops.domain.identifiers import ServiceId
from sentinelops.domain.topology import ServiceTopology


class RootCauseCategory(StrEnum):
    DATABASE_CONNECTION_EXHAUSTION = "database_connection_exhaustion"
    REDIS_OUTAGE = "redis_outage"
    APPLICATION_LATENCY_REGRESSION = "application_latency_regression"
    PAYMENT_SERVICE_FAILURE = "payment_service_failure"


class RootCause(BaseModel):
    """Immutable root cause: a category and the component it names."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    # Strict(): lax mode would accept a plain string, bytes or another enum with
    # the same value (e.g. the simulation's FaultCategory) and convert it.
    # JSON input still accepts the string value.
    category: Annotated[RootCauseCategory, Strict()]
    component_id: ServiceId


# DOMAIN_MODEL.md §5.4: categories whose component is any service of one kind.
_KIND_BY_CATEGORY: dict[RootCauseCategory, ServiceKind] = {
    RootCauseCategory.DATABASE_CONNECTION_EXHAUSTION: ServiceKind.DATABASE,
    RootCauseCategory.REDIS_OUTAGE: ServiceKind.CACHE,
    RootCauseCategory.APPLICATION_LATENCY_REGRESSION: ServiceKind.APPLICATION,
}

# DOMAIN_MODEL.md §5.4: categories whose component is one named service.
_SERVICE_BY_CATEGORY: dict[RootCauseCategory, str] = {
    RootCauseCategory.PAYMENT_SERVICE_FAILURE: "payment-service",
}


def validate_root_cause_component(root_cause: RootCause, topology: ServiceTopology) -> None:
    """Check that ``root_cause`` names a topology component its category permits.

    Raises ``TypeError`` if ``root_cause`` is not a ``RootCause`` or
    ``topology`` not a ``ServiceTopology``, and otherwise a
    ``RootCauseTopologyError`` subclass (a ``DomainError``), checked in order:

    - ``UnknownRootCauseComponentError``: ``component_id`` is not in the topology.
    - ``IncompatibleRootCauseComponentError``: the component is not the one the
      category permits (§5.4): wrong service kind, or, for
      ``payment_service_failure``, not ``payment-service``.
    """

    if not isinstance(root_cause, RootCause):
        raise TypeError(f"root_cause must be a RootCause, got {type(root_cause).__name__}")

    if not isinstance(topology, ServiceTopology):
        raise TypeError(f"topology must be a ServiceTopology, got {type(topology).__name__}")

    service = next((s for s in topology.services if s.id == root_cause.component_id), None)

    if service is None:
        raise UnknownRootCauseComponentError(root_cause.category, root_cause.component_id)

    category = root_cause.category

    if category in _SERVICE_BY_CATEGORY:
        if service.id != _SERVICE_BY_CATEGORY[category]:
            raise IncompatibleRootCauseComponentError(
                category,
                service.id,
                f"must be '{_SERVICE_BY_CATEGORY[category]}'",
            )
        return

    if service.kind is not _KIND_BY_CATEGORY[category]:
        raise IncompatibleRootCauseComponentError(
            category,
            service.id,
            f"must be a service of kind '{_KIND_BY_CATEGORY[category].value}', "
            f"not '{service.kind.value}'",
        )
