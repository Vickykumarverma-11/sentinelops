"""Tests for deterministic MetricSnapshot generation (simulation/metrics/generator.py)."""

import ast
import inspect
import os
import subprocess
import sys
import typing
from datetime import UTC, datetime, timedelta, timezone
from itertools import pairwise
from pathlib import Path
from types import MappingProxyType

import pytest
from pydantic import ValidationError

from sentinelops.domain.enums import ServiceKind
from sentinelops.domain.errors import MissingApplicableMetricsError, UnexpectedMetricsError
from sentinelops.domain.identifiers import generate_incident_id
from sentinelops.domain.metric_name import MetricName
from sentinelops.domain.metric_snapshot import MetricSnapshot
from sentinelops.domain.service import Service
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.validation import validate_metric_snapshot_topology
from sentinelops.simulation.metrics import baseline as baseline_module
from sentinelops.simulation.metrics import effects as effects_module
from sentinelops.simulation.metrics import generator as generator_module
from sentinelops.simulation.metrics.baseline import DEFAULT_HEALTHY_BASELINE, HealthyBaseline
from sentinelops.simulation.metrics.effects import MetricEffect, OverlappingMetricEffectsError
from sentinelops.simulation.metrics.generator import (
    DEFAULT_SAMPLING_INTERVAL,
    MAX_EVIDENCE_SEQUENCE,
    EffectOutsideWindowError,
    EvidenceIdExhaustedError,
    InvalidSamplingIntervalError,
    InvalidSamplingWindowError,
    MissingBaselineServiceError,
    UnknownEffectTargetError,
    generate_metric_snapshots,
    sampling_timestamps,
)
from sentinelops.simulation.scenarios.models import FaultCategory, ScenarioDefinition

BACKEND_DIR = Path(__file__).parents[1]
SCENARIO_FIXTURE = (
    BACKEND_DIR.parent / "simulation/scenarios/database_connection_exhaustion/scenario.json"
)

INCIDENT_ID = "INC-A1B2C3"
START = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
END = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)

# Approved topology services that have documented applicable metrics, sorted
# (written literally, not derived). redis-cache has none (ADR-013 D16).
SNAPSHOT_SERVICE_IDS = (
    "database",
    "inventory-service",
    "order-service",
    "payment-service",
)


# Exact metric set per reporting service (ADR-013 D10, D19, D21), written
# literally in MetricName declaration order.
EXPECTED_METRICS = {
    "order-service": (
        "request_rate_rps",
        "error_rate",
        "latency_p50_ms",
        "latency_p99_ms",
        "cache_hit_ratio",
        "cache_connection_errors_per_s",
        "cache_fallback_requests_per_s",
    ),
    "payment-service": ("request_rate_rps", "error_rate", "latency_p50_ms", "latency_p99_ms"),
    "inventory-service": (
        "request_rate_rps",
        "error_rate",
        "latency_p50_ms",
        "latency_p99_ms",
        "cache_hit_ratio",
        "cache_connection_errors_per_s",
        "cache_fallback_requests_per_s",
    ),
    "database": (
        "latency_p99_ms",
        "db_connections_active",
        "db_connections_max",
        "db_connection_wait_ms",
        "db_connection_utilisation",
        "db_queries_per_s",
    ),
}


@pytest.fixture
def generate(topology):
    """Call the generator with valid defaults; keyword overrides replace them."""

    def _generate(**overrides: object) -> tuple[MetricSnapshot, ...]:
        arguments: dict[str, object] = {
            "incident_id": INCIDENT_ID,
            "window_start": START,
            "window_end": END,
            "topology": topology,
            "baseline": DEFAULT_HEALTHY_BASELINE,
        }
        arguments.update(overrides)
        return generate_metric_snapshots(**arguments)

    return _generate


def _single_service_topology(
    service_id: str = "database", kind: ServiceKind = ServiceKind.DATABASE
) -> ServiceTopology:
    return ServiceTopology(
        services=(Service(id=service_id, display_name="Only", kind=kind),),
        dependencies=(),
    )


# --- Sampling timestamps ----------------------------------------------------------


def test_default_interval_is_five_minutes():
    assert DEFAULT_SAMPLING_INTERVAL == timedelta(minutes=5)


