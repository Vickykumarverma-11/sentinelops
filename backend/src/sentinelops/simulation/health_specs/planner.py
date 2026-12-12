"""Plan observable health-check specs for a cache outage (M8.3, redis outage only).

``plan_cache_outage_health_checks`` turns *observable* inputs into
``HealthCheckSpec``s for the generic health-check generator: the metric effects
produced by redis outage propagation, the healthy baseline, the topology, the
incident window and the metric sampling interval. It never receives the
scenario, its resolved configuration, the fault, the failing fraction or the
hidden ``PropagationRecord``.

**Cadence (approved).** One round of checks at every metric sampling time
(``sampling_timestamps``: ``window_start`` plus multiples of the interval,
including ``window_end`` when it is on the grid). At each time, every service
gets a liveness and a readiness check, and every dependency edge a dependency
check from its caller. An effect is active at a sampling time with the same
half-open rule the metric generator uses (``MetricEffect.is_active_at``).

**Outage (approved).** The outage span is the span of the cache callers'
``cache_fallback_requests_per_s`` effects. Every application service with a
cache dependency must have one, with identical ``cache_connection_errors_per_s``
and ``cache_hit_ratio`` effect spans, and all callers must share one span and
one cache. Only a **full** outage is supported. Propagation rule G2 (ADR-013)
sets the observed hit ratio to ``(1 − f) × h``, with ``f`` the failing fraction
and ``h`` the caller's baseline hit ratio. **When ``h > 0``**, that is 0 exactly
when ``f = 1``, so an observed hit ratio of ``0.0`` identifies a full outage
and any other value a partial one, which is rejected (partial-outage health is
deferred). **When ``h = 0``** the observed hit ratio is 0 for every ``f``, so a
full and a partial outage look the same; the planner therefore rejects any
cache caller whose baseline ``cache_hit_ratio`` is exactly 0 (audit correction,
2026-12-12) instead of guessing.

**Status matrix (approved).** While the outage is active: the cache's liveness
and readiness are ``unhealthy``, and every caller's dependency check on the
cache is ``unhealthy``. Everything else is ``healthy``, except database
readiness, which is derived at each sampling time from the observable
``db_connection_utilisation`` (the active effect, else the baseline) by
``database_readiness``: ``unhealthy`` exactly when the pool is exhausted
(utilisation ≥ 1.0, i.e. ``db_connections_active == db_connections_max``,
DOMAIN_MODEL §3.4); it is never hard-coded. Database liveness stays ``healthy``
(§3.4). ``response_time_ms`` and ``detail`` are always ``None``: no latency or
text is invented.

**No exhausted database (audit correction, 2026-12-12).** The redis planner
rejects any database utilisation ≥ 1.0, in an effect or the baseline. An
exhausted pool is the ``database_connection_exhaustion`` signature (§3.4), in
which callers' dependency checks on the database are also ``unhealthy``; this
planner only models the redis matrix, so it would emit readiness ``unhealthy``
next to healthy dependency checks, a combination the domain says does not
occur. A protected redis run can never reach it: propagation rejects a peak at
the pool limit (ADR-013 G6) or above the configured ceiling (§3.5). The
exhaustion rule itself stays testable through ``database_readiness``.

**Identity (approved, DOMAIN_MODEL §5.7).** For liveness and readiness,
``service_id`` is the service being observed; the probe is external and not
modelled. For dependency checks, ``service_id`` is the caller.
"""

from datetime import datetime, timedelta

from pydantic import TypeAdapter

from sentinelops.domain.datetimes import UtcDatetime
from sentinelops.domain.enums import DependencyKind, HealthCheckType, HealthStatus, ServiceKind
from sentinelops.domain.identifiers import MAX_EVIDENCE_SEQUENCE, IncidentId
from sentinelops.domain.incident import MAX_INCIDENT_WINDOW
from sentinelops.domain.metric_name import MetricName
from sentinelops.domain.topology import ServiceTopology
from sentinelops.simulation.health.generator import HealthCheckSpec
from sentinelops.simulation.health_specs.errors import HealthPlanningError
from sentinelops.simulation.metrics.baseline import HealthyBaseline
from sentinelops.simulation.metrics.effects import MetricEffect, validate_metric_effects
from sentinelops.simulation.metrics.generator import sampling_timestamps

