"""M7 Stage 2: scenario configuration schema, propagation-profile-v1 and resolver.

ADR-004 clarification 3 and R1; DOMAIN_MODEL.md §3.2, §3.2.1, §3.5.
"""

import ast
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from sentinelops.domain.enums import DependencyKind
from sentinelops.domain.metric_name import MetricName
from sentinelops.simulation.ground_truth import EdgePropagation, PropagationRecord
from sentinelops.simulation.metrics.baseline import DEFAULT_HEALTHY_BASELINE
from sentinelops.simulation.scenarios.config import (
    APPROVED_EDGE_ENDPOINTS,
    DEFAULT_PROPAGATION_PROFILE,
    PROPAGATION_PROFILE_V1,
    PROPAGATION_PROFILES,
    EdgeId,
    FallbackProtection,
    PropagationProfile,
    RedisOutageFault,
    ScenarioConfigurationError,
)
from sentinelops.simulation.scenarios.loader import ScenarioFixtureError, load_scenarios
from sentinelops.simulation.scenarios.models import ExpectedOutcome, ScenarioDefinition
from sentinelops.simulation.scenarios.registry import ScenarioRegistry
from sentinelops.simulation.scenarios.resolver import (
    ResolvedScenarioConfig,
    resolve_scenario_config,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
DB_FIXTURE = REPO_ROOT / "simulation/scenarios/database_connection_exhaustion/scenario.json"

WINDOW_START = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)
WINDOW_END = WINDOW_START + timedelta(hours=2)

# DOMAIN_MODEL.md §3.2 edge table, written literally:
# (caller, callee, kind, request share, timeout ms, baseline cache hit ratio).
APPROVED_EDGES = {
    "E1": ("order-service", "payment-service", "sync_rpc", 0.30, 2000.0, None),
    "E2": ("order-service", "inventory-service", "sync_rpc", 0.60, 1000.0, None),
    "E3": ("order-service", "database", "database", 1.00, 500.0, None),
    "E4": ("payment-service", "database", "database", 1.00, 500.0, None),
    "E5": ("inventory-service", "database", "database", 1.00, 500.0, None),
    "E6": ("inventory-service", "redis-cache", "cache", 0.90, 50.0, 0.90),
    "E7": ("order-service", "redis-cache", "cache", 0.40, 50.0, 0.70),
}

NON_FINITE = [float("nan"), float("inf"), float("-inf"), 10**400]
NOT_A_NUMBER = [True, "0.5", Decimal("0.5"), b"0.5", [0.5]]


def scenario_data(**overrides) -> dict:
    data = {
        "scenario_id": "redis-outage-test-01",
        "name": "Redis outage",
        "description": "Test scenario",
        "seed": 1042,
        "severity": "sev2",
        "reported_service_id": "order-service",
        "window_start": "2026-12-03T10:00:00Z",
        "window_end": "2026-12-03T12:00:00Z",
        "fault_category": "redis_outage",
        "fault": {"start_at": "2026-12-03T10:30:00Z", "failing_fraction": 1.0},
        "incident_title": "Elevated response times on order-service",
        # An enum member, so Python-mode validation (strict) accepts it too.
        "expected_outcome": ExpectedOutcome.DIAGNOSE,
    }
    data.update(overrides)
    if "detected_at" not in overrides:
        # S5.1: detected at the fault start (or window start) unless given.
        fault = data.get("fault")
        data["detected_at"] = fault["start_at"] if isinstance(fault, dict) else data["window_start"]
    return {key: value for key, value in data.items() if value is not None}


def make(**overrides) -> ScenarioDefinition:
    return ScenarioDefinition.model_validate_json(json.dumps(scenario_data(**overrides)))


def make_python(**overrides) -> ScenarioDefinition:
    """Build from Python objects, so non-JSON values (bool, Decimal, nan) reach validation."""

    return ScenarioDefinition.model_validate(scenario_data(**overrides))


def edge_tuple(config) -> tuple:
    return (
        config.source_id,
        config.target_id,
        config.kind.value,
        config.request_share,
        config.timeout_ms,
        config.baseline_cache_hit_ratio,
    )


# --- Profile identity and values -----------------------------------------------------


def test_profile_identity_and_version():
    assert PROPAGATION_PROFILE_V1.name == "propagation-profile-v1"
    assert DEFAULT_PROPAGATION_PROFILE == "propagation-profile-v1"
    assert list(PROPAGATION_PROFILES) == ["propagation-profile-v1"]
    assert PROPAGATION_PROFILES["propagation-profile-v1"] is PROPAGATION_PROFILE_V1


def test_profile_edges_match_the_approved_edge_table():
    assert {
        edge_id.value: edge_tuple(config)
        for edge_id, config in PROPAGATION_PROFILE_V1.edges.items()
    } == APPROVED_EDGES
    assert list(PROPAGATION_PROFILE_V1.edges) == list(EdgeId)


