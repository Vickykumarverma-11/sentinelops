"""Generic health-check evidence generator (M8.3)."""

import ast
import inspect
import itertools
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

import sentinelops.simulation.health.generator as generator_module
from sentinelops.domain.enums import HealthCheckType, HealthStatus
from sentinelops.domain.errors import (
    InvalidDependencyCheckCallerError,
    UnknownDependencyEdgeError,
    UnknownHealthCheckServiceError,
)
from sentinelops.domain.health_check import HealthCheckResult
from sentinelops.domain.identifiers import MAX_EVIDENCE_SEQUENCE
from sentinelops.simulation.health.generator import (
    DuplicateHealthCheckError,
    HealthCheckEvidenceIdExhaustedError,
    HealthCheckOutsideWindowError,
    HealthCheckSpec,
    InvalidHealthCheckWindowError,
    generate_health_checks,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
INCIDENT = "INC-AB4B24"
W0 = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
W1 = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
LIVENESS = HealthCheckType.LIVENESS
READINESS = HealthCheckType.READINESS
DEPENDENCY = HealthCheckType.DEPENDENCY


def _spec(service_id="order-service", timestamp=W0, check_type=LIVENESS, **overrides):
    return HealthCheckSpec(
        service_id=service_id,
        timestamp=timestamp,
        check_type=check_type,
        status=overrides.pop("status", HealthStatus.HEALTHY),
        **overrides,
    )


def _generate(topology, specs, **overrides):
    arguments = {
        "incident_id": INCIDENT,
        "window_start": W0,
        "window_end": W1,
        "topology": topology,
        "specs": specs,
    }
    arguments.update(overrides)
    return generate_health_checks(**arguments)


# --- Spec validation reuses the domain rules ---------------------------------------


def test_spec_is_frozen_and_forbids_extra_fields():
    spec = _spec()

    with pytest.raises(ValidationError):
        spec.status = HealthStatus.UNHEALTHY  # type: ignore[misc]

    with pytest.raises(ValidationError):
        _spec(scenario_id="redis-outage-protected-fallback-01")

    with pytest.raises(ValidationError):
        _spec(id="INC-AB4B24-HC-0001")


def test_dependency_spec_requires_a_target():
    with pytest.raises(ValidationError, match="require a target_service_id"):
        _spec(check_type=DEPENDENCY)


@pytest.mark.parametrize("check_type", [LIVENESS, READINESS])
def test_non_dependency_spec_forbids_a_target(check_type):
    with pytest.raises(ValidationError, match="Only dependency checks"):
        _spec(check_type=check_type, target_service_id="database")


def test_unknown_status_forbids_a_response_time():
    with pytest.raises(ValidationError, match="requires response_time_ms=None"):
        _spec(status=HealthStatus.UNKNOWN, response_time_ms=10.0)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("response_time_ms", -1.0),
        ("response_time_ms", float("inf")),
        ("response_time_ms", "12.5"),
        ("response_time_ms", True),
        ("detail", "x" * 501),
        ("detail", b"x"),
        ("service_id", "Order"),
        ("timestamp", datetime(2026, 12, 3, 10, 0)),
        ("status", "fine"),
    ],
)
def test_spec_fields_use_the_domain_constraints(field, value):
    with pytest.raises(ValidationError):
        _spec(**{field: value})


def test_spec_field_types_are_the_domain_types():
    for name in ("target_service_id", "response_time_ms", "detail"):
        domain = HealthCheckResult.model_fields[name]
        spec = HealthCheckSpec.model_fields[name]
        assert spec.annotation == domain.annotation
        assert spec.metadata == domain.metadata


# --- Generation and IDs --------------------------------------------------------------


