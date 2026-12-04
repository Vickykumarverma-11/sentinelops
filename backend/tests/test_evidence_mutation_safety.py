"""Application-level evidence mutation safety (DOMAIN_MODEL.md §6.3).

Pydantic's frozen models can still be bypassed by low-level operations
(``model_copy(update=...)``, ``model_construct()``, ``object.__setattr__``).
These tests don't re-test Pydantic. They verify the project's own guarantees:

1. Production code never uses a validation-bypassing operation.
2. The serialized-data path (JSON), which stored evidence will be loaded
   through, enforces the same identity rules as the constructor.
3. Nothing reachable from a constructed evidence object is mutable.
"""

import ast
import json
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path
from types import MappingProxyType

import pytest
from pydantic import ValidationError

from sentinelops.domain.enums import HealthCheckType, HealthStatus, LogLevel
from sentinelops.domain.evidence import Evidence
from sentinelops.domain.health_check import HealthCheckResult
from sentinelops.domain.log_event import LogEvent
from sentinelops.domain.metric_snapshot import MetricSnapshot

PRODUCTION_ROOT = Path(__file__).resolve().parents[1] / "src" / "sentinelops"
TIMESTAMP = datetime(2026, 11, 27, 10, 0, tzinfo=UTC)

# Method names that construct or copy a model without running validation.
FORBIDDEN_METHODS = frozenset({"model_copy", "model_construct"})
# object.<name>(...) bypasses a frozen model's __setattr__/__delattr__.
FORBIDDEN_OBJECT_DUNDERS = frozenset({"__setattr__", "__delattr__"})


def find_validation_bypasses(source: str) -> list[str]:
    """Return a description of each validation-bypassing operation in ``source``."""
    findings = []

    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Attribute):
            continue
        if node.attr in FORBIDDEN_METHODS:
            findings.append(f"line {node.lineno}: .{node.attr}")
        elif node.attr == "__dict__":
            findings.append(f"line {node.lineno}: .__dict__")
        elif (
            node.attr in FORBIDDEN_OBJECT_DUNDERS
            and isinstance(node.value, ast.Name)
            and node.value.id == "object"
        ):
            findings.append(f"line {node.lineno}: object.{node.attr}")

    return findings


# ------------------------------------------- 1. no bypasses in production code


@pytest.mark.parametrize(
    "snippet",
    [
        "event.model_copy(update={'id': 'x'})",
        "event.model_copy(deep=True)",
        "LogEvent.model_construct(id='x')",
        "copy = event.model_copy",
        "object.__setattr__(event, 'status', 'healthy')",
        "object.__delattr__(event, 'status')",
        "event.__dict__['status'] = 'healthy'",
    ],
)
def test_scanner_detects_each_bypass_form(snippet):
    # Guards the guard: if the scanner stopped matching, the production scan
    # below would pass vacuously.
    assert find_validation_bypasses(snippet)


def test_scanner_ignores_comments_strings_and_validated_paths():
    source = (
        "# model_copy(update=...) skips validation\n"
        "note = 'model_construct is unsafe'\n"
        "rebuilt = Incident.model_validate({**incident.model_dump(), 'status': s})\n"
        "setattr(namespace, 'x', 1)\n"
    )

    assert find_validation_bypasses(source) == []


def test_production_code_uses_no_validation_bypassing_operations():
    modules = sorted(PRODUCTION_ROOT.rglob("*.py"))
    assert modules, f"no production modules found under {PRODUCTION_ROOT}"

    violations = [
        f"{path.relative_to(PRODUCTION_ROOT)} {finding}"
        for path in modules
        for finding in find_validation_bypasses(path.read_text(encoding="utf-8"))
    ]

    assert violations == [], (
        "Production code must build changed models through a validated path "
        "(constructor or model_validate), never bypass validation:\n" + "\n".join(violations)
    )


# ------------------------------- 2. JSON load path enforces evidence identity