def test_profile_edges_match_the_approved_topology(topology):
    profile_edges = {
        (config.source_id, config.target_id, config.kind)
        for config in PROPAGATION_PROFILE_V1.edges.values()
    }
    topology_edges = {(d.source_id, d.target_id, d.kind) for d in topology.dependencies}

    assert profile_edges == topology_edges
    assert len(PROPAGATION_PROFILE_V1.edges) == len(topology.dependencies) == 7


def test_profile_is_consistent_with_healthy_baseline_v3():
    edges = PROPAGATION_PROFILE_V1.edges
    order = DEFAULT_HEALTHY_BASELINE.metrics_for("order-service")
    payment = DEFAULT_HEALTHY_BASELINE.metrics_for("payment-service")
    inventory = DEFAULT_HEALTHY_BASELINE.metrics_for("inventory-service")
    database = DEFAULT_HEALTHY_BASELINE.metrics_for("database")
    rps = MetricName.REQUEST_RATE_RPS

    assert (
        PROPAGATION_PROFILE_V1.resources.database.db_connections_max
        == (database[MetricName.DB_CONNECTIONS_MAX])
    )
    assert edges[EdgeId.E7].baseline_cache_hit_ratio == order[MetricName.CACHE_HIT_RATIO]
    assert edges[EdgeId.E6].baseline_cache_hit_ratio == inventory[MetricName.CACHE_HIT_RATIO]
    assert payment[rps] == pytest.approx(order[rps] * edges[EdgeId.E1].request_share)
    assert inventory[rps] == pytest.approx(order[rps] * edges[EdgeId.E2].request_share)

    # D22: rate x db_share + rate x cache_share x (1 - hit_ratio), per caller.
    def queries(rate, db_edge, cache_edge=None):
        total = rate * edges[db_edge].request_share
        if cache_edge is not None:
            cache = edges[cache_edge]
            total += rate * cache.request_share * (1 - cache.baseline_cache_hit_ratio)
        return total

    expected = (
        queries(order[rps], EdgeId.E3, EdgeId.E7)
        + queries(payment[rps], EdgeId.E4)
        + queries(inventory[rps], EdgeId.E5, EdgeId.E6)
    )
    assert database[MetricName.DB_QUERIES_PER_S] == pytest.approx(expected)


def test_profile_has_no_fallback_protection_or_fault():
    # The ceiling is a per-scenario setting, never a profile default (ADR-004 R1).
    assert set(type(PROPAGATION_PROFILE_V1).model_fields) == {"name", "edges", "resources"}


def test_no_hard_coded_ceiling_in_production_code():
    src = BACKEND_DIR / "src"
    found = [
        f"{path.relative_to(src)}:{node.lineno}"
        for path in sorted(src.rglob("*.py"))
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Constant) and node.value == 0.85
    ]

    assert found == []


# --- Existing fixture ----------------------------------------------------------------


def test_database_exhaustion_fixture_is_pinned():
    # S11 (ADR-019) added only the "fault" block; every earlier field is unchanged.
    assert json.loads(DB_FIXTURE.read_text(encoding="utf-8")) == {
        "scenario_id": "database-connection-exhaustion-01",
        "name": "Database Connection Exhaustion",
        "description": (
            "An incident where database connection availability becomes insufficient "
            "to handle incoming application requests."
        ),
        "seed": 42,
        "severity": "sev1",
        "reported_service_id": "order-service",
        "window_start": "2026-12-03T10:00:00Z",
        "window_end": "2026-12-03T12:00:00Z",
        "fault_category": "database_connection_exhaustion",
        "fault": {"start_at": "2026-12-03T10:20:00Z", "leaked_connections": 72},
        # S5.1 approved metadata.
        "incident_title": "Request failures on order-service",
        "detected_at": "2026-12-03T10:30:00Z",
        "expected_outcome": "diagnose",
    }


def test_database_exhaustion_fixture_resolves_entirely_from_the_profile():
    scenario = ScenarioDefinition.model_validate_json(DB_FIXTURE.read_text(encoding="utf-8"))
    resolved = resolve_scenario_config(scenario)

    assert scenario.baseline_profile == "propagation-profile-v1"
    assert resolved.profile == "propagation-profile-v1"
    assert dict(resolved.edges) == dict(PROPAGATION_PROFILE_V1.edges)
    assert resolved.resources == PROPAGATION_PROFILE_V1.resources
    assert resolved.fallback_protection == FallbackProtection(enabled=False)
    # S11: the fault (no profile default) resolves with an explicit end time.
    assert resolved.fault.model_dump(mode="json") == {
        "start_at": "2026-12-03T10:20:00Z",
        "end_at": "2026-12-03T12:00:00Z",
        "leaked_connections": 72,
    }


