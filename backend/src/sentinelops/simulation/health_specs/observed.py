"""Plan health checks from observed metric values (S11, ADR-019).

The category-neutral health planner used by the database exhaustion, latency
regression and payment failure scenarios. Like ``planner.plan_cache_outage_health_checks``
(which keeps serving the redis outage unchanged), its inputs are observable
only: the metric effects, the healthy baseline, the topology, the window and
the sampling interval, plus a named ``HealthProfile``. It never sees the
scenario, the category, the fault or the hidden propagation record. Every
status is derived from values an observer could read in the metric
snapshots at that time (the active effect, else the baseline):

| Check | Status |
|---|---|
| liveness, every service | ``healthy``: no scenario on this path stops a process |
| readiness, database | ``database_readiness(db_connection_utilisation)`` (§3.4) |
| readiness, other services | ``healthy``: readiness covers only own resources (§5.7) |
| dependency → database | ``unhealthy`` when the target's utilisation ≥ 1.0, else ``healthy`` |
| dependency → cache | ``unhealthy`` when the caller's ``cache_connection_errors_per_s`` > 0 |
| dependency → application | see below |

For a dependency on an application: the target's ``error_rate`` ≥
``unhealthy_error_rate`` → ``unhealthy``; ≥ ``degraded_error_rate``, or the
target's p99 ≥ ``degraded_p99_multiplier`` × its baseline p99 → ``degraded``;
else ``healthy``.

The application thresholds are DOMAIN_MODEL §3.3's caller health
classification, held by the named profile ``health-profile-v1``, not by code.
Cadence and identity are as in M8.3 (one round per sampling time; for a
dependency check ``service_id`` is the caller). ``response_time_ms`` and
``detail`` stay ``None``.
"""

from datetime import datetime, timedelta
from typing import Annotated, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    Strict,
    StringConstraints,
    TypeAdapter,
    model_validator,
)

from sentinelops.domain.datetimes import UtcDatetime
from sentinelops.domain.enums import HealthCheckType, HealthStatus, ServiceKind
from sentinelops.domain.identifiers import MAX_EVIDENCE_SEQUENCE, IncidentId
from sentinelops.domain.incident import MAX_INCIDENT_WINDOW
from sentinelops.domain.metric_name import MetricName
from sentinelops.domain.topology import ServiceTopology
from sentinelops.simulation.health.generator import HealthCheckSpec
from sentinelops.simulation.health_specs.errors import HealthPlanningError
from sentinelops.simulation.health_specs.planner import database_readiness
from sentinelops.simulation.metrics.baseline import HealthyBaseline
from sentinelops.simulation.metrics.effects import MetricEffect, validate_metric_effects
from sentinelops.simulation.metrics.generator import sampling_timestamps

_INCIDENT_ID_ADAPTER: TypeAdapter[str] = TypeAdapter(IncidentId)
_UTC_DATETIME_ADAPTER: TypeAdapter[datetime] = TypeAdapter(UtcDatetime)

_Share = Annotated[float, Strict(), Field(gt=0.0, le=1.0)]


