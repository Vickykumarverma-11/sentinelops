"""Cross-object validation for evidence against the service topology."""

from sentinelops.domain.enums import HealthCheckType, ServiceKind
from sentinelops.domain.errors import (
    InvalidDependencyCheckCallerError,
    UnknownDependencyEdgeError,
    UnknownHealthCheckServiceError,
)
from sentinelops.domain.health_check import HealthCheckResult
from sentinelops.domain.topology import ServiceTopology


def validate_health_check_topology(
    result: HealthCheckResult,
    topology: ServiceTopology,
) -> None:
    """Validate service membership, caller kind and dependency edge.

    Raises a ``HealthCheckTopologyError`` subclass (a ``DomainError``) on the
    first violation, checked in this order:

    - ``UnknownHealthCheckServiceError``: ``service_id`` is not in the topology.
    - ``InvalidDependencyCheckCallerError``: a non-application service
      performed a dependency check.
    - ``UnknownDependencyEdgeError``: ``service_id -> target_service_id`` is
      not an edge of the topology.
    """

    service_by_id = {service.id: service for service in topology.services}

    caller = service_by_id.get(result.service_id)

    if caller is None:
        raise UnknownHealthCheckServiceError(result.service_id, result.target_service_id)

    if result.check_type != HealthCheckType.DEPENDENCY:
        return

    if caller.kind != ServiceKind.APPLICATION:
        raise InvalidDependencyCheckCallerError(result.service_id, result.target_service_id)

    dependencies = topology.dependencies_of(result.service_id)

    valid_targets = {dependency.target_id for dependency in dependencies}

    if result.target_service_id not in valid_targets:
        raise UnknownDependencyEdgeError(result.service_id, result.target_service_id)