# DOMAIN_MODEL §3.4: the pool is exhausted when active connections equal the
# maximum, i.e. utilisation (active / max) reaches 1.0.
DB_EXHAUSTED_UTILISATION = 1.0


def database_readiness(utilisation: float) -> HealthStatus:
    """Database readiness from connection utilisation (DOMAIN_MODEL §3.4).

    ``unhealthy`` exactly when the pool is exhausted (utilisation ≥ 1.0, i.e.
    ``db_connections_active == db_connections_max``), otherwise ``healthy``.
    """

    if isinstance(utilisation, bool) or not isinstance(utilisation, int | float):
        raise TypeError("utilisation must be an int or float")

    return (
        HealthStatus.UNHEALTHY if utilisation >= DB_EXHAUSTED_UTILISATION else HealthStatus.HEALTHY
    )


_FALLBACK = MetricName.CACHE_FALLBACK_REQUESTS_PER_S
_CACHE_ERRORS = MetricName.CACHE_CONNECTION_ERRORS_PER_S
_HIT_RATIO = MetricName.CACHE_HIT_RATIO
_OUTAGE_METRICS = (_FALLBACK, _CACHE_ERRORS, _HIT_RATIO)
_UNSUPPORTED_METRICS = (MetricName.REQUEST_RATE_RPS, MetricName.ERROR_RATE)

_INCIDENT_ID_ADAPTER: TypeAdapter[str] = TypeAdapter(IncidentId)
_UTC_DATETIME_ADAPTER: TypeAdapter[datetime] = TypeAdapter(UtcDatetime)

_HEALTHY = HealthStatus.HEALTHY
_UNHEALTHY = HealthStatus.UNHEALTHY


def _validate_window(window_start: datetime, window_end: datetime) -> tuple[datetime, datetime]:
    start = _UTC_DATETIME_ADAPTER.validate_python(window_start)
    end = _UTC_DATETIME_ADAPTER.validate_python(window_end)

    if start >= end:
        raise HealthPlanningError("window_start must be before window_end")

    if end - start > MAX_INCIDENT_WINDOW:
        raise HealthPlanningError(f"incident window must not exceed {MAX_INCIDENT_WINDOW}")

    return start, end


def _validate_effects(
    effects: tuple[MetricEffect, ...],
    topology: ServiceTopology,
    window_start: datetime,
    window_end: datetime,
) -> None:
    validate_metric_effects(effects)
    service_ids = {service.id for service in topology.services}

    for effect in effects:
        if effect.metric_name in _UNSUPPORTED_METRICS:
            raise HealthPlanningError(
                f"effects on '{effect.metric_name.value}' ('{effect.service_id}') are not "
                "supported by the cache outage health planner"
            )

        if effect.service_id not in service_ids:
            raise HealthPlanningError(f"effect names unknown service '{effect.service_id}'")

        if not window_start <= effect.start_at < window_end:
            raise HealthPlanningError(
                f"'{effect.service_id}' {effect.metric_name.value} effect starts outside the window"
            )

        if effect.end_at is not None and effect.end_at > window_end:
            raise HealthPlanningError(
                f"'{effect.service_id}' {effect.metric_name.value} effect ends after the window"
            )


def _validate_topology(topology: ServiceTopology) -> None:
    kinds = {service.id: service.kind for service in topology.services}

    for dependency in topology.dependencies:
        if kinds[dependency.source_id] is not ServiceKind.APPLICATION:
            raise HealthPlanningError(
                f"dependency checks need an application caller; "
                f"'{dependency.source_id}' is a {kinds[dependency.source_id].value}"
            )


def _cache_callers(topology: ServiceTopology) -> dict[str, str]:
    """Map each application service with a cache dependency to its one cache."""

    callers: dict[str, str] = {}

    for service in sorted(topology.services, key=lambda s: s.id):
        caches = sorted(
            dependency.target_id
            for dependency in topology.dependencies_of(service.id)
            if dependency.kind is DependencyKind.CACHE
        )

        if not caches:
            continue

        if service.kind is not ServiceKind.APPLICATION or len(caches) != 1:
            raise HealthPlanningError(
                f"'{service.id}' must be an application service with exactly one cache "
                f"dependency, found {caches}"
            )

        callers[service.id] = caches[0]

    return callers