class HealthProfile(BaseModel):
    """Named thresholds for classifying an application dependency (DOMAIN_MODEL §3.3)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: Annotated[
        str,
        Strict(),
        StringConstraints(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9-]*$"),
    ]
    unhealthy_error_rate: _Share
    degraded_error_rate: _Share
    degraded_p99_multiplier: Annotated[float, Strict(), Field(gt=1.0)]

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.degraded_error_rate >= self.unhealthy_error_rate:
            raise ValueError("degraded_error_rate must be below unhealthy_error_rate")
        return self


# health-profile-v1: the §3.3 classification thresholds. Designed values.
HEALTH_PROFILE_V1 = HealthProfile(
    name="health-profile-v1",
    unhealthy_error_rate=0.50,
    degraded_error_rate=0.05,
    degraded_p99_multiplier=2.0,
)


def _value_at(
    service_id: str,
    name: MetricName,
    timestamp: datetime,
    effects: tuple[MetricEffect, ...],
    baseline: HealthyBaseline,
) -> float:
    for effect in effects:
        if (
            effect.service_id == service_id
            and effect.metric_name is name
            and effect.is_active_at(timestamp)
        ):
            return effect.value
    try:
        return baseline.metrics_for(service_id)[name]
    except KeyError:
        raise HealthPlanningError(
            f"healthy baseline '{baseline.profile}' has no '{name.value}' for '{service_id}'"
        ) from None


def _application_status(
    target: str,
    timestamp: datetime,
    effects: tuple[MetricEffect, ...],
    baseline: HealthyBaseline,
    profile: HealthProfile,
) -> HealthStatus:
    error_rate = _value_at(target, MetricName.ERROR_RATE, timestamp, effects, baseline)
    p99 = _value_at(target, MetricName.LATENCY_P99_MS, timestamp, effects, baseline)
    healthy_p99 = baseline.metrics_for(target)[MetricName.LATENCY_P99_MS]

    if error_rate >= profile.unhealthy_error_rate:
        return HealthStatus.UNHEALTHY
    if error_rate >= profile.degraded_error_rate or p99 >= (
        profile.degraded_p99_multiplier * healthy_p99
    ):
        return HealthStatus.DEGRADED
    return HealthStatus.HEALTHY


def plan_observed_health_checks(
    *,
    incident_id: str,
    window_start: datetime,
    window_end: datetime,
    topology: ServiceTopology,
    baseline: HealthyBaseline,
    effects: tuple[MetricEffect, ...],
    sampling_interval: timedelta,
    profile: HealthProfile = HEALTH_PROFILE_V1,
) -> tuple[HealthCheckSpec, ...]:
    """One round of checks at every metric sampling time; see the module docstring.

    Raises ``TypeError`` for wrong argument types and ``HealthPlanningError``
    for an effect on an unknown service, a missing baseline value, a dependency
    from a non-application service or a check count above
    ``MAX_EVIDENCE_SEQUENCE``.
    """

    _INCIDENT_ID_ADAPTER.validate_python(incident_id)
    if not isinstance(topology, ServiceTopology):
        raise TypeError("topology must be a ServiceTopology")
    if not isinstance(baseline, HealthyBaseline):
        raise TypeError("baseline must be a HealthyBaseline")
    if not isinstance(profile, HealthProfile):
        raise TypeError("profile must be a HealthProfile")

    start = _UTC_DATETIME_ADAPTER.validate_python(window_start)
    end = _UTC_DATETIME_ADAPTER.validate_python(window_end)
    if start >= end or end - start > MAX_INCIDENT_WINDOW:
        raise HealthPlanningError("invalid incident window")
    timestamps = sampling_timestamps(start, end, sampling_interval)
    validate_metric_effects(effects)

    kinds = {service.id: service.kind for service in topology.services}
    for effect in effects:
        if effect.service_id not in kinds:
            raise HealthPlanningError(f"effect names unknown service '{effect.service_id}'")
    for dependency in topology.dependencies:
        if kinds[dependency.source_id] is not ServiceKind.APPLICATION:
            raise HealthPlanningError(
                f"dependency checks need an application caller; '{dependency.source_id}' is a "
                f"{kinds[dependency.source_id].value}"
            )

    services = sorted(topology.services, key=lambda s: s.id)
    dependencies = sorted(topology.dependencies, key=lambda d: (d.source_id, d.target_id))
    count = len(timestamps) * (2 * len(services) + len(dependencies))
    if count > MAX_EVIDENCE_SEQUENCE:
        raise HealthPlanningError(
            f"the run needs {count} HC evidence IDs; the limit is {MAX_EVIDENCE_SEQUENCE}"
        )

    def utilisation(service_id: str, timestamp: datetime) -> float:
        return _value_at(
            service_id, MetricName.DB_CONNECTION_UTILISATION, timestamp, effects, baseline
        )

    specs: list[HealthCheckSpec] = []
    for timestamp in timestamps:
        for service in services:
            readiness = (
                database_readiness(utilisation(service.id, timestamp))
                if service.kind is ServiceKind.DATABASE
                else HealthStatus.HEALTHY
            )
            for check_type, status in (
                (HealthCheckType.LIVENESS, HealthStatus.HEALTHY),
                (HealthCheckType.READINESS, readiness),
            ):
                specs.append(
                    HealthCheckSpec(
                        service_id=service.id,
                        timestamp=timestamp,
                        check_type=check_type,
                        status=status,
                    )
                )

        for dependency in dependencies:
            target_kind = kinds[dependency.target_id]
            if target_kind is ServiceKind.DATABASE:
                status = database_readiness(utilisation(dependency.target_id, timestamp))
            elif target_kind is ServiceKind.CACHE:
                errors = _value_at(
                    dependency.source_id,
                    MetricName.CACHE_CONNECTION_ERRORS_PER_S,
                    timestamp,
                    effects,
                    baseline,
                )
                status = HealthStatus.UNHEALTHY if errors > 0 else HealthStatus.HEALTHY
            else:
                status = _application_status(
                    dependency.target_id, timestamp, effects, baseline, profile
                )
            specs.append(
                HealthCheckSpec(
                    service_id=dependency.source_id,
                    timestamp=timestamp,
                    check_type=HealthCheckType.DEPENDENCY,
                    status=status,
                    target_service_id=dependency.target_id,
                )
            )

    return tuple(specs)