def test_fields_are_copied_and_ids_are_sequential(topology):
    specs = (
        _spec("database", W0, READINESS, response_time_ms=3.5, detail="ok"),
        _spec(
            "order-service",
            W0,
            DEPENDENCY,
            target_service_id="redis-cache",
            status=HealthStatus.UNHEALTHY,
        ),
        _spec("redis-cache", W1, LIVENESS, status=HealthStatus.UNKNOWN),
    )
    results = _generate(topology, specs)

    assert [r.id for r in results] == [f"{INCIDENT}-HC-000{n}" for n in (1, 2, 3)]
    assert all(r.incident_id == INCIDENT for r in results)
    assert (
        results[0].service_id,
        results[0].check_type,
        results[0].response_time_ms,
        results[0].detail,
    ) == ("database", READINESS, 3.5, "ok")
    assert (results[1].target_service_id, results[1].status) == (
        "redis-cache",
        HealthStatus.UNHEALTHY,
    )
    assert results[2].status is HealthStatus.UNKNOWN and results[2].response_time_ms is None


def test_empty_specs_give_no_results(topology):
    assert _generate(topology, ()) == ()
    assert _generate(topology, []) == ()


def test_order_is_timestamp_service_check_type_target(topology):
    later = W0 + timedelta(minutes=5)
    specs = [
        _spec("order-service", later, LIVENESS),
        _spec("order-service", W0, DEPENDENCY, target_service_id="redis-cache"),
        _spec("order-service", W0, DEPENDENCY, target_service_id="database"),
        _spec("order-service", W0, READINESS),
        _spec("order-service", W0, LIVENESS),
        _spec("database", W0, READINESS),
    ]
    results = _generate(topology, specs)

    assert [
        (r.timestamp, r.service_id, r.check_type.value, r.target_service_id) for r in results
    ] == [
        (W0, "database", "readiness", None),
        (W0, "order-service", "liveness", None),
        (W0, "order-service", "readiness", None),
        (W0, "order-service", "dependency", "database"),
        (W0, "order-service", "dependency", "redis-cache"),
        (later, "order-service", "liveness", None),
    ]


def test_every_permutation_gives_identical_output(topology):
    specs = [
        _spec("order-service", W0, DEPENDENCY, target_service_id="payment-service"),
        _spec("payment-service", W0, LIVENESS, status=HealthStatus.DEGRADED),
        _spec("order-service", W0, LIVENESS),
        _spec("redis-cache", W0 + timedelta(minutes=5), READINESS, status=HealthStatus.UNHEALTHY),
    ]
    expected = [r.model_dump_json() for r in _generate(topology, specs)]

    for permutation in itertools.permutations(specs):
        assert [r.model_dump_json() for r in _generate(topology, list(permutation))] == expected


# --- Rejections ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "duplicate",
    [
        _spec("order-service", W0, LIVENESS),
        _spec("order-service", W0, LIVENESS, status=HealthStatus.UNHEALTHY),
        _spec("order-service", W0, LIVENESS, response_time_ms=1.0),
    ],
    ids=["identical", "different-status", "different-response-time"],
)
def test_duplicate_checks_are_rejected(topology, duplicate):
    with pytest.raises(DuplicateHealthCheckError, match="Duplicate liveness check"):
        _generate(topology, [_spec("order-service", W0, LIVENESS), duplicate])


def test_same_check_at_different_times_or_targets_is_not_a_duplicate(topology):
    specs = [
        _spec("order-service", W0, DEPENDENCY, target_service_id="database"),
        _spec("order-service", W0, DEPENDENCY, target_service_id="redis-cache"),
        _spec(
            "order-service",
            W0 + timedelta(microseconds=1),
            DEPENDENCY,
            target_service_id="database",
        ),
    ]

    assert len(_generate(topology, specs)) == 3


def test_unknown_service_is_rejected(topology):
    with pytest.raises(UnknownHealthCheckServiceError):
        _generate(topology, [_spec("billing-service")])