# --- Valid configurations ------------------------------------------------------------


def test_valid_complete_configuration_is_kept_exactly():
    edges = {
        edge_id: {
            "request_share": 0.5,
            "timeout_ms": 123.0,
            **({"baseline_cache_hit_ratio": 0.55} if edge_id in ("E6", "E7") else {}),
        }
        for edge_id in APPROVED_EDGES
    }
    scenario = make(
        baseline_profile="propagation-profile-v1",
        edges=edges,
        resources={"database": {"db_connections_max": 120}},
        fallback_protection={"enabled": True, "db_connection_utilisation_ceiling": 0.85},
        fault={
            "start_at": "2026-12-03T10:30:00Z",
            "end_at": "2026-12-03T11:30:00Z",
            "failing_fraction": 0.5,
        },
    )
    resolved = resolve_scenario_config(scenario)

    for edge_id, config in resolved.edges.items():
        assert config.request_share == 0.5
        assert config.timeout_ms == 123.0
        expected_ratio = 0.55 if config.kind is DependencyKind.CACHE else None
        assert config.baseline_cache_hit_ratio == expected_ratio
        # Endpoints and kind always come from the profile.
        assert edge_tuple(config)[:3] == APPROVED_EDGES[edge_id.value][:3]
    assert resolved.resources.database.db_connections_max == 120
    assert resolved.fallback_protection.db_connection_utilisation_ceiling == 0.85
    assert resolved.fault == RedisOutageFault(
        start_at=WINDOW_START + timedelta(minutes=30),
        end_at=WINDOW_START + timedelta(minutes=90),
        failing_fraction=0.5,
    )


def test_partial_edge_override_keeps_other_profile_values():
    resolved = resolve_scenario_config(make(edges={"E6": {"baseline_cache_hit_ratio": 0.8}}))
    e6 = resolved.edges[EdgeId.E6]

    assert e6.baseline_cache_hit_ratio == 0.8
    assert (e6.request_share, e6.timeout_ms) == (0.90, 50.0)
    for edge_id in EdgeId:
        if edge_id is not EdgeId.E6:
            assert resolved.edges[edge_id] == PROPAGATION_PROFILE_V1.edges[edge_id]


@pytest.mark.parametrize(
    "override,field,value",
    [
        ({"E1": {"request_share": 0.0}}, "request_share", 0.0),  # boundary
        ({"E2": {"request_share": 1.0}}, "request_share", 1.0),  # boundary
        ({"E3": {"timeout_ms": 0.001}}, "timeout_ms", 0.001),
        ({"E7": {"baseline_cache_hit_ratio": 0.0}}, "baseline_cache_hit_ratio", 0.0),
        ({"E7": {"baseline_cache_hit_ratio": 1.0}}, "baseline_cache_hit_ratio", 1.0),
        ({"E4": {"timeout_ms": 750}}, "timeout_ms", 750.0),  # int stored as float
    ],
)
def test_explicit_overrides_are_preserved(override, field, value):
    resolved = resolve_scenario_config(make(edges=override))
    (edge_id,) = override

    assert getattr(resolved.edges[EdgeId(edge_id)], field) == value


def test_override_equal_to_profile_value_is_accepted():
    resolved = resolve_scenario_config(make(edges={"E6": {"request_share": 0.90}}))

    assert resolved.edges == PROPAGATION_PROFILE_V1.edges


def test_resources_override_replaces_profile_value():
    resolved = resolve_scenario_config(make(resources={"database": {"db_connections_max": 1}}))

    assert resolved.resources.database.db_connections_max == 1


def test_fault_without_end_resolves_to_window_end():
    scenario = make()
    resolved = resolve_scenario_config(scenario)

    assert scenario.fault.end_at is None
    assert resolved.fault.end_at == WINDOW_END
    assert resolved.fault.start_at == WINDOW_START + timedelta(minutes=30)


def test_fault_may_start_at_window_start_and_end_at_window_end():
    scenario = make(
        fault={
            "start_at": "2026-12-03T10:00:00Z",
            "end_at": "2026-12-03T12:00:00Z",
            "failing_fraction": 1.0,
        }
    )

    assert resolve_scenario_config(scenario).fault.start_at == WINDOW_START


def test_omitted_fallback_protection_resolves_to_disabled():
    resolved = resolve_scenario_config(make())

    assert resolved.fallback_protection == FallbackProtection(enabled=False)
    assert resolved.fallback_protection.db_connection_utilisation_ceiling is None


def test_explicitly_disabled_protection_is_allowed_for_redis_outage():
    resolved = resolve_scenario_config(make(fallback_protection={"enabled": False}))

    assert resolved.fallback_protection.enabled is False