def test_aligned_window_includes_start_and_end():
    timestamps = sampling_timestamps(START, END)

    assert len(timestamps) == 25
    assert timestamps[0] == START
    assert timestamps[-1] == END


def test_timestamps_are_evenly_spaced():
    timestamps = sampling_timestamps(START, END)

    assert all(b - a == timedelta(minutes=5) for a, b in pairwise(timestamps))


def test_unaligned_window_end_is_not_forced():
    timestamps = sampling_timestamps(START, START + timedelta(minutes=12))

    assert timestamps == (
        START,
        START + timedelta(minutes=5),
        START + timedelta(minutes=10),
    )


def test_window_shorter_than_interval_has_only_start():
    assert sampling_timestamps(START, START + timedelta(minutes=4)) == (START,)


def test_window_equal_to_interval_has_two_timestamps():
    assert sampling_timestamps(START, START + timedelta(minutes=5)) == (
        START,
        START + timedelta(minutes=5),
    )


def test_custom_interval():
    timestamps = sampling_timestamps(START, END, timedelta(minutes=30))

    assert timestamps == tuple(START + timedelta(minutes=30 * i) for i in range(5))


def test_timestamps_are_utc():
    assert all(ts.tzinfo is UTC for ts in sampling_timestamps(START, END))


def test_zero_offset_timezone_is_normalised_to_utc():
    start = START.replace(tzinfo=timezone(timedelta(0)))

    assert sampling_timestamps(start, END)[0].tzinfo is UTC


# --- Invalid intervals and windows ------------------------------------------------


@pytest.mark.parametrize(
    "interval",
    [
        pytest.param(timedelta(0), id="zero"),
        pytest.param(timedelta(minutes=-5), id="negative"),
        pytest.param(timedelta(seconds=1, microseconds=500), id="sub-second-part"),
        pytest.param(timedelta(milliseconds=500), id="below-one-second"),
    ],
)
def test_invalid_interval_is_rejected(interval, generate):
    with pytest.raises(InvalidSamplingIntervalError):
        sampling_timestamps(START, END, interval)

    with pytest.raises(InvalidSamplingIntervalError):
        generate(interval=interval)


@pytest.mark.parametrize("interval", [300, 300.0, "PT5M", None, True])
def test_non_timedelta_interval_is_rejected(interval, generate):
    with pytest.raises(TypeError):
        sampling_timestamps(START, END, interval)

    with pytest.raises(TypeError):
        generate(interval=interval)


@pytest.mark.parametrize(
    "start,end",
    [
        pytest.param(START, START, id="empty"),
        pytest.param(END, START, id="reversed"),
    ],
)
def test_empty_or_reversed_window_is_rejected(start, end, generate):
    with pytest.raises(InvalidSamplingWindowError):
        sampling_timestamps(start, end)

    with pytest.raises(InvalidSamplingWindowError):
        generate(window_start=start, window_end=end)


@pytest.mark.parametrize(
    "field,value",
    [
        pytest.param("window_start", datetime(2026, 12, 3, 10, 0), id="naive-start"),
        pytest.param("window_end", datetime(2026, 12, 3, 12, 0), id="naive-end"),
        pytest.param(
            "window_start",
            datetime(2026, 12, 3, 10, 0, tzinfo=timezone(timedelta(hours=5, minutes=30))),
            id="offset-start",
        ),
        pytest.param("window_start", "2026-12-03T10:00:00Z", id="string-start"),
        pytest.param("window_end", 1_764_756_000, id="int-end"),
    ],
)
def test_non_utc_window_is_rejected(field, value, generate):
    with pytest.raises(ValidationError):
        generate(**{field: value})


# --- Invalid inputs ---------------------------------------------------------------


@pytest.mark.parametrize(
    "incident_id",
    ["INC-a1b2c3", "INC-A1B2C", "A1B2C3", "INC-A1B2C3-MET-0001", b"INC-A1B2C3", 123, None],
)
def test_invalid_incident_id_is_rejected(incident_id, generate):
    with pytest.raises(ValidationError):
        generate(incident_id=incident_id)