@pytest.mark.parametrize("caller", ["database", "redis-cache"])
def test_non_application_dependency_caller_is_rejected(topology, caller):
    with pytest.raises(InvalidDependencyCheckCallerError):
        _generate(topology, [_spec(caller, W0, DEPENDENCY, target_service_id="database")])


@pytest.mark.parametrize(
    ("caller", "target"),
    [
        ("payment-service", "redis-cache"),
        ("database", "order-service"),
        ("inventory-service", "order-service"),
        ("order-service", "billing"),
    ],
)
def test_non_edges_are_rejected(topology, caller, target):
    with pytest.raises((UnknownDependencyEdgeError, InvalidDependencyCheckCallerError)):
        _generate(topology, [_spec(caller, W0, DEPENDENCY, target_service_id=target)])


def test_one_invalid_spec_rejects_the_whole_batch(topology):
    specs = [_spec("order-service"), _spec("billing-service")]

    with pytest.raises(UnknownHealthCheckServiceError):
        _generate(topology, specs)


@pytest.mark.parametrize("timestamp", [W0, W1])
def test_window_boundaries_are_inclusive(topology, timestamp):
    assert len(_generate(topology, [_spec(timestamp=timestamp)])) == 1


@pytest.mark.parametrize(
    "timestamp", [W0 - timedelta(microseconds=1), W1 + timedelta(microseconds=1)]
)
def test_timestamps_outside_the_window_are_rejected(topology, timestamp):
    with pytest.raises(HealthCheckOutsideWindowError):
        _generate(topology, [_spec(timestamp=timestamp)])


@pytest.mark.parametrize(
    ("start", "end"),
    [(W1, W0), (W0, W0), (W0, W0 + timedelta(hours=6, microseconds=1))],
)
def test_invalid_windows_are_rejected(topology, start, end):
    with pytest.raises(InvalidHealthCheckWindowError):
        _generate(topology, [], window_start=start, window_end=end)


def test_six_hour_window_is_accepted(topology):
    assert _generate(topology, [], window_end=W0 + timedelta(hours=6)) == ()


@pytest.mark.parametrize(
    ("start", "end"),
    [(datetime(2026, 12, 3, 10), W1), (W0, "2026-12-03T12:00:00Z")],
)
def test_naive_or_string_window_is_rejected(topology, start, end):
    with pytest.raises(ValidationError):
        _generate(topology, [], window_start=start, window_end=end)


def _many_specs(count: int) -> list[HealthCheckSpec]:
    return [_spec("order-service", W0 + timedelta(microseconds=k), LIVENESS) for k in range(count)]


def test_9999_checks_are_accepted(topology):
    results = _generate(topology, _many_specs(MAX_EVIDENCE_SEQUENCE))

    assert len(results) == 9_999
    assert results[-1].id == f"{INCIDENT}-HC-9999"


def test_10000_checks_are_rejected_before_any_result_is_built(topology, monkeypatch):
    specs = _many_specs(MAX_EVIDENCE_SEQUENCE + 1)

    def no_results(**_):
        raise AssertionError("a HealthCheckResult was built before the budget check")

    monkeypatch.setattr(generator_module, "HealthCheckResult", no_results)

    with pytest.raises(HealthCheckEvidenceIdExhaustedError, match="10000 HC evidence IDs"):
        _generate(topology, specs)


@pytest.mark.parametrize("specs", [set(), {}, (s for s in ()), "abc", None])
def test_specs_must_be_a_tuple_or_list(topology, specs):
    with pytest.raises(TypeError):
        _generate(topology, specs)


def test_specs_must_contain_only_health_check_specs(topology):
    with pytest.raises(TypeError, match=r"specs\[1\]"):
        _generate(topology, [_spec(), _spec().model_dump()])


def test_topology_type_is_checked():
    with pytest.raises(TypeError):
        _generate("topology", [])


@pytest.mark.parametrize("incident_id", ["INC-xyz", "AB4B24", 1])
def test_invalid_incident_id_is_rejected(topology, incident_id):
    with pytest.raises(ValidationError):
        _generate(topology, [], incident_id=incident_id)


