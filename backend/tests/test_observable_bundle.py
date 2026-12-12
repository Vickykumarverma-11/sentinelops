"""ObservableEvidence: ownership, ordering, window and leakage (M8.2; health checks M8.3)."""

import json
import os
import subprocess
import sys
import typing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from sentinelops.domain.enums import HealthCheckType, HealthStatus
from sentinelops.domain.health_check import HealthCheckResult
from sentinelops.domain.log_event import LogEvent
from sentinelops.domain.metric_name import MetricName
from sentinelops.domain.metric_snapshot import MetricSnapshot
from sentinelops.evidence.bundle import ObservableEvidence

BACKEND_DIR = Path(__file__).resolve().parents[1]
INCIDENT = "INC-AB4B24"
W0 = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
W1 = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)


def _snapshot(n: int, *, incident: str = INCIDENT, timestamp: datetime = W0) -> MetricSnapshot:
    return MetricSnapshot(
        id=f"{incident}-MET-{n:04d}",
        incident_id=incident,
        service_id="payment-service",
        timestamp=timestamp,
        values={MetricName.ERROR_RATE: 0.001},
    )


def _event(n: int, *, incident: str = INCIDENT, timestamp: datetime = W0) -> LogEvent:
    return LogEvent(
        id=f"{incident}-LOG-{n:04d}",
        incident_id=incident,
        service_id="order-service",
        timestamp=timestamp,
        level="info",
        message="Periodic request summary",
        attributes={"requests": 1},
    )


def _check(n: int, *, incident: str = INCIDENT, timestamp: datetime = W0) -> HealthCheckResult:
    return HealthCheckResult(
        id=f"{incident}-HC-{n:04d}",
        incident_id=incident,
        service_id="redis-cache",
        timestamp=timestamp,
        check_type=HealthCheckType.LIVENESS,
        status=HealthStatus.UNHEALTHY,
    )


def _bundle(**overrides: object) -> ObservableEvidence:
    values: dict[str, object] = {
        "incident_id": INCIDENT,
        "window_start": W0,
        "window_end": W1,
        "metric_snapshots": (_snapshot(1), _snapshot(2, timestamp=W1)),
        "log_events": (_event(1), _event(2, timestamp=W1)),
        "health_checks": (),
    }
    values.update(overrides)
    return ObservableEvidence(**values)


def test_valid_bundle_and_json_round_trip():
    bundle = _bundle()

    assert ObservableEvidence.model_validate_json(bundle.model_dump_json()) == bundle


def test_empty_tuples_are_allowed():
    assert _bundle(metric_snapshots=(), log_events=()).log_events == ()


def test_bundle_is_frozen():
    bundle = _bundle()

    with pytest.raises(ValidationError):
        bundle.log_events = ()  # type: ignore[misc]


@pytest.mark.parametrize(
    "extra", ["propagation", "resolved_config", "hidden", "ground_truth", "scenario_id"]
)
def test_hidden_fields_are_rejected(extra):
    with pytest.raises(ValidationError):
        _bundle(**{extra: {}})


@pytest.mark.parametrize(
    "overrides",
    [
        {"metric_snapshots": (_snapshot(1, incident="INC-AB4B25"),)},
        {"log_events": (_event(1, incident="INC-AB4B25"),)},
    ],
)
def test_items_from_another_incident_are_rejected(overrides):
    with pytest.raises(ValidationError, match="another incident"):
        _bundle(**overrides)


@pytest.mark.parametrize(
    "timestamp", [W0 - timedelta(microseconds=1), W1 + timedelta(microseconds=1)]
)
def test_items_outside_the_window_are_rejected(timestamp):
    with pytest.raises(ValidationError, match="outside the incident window"):
        _bundle(log_events=(_event(1, timestamp=timestamp),))


def test_duplicate_ids_are_rejected():
    with pytest.raises(ValidationError, match="duplicate evidence ID"):
        _bundle(log_events=(_event(1), _event(1)))


@pytest.mark.parametrize(
    "overrides",
    [
        {"log_events": (_event(2), _event(1))},
        {"metric_snapshots": (_snapshot(2), _snapshot(1))},
    ],
)
def test_unordered_items_are_rejected(overrides):
    with pytest.raises(ValidationError, match="strictly increasing"):
        _bundle(**overrides)


@pytest.mark.parametrize(
    ("start", "end"), [(W1, W0), (W0, W0), (W0, W0 + timedelta(hours=6, microseconds=1))]
)
def test_invalid_windows_are_rejected(start, end):
    with pytest.raises(ValidationError):
        _bundle(window_start=start, window_end=end, metric_snapshots=(), log_events=())


def test_six_hour_window_is_accepted():
    _bundle(window_end=W0 + timedelta(hours=6))


def test_evidence_of_the_wrong_type_is_rejected():
    with pytest.raises(ValidationError):
        _bundle(metric_snapshots=(_event(1),))