def make_log_event() -> LogEvent:
    return LogEvent(
        id="INC-ABCDEF-LOG-0001",
        incident_id="INC-ABCDEF",
        service_id="order-service",
        timestamp=TIMESTAMP,
        level=LogLevel.ERROR,
        message="Timed out acquiring database connection",
        error_type="PoolTimeoutError",
        attributes={"dependency": "database", "wait_ms": 500, "ratio": 0.5, "retry": True},
    )


def make_health_check() -> HealthCheckResult:
    return HealthCheckResult(
        id="INC-ABCDEF-HC-0001",
        incident_id="INC-ABCDEF",
        service_id="order-service",
        timestamp=TIMESTAMP,
        check_type=HealthCheckType.DEPENDENCY,
        status=HealthStatus.UNHEALTHY,
        target_service_id="database",
        response_time_ms=480.0,
        detail="connection pool exhausted",
    )


def make_metric_snapshot() -> MetricSnapshot:
    return MetricSnapshot(
        id="INC-ABCDEF-MET-0001",
        incident_id="INC-ABCDEF",
        service_id="database",
        timestamp=TIMESTAMP,
        values={
            "db_connections_active": 96,
            "db_connections_max": 100,
            "db_connection_utilisation": 0.96,
        },
    )


EVIDENCE_FACTORIES = [
    pytest.param(make_log_event, id="log-event"),
    pytest.param(make_health_check, id="health-check"),
    pytest.param(make_metric_snapshot, id="metric-snapshot"),
]


@pytest.mark.parametrize("factory", EVIDENCE_FACTORIES)
@pytest.mark.parametrize(
    ("field", "tamper", "expected_message"),
    [
        pytest.param(
            "incident_id",
            lambda ev: "INC-123456",
            "belong to the specified incident",
            id="foreign-incident-id",
        ),
        pytest.param(
            "id",
            lambda ev: ev.id.replace("INC-ABCDEF", "INC-123456"),
            "belong to the specified incident",
            id="id-from-other-incident",
        ),
        pytest.param(
            "id",
            # Any type segment other than the evidence's own (MET for LOG/HC).
            lambda ev: f"{ev.incident_id}-{'HC' if ev.EVIDENCE_TYPE == 'MET' else 'MET'}-0001",
            "evidence type",
            id="wrong-evidence-type",
        ),
    ],
)
def test_json_load_enforces_evidence_identity(factory, field, tamper, expected_message):
    evidence = factory()
    payload = json.loads(evidence.model_dump_json())
    payload[field] = tamper(evidence)

    with pytest.raises(ValidationError, match=expected_message):
        type(evidence).model_validate_json(json.dumps(payload))


# ----------------------------------- 3. nothing reachable is mutable

IMMUTABLE_SCALARS = (str, int, float, bool, type(None), datetime, Enum)


def assert_deeply_immutable(evidence: Evidence) -> None:
    for name in type(evidence).model_fields:
        value = getattr(evidence, name)

        if isinstance(value, MappingProxyType):
            for key, item in value.items():
                assert isinstance(key, str), f"{name} key {key!r} is {type(key).__name__}"
                assert isinstance(item, IMMUTABLE_SCALARS), (
                    f"{name}[{key!r}] is mutable {type(item).__name__}"
                )
        else:
            assert isinstance(value, IMMUTABLE_SCALARS), (
                f"field {name!r} holds mutable {type(value).__name__}"
            )


@pytest.mark.parametrize("factory", EVIDENCE_FACTORIES)
def test_constructed_evidence_is_deeply_immutable(factory):
    assert_deeply_immutable(factory())


@pytest.mark.parametrize("factory", EVIDENCE_FACTORIES)
def test_evidence_restored_from_json_is_deeply_immutable(factory):
    evidence = factory()

    restored = type(evidence).model_validate_json(evidence.model_dump_json())

    assert restored == evidence
    assert_deeply_immutable(restored)


@pytest.mark.parametrize("factory", EVIDENCE_FACTORIES)
def test_evidence_restored_from_python_dump_is_deeply_immutable(factory):
    evidence = factory()

    restored = type(evidence).model_validate(evidence.model_dump())

    assert restored == evidence
    assert_deeply_immutable(restored)