def _outage(
    effects: tuple[MetricEffect, ...],
    topology: ServiceTopology,
    baseline: HealthyBaseline,
) -> tuple[str, MetricEffect] | None:
    """Return ``(cache_id, span_effect)`` for a full cache outage, or ``None``."""

    by_key: dict[tuple[str, MetricName], MetricEffect] = {}

    for effect in effects:
        if effect.metric_name not in _OUTAGE_METRICS:
            continue

        key = (effect.service_id, effect.metric_name)

        if key in by_key:
            raise HealthPlanningError(
                f"more than one '{effect.metric_name.value}' effect for '{effect.service_id}'"
            )

        by_key[key] = effect

    if not by_key:
        return None

    callers = _cache_callers(topology)
    affected = sorted({service_id for service_id, _ in by_key})

    if affected != sorted(callers):
        raise HealthPlanningError(
            f"a cache outage must affect every cache caller {sorted(callers)}; "
            f"effects name {affected}"
        )

    if len(set(callers.values())) != 1:
        raise HealthPlanningError(
            f"cache callers use more than one cache: {sorted(set(callers.values()))}"
        )

    spans: set[tuple[datetime, datetime | None]] = set()

    for service_id in affected:
        fallback = by_key.get((service_id, _FALLBACK))
        errors = by_key.get((service_id, _CACHE_ERRORS))
        hit_ratio = by_key.get((service_id, _HIT_RATIO))

        if fallback is None or errors is None or hit_ratio is None:
            raise HealthPlanningError(
                f"'{service_id}' needs '{_FALLBACK.value}', '{_CACHE_ERRORS.value}' and "
                f"'{_HIT_RATIO.value}' effects"
            )

        if (errors.value, errors.start_at, errors.end_at) != (
            fallback.value,
            fallback.start_at,
            fallback.end_at,
        ):
            raise HealthPlanningError(
                f"'{service_id}': '{_CACHE_ERRORS.value}' effect does not match its "
                f"'{_FALLBACK.value}' effect"
            )

        if (hit_ratio.start_at, hit_ratio.end_at) != (fallback.start_at, fallback.end_at):
            raise HealthPlanningError(
                f"'{service_id}': '{_HIT_RATIO.value}' effect span does not match its "
                f"'{_FALLBACK.value}' effect"
            )

        # G2 (ADR-013): observed = (1 - f) x h. With h = 0 it is 0 for every f,
        # so a full outage cannot be told from a partial one: reject.
        if _baseline_metric(baseline, service_id, _HIT_RATIO) == 0.0:
            raise HealthPlanningError(
                f"'{service_id}' has a baseline '{_HIT_RATIO.value}' of 0, so a full cache "
                "outage cannot be distinguished from a partial one"
            )

        if hit_ratio.value != 0.0:
            raise HealthPlanningError(
                f"'{service_id}' shows a partial cache outage (observed hit ratio "
                f"{hit_ratio.value}); health checks for partial outages are deferred"
            )

        if fallback.value <= 0.0:
            raise HealthPlanningError(
                f"'{service_id}' full cache outage must show fallback requests"
            )

        spans.add((fallback.start_at, fallback.end_at))

    if len(spans) != 1:
        raise HealthPlanningError("cache callers do not share one outage span")

    first = by_key[(affected[0], _FALLBACK)]
    return next(iter(callers.values())), first


def _baseline_metric(baseline: HealthyBaseline, service_id: str, name: MetricName) -> float:
    try:
        return baseline.metrics_for(service_id)[name]
    except KeyError:
        raise HealthPlanningError(
            f"healthy baseline '{baseline.profile}' has no '{name.value}' for '{service_id}'"
        ) from None


