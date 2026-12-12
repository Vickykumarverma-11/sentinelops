"""Redis outage propagation: from a resolved configuration to metric effects.

ADR-013 M7 Stage 3 (D26, D29–D31 and the Stage 3 decisions G1–G7);
DOMAIN_MODEL.md §3.2 (cache-path reads), §3.3 (soft edge, callee failing) and
§3.5 (protected fallback, reject don't clamp).

``compute_redis_outage_propagation`` takes a ``ResolvedScenarioConfig`` and the
healthy baseline and returns:

- ``effects``: generic ``MetricEffect``s for the existing metric generator. They
  describe what is observed and carry no category or scenario label;
- ``record``: the hidden ``PropagationRecord`` (``GroundTruth.propagation``).

Semantics, per cache edge E (E6 inventory, E7 order) with caller rate ``r``,
request share ``s``, baseline hit ratio ``h`` and failing fraction ``f``:

- fallback requests/s = ``r × s × f`` (G1). Every failed cache read falls back to
  the database, so this is also ``cache_connection_errors_per_s`` (D30: failed
  cache attempts);
- added database queries/s = fallback × ``h`` (G1): only the lost hits are new
  database reads; a miss already read the database (D22);
- observed ``cache_hit_ratio`` = ``(1 − f) × h`` (G2), with all attempted cache
  reads as the denominator;
- database active connections = baseline active + ``ceil(added queries/s × W)``,
  with ``W`` = baseline active / baseline queries/s (Little's law, D26);
  utilisation = active / ``db_connections_max``.

Unchanged by decision: ``db_connection_wait_ms`` (D30), database and caller
latency (D31), request and error rates.

Rejected, never clamped (ADR-004 R1, R11): a ``redis_outage`` without fault
parameters (G4); a baseline that does not match the configuration (G5); peak
active connections at or above ``db_connections_max`` (G6); peak utilisation
above an enabled fallback ceiling.

All arithmetic uses ``Fraction`` and converts to ``float`` only when building
the output models (G7). Configuration and baseline floats enter through their
shortest decimal representation (``Fraction(repr(x))``), so a designed value
such as 0.30 is exactly 3/10 rather than its binary approximation.

This module holds no numeric propagation constants: every number comes from the
configuration or the baseline (DOMAIN_MODEL.md §3.2.1).
"""

import math
from fractions import Fraction

from pydantic import BaseModel, ConfigDict, ValidationError

from sentinelops.domain.enums import DependencyKind
from sentinelops.domain.metric_name import MetricName
from sentinelops.simulation.ground_truth import EdgePropagation, PropagationRecord
from sentinelops.simulation.metrics.baseline import HealthyBaseline
from sentinelops.simulation.metrics.effects import MetricEffect
from sentinelops.simulation.scenarios.config import (
    EdgeConfig,
    EdgeId,
    ScenarioConfigurationError,
)
from sentinelops.simulation.scenarios.models import FaultCategory
from sentinelops.simulation.scenarios.resolver import ResolvedScenarioConfig

_METRIC_ORDER = {name: index for index, name in enumerate(MetricName)}