@pytest.mark.parametrize(
    "field,value",
    [
        pytest.param("topology", {"services": ()}, id="topology-dict"),
        pytest.param("baseline", {"database": {}}, id="baseline-dict"),
    ],
)
def test_wrong_input_types_are_rejected(field, value, generate):
    with pytest.raises(TypeError):
        generate(**{field: value})


def test_arguments_are_keyword_only(topology):
    with pytest.raises(TypeError):
        generate_metric_snapshots(  # type: ignore[misc]
            INCIDENT_ID, START, END, topology, DEFAULT_HEALTHY_BASELINE
        )


def test_registry_argument_is_no_longer_accepted(generate):
    # ADR-013 D18: validation uses the domain contract, not the simulation registry.
    with pytest.raises(TypeError):
        generate(registry=object())


# --- Ordering, IDs and coverage ---------------------------------------------------


def test_snapshot_count_is_timestamps_times_services_with_metrics(generate):
    assert len(generate()) == 25 * 4


def test_service_without_applicable_metrics_gets_no_snapshot(generate):
    # ADR-013 D16: no cache metric is invented for redis-cache.
    assert all(s.service_id != "redis-cache" for s in generate())


def test_topology_with_only_a_cache_service_produces_no_snapshots(generate):
    topology = _single_service_topology("redis-cache", ServiceKind.CACHE)

    assert generate(topology=topology) == ()


def test_baseline_entry_for_service_without_applicable_metrics_is_rejected(generate):
    metrics = {k: dict(v) for k, v in DEFAULT_HEALTHY_BASELINE.service_metrics.items()}
    metrics["redis-cache"] = {"cache_hit_ratio": 0.9}

    with pytest.raises(UnexpectedMetricsError, match="redis-cache"):
        generate(baseline=HealthyBaseline(profile="with-cache", service_metrics=metrics))


def test_snapshots_are_ordered_by_timestamp_then_service(generate):
    snapshots = generate()
    keys = [(s.timestamp, s.service_id) for s in snapshots]

    assert keys == sorted(keys)
    assert tuple(s.service_id for s in snapshots[:4]) == SNAPSHOT_SERVICE_IDS


def test_each_service_and_timestamp_appears_exactly_once(generate):
    snapshots = generate()
    pairs = [(s.timestamp, s.service_id) for s in snapshots]
    expected = {(ts, sid) for ts in sampling_timestamps(START, END) for sid in SNAPSHOT_SERVICE_IDS}

    assert len(pairs) == len(set(pairs))
    assert set(pairs) == expected


def test_ids_use_one_sequential_counter_per_incident(generate):
    snapshots = generate()

    assert [s.id for s in snapshots] == [
        f"{INCIDENT_ID}-MET-{n:04d}" for n in range(1, len(snapshots) + 1)
    ]


def test_counter_does_not_restart_per_service(generate):
    database_ids = [s.id for s in generate() if s.service_id == "database"]

    assert database_ids[:3] == [
        f"{INCIDENT_ID}-MET-0001",
        f"{INCIDENT_ID}-MET-0005",
        f"{INCIDENT_ID}-MET-0009",
    ]


def test_snapshots_belong_to_the_incident(generate):
    assert all(s.incident_id == INCIDENT_ID for s in generate())


def test_topology_input_order_does_not_change_output(generate, topology):
    reversed_topology = ServiceTopology(
        services=topology.services[::-1], dependencies=topology.dependencies[::-1]
    )

    assert generate(topology=reversed_topology) == generate()


@pytest.mark.parametrize("service_id", list(EXPECTED_METRICS))
def test_every_snapshot_has_exactly_the_applicable_metrics(service_id, generate):
    # D10 completeness: every applicable metric, nothing else, in declaration order.
    snapshots = [s for s in generate() if s.service_id == service_id]

    assert len(snapshots) == 25
    for snapshot in snapshots:
        assert tuple(name.value for name in snapshot.values) == EXPECTED_METRICS[service_id]


def test_reference_run_has_100_snapshots_and_none_for_redis(generate):
    snapshots = generate()

    assert len(snapshots) == 100
    assert {s.service_id for s in snapshots} == set(EXPECTED_METRICS)
    assert "redis-cache" not in {s.service_id for s in snapshots}