def test_redis_outage_without_fault_is_allowed_at_this_stage():
    resolved = resolve_scenario_config(make(fault=None))

    assert resolved.fault is None


# --- Unknown fields -------------------------------------------------------------------


@pytest.mark.parametrize(
    "overrides",
    [
        {"extra": 1},
        {"edges": {"E6": {"request_share": 0.5, "extra": 1}}},
        {"edges": {"E8": {"request_share": 0.5}}},
        {"edges": {"e6": {"request_share": 0.5}}},
        {"resources": {"database": {"db_connections_max": 100, "extra": 1}}},
        {"resources": {"cache": {"db_connections_max": 100}}},
        {"resources": {"database": {"db_connections_max": 100}, "extra": {}}},
        {
            "fallback_protection": {
                "enabled": True,
                "db_connection_utilisation_ceiling": 0.8,
                "extra": 1,
            }
        },
        {"fault": {"start_at": "2026-12-03T10:30:00Z", "failing_fraction": 1.0, "extra": 1}},
        {"health_thresholds": {"unhealthy_error_rate": 0.5}},  # deferred (A11)
    ],
)
def test_unknown_fields_are_rejected(overrides):
    with pytest.raises(ValidationError):
        make(**overrides)


def test_non_string_edge_key_is_rejected():
    with pytest.raises(ValidationError):
        make_python(edges={b"E6": {"request_share": 0.5}})


def test_unknown_profile_is_rejected():
    with pytest.raises(ValidationError, match="unknown propagation profile"):
        make(baseline_profile="propagation-profile-v0")


# --- Invalid numbers ------------------------------------------------------------------

FLOAT_FIELDS = [
    ("edges", lambda v: {"edges": {"E6": {"request_share": v}}}),
    ("edges", lambda v: {"edges": {"E6": {"timeout_ms": v}}}),
    ("edges", lambda v: {"edges": {"E6": {"baseline_cache_hit_ratio": v}}}),
    (
        "fallback",
        lambda v: {
            "fallback_protection": {"enabled": True, "db_connection_utilisation_ceiling": v}
        },
    ),
    ("fault", lambda v: {"fault": {"start_at": "2026-12-03T10:30:00Z", "failing_fraction": v}}),
]


@pytest.mark.parametrize("value", NON_FINITE, ids=["nan", "inf", "-inf", "huge-int"])
@pytest.mark.parametrize("builder", [b for _, b in FLOAT_FIELDS])
def test_non_finite_numbers_are_rejected(builder, value):
    with pytest.raises(ValidationError):
        make_python(**builder(value))


@pytest.mark.parametrize("value", NOT_A_NUMBER, ids=["bool", "str", "decimal", "bytes", "list"])
@pytest.mark.parametrize("builder", [b for _, b in FLOAT_FIELDS])
def test_non_numbers_are_rejected(builder, value):
    with pytest.raises(ValidationError):
        make_python(**builder(value))


def test_json_nan_and_infinity_are_rejected():
    for literal in ("NaN", "Infinity", "-Infinity"):
        raw = json.dumps(scenario_data(edges={"E6": {"request_share": 0.5}})).replace(
            "0.5", literal
        )
        with pytest.raises(ValidationError):
            ScenarioDefinition.model_validate_json(raw)


@pytest.mark.parametrize(
    "overrides",
    [
        {"edges": {"E6": {"request_share": -0.01}}},
        {"edges": {"E6": {"request_share": 1.01}}},
        {"edges": {"E6": {"timeout_ms": 0}}},
        {"edges": {"E6": {"timeout_ms": -5}}},
        {"edges": {"E6": {"baseline_cache_hit_ratio": -0.1}}},
        {"edges": {"E6": {"baseline_cache_hit_ratio": 1.1}}},
        {"fallback_protection": {"enabled": True, "db_connection_utilisation_ceiling": 0}},
        {"fallback_protection": {"enabled": True, "db_connection_utilisation_ceiling": 1}},
        {"fallback_protection": {"enabled": True, "db_connection_utilisation_ceiling": 1.2}},
        {"fault": {"start_at": "2026-12-03T10:30:00Z", "failing_fraction": 0}},
        {"fault": {"start_at": "2026-12-03T10:30:00Z", "failing_fraction": 1.01}},
        {"resources": {"database": {"db_connections_max": 0}}},
        {"resources": {"database": {"db_connections_max": -1}}},
        {"resources": {"database": {"db_connections_max": 100.0}}},
        {"resources": {"database": {"db_connections_max": 100.5}}},
        {"resources": {"database": {"db_connections_max": "100"}}},
    ],
)
def test_out_of_range_values_are_rejected(overrides):
    with pytest.raises(ValidationError):
        make(**overrides)