class RedisOutagePropagation(BaseModel):
    """Effects to apply to the healthy baseline, and the hidden causal record."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    effects: tuple[MetricEffect, ...]
    record: PropagationRecord


# --- Exact arithmetic ---------------------------------------------------------------


def _exact(value: float) -> Fraction:
    """The shortest decimal that round-trips ``value``, as an exact fraction (G7)."""

    return Fraction(repr(float(value)))


def _baseline_value(baseline: HealthyBaseline, service_id: str, name: MetricName) -> Fraction:
    try:
        return _exact(baseline.metrics_for(service_id)[name])
    except KeyError:
        raise ScenarioConfigurationError(
            f"healthy baseline '{baseline.profile}' has no '{name.value}' for '{service_id}'"
        ) from None


# --- Topology from the resolved edges -----------------------------------------------


def _edges_of_kind(
    config: ResolvedScenarioConfig, kind: DependencyKind
) -> tuple[tuple[EdgeId, EdgeConfig], ...]:
    return tuple((edge_id, edge) for edge_id, edge in config.edges.items() if edge.kind is kind)


def _database_service(config: ResolvedScenarioConfig) -> str:
    targets = sorted(
        {edge.target_id for _, edge in _edges_of_kind(config, DependencyKind.DATABASE)}
    )

    if len(targets) != 1:
        raise ScenarioConfigurationError(f"expected exactly one database service, got {targets}")

    return targets[0]


def _request_rates(
    config: ResolvedScenarioConfig, baseline: HealthyBaseline
) -> dict[str, Fraction]:
    """Request rate of every caller, derived along the sync_rpc edges.

    A caller without an incoming sync_rpc edge is an entry point; its rate comes
    from the baseline. Every other caller's rate is the sum of
    ``caller rate × request share`` over its incoming sync_rpc edges.
    """

    rpc_edges = _edges_of_kind(config, DependencyKind.SYNC_RPC)
    callers = sorted({edge.source_id for edge in config.edges.values()})
    rates: dict[str, Fraction] = {}

    def rate_of(service_id: str) -> Fraction:
        if service_id not in rates:
            incoming = [edge for _, edge in rpc_edges if edge.target_id == service_id]

            if incoming:
                rates[service_id] = sum(
                    (rate_of(edge.source_id) * _exact(edge.request_share) for edge in incoming),
                    Fraction(0),
                )
            else:
                rates[service_id] = _baseline_value(
                    baseline, service_id, MetricName.REQUEST_RATE_RPS
                )

        return rates[service_id]

    for service_id in callers:
        rate_of(service_id)

    return {service_id: rates[service_id] for service_id in callers}


def _single_edge(
    config: ResolvedScenarioConfig, caller: str, kind: DependencyKind
) -> tuple[EdgeId, EdgeConfig] | None:
    edges = [(i, e) for i, e in _edges_of_kind(config, kind) if e.source_id == caller]

    if len(edges) > 1:
        names = [edge_id.value for edge_id, _ in edges]
        raise ScenarioConfigurationError(
            f"'{caller}' has more than one {kind.value} edge ({names}); not supported"
        )

    return edges[0] if edges else None


# --- G5: baseline and configuration must agree --------------------------------------


def _mismatch(baseline: HealthyBaseline, what: str, actual: Fraction, expected: Fraction) -> None:
    if actual != expected:
        raise ScenarioConfigurationError(
            f"healthy baseline '{baseline.profile}' does not match the configuration: "
            f"{what} is {float(actual)}, the configuration implies {float(expected)}"
        )


def validate_baseline_matches_config(
    config: ResolvedScenarioConfig, baseline: HealthyBaseline
) -> None:
    """Raise ``ScenarioConfigurationError`` unless ``baseline`` fits ``config`` exactly (G5).

    Checked with exact fractions, no tolerance:

    - request rates of callers reached through sync_rpc edges equal
      ``caller rate × request share`` (E1, E2);
    - each cache caller's ``cache_hit_ratio`` equals its edge's baseline hit
      ratio, and its fallback and cache-error rates are 0 (a healthy cache);
    - ``db_connections_max`` equals the resolved resources;
    - ``db_queries_per_s`` equals the cache-path read total (D22):
      ``Σ rate × db_share + rate × cache_share × (1 − hit_ratio)``, and is
      positive (Little's law needs it, D26).

    Custom scenario-specific healthy baselines are not supported in this stage.
    """

    if not isinstance(config, ResolvedScenarioConfig):
        raise TypeError("config must be a ResolvedScenarioConfig")

    if not isinstance(baseline, HealthyBaseline):
        raise TypeError("baseline must be a HealthyBaseline")

    database = _database_service(config)
    rates = _request_rates(config, baseline)
    rpc_targets = {edge.target_id for _, edge in _edges_of_kind(config, DependencyKind.SYNC_RPC)}

    for service_id in sorted(rpc_targets):
        _mismatch(
            baseline,
            f"{service_id} request_rate_rps",
            _baseline_value(baseline, service_id, MetricName.REQUEST_RATE_RPS),
            rates[service_id],
        )

    expected_queries = Fraction(0)

    for caller, rate in rates.items():
        db_edge = _single_edge(config, caller, DependencyKind.DATABASE)
        cache_edge = _single_edge(config, caller, DependencyKind.CACHE)

        if db_edge is not None:
            expected_queries += rate * _exact(db_edge[1].request_share)

        if cache_edge is None:
            continue

        if db_edge is None:
            raise ScenarioConfigurationError(
                f"'{caller}' has a cache edge but no database edge to fall back to"
            )

        edge = cache_edge[1]
        hit_ratio = _exact(edge.baseline_cache_hit_ratio)
        expected_queries += rate * _exact(edge.request_share) * (1 - hit_ratio)

        _mismatch(
            baseline,
            f"{caller} cache_hit_ratio",
            _baseline_value(baseline, caller, MetricName.CACHE_HIT_RATIO),
            hit_ratio,
        )
        for name in (
            MetricName.CACHE_FALLBACK_REQUESTS_PER_S,
            MetricName.CACHE_CONNECTION_ERRORS_PER_S,
        ):
            _mismatch(
                baseline,
                f"{caller} {name.value}",
                _baseline_value(baseline, caller, name),
                Fraction(0),
            )

    _mismatch(
        baseline,
        f"{database} db_connections_max",
        _baseline_value(baseline, database, MetricName.DB_CONNECTIONS_MAX),
        Fraction(config.resources.database.db_connections_max),
    )
    _mismatch(
        baseline,
        f"{database} db_queries_per_s",
        _baseline_value(baseline, database, MetricName.DB_QUERIES_PER_S),
        expected_queries,
    )

    if expected_queries <= 0:
        raise ScenarioConfigurationError("baseline db_queries_per_s must be positive")


# --- Propagation --------------------------------------------------------------------


def compute_redis_outage_propagation(
    config: ResolvedScenarioConfig, baseline: HealthyBaseline
) -> RedisOutagePropagation:
    """Compute the metric effects and hidden record of a redis outage.

    Raises ``TypeError`` for wrong argument types and
    ``ScenarioConfigurationError`` if the scenario is not a ``redis_outage``,
    has no fault parameters (G4), does not match the baseline (G5), would
    reach ``db_connections_max`` (G6) or would exceed an enabled fallback
    ceiling (ADR-004 R1). Nothing is clamped.
    """

    if not isinstance(config, ResolvedScenarioConfig):
        raise TypeError("config must be a ResolvedScenarioConfig")

    if not isinstance(baseline, HealthyBaseline):
        raise TypeError("baseline must be a HealthyBaseline")

    if config.fault_category is not FaultCategory.REDIS_OUTAGE:
        raise ScenarioConfigurationError(
            f"propagation is defined only for redis_outage, not '{config.fault_category.value}'"
        )

    fault = config.fault
    if fault is None:
        raise ScenarioConfigurationError("a redis_outage scenario needs fault parameters (G4)")

    validate_baseline_matches_config(config, baseline)

    failing = _exact(fault.failing_fraction)
    database = _database_service(config)
    rates = _request_rates(config, baseline)

    # Per cache edge: (caller, fallback/s, added queries/s, observed hit ratio).
    cache_loads: dict[EdgeId, tuple[str, Fraction, Fraction, Fraction]] = {}

    for edge_id, edge in _edges_of_kind(config, DependencyKind.CACHE):
        hit_ratio = _exact(edge.baseline_cache_hit_ratio)
        fallback = rates[edge.source_id] * _exact(edge.request_share) * failing
        cache_loads[edge_id] = (
            edge.source_id,
            fallback,
            fallback * hit_ratio,
            (1 - failing) * hit_ratio,
        )

    added_queries = sum((load[2] for load in cache_loads.values()), Fraction(0))

    baseline_active = _baseline_value(baseline, database, MetricName.DB_CONNECTIONS_ACTIVE)
    baseline_queries = _baseline_value(baseline, database, MetricName.DB_QUERIES_PER_S)
    connections_max = config.resources.database.db_connections_max

    # Little's law (D26): each query holds a connection for W = active / queries s.
    added_active = math.ceil(added_queries * baseline_active / baseline_queries)
    peak_active = baseline_active + added_active
    peak_utilisation = peak_active / connections_max

    if peak_active >= connections_max:
        raise ScenarioConfigurationError(
            f"peak active connections {float(peak_active)} reach db_connections_max "
            f"{connections_max} (utilisation {float(peak_utilisation)}); a fallback that "
            "exhausts the database is the deferred cascade scenario"
        )

    protection = config.fallback_protection
    ceiling = protection.db_connection_utilisation_ceiling if protection.enabled else None

    if ceiling is not None and peak_utilisation > _exact(ceiling):
        raise ScenarioConfigurationError(
            f"peak db_connection_utilisation {float(peak_utilisation)} exceeds the "
            f"configured ceiling {ceiling} (reject, don't clamp)"
        )

    # G3: a fault that lasts to the window end stays open-ended, so the inclusive
    # final sample at window_end is still in the fault state ([start, end) would
    # exclude it).
    end_at = None if fault.end_at == config.window_end else fault.end_at

    values: dict[tuple[str, MetricName], Fraction] = {
        (database, MetricName.DB_QUERIES_PER_S): baseline_queries + added_queries,
        (database, MetricName.DB_CONNECTIONS_ACTIVE): peak_active,
        (database, MetricName.DB_CONNECTION_UTILISATION): peak_utilisation,
    }
    for caller, fallback, _, observed_hit_ratio in cache_loads.values():
        values[(caller, MetricName.CACHE_HIT_RATIO)] = observed_hit_ratio
        values[(caller, MetricName.CACHE_CONNECTION_ERRORS_PER_S)] = fallback
        values[(caller, MetricName.CACHE_FALLBACK_REQUESTS_PER_S)] = fallback

    effects = tuple(
        MetricEffect(
            service_id=service_id,
            metric_name=name,
            value=float(values[(service_id, name)]),
            start_at=fault.start_at,
            end_at=end_at,
        )
        for service_id, name in sorted(values, key=lambda key: (key[0], _METRIC_ORDER[key[1]]))
    )

    try:
        record = PropagationRecord(
            edges={
                edge_id: EdgePropagation(
                    fallback_requests_per_s=float(load[1]),
                    added_db_queries_per_s=float(load[2]),
                )
                for edge_id, load in cache_loads.items()
            },
            added_db_queries_per_s=float(added_queries),
            added_db_connections_active=added_active,
            peak_db_connection_utilisation=float(peak_utilisation),
            db_connection_utilisation_ceiling=ceiling,
        )
    except ValidationError as exc:
        raise ScenarioConfigurationError(f"propagation record is inconsistent: {exc}") from exc

    return RedisOutagePropagation(effects=effects, record=record)