def test_healthy_database_query_rate_is_d22_value(generate):
    database = [s for s in generate() if s.service_id == "database"]

    assert {s.values[MetricName.DB_QUERIES_PER_S] for s in database} == {248.88}


def test_healthy_snapshots_equal_baseline(generate):
    for snapshot in generate():
        assert dict(snapshot.values) == dict(
            DEFAULT_HEALTHY_BASELINE.metrics_for(snapshot.service_id)
        )


def test_snapshots_are_immutable_evidence(generate):
    snapshot = generate()[0]

    assert isinstance(snapshot.values, MappingProxyType)
    assert snapshot.values is not DEFAULT_HEALTHY_BASELINE.metrics_for(snapshot.service_id)

    with pytest.raises(TypeError):
        snapshot.values[MetricName.DB_CONNECTIONS_ACTIVE] = 0.0  # type: ignore[index]


def test_every_snapshot_is_valid_against_topology(generate, topology):
    for snapshot in generate():
        validate_metric_snapshot_topology(snapshot, topology)


def test_smaller_topology_uses_only_its_services(generate):
    snapshots = generate(topology=_single_service_topology())

    assert {s.service_id for s in snapshots} == {"database"}
    assert len(snapshots) == 25


# --- Unknown / missing services and definitions -----------------------------------


def test_topology_service_without_baseline_is_rejected(generate):
    baseline = HealthyBaseline(
        profile="partial",
        service_metrics={
            k: v for k, v in DEFAULT_HEALTHY_BASELINE.service_metrics.items() if k != "database"
        },
    )

    with pytest.raises(MissingBaselineServiceError, match="'database'"):
        generate(baseline=baseline)


def test_unknown_topology_service_is_rejected(generate):
    with pytest.raises(MissingBaselineServiceError, match="'search-service'"):
        generate(topology=_single_service_topology("search-service"))


def test_baseline_missing_an_applicable_metric_is_rejected(generate):
    metrics = {k: dict(v) for k, v in DEFAULT_HEALTHY_BASELINE.service_metrics.items()}
    del metrics["database"][MetricName.DB_CONNECTION_WAIT_MS]

    with pytest.raises(MissingApplicableMetricsError, match="db_connection_wait_ms"):
        generate(baseline=HealthyBaseline(profile="broken", service_metrics=metrics))


def test_baseline_with_unexpected_metric_is_rejected(generate):
    metrics = {k: dict(v) for k, v in DEFAULT_HEALTHY_BASELINE.service_metrics.items()}
    metrics["payment-service"]["cache_fallback_requests_per_s"] = 0.0

    with pytest.raises(UnexpectedMetricsError, match="cache_fallback_requests_per_s"):
        generate(baseline=HealthyBaseline(profile="broken", service_metrics=metrics))


def test_baseline_checked_against_topology_not_service_ids(generate):
    # Without the E7 cache edge, order-service must not report cache metrics (D5, D21).
    services = tuple(
        Service(id=i, display_name=i, kind=k)
        for i, k in [("order-service", ServiceKind.APPLICATION), ("redis-cache", ServiceKind.CACHE)]
    )
    topology = ServiceTopology(services=services, dependencies=())

    with pytest.raises(UnexpectedMetricsError, match="cache_fallback_requests_per_s"):
        generate(topology=topology)


# --- Evidence ID limit ------------------------------------------------------------


def test_max_evidence_sequence_is_9999():
    assert MAX_EVIDENCE_SEQUENCE == 9999


def test_exactly_9999_snapshots_are_allowed(generate):
    snapshots = generate(
        topology=_single_service_topology(),
        window_end=START + timedelta(seconds=9998),
        interval=timedelta(seconds=1),
    )

    assert len(snapshots) == 9999
    assert snapshots[-1].id == f"{INCIDENT_ID}-MET-9999"


def test_10000_snapshots_are_rejected(generate):
    with pytest.raises(EvidenceIdExhaustedError, match="10000"):
        generate(
            topology=_single_service_topology(),
            window_end=START + timedelta(seconds=9999),
            interval=timedelta(seconds=1),
        )


def test_limit_counts_all_services_with_snapshots(generate):
    # 2500 timestamps x 4 services = 10000 IDs.
    with pytest.raises(EvidenceIdExhaustedError, match="10000"):
        generate(window_end=START + timedelta(seconds=2499), interval=timedelta(seconds=1))