@pytest.mark.parametrize("value", [True, Decimal(100), 100.0, "100"])
def test_connection_count_must_be_a_strict_int(value):
    with pytest.raises(ValidationError):
        make_python(resources={"database": {"db_connections_max": value}})


@pytest.mark.parametrize("value", [1, "true", "yes"])
def test_fallback_enabled_must_be_a_strict_bool(value):
    with pytest.raises(ValidationError):
        make(fallback_protection={"enabled": value, "db_connection_utilisation_ceiling": 0.8})


# --- Contradictory settings ---------------------------------------------------------


@pytest.mark.parametrize(
    "overrides,message",
    [
        ({"fallback_protection": {"enabled": True}}, "needs db_connection_utilisation_ceiling"),
        (
            {"fallback_protection": {"enabled": False, "db_connection_utilisation_ceiling": 0.8}},
            "only allowed when fallback protection is enabled",
        ),
        (
            {
                "fault_category": "database_connection_exhaustion",
                "fault": None,
                "fallback_protection": {"enabled": True, "db_connection_utilisation_ceiling": 0.85},
            },
            "applies only to redis_outage",
        ),
        (
            {
                "fault_category": "database_connection_exhaustion",
                "fault": None,
                "fallback_protection": {"enabled": False},
            },
            "applies only to redis_outage",
        ),
        (
            {"fault_category": "payment_service_failure"},
            "must be a PaymentFailureFault, got RedisOutageFault",
        ),
        (
            {"fault": {"start_at": "2026-12-03T09:59:00Z", "failing_fraction": 1.0}},
            "inside the scenario window",
        ),
        (
            {"fault": {"start_at": "2026-12-03T12:00:00Z", "failing_fraction": 1.0}},
            "inside the scenario window",
        ),
        (
            {
                "fault": {
                    "start_at": "2026-12-03T10:30:00Z",
                    "end_at": "2026-12-03T12:00:01Z",
                    "failing_fraction": 1.0,
                }
            },
            "must not be after window_end",
        ),
        (
            {
                "fault": {
                    "start_at": "2026-12-03T10:30:00Z",
                    "end_at": "2026-12-03T10:30:00Z",
                    "failing_fraction": 1.0,
                }
            },
            "end_at must be after start_at",
        ),
        ({"edges": {}}, "omitted rather than empty"),
        ({"edges": {"E6": {}}}, "at least one value"),
        ({"edges": {"E6": {"request_share": None}}}, "must be omitted, not null"),
    ],
)
def test_contradictory_settings_are_rejected(overrides, message):
    with pytest.raises(ValidationError, match=message):
        make(**overrides)


@pytest.mark.parametrize("edge_id", ["E1", "E2", "E3", "E4", "E5"])
def test_cache_hit_ratio_on_a_non_cache_edge_fails_resolution(edge_id):
    scenario = make(edges={edge_id: {"baseline_cache_hit_ratio": 0.5}})

    with pytest.raises(ScenarioConfigurationError, match="applies only to cache edges") as info:
        resolve_scenario_config(scenario)

    assert isinstance(info.value.__cause__, ValidationError)


def test_resolver_rejects_non_scenarios():
    with pytest.raises(TypeError):
        resolve_scenario_config(scenario_data())


def test_loader_rejects_a_fixture_with_invalid_configuration(tmp_path):
    fixture_dir = tmp_path / "bad"
    fixture_dir.mkdir()
    (fixture_dir / "scenario.json").write_text(
        json.dumps(scenario_data(edges={"E6": {"request_share": 2}})), encoding="utf-8"
    )

    with pytest.raises(ScenarioFixtureError):
        load_scenarios(tmp_path, ScenarioRegistry())


# --- Resolved model rules -------------------------------------------------------------


def resolved_kwargs(**overrides) -> dict:
    kwargs = resolve_scenario_config(make()).model_dump()
    kwargs.update(overrides)
    return kwargs


def test_resolved_config_round_trips_through_json():
    resolved = resolve_scenario_config(make())

    assert ResolvedScenarioConfig.model_validate_json(resolved.model_dump_json()) == resolved


@pytest.mark.parametrize(
    "overrides,message",
    [
        ({"edges": {"E1": PROPAGATION_PROFILE_V1.edges[EdgeId.E1].model_dump()}}, "missing E2"),
        (
            {"fault": {"start_at": WINDOW_START, "end_at": None, "failing_fraction": 1.0}},
            "explicit end_at",
        ),
        ({"fault_category": "database_connection_exhaustion"}, "must be a DatabaseExhaustionFault"),
        (
            {
                "fault": None,
                "fault_category": "database_connection_exhaustion",
                "fallback_protection": {"enabled": True, "db_connection_utilisation_ceiling": 0.8},
            },
            "applies only to redis_outage",
        ),
        ({"window_end": WINDOW_START}, "window_start must be before window_end"),
        ({"extra": 1}, "Extra inputs"),
    ],
)
def test_resolved_config_rejects_incomplete_or_contradictory_values(overrides, message):
    with pytest.raises(ValidationError, match=message):
        ResolvedScenarioConfig.model_validate(resolved_kwargs(**overrides))


