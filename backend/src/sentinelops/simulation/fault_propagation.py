"""Propagation of the database, latency and payment faults (S11, ADR-019).

``compute_fault_propagation(config, baseline)`` is the counterpart of
``propagation.compute_redis_outage_propagation`` (which keeps serving the
redis outage, unchanged) for ``database_connection_exhaustion``,
``application_latency_regression`` and ``payment_service_failure``. It returns
a ``FaultPropagation``:

- ``effects``: generic ``MetricEffect``s for the metric generator and the
  observed-value health planner;
- ``streams`` and ``events``: observable log descriptions for
  ``log_specs.streams.plan_stream_logs``;
- ``record``: the hidden causal record (``GroundTruth.propagation``).

Effects, streams and events describe what is observed; they carry no category,
scenario or role. The model (docs/architecture/MULTI_FAULT_SIMULATION.md §3),
computed with exact fractions, callees first:

- fault-attributable failure share ``p(s) = 1 − (1 − own(s)) ×
  Π (1 − share(e) × p(target(e)))`` over the hard edges (``sync_rpc``,
  ``database``) of ``s``; cache edges are soft and contribute nothing; edge
  failures are independent (a designed assumption);
- observed error rate ``1 − (1 − baseline error rate) × (1 − p(s))``;
- database acquire timeouts: when a share ≥ 1/100 of a service's requests
  waits the full timeout on one database edge its p99 becomes at least that
  timeout, at ≥ 1/2 its p50 too (the percentile definitions);
- a slow callee adds ``request_share × added latency`` to its callers (§3.3).

Every number comes from the resolved configuration or the baseline. Nothing is
clamped: unsupported configurations raise ``ScenarioConfigurationError``.
"""

from fractions import Fraction

from pydantic import BaseModel, ConfigDict, ValidationError

from sentinelops.domain.enums import DependencyKind, LogLevel
from sentinelops.domain.metric_name import MetricName
from sentinelops.simulation.ground_truth import (
    DatabaseExhaustionRecord,
    FaultRecord,
    LatencyRegressionRecord,
    PaymentFailureRecord,
    ServiceImpact,
)
from sentinelops.simulation.log_specs.streams import LogStream
from sentinelops.simulation.logs.generator import LogEventSpec
from sentinelops.simulation.metrics.baseline import HealthyBaseline
from sentinelops.simulation.metrics.effects import MetricEffect
from sentinelops.simulation.propagation import (
    _baseline_value,
    _database_service,
    _edges_of_kind,
    _exact,
    _request_rates,
    validate_baseline_matches_config,
)
from sentinelops.simulation.scenarios.config import (
    DatabaseExhaustionFault,
    LatencyRegressionFault,
    PaymentFailureFault,
    ScenarioConfigurationError,
)
from sentinelops.simulation.scenarios.models import FaultCategory
from sentinelops.simulation.scenarios.resolver import ResolvedScenarioConfig

# DOMAIN_MODEL §5.4: payment_service_failure names this one service.
PAYMENT_SERVICE_ID = "payment-service"

# Observable log vocabulary (DOMAIN_MODEL §3.3). The labelling step matches
# these; the rules engine knows none of them.
POOL_TIMEOUT_ERROR = "PoolTimeoutError"
DEPENDENCY_ERROR = "DependencyUnavailableError"
PAYMENT_ERROR = "PaymentProcessingError"
DEPENDENCY_ATTRIBUTE = "dependency"
CHANGE_ATTRIBUTE = "change"
CHANGE_MESSAGE = "Release rolled out"
CHANGE_KIND = "release"
RELEASE_VERSION = "4.18.0"
PREVIOUS_VERSION = "4.17.2"

_ONE_PERCENT = Fraction(1, 100)  # p99: the slowest 1 % of requests
_HALF = Fraction(1, 2)  # p50: the median
_METRIC_ORDER = {name: index for index, name in enumerate(MetricName)}