def test_limit_does_not_count_services_without_snapshots(generate):
    # 2000 timestamps x 4 services = 8000 IDs; redis-cache would have made it 10000.
    snapshots = generate(window_end=START + timedelta(seconds=1999), interval=timedelta(seconds=1))

    assert len(snapshots) == 8000
    assert snapshots[-1].id == f"{INCIDENT_ID}-MET-8000"


def test_limit_is_checked_before_building_snapshots(generate, monkeypatch):
    def fail(*args: object, **kwargs: object) -> None:
        raise AssertionError("a snapshot was built")

    monkeypatch.setattr(generator_module, "MetricSnapshot", fail)

    with pytest.raises(EvidenceIdExhaustedError):
        generate(window_end=START + timedelta(days=365), interval=timedelta(seconds=1))


# --- Reproducibility --------------------------------------------------------------


def test_repeated_runs_are_identical(generate):
    first = generate()
    second = generate()

    assert first == second
    assert [s.model_dump_json() for s in first] == [s.model_dump_json() for s in second]


def test_different_incidents_differ_only_in_ids(generate):
    other = generate(incident_id="INC-FFFFFF")

    assert [s.id.removeprefix("INC-FFFFFF") for s in other] == [
        s.id.removeprefix(INCIDENT_ID) for s in generate()
    ]


_SUBPROCESS_SCRIPT = """
import hashlib
from datetime import UTC, datetime

from sentinelops.domain.dependency import Dependency
from sentinelops.domain.service import Service
from sentinelops.domain.topology import ServiceTopology
from sentinelops.simulation.metrics.baseline import DEFAULT_HEALTHY_BASELINE
from sentinelops.simulation.metrics.effects import MetricEffect
from sentinelops.simulation.metrics.generator import generate_metric_snapshots

services = tuple(
    Service(id=i, display_name=i, kind=k)
    for i, k in [
        ("order-service", "application"),
        ("payment-service", "application"),
        ("inventory-service", "application"),
        ("database", "database"),
        ("redis-cache", "cache"),
    ]
)
edges = [
    ("order-service", "payment-service", "sync_rpc", "hard"),
    ("order-service", "inventory-service", "sync_rpc", "hard"),
    ("order-service", "database", "database", "hard"),
    ("payment-service", "database", "database", "hard"),
    ("inventory-service", "database", "database", "hard"),
    ("inventory-service", "redis-cache", "cache", "soft"),
    ("order-service", "redis-cache", "cache", "soft"),
]
topology = ServiceTopology(
    services=services,
    dependencies=tuple(
        Dependency(source_id=a, target_id=b, kind=k, criticality=c) for a, b, k, c in edges
    ),
)
start = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
end = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
effects = (
    MetricEffect(service_id="database", metric_name="db_connection_wait_ms", value=90,
                 start_at=datetime(2026, 12, 3, 10, 30, tzinfo=UTC)),
)
snapshots = generate_metric_snapshots(
    incident_id="INC-A1B2C3", window_start=start, window_end=end, topology=topology,
    baseline=DEFAULT_HEALTHY_BASELINE, effects=effects,
)
payload = "\\n".join(s.model_dump_json() for s in snapshots).encode()
print(hashlib.sha256(payload).hexdigest())
"""