def _reject_exhausted_databases(
    effects: tuple[MetricEffect, ...],
    topology: ServiceTopology,
    baseline: HealthyBaseline,
) -> None:
    """Reject utilisation ≥ 1.0 for any database (see the module docstring)."""

    name = MetricName.DB_CONNECTION_UTILISATION

    for service in sorted(topology.services, key=lambda s: s.id):
        if service.kind is not ServiceKind.DATABASE:
            continue

        values = [("baseline", _baseline_metric(baseline, service.id, name))]
        values += [
            (f"effect from {effect.start_at.isoformat()}", effect.value)
            for effect in effects
            if effect.service_id == service.id and effect.metric_name is name
        ]

        for source, value in values:
            if value >= DB_EXHAUSTED_UTILISATION:
                raise HealthPlanningError(
                    f"'{service.id}' {name.value} {value} ({source}) means an exhausted "
                    "pool, which the redis outage health planner does not model"
                )


def _utilisation_at(
    database_id: str,
    timestamp: datetime,
    effects: tuple[MetricEffect, ...],
    baseline: HealthyBaseline,
) -> float:
    for effect in effects:
        if (
            effect.service_id == database_id
            and effect.metric_name is MetricName.DB_CONNECTION_UTILISATION
            and effect.is_active_at(timestamp)
        ):
            return effect.value

    return _baseline_metric(baseline, database_id, MetricName.DB_CONNECTION_UTILISATION)


def plan_cache_outage_health_checks(
    *,
    incident_id: str,
    window_start: datetime,
    window_end: datetime,
    topology: ServiceTopology,
    baseline: HealthyBaseline,
    effects: tuple[MetricEffect, ...],
    sampling_interval: timedelta,
) -> tuple[HealthCheckSpec, ...]:
    """Plan one round of health checks at every metric sampling time.

    Returns specs ordered by sampling time, then service ID, check type and
    target. The generator re-sorts them by content and assigns HC IDs.

    Raises ``TypeError`` for wrong argument types and ``HealthPlanningError``
    for unsupported or inconsistent inputs (including a partial outage, a cache
    caller with a zero baseline hit ratio, or database utilisation ≥ 1.0) or a
    check count above ``MAX_EVIDENCE_SEQUENCE``, checked before any spec is
    built.
    """

    _INCIDENT_ID_ADAPTER.validate_python(incident_id)

    if not isinstance(topology, ServiceTopology):
        raise TypeError("topology must be a ServiceTopology")

    if not isinstance(baseline, HealthyBaseline):
        raise TypeError("baseline must be a HealthyBaseline")

    start, end = _validate_window(window_start, window_end)
    timestamps = sampling_timestamps(start, end, sampling_interval)
    _validate_effects(effects, topology, start, end)
    _validate_topology(topology)
    _reject_exhausted_databases(effects, topology, baseline)
    outage = _outage(effects, topology, baseline)

    services = sorted(topology.services, key=lambda s: s.id)
    dependencies = sorted(topology.dependencies, key=lambda d: (d.source_id, d.target_id))
    count = len(timestamps) * (2 * len(services) + len(dependencies))

    if count > MAX_EVIDENCE_SEQUENCE:
        raise HealthPlanningError(
            f"the run needs {count} HC evidence IDs; the limit is {MAX_EVIDENCE_SEQUENCE}"
        )

    specs: list[HealthCheckSpec] = []

    for timestamp in timestamps:
        cache_down = outage is not None and outage[1].is_active_at(timestamp)
        down_cache = outage[0] if cache_down and outage is not None else None

        for service in services:
            liveness = _UNHEALTHY if service.id == down_cache else _HEALTHY
            readiness = liveness

            if service.kind is ServiceKind.DATABASE:
                utilisation = _utilisation_at(service.id, timestamp, effects, baseline)
                readiness = database_readiness(utilisation)

            for check_type, status in (
                (HealthCheckType.LIVENESS, liveness),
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
            specs.append(
                HealthCheckSpec(
                    service_id=dependency.source_id,
                    timestamp=timestamp,
                    check_type=HealthCheckType.DEPENDENCY,
                    status=_UNHEALTHY if dependency.target_id == down_cache else _HEALTHY,
                    target_service_id=dependency.target_id,
                )
            )

    return tuple(specs)