def test_resolved_config_requires_every_field():
    for field in ResolvedScenarioConfig.model_fields:
        kwargs = resolved_kwargs()
        del kwargs[field]
        with pytest.raises(ValidationError):
            ResolvedScenarioConfig.model_validate(kwargs)


# --- Completeness, determinism, immutability --------------------------------------------


def test_resolved_config_is_complete():
    resolved = resolve_scenario_config(make())
    dumped = resolved.model_dump(mode="json")

    assert set(dumped) == {
        "profile",
        "fault_category",
        "window_start",
        "window_end",
        "edges",
        "resources",
        "fallback_protection",
        "fault",
    }
    assert list(dumped["edges"]) == [edge_id.value for edge_id in EdgeId]
    for edge in dumped["edges"].values():
        assert {"source_id", "target_id", "kind", "request_share", "timeout_ms"} <= set(edge)
    assert dumped["resources"] == {"database": {"db_connections_max": 100}}
    assert dumped["fault"]["end_at"] == "2026-12-03T12:00:00Z"


def test_resolution_is_deterministic_and_independent_of_override_order():
    forward = make(edges={"E7": {"timeout_ms": 40}, "E6": {"timeout_ms": 30}})
    backward = make(edges={"E6": {"timeout_ms": 30}, "E7": {"timeout_ms": 40}})

    first = resolve_scenario_config(forward).model_dump_json()

    assert resolve_scenario_config(forward).model_dump_json() == first
    assert resolve_scenario_config(backward).model_dump_json() == first