def _run_with_hash_seed(hash_seed: str) -> str:
    env = {**os.environ, "PYTHONHASHSEED": hash_seed}
    env["PYTHONPATH"] = os.pathsep.join(
        filter(None, [str(BACKEND_DIR / "src"), env.get("PYTHONPATH")])
    )
    result = subprocess.run(
        [sys.executable, "-c", _SUBPROCESS_SCRIPT],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def test_output_is_identical_across_hash_seeds():
    digests = {_run_with_hash_seed(seed) for seed in ("0", "1", "12345")}

    assert len(digests) == 1
    assert len(digests.pop()) == 64


# --- Fault effects ----------------------------------------------------------------


def _db_effect(**overrides: object) -> MetricEffect:
    data: dict[str, object] = {
        "service_id": "database",
        "metric_name": "db_connection_wait_ms",
        "value": 90,
        "start_at": START + timedelta(minutes=30),
        "end_at": START + timedelta(minutes=60),
    }
    data.update(overrides)
    return MetricEffect(**data)


def test_effect_applies_only_inside_its_interval(generate):
    snapshots = generate(effects=(_db_effect(),))
    database = {
        s.timestamp: s.values[MetricName.DB_CONNECTION_WAIT_MS]
        for s in snapshots
        if s.service_id == "database"
    }

    assert database[START + timedelta(minutes=25)] == 1.0
    assert database[START + timedelta(minutes=30)] == 90.0
    assert database[START + timedelta(minutes=55)] == 90.0
    assert database[START + timedelta(minutes=60)] == 1.0


def test_effect_changes_only_its_target_metric(generate):
    healthy = generate()
    affected = generate(effects=(_db_effect(),))

    differing = [
        (h.service_id, name)
        for h, a in zip(healthy, affected, strict=True)
        for name in h.values
        if h.values[name] != a.values[name]
    ]

    assert set(differing) == {("database", MetricName.DB_CONNECTION_WAIT_MS)}
    assert len(differing) == 6  # 10:30, 10:35, ..., 10:55
    assert [h.id for h in healthy] == [a.id for a in affected]


def test_effects_do_not_change_the_baseline(generate):
    generate(effects=(_db_effect(),))

    assert DEFAULT_HEALTHY_BASELINE.metrics_for("database")[MetricName.DB_CONNECTION_WAIT_MS] == 1.0


def test_effect_order_does_not_change_output(generate):
    effects = (
        _db_effect(),
        _db_effect(metric_name="db_queries_per_s", value=500),
        _db_effect(service_id="order-service", metric_name="error_rate", value=0.4),
    )

    assert generate(effects=effects) == generate(effects=effects[::-1])


def test_effect_starting_before_window_is_active_from_window_start(generate):
    snapshots = generate(effects=(_db_effect(start_at=START - timedelta(hours=1), end_at=None),))

    assert all(
        s.values[MetricName.DB_CONNECTION_WAIT_MS] == 90.0
        for s in snapshots
        if s.service_id == "database"
    )


def test_effect_value_is_validated_by_snapshot_bounds(generate):
    with pytest.raises(ValidationError, match="above its maximum"):
        generate(effects=(_db_effect(metric_name="db_connection_utilisation", value=1.5),))


def test_fractional_effect_on_count_metric_is_rejected(generate):
    with pytest.raises(ValidationError, match="must be a whole number"):
        generate(effects=(_db_effect(metric_name="db_connections_active", value=90.5),))


def test_whole_float_effect_on_count_metric_is_accepted(generate):
    effects = (
        _db_effect(metric_name="db_connections_active", value=90.0),
        _db_effect(metric_name="db_connection_utilisation", value=0.9),
    )

    snapshots = generate(effects=effects)
    affected = next(
        s for s in snapshots if s.service_id == "database" and s.timestamp == effects[0].start_at
    )

    assert affected.values[MetricName.DB_CONNECTIONS_ACTIVE] == 90.0
    assert affected.values[MetricName.DB_CONNECTION_UTILISATION] == 0.9


def test_effect_breaking_utilisation_consistency_is_rejected(generate):
    # D6: changing active connections alone leaves utilisation at 0.35.
    with pytest.raises(ValidationError, match="db_connection_utilisation must equal"):
        generate(effects=(_db_effect(metric_name="db_connections_active", value=90),))


def test_effect_on_service_without_snapshots_is_rejected(generate):
    with pytest.raises(UnknownEffectTargetError, match="redis-cache"):
        generate(effects=(_db_effect(service_id="redis-cache"),))


def test_effect_on_service_outside_topology_is_rejected(generate):
    with pytest.raises(UnknownEffectTargetError, match="search-service"):
        generate(effects=(_db_effect(service_id="search-service"),))


def test_effect_on_metric_not_reported_by_service_is_rejected(generate):
    with pytest.raises(UnknownEffectTargetError, match="error_rate"):
        generate(effects=(_db_effect(metric_name="error_rate"),))


@pytest.mark.parametrize(
    "start_at,end_at",
    [
        pytest.param(END + timedelta(seconds=1), None, id="starts-after-window"),
        pytest.param(START - timedelta(hours=1), START, id="ends-at-window-start"),
    ],
)
def test_effect_outside_window_is_rejected(start_at, end_at, generate):
    with pytest.raises(EffectOutsideWindowError):
        generate(effects=(_db_effect(start_at=start_at, end_at=end_at),))


def test_overlapping_effects_are_rejected(generate):
    with pytest.raises(OverlappingMetricEffectsError):
        generate(effects=(_db_effect(), _db_effect(value=50, end_at=None)))


def test_effects_must_be_a_tuple(generate):
    with pytest.raises(TypeError):
        generate(effects=[_db_effect()])


# --- Determinism and GroundTruth boundary (static) --------------------------------

_METRIC_GENERATION_MODULES = (baseline_module, effects_module, generator_module)

_FORBIDDEN_CALLS = {
    ("datetime", "now"),
    ("datetime", "utcnow"),
    ("datetime", "today"),
    ("date", "today"),
    ("time", "time"),
    ("uuid", "uuid4"),
    ("uuid", "uuid1"),
    ("os", "urandom"),
}


def _module_tree(module: object) -> ast.Module:
    return ast.parse(Path(inspect.getfile(module)).read_text(encoding="utf-8"))


@pytest.mark.parametrize("module", _METRIC_GENERATION_MODULES, ids=lambda m: m.__name__)
def test_no_clock_randomness_or_uuid_in_metric_generation(module):
    for node in ast.walk(_module_tree(module)):
        if isinstance(node, ast.Import | ast.ImportFrom):
            names = [alias.name for alias in node.names]
            module_name = getattr(node, "module", None) or ""
            assert "random" not in names and module_name != "random"
            assert "secrets" not in names and module_name != "secrets"

        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            assert (node.value.id, node.attr) not in _FORBIDDEN_CALLS


@pytest.mark.parametrize("module", _METRIC_GENERATION_MODULES, ids=lambda m: m.__name__)
def test_metric_generation_does_not_import_scenarios(module):
    for node in ast.walk(_module_tree(module)):
        if isinstance(node, ast.ImportFrom):
            assert not (node.module or "").startswith("sentinelops.simulation.scenarios")

        if isinstance(node, ast.Import):
            assert not any(
                alias.name.startswith("sentinelops.simulation.scenarios") for alias in node.names
            )


def test_generator_signature_takes_only_observable_inputs():
    hints = typing.get_type_hints(generate_metric_snapshots)
    parameters = set(inspect.signature(generate_metric_snapshots).parameters)

    assert parameters == {
        "incident_id",
        "window_start",
        "window_end",
        "topology",
        "baseline",
        "interval",
        "effects",
    }
    assert not any(
        hidden in repr(hint)
        for hint in hints.values()
        for hidden in ("ScenarioDefinition", "FaultCategory", "GroundTruth", "Any")
    )


# --- No label leakage at runtime --------------------------------------------------


def test_generated_evidence_contains_no_scenario_labels(topology):
    scenario = ScenarioDefinition.model_validate_json(SCENARIO_FIXTURE.read_text(encoding="utf-8"))
    effects = (
        MetricEffect(
            service_id="database",
            metric_name="db_connection_wait_ms",
            value=99,
            start_at=scenario.window_start + timedelta(minutes=30),
        ),
    )

    # How a simulation-side caller passes observable data only.
    snapshots = generate_metric_snapshots(
        incident_id=generate_incident_id(scenario.scenario_id, scenario.seed),
        window_start=scenario.window_start,
        window_end=scenario.window_end,
        topology=topology,
        baseline=DEFAULT_HEALTHY_BASELINE,
        effects=effects,
    )
    serialized = "\n".join(s.model_dump_json() for s in snapshots)
    labels = [
        scenario.scenario_id,
        scenario.name,
        scenario.description,
        *(category.value for category in FaultCategory),
        "fault_category",
        "scenario",
    ]

    assert snapshots
    for label in labels:
        assert label.lower() not in serialized.lower(), label


def test_snapshot_schema_has_no_label_fields():
    forbidden = {"scenario_id", "seed", "fault_category", "expected_outcome", "role"}

    assert forbidden.isdisjoint(MetricSnapshot.model_fields)