class FaultPropagation(BaseModel):
    """Observable effects, log streams and events, and the hidden causal record."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    effects: tuple[MetricEffect, ...]
    streams: tuple[LogStream, ...]
    events: tuple[LogEventSpec, ...]
    record: FaultRecord


# --- helpers ----------------------------------------------------------------------------


def _applications(config: ResolvedScenarioConfig) -> tuple[str, ...]:
    """Services with outgoing edges: the application services of the approved topology."""

    return tuple(sorted({edge.source_id for edge in config.edges.values()}))


def _failure_shares(
    config: ResolvedScenarioConfig, own: dict[str, Fraction], database_failure: Fraction
) -> dict[str, Fraction]:
    """``p(s)`` for every application service (module docstring)."""

    kinds = {edge.target_id: edge.kind for edge in config.edges.values()}
    applications = set(_applications(config))
    memo: dict[str, Fraction] = {}

    def share(service: str) -> Fraction:
        if service not in memo:
            if service not in applications:
                memo[service] = (
                    database_failure if kinds.get(service) is DependencyKind.DATABASE else 0
                )
            else:
                survive = 1 - own.get(service, Fraction(0))
                for edge in config.edges.values():
                    if edge.source_id == service and edge.kind is not DependencyKind.CACHE:
                        survive *= 1 - _exact(edge.request_share) * share(edge.target_id)
                memo[service] = 1 - survive
        return Fraction(memo[service])

    return {service: share(service) for service in sorted(applications)}


def _observed_error_rate(baseline: HealthyBaseline, service: str, share: Fraction) -> Fraction:
    healthy = _baseline_value(baseline, service, MetricName.ERROR_RATE)
    return 1 - (1 - healthy) * (1 - share)


def _effects(values: dict[tuple[str, MetricName], Fraction], start_at, end_at):
    return tuple(
        MetricEffect(
            service_id=service_id,
            metric_name=name,
            value=float(values[(service_id, name)]),
            start_at=start_at,
            end_at=end_at,
        )
        for service_id, name in sorted(values, key=lambda key: (key[0], _METRIC_ORDER[key[1]]))
    )


def _stream(service, error_type, message, summary, attributes, target, rate, start_at, end_at):
    return LogStream(
        service_id=service,
        level=LogLevel.ERROR,
        error_type=error_type,
        message=message,
        summary_message=summary,
        attributes=attributes,
        trace_target_id=target,
        rate=float(rate),
        start_at=start_at,
        end_at=end_at,
    )


def _dependency_streams(
    config: ResolvedScenarioConfig,
    rates: dict[str, Fraction],
    shares: dict[str, Fraction],
    database_failure: Fraction,
    start_at,
    end_at,
) -> list[LogStream]:
    """One ERROR stream per hard edge whose target fails (§3.3 caller logs)."""

    streams = []
    for edge in sorted(config.edges.values(), key=lambda e: (e.source_id, e.target_id)):
        if edge.kind is DependencyKind.DATABASE and database_failure > 0:
            rate = rates[edge.source_id] * _exact(edge.request_share) * database_failure
            streams.append(
                _stream(
                    edge.source_id,
                    POOL_TIMEOUT_ERROR,
                    "Timed out acquiring a database connection",
                    "Connection acquisition timeouts continuing; further occurrences aggregated",
                    {DEPENDENCY_ATTRIBUTE: edge.target_id},
                    edge.target_id,
                    rate,
                    start_at,
                    end_at,
                )
            )
        elif edge.kind is DependencyKind.SYNC_RPC and shares.get(edge.target_id, 0) > 0:
            rate = rates[edge.source_id] * _exact(edge.request_share) * shares[edge.target_id]
            streams.append(
                _stream(
                    edge.source_id,
                    DEPENDENCY_ERROR,
                    "Call to dependency failed",
                    "Dependency call failures continuing; further occurrences aggregated",
                    {DEPENDENCY_ATTRIBUTE: edge.target_id},
                    edge.target_id,
                    rate,
                    start_at,
                    end_at,
                )
            )
    return streams


def _impact(failure: Fraction, p50: Fraction, p99: Fraction) -> ServiceImpact:
    return ServiceImpact(
        failure_share=float(failure),
        added_latency_p50_ms=float(p50),
        added_latency_p99_ms=float(p99),
    )


# --- the three categories ------------------------------------------------------------------


def _database_exhaustion(config, baseline, fault: DatabaseExhaustionFault, end_at):
    database = _database_service(config)
    connections_max = config.resources.database.db_connections_max
    leaked = fault.leaked_connections
    if leaked > connections_max:
        raise ScenarioConfigurationError(
            f"leaked_connections {leaked} exceeds db_connections_max {connections_max}"
        )

    demand_value = _baseline_value(baseline, database, MetricName.DB_CONNECTIONS_ACTIVE)
    if demand_value.denominator != 1 or demand_value < 1:
        raise ScenarioConfigurationError("baseline db_connections_active must be a whole number")
    demand = int(demand_value)
    working = connections_max - leaked
    if working >= demand:
        raise ScenarioConfigurationError(
            f"{working} working connections still cover the healthy demand of {demand}: the "
            "leak does not exhaust the pool"
        )
    failure = 1 - Fraction(working, demand)

    db_edges = _edges_of_kind(config, DependencyKind.DATABASE)
    timeouts = {_exact(edge.timeout_ms) for _, edge in db_edges}
    if len(timeouts) != 1:
        raise ScenarioConfigurationError(
            "database edges with different acquire timeouts are not supported"
        )
    (timeout,) = timeouts

    healthy_wait = _baseline_value(baseline, database, MetricName.DB_CONNECTION_WAIT_MS)
    healthy_queries = _baseline_value(baseline, database, MetricName.DB_QUERIES_PER_S)
    served = healthy_queries * (1 - failure)
    values: dict[tuple[str, MetricName], Fraction] = {
        (database, MetricName.DB_CONNECTIONS_ACTIVE): Fraction(connections_max),
        (database, MetricName.DB_CONNECTION_UTILISATION): Fraction(1),
        (database, MetricName.DB_CONNECTION_WAIT_MS): failure * timeout
        + (1 - failure) * healthy_wait,
        (database, MetricName.DB_QUERIES_PER_S): served,
    }

    shares = _failure_shares(config, {}, failure)
    impacts = {}
    for service, share in shares.items():
        if share == 0:
            continue
        values[(service, MetricName.ERROR_RATE)] = _observed_error_rate(baseline, service, share)
        waiting = max(
            (
                _exact(edge.request_share) * failure
                for _, edge in db_edges
                if edge.source_id == service
            ),
            default=Fraction(0),
        )
        p50 = _baseline_value(baseline, service, MetricName.LATENCY_P50_MS)
        p99 = _baseline_value(baseline, service, MetricName.LATENCY_P99_MS)
        new_p50 = max(p50, timeout) if waiting >= _HALF else p50
        new_p99 = max(p99, timeout) if waiting >= _ONE_PERCENT else p99
        if new_p50 != p50:
            values[(service, MetricName.LATENCY_P50_MS)] = new_p50
        if new_p99 != p99:
            values[(service, MetricName.LATENCY_P99_MS)] = new_p99
        impacts[service] = _impact(share, new_p50 - p50, new_p99 - p99)

    rates = _request_rates(config, baseline)
    streams = _dependency_streams(config, rates, shares, failure, fault.start_at, end_at)
    record = DatabaseExhaustionRecord(
        database_id=database,
        leaked_connections=leaked,
        working_connections=working,
        connection_demand=demand,
        acquisition_failure_share=float(failure),
        served_db_queries_per_s=float(served),
        impacts=impacts,
    )
    return _effects(values, fault.start_at, end_at), tuple(streams), (), record


def _latency_regression(config, baseline, fault: LatencyRegressionFault, end_at):
    component = fault.component_id
    if component not in _applications(config):
        raise ScenarioConfigurationError(
            f"'{component}' is not an application service of the configuration"
        )
    delta = _exact(fault.added_latency_ms)
    rpc_edges = [edge for _, edge in _edges_of_kind(config, DependencyKind.SYNC_RPC)]
    memo: dict[str, Fraction] = {}

    def added(service: str) -> Fraction:
        if service not in memo:
            memo[service] = (
                delta
                if service == component
                else sum(
                    (
                        _exact(edge.request_share) * added(edge.target_id)
                        for edge in rpc_edges
                        if edge.source_id == service
                    ),
                    Fraction(0),
                )
            )
        return memo[service]

    values: dict[tuple[str, MetricName], Fraction] = {}
    impacts = {}
    for service in _applications(config):
        extra = added(service)
        if extra == 0:
            continue
        for name in (MetricName.LATENCY_P50_MS, MetricName.LATENCY_P99_MS):
            values[(service, name)] = _baseline_value(baseline, service, name) + extra
        if service != component:
            impacts[service] = _impact(Fraction(0), extra, extra)

    for edge in rpc_edges:
        slow_p99 = values.get((edge.target_id, MetricName.LATENCY_P99_MS))
        if slow_p99 is not None and slow_p99 >= _exact(edge.timeout_ms):
            raise ScenarioConfigurationError(
                f"'{edge.target_id}' p99 {float(slow_p99)} ms would reach the "
                f"{edge.source_id} timeout {edge.timeout_ms} ms; timeout-inducing regressions "
                "are not supported"
            )

    marker = LogEventSpec(
        service_id=component,
        timestamp=fault.start_at,
        level=LogLevel.INFO,
        message=CHANGE_MESSAGE,
        attributes={
            CHANGE_ATTRIBUTE: CHANGE_KIND,
            "version": RELEASE_VERSION,
            "previous_version": PREVIOUS_VERSION,
        },
    )
    record = LatencyRegressionRecord(
        component_id=component, added_latency_ms=float(delta), impacts=impacts
    )
    return _effects(values, fault.start_at, end_at), (), (marker,), record


def _payment_failure(config, baseline, fault: PaymentFailureFault, end_at):
    if PAYMENT_SERVICE_ID not in _applications(config):
        raise ScenarioConfigurationError(f"the configuration has no '{PAYMENT_SERVICE_ID}'")
    fraction = _exact(fault.error_fraction)
    shares = _failure_shares(config, {PAYMENT_SERVICE_ID: fraction}, Fraction(0))
    rates = _request_rates(config, baseline)

    values = {
        (service, MetricName.ERROR_RATE): _observed_error_rate(baseline, service, share)
        for service, share in shares.items()
        if share > 0
    }
    impacts = {
        service: _impact(share, Fraction(0), Fraction(0))
        for service, share in shares.items()
        if share > 0 and service != PAYMENT_SERVICE_ID
    }
    own = _stream(
        PAYMENT_SERVICE_ID,
        PAYMENT_ERROR,
        "Payment charge failed",
        "Payment charge failures continuing; further occurrences aggregated",
        {"operation": "charge"},
        PAYMENT_SERVICE_ID,
        rates[PAYMENT_SERVICE_ID] * fraction,
        fault.start_at,
        end_at,
    )
    streams = [
        own,
        *_dependency_streams(config, rates, shares, Fraction(0), fault.start_at, end_at),
    ]
    record = PaymentFailureRecord(
        component_id=PAYMENT_SERVICE_ID, error_fraction=float(fraction), impacts=impacts
    )
    return _effects(values, fault.start_at, end_at), tuple(streams), (), record


_BY_CATEGORY = {
    FaultCategory.DATABASE_CONNECTION_EXHAUSTION: (DatabaseExhaustionFault, _database_exhaustion),
    FaultCategory.APPLICATION_LATENCY_REGRESSION: (LatencyRegressionFault, _latency_regression),
    FaultCategory.PAYMENT_SERVICE_FAILURE: (PaymentFailureFault, _payment_failure),
}
SUPPORTED_CATEGORIES = frozenset(_BY_CATEGORY)


def compute_fault_propagation(
    config: ResolvedScenarioConfig, baseline: HealthyBaseline
) -> FaultPropagation:
    """Effects, log streams, events and the hidden record of a non-redis fault.

    Raises ``TypeError`` for wrong argument types and
    ``ScenarioConfigurationError`` for ``redis_outage`` (use
    ``propagation.compute_redis_outage_propagation``), a missing fault, a
    baseline that does not match the configuration (G5), or a fault this model
    does not support (see each category above). Nothing is clamped.
    """

    if not isinstance(config, ResolvedScenarioConfig):
        raise TypeError("config must be a ResolvedScenarioConfig")
    if not isinstance(baseline, HealthyBaseline):
        raise TypeError("baseline must be a HealthyBaseline")
    if config.fault_category not in _BY_CATEGORY:
        raise ScenarioConfigurationError(
            f"compute_fault_propagation does not handle '{config.fault_category.value}'"
        )
    model, compute = _BY_CATEGORY[config.fault_category]
    fault = config.fault
    if fault is None:
        raise ScenarioConfigurationError(
            f"a {config.fault_category.value} scenario needs fault parameters"
        )
    if type(fault) is not model:
        raise ScenarioConfigurationError(f"fault must be a {model.__name__}")

    validate_baseline_matches_config(config, baseline)
    # As G3: a fault lasting to the window end stays open-ended, so the
    # inclusive final sample is still in the fault state.
    end_at = None if fault.end_at == config.window_end else fault.end_at

    try:
        effects, streams, events, record = compute(config, baseline, fault, end_at)
        return FaultPropagation(effects=effects, streams=streams, events=events, record=record)
    except ValidationError as exc:
        raise ScenarioConfigurationError(f"propagation is inconsistent: {exc}") from exc