def test_resolution_is_identical_across_hash_seeds(tmp_path):
    code = (
        "import json, sys\n"
        "from sentinelops.simulation.scenarios.models import ScenarioDefinition\n"
        "from sentinelops.simulation.scenarios.resolver import resolve_scenario_config\n"
        "s = ScenarioDefinition.model_validate_json(sys.stdin.read())\n"
        "print(resolve_scenario_config(s).model_dump_json())\n"
    )
    payload = json.dumps(scenario_data(edges={"E7": {"timeout_ms": 40}, "E6": {"timeout_ms": 30}}))
    outputs = set()

    for seed in ("0", "1", "12345"):
        env = {**os.environ, "PYTHONPATH": str(BACKEND_DIR / "src"), "PYTHONHASHSEED": seed}
        result = subprocess.run(
            [sys.executable, "-c", code],
            input=payload,
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        outputs.add(result.stdout)

    assert len(outputs) == 1


def test_resolution_does_not_mutate_its_inputs():
    scenario = make(edges={"E6": {"baseline_cache_hit_ratio": 0.8}})
    scenario_before = scenario.model_dump_json()
    profile_before = PROPAGATION_PROFILE_V1.model_dump_json()

    resolve_scenario_config(scenario)

    assert scenario.model_dump_json() == scenario_before
    assert PROPAGATION_PROFILE_V1.model_dump_json() == profile_before
    assert PROPAGATION_PROFILE_V1.edges[EdgeId.E6].baseline_cache_hit_ratio == 0.90


def test_configuration_mappings_and_models_are_read_only():
    scenario = make(edges={"E6": {"timeout_ms": 30}})
    resolved = resolve_scenario_config(scenario)

    with pytest.raises(TypeError):
        resolved.edges[EdgeId.E1] = resolved.edges[EdgeId.E2]
    with pytest.raises(TypeError):
        scenario.edges[EdgeId.E7] = scenario.edges[EdgeId.E6]
    with pytest.raises(TypeError):
        PROPAGATION_PROFILE_V1.edges[EdgeId.E1] = PROPAGATION_PROFILE_V1.edges[EdgeId.E2]
    with pytest.raises(ValidationError):
        resolved.profile = "other"
    with pytest.raises(ValidationError):
        resolved.edges[EdgeId.E1].request_share = 0.1


# --- PropagationRecord --------------------------------------------------------------


def record_kwargs(**overrides) -> dict:
    kwargs = {
        "edges": {
            "E6": {"fallback_requests_per_s": 64.8, "added_db_queries_per_s": 58.32},
            "E7": {"fallback_requests_per_s": 48.0, "added_db_queries_per_s": 33.6},
        },
        "added_db_queries_per_s": 91.92,
        "added_db_connections_active": 13,
        "peak_db_connection_utilisation": 0.48,
        "db_connection_utilisation_ceiling": 0.85,
    }
    kwargs.update(overrides)
    return kwargs


def test_valid_propagation_record():
    record = PropagationRecord.model_validate(record_kwargs())

    assert list(record.edges) == [EdgeId.E6, EdgeId.E7]
    assert record.edges[EdgeId.E6] == EdgePropagation(
        fallback_requests_per_s=64.8, added_db_queries_per_s=58.32
    )
    assert PropagationRecord.model_validate_json(record.model_dump_json()) == record


def test_peak_equal_to_ceiling_is_allowed_and_ceiling_is_optional():
    PropagationRecord.model_validate(record_kwargs(peak_db_connection_utilisation=0.85))
    PropagationRecord.model_validate(record_kwargs(db_connection_utilisation_ceiling=None))


@pytest.mark.parametrize(
    "overrides,message",
    [
        ({"peak_db_connection_utilisation": 0.86}, "exceeds the ceiling"),
        ({"added_db_queries_per_s": 90.0}, "does not equal the sum"),
        (
            {
                "edges": {"E3": {"fallback_requests_per_s": 1.0, "added_db_queries_per_s": 1.0}},
                "added_db_queries_per_s": 1.0,
            },
            "only for cache edges",
        ),
        ({"edges": {}, "added_db_queries_per_s": 0.0}, "at least one cache edge"),
        ({"added_db_connections_active": -1}, "greater than or equal to 0"),
        ({"added_db_connections_active": 13.0}, "valid integer"),
        ({"added_db_connections_active": True}, "valid integer"),
        ({"peak_db_connection_utilisation": 1.5}, "less than or equal to 1"),
        ({"peak_db_connection_utilisation": float("nan")}, "finite"),
        ({"added_db_queries_per_s": float("inf")}, "finite"),
        ({"db_connection_utilisation_ceiling": 1.0}, "less than 1"),
        ({"extra": 1}, "Extra inputs"),
    ],
)
def test_invalid_propagation_record_is_rejected(overrides, message):
    with pytest.raises(ValidationError, match=message):
        PropagationRecord.model_validate(record_kwargs(**overrides))


def test_negative_edge_propagation_is_rejected():
    with pytest.raises(ValidationError):
        EdgePropagation(fallback_requests_per_s=-1.0, added_db_queries_per_s=0.0)


# --- Direct construction invariants (M7 Stage 2 review correction 2) ------------------


def edges_with(edge_id: str, **changes) -> dict:
    edges = {key.value: config.model_dump() for key, config in PROPAGATION_PROFILE_V1.edges.items()}
    edges[edge_id] = {**edges[edge_id], **changes}
    return edges


def test_profile_endpoints_come_from_the_single_approved_definition():
    assert list(APPROVED_EDGE_ENDPOINTS) == list(EdgeId)
    for edge_id, config in PROPAGATION_PROFILE_V1.edges.items():
        approved = APPROVED_EDGE_ENDPOINTS[edge_id]
        assert (config.source_id, config.target_id, config.kind) == (
            approved.source_id,
            approved.target_id,
            approved.kind,
        )


def test_approved_endpoints_match_the_approved_topology(topology):
    approved = {(e.source_id, e.target_id, e.kind) for e in APPROVED_EDGE_ENDPOINTS.values()}

    assert approved == {(d.source_id, d.target_id, d.kind) for d in topology.dependencies}


def test_approved_endpoints_are_read_only():
    with pytest.raises(TypeError):
        APPROVED_EDGE_ENDPOINTS[EdgeId.E1] = APPROVED_EDGE_ENDPOINTS[EdgeId.E2]
    with pytest.raises(ValidationError):
        APPROVED_EDGE_ENDPOINTS[EdgeId.E1].target_id = "database"


@pytest.mark.parametrize("profile", ["no-such-profile", "propagation-profile-v0"])
def test_resolved_config_rejects_unknown_profile(profile):
    with pytest.raises(ValidationError, match="unknown propagation profile"):
        ResolvedScenarioConfig.model_validate(resolved_kwargs(profile=profile))


@pytest.mark.parametrize("profile", ["", "Propagation-Profile-V1", 1])
def test_resolved_config_rejects_malformed_profile(profile):
    with pytest.raises(ValidationError):
        ResolvedScenarioConfig.model_validate(resolved_kwargs(profile=profile))


def test_resolved_config_rejects_unexpected_edge():
    edges = edges_with("E1")
    edges["E8"] = edges["E1"]

    with pytest.raises(ValidationError):
        ResolvedScenarioConfig.model_validate(resolved_kwargs(edges=edges))


@pytest.mark.parametrize("missing", [edge_id.value for edge_id in EdgeId])
def test_resolved_config_rejects_each_missing_edge(missing):
    edges = edges_with("E1")
    del edges[missing]

    with pytest.raises(ValidationError, match=f"missing {missing}"):
        ResolvedScenarioConfig.model_validate(resolved_kwargs(edges=edges))


@pytest.mark.parametrize(
    "edge_id,changes",
    [
        pytest.param("E1", {"source_id": "inventory-service"}, id="wrong-source"),
        pytest.param("E3", {"target_id": "payment-service"}, id="wrong-target"),
        pytest.param("E2", {"kind": "database"}, id="wrong-kind"),
        pytest.param(
            "E3", {"kind": "cache", "baseline_cache_hit_ratio": 0.5}, id="non-cache-edge-as-cache"
        ),
        pytest.param(
            "E6",
            {"source_id": "order-service"},
            id="cache-edge-moved-to-other-caller",
        ),
    ],
)
def test_resolved_config_rejects_edges_that_differ_from_the_approved_topology(edge_id, changes):
    with pytest.raises(ValidationError, match=f"edge {edge_id} must be"):
        ResolvedScenarioConfig.model_validate(resolved_kwargs(edges=edges_with(edge_id, **changes)))


def test_resolved_config_rejects_swapped_edges():
    edges = edges_with("E1")
    edges["E6"], edges["E7"] = edges["E7"], edges["E6"]

    with pytest.raises(ValidationError, match="edge E6 must be"):
        ResolvedScenarioConfig.model_validate(resolved_kwargs(edges=edges))


@pytest.mark.parametrize("edge_id", ["E1", "E2", "E3", "E4", "E5"])
def test_resolved_config_rejects_cache_hit_ratio_on_non_cache_edge(edge_id):
    edges = edges_with(edge_id, baseline_cache_hit_ratio=0.5)

    with pytest.raises(ValidationError, match="applies only to cache edges"):
        ResolvedScenarioConfig.model_validate(resolved_kwargs(edges=edges))


@pytest.mark.parametrize("edge_id", ["E6", "E7"])
def test_resolved_config_rejects_cache_edge_without_hit_ratio(edge_id):
    edges = edges_with(edge_id, baseline_cache_hit_ratio=None)

    with pytest.raises(ValidationError, match="needs baseline_cache_hit_ratio"):
        ResolvedScenarioConfig.model_validate(resolved_kwargs(edges=edges))


@pytest.mark.parametrize(
    "window_end,message",
    [
        (WINDOW_START + timedelta(hours=6, seconds=1), "must not exceed 6 hours"),
        (WINDOW_START + timedelta(hours=7), "must not exceed 6 hours"),
        (WINDOW_START, "window_start must be before window_end"),
        (WINDOW_START - timedelta(minutes=1), "window_start must be before window_end"),
    ],
)
def test_resolved_config_rejects_invalid_window(window_end, message):
    kwargs = resolved_kwargs(window_end=window_end, fault=None)

    with pytest.raises(ValidationError, match=message):
        ResolvedScenarioConfig.model_validate(kwargs)


def test_resolved_config_accepts_a_six_hour_window():
    kwargs = resolved_kwargs(window_end=WINDOW_START + timedelta(hours=6))

    assert ResolvedScenarioConfig.model_validate(kwargs).window_end == (
        WINDOW_START + timedelta(hours=6)
    )


@pytest.mark.parametrize(
    "overrides,message",
    [
        (
            {
                "fault": {
                    "start_at": WINDOW_START - timedelta(minutes=1),
                    "end_at": WINDOW_END,
                    "failing_fraction": 1.0,
                }
            },
            "inside the scenario window",
        ),
        (
            {
                "fault": {
                    "start_at": WINDOW_START,
                    "end_at": WINDOW_END + timedelta(seconds=1),
                    "failing_fraction": 1.0,
                }
            },
            "must not be after window_end",
        ),
        ({"fallback_protection": {"enabled": True}}, "needs db_connection_utilisation_ceiling"),
        (
            {
                "fault": None,
                "fault_category": "payment_service_failure",
                "fallback_protection": {"enabled": True, "db_connection_utilisation_ceiling": 0.8},
            },
            "applies only to redis_outage",
        ),
    ],
)
def test_resolved_config_keeps_fault_and_fallback_rules(overrides, message):
    with pytest.raises(ValidationError, match=message):
        ResolvedScenarioConfig.model_validate(resolved_kwargs(**overrides))


def test_profile_with_wrong_endpoints_is_rejected():
    edges = edges_with("E4", target_id="redis-cache")

    with pytest.raises(ValidationError, match="edge E4 must be"):
        PropagationProfile(
            name="propagation-profile-test",
            edges=edges,
            resources=PROPAGATION_PROFILE_V1.resources,
        )


def test_resolver_output_satisfies_every_direct_construction_invariant():
    resolved = resolve_scenario_config(make(edges={"E7": {"timeout_ms": 40}}))

    assert ResolvedScenarioConfig.model_validate(resolved.model_dump()) == resolved