def test_field_types_are_domain_types_only():
    hints = typing.get_type_hints(ObservableEvidence)
    modules = set()

    def walk(annotation):
        for argument in typing.get_args(annotation):
            walk(argument)
        origin = typing.get_origin(annotation)
        target = annotation if origin is None else origin
        module = getattr(target, "__module__", "")
        if module.startswith("sentinelops"):
            modules.add(module)

    for name in ObservableEvidence.model_fields:
        walk(hints[name])

    assert modules
    assert all(module.startswith("sentinelops.domain.") for module in modules)


def _json_keys(node) -> set[str]:
    if isinstance(node, dict):
        keys = set(node)
        for value in node.values():
            keys |= _json_keys(value)
        return keys
    if isinstance(node, list):
        return set().union(*(_json_keys(item) for item in node)) if node else set()
    return set()


def test_serialized_bundle_has_no_hidden_keys():
    keys = _json_keys(json.loads(_bundle().model_dump_json()))

    assert keys.isdisjoint(
        {
            "propagation",
            "resolved_config",
            "fallback_protection",
            "failing_fraction",
            "added_db_queries_per_s",
            "edges",
            "E6",
            "E7",
            "scenario_id",
            "seed",
            "fault",
        }
    )


_SCRIPT = """
import sys
from sentinelops.evidence.bundle import ObservableEvidence
bundle = ObservableEvidence.model_validate_json(sys.stdin.read())
loaded = sorted(m for m in sys.modules if m.startswith("sentinelops."))
assert not any(m.startswith(("sentinelops.simulation", "sentinelops.evaluation"))
               for m in loaded), loaded
print(len(bundle.log_events))
"""


def test_loading_a_bundle_does_not_import_simulation_or_evaluation():
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    env["PYTHONPATH"] = os.pathsep.join(
        filter(None, [str(BACKEND_DIR / "src"), env.get("PYTHONPATH")])
    )
    result = subprocess.run(
        [sys.executable, "-c", _SCRIPT],
        input=_bundle().model_dump_json(),
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout.strip() == "2"


# --- Health checks (M8.3) -----------------------------------------------------------------


def _with_checks(**overrides: object) -> ObservableEvidence:
    return _bundle(health_checks=(_check(1), _check(2, timestamp=W1)), **overrides)


def test_bundle_with_health_checks_round_trips():
    bundle = _with_checks()

    assert ObservableEvidence.model_validate_json(bundle.model_dump_json()) == bundle
    assert [c.id for c in bundle.health_checks] == ["INC-AB4B24-HC-0001", "INC-AB4B24-HC-0002"]


def test_health_checks_field_is_required():
    values = _bundle().model_dump()
    del values["health_checks"]

    with pytest.raises(ValidationError, match="health_checks"):
        ObservableEvidence.model_validate(values)


def test_empty_health_checks_are_a_valid_generic_bundle():
    assert _bundle(health_checks=()).health_checks == ()


def test_health_checks_from_another_incident_are_rejected():
    with pytest.raises(ValidationError, match="health_checks: .* belongs to another incident"):
        _bundle(health_checks=(_check(1, incident="INC-AB4B25"),))


@pytest.mark.parametrize(
    "timestamp", [W0 - timedelta(microseconds=1), W1 + timedelta(microseconds=1)]
)
def test_health_checks_outside_the_window_are_rejected(timestamp):
    with pytest.raises(ValidationError, match="outside the incident window"):
        _bundle(health_checks=(_check(1, timestamp=timestamp),))


def test_duplicate_health_check_ids_are_rejected():
    with pytest.raises(ValidationError, match="duplicate evidence ID"):
        _bundle(health_checks=(_check(1), _check(1)))


def test_unordered_health_checks_are_rejected():
    with pytest.raises(ValidationError, match="strictly increasing"):
        _bundle(health_checks=(_check(2), _check(1)))


@pytest.mark.parametrize(
    "overrides",
    [
        {"health_checks": (_event(3),)},
        {"health_checks": (_snapshot(3),)},
        {"log_events": (_check(3),)},
        {"metric_snapshots": (_check(3),)},
    ],
    ids=["log-as-hc", "met-as-hc", "hc-as-log", "hc-as-met"],
)
def test_evidence_in_the_wrong_collection_is_rejected(overrides):
    with pytest.raises(ValidationError):
        _bundle(**overrides)


def test_ids_are_unique_across_all_three_collections():
    bundle = _with_checks()
    ids = [
        item.id
        for items in (bundle.metric_snapshots, bundle.log_events, bundle.health_checks)
        for item in items
    ]

    # The type segment (MET/LOG/HC) makes cross-collection collisions impossible
    # for valid evidence; the bundle still checks one shared ID set.
    assert len(set(ids)) == len(ids) == 6