def test_results_are_frozen(topology):
    (result,) = _generate(topology, [_spec()])

    with pytest.raises(ValidationError):
        result.status = HealthStatus.UNHEALTHY  # type: ignore[misc]


# --- Determinism and boundaries ---------------------------------------------------------

_SCRIPT = """
from datetime import UTC, datetime, timedelta
from sentinelops.domain.dependency import Dependency
from sentinelops.domain.enums import Criticality, DependencyKind, ServiceKind
from sentinelops.domain.service import Service
from sentinelops.domain.topology import ServiceTopology
from sentinelops.simulation.health.generator import HealthCheckSpec, generate_health_checks

services = tuple(Service(id=s, display_name=s, kind=k) for s, k in (
    ("order-service", ServiceKind.APPLICATION), ("database", ServiceKind.DATABASE),
    ("redis-cache", ServiceKind.CACHE)))
dependencies = (
    Dependency(source_id="order-service", target_id="database",
               kind=DependencyKind.DATABASE, criticality=Criticality.HARD),
    Dependency(source_id="order-service", target_id="redis-cache",
               kind=DependencyKind.CACHE, criticality=Criticality.SOFT),
)
topology = ServiceTopology(services=services, dependencies=dependencies)
w0 = datetime(2026, 12, 3, 10, tzinfo=UTC)
specs = {
    HealthCheckSpec(service_id=s, timestamp=w0 + timedelta(minutes=5 * k),
                    check_type="liveness", status="healthy")
    for s in ("order-service", "database", "redis-cache") for k in range(10)
}
results = generate_health_checks(incident_id="INC-AB4B24", window_start=w0,
                                 window_end=w0 + timedelta(hours=1), topology=topology,
                                 specs=list(specs))
print("\\n".join(r.model_dump_json() for r in results))
"""


def _run_with_hash_seed(hash_seed: str) -> str:
    env = {**os.environ, "PYTHONHASHSEED": hash_seed, "PYTHONDONTWRITEBYTECODE": "1"}
    env["PYTHONPATH"] = os.pathsep.join(
        filter(None, [str(BACKEND_DIR / "src"), env.get("PYTHONPATH")])
    )
    result = subprocess.run(
        [sys.executable, "-c", _SCRIPT], env=env, capture_output=True, text=True, check=True
    )
    return result.stdout


def test_output_is_identical_across_hash_seeds():
    # The input list comes from a set, so its order differs between seeds.
    outputs = {_run_with_hash_seed(seed) for seed in ("0", "1", "12345")}

    assert len(outputs) == 1
    assert len(outputs.pop().splitlines()) == 30


_FORBIDDEN_IMPORTS = (
    "random",
    "secrets",
    "uuid",
    "sentinelops.simulation.scenarios",
    "sentinelops.simulation.propagation",
    "sentinelops.simulation.ground_truth",
    "sentinelops.simulation.run",
    "sentinelops.simulation.health_specs",
)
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


def _tree() -> ast.Module:
    return ast.parse(Path(inspect.getfile(generator_module)).read_text(encoding="utf-8"))


def test_generator_imports_nothing_hidden_or_random():
    for node in ast.walk(_tree()):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0
            names = [node.module or "", *(f"{node.module}.{a.name}" for a in node.names)]
        for name in names:
            for forbidden in _FORBIDDEN_IMPORTS:
                assert name != forbidden and not name.startswith(f"{forbidden}.")


def test_generator_uses_no_clock_or_randomness():
    for node in ast.walk(_tree()):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            assert (node.value.id, node.attr) not in _FORBIDDEN_CALLS


def test_signature_takes_observable_inputs_only():
    assert set(inspect.signature(generate_health_checks).parameters) == {
        "incident_id",
        "window_start",
        "window_end",
        "topology",
        "specs",
    }
