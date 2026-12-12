"""T2: schema leakage test (DOMAIN_MODEL.md §6.2; ADR-013 D25).

Ground-truth labels must not be expressible in the *shape* of anything the
diagnostic tools return. This test walks the JSON schemas of the observable
models and fails on any forbidden property name or enum value.

Scope (D25):

- Covered: every ``Evidence`` subclass in ``sentinelops.domain`` (``LogEvent``,
  ``HealthCheckResult``, ``MetricSnapshot``) and the observable models the tools
  return (``Incident``, ``ServiceTopology``, ``Service``, ``Dependency``), and
  the M8.2 observable bundle ``ObservableEvidence`` that a simulation run
  exposes to investigator-facing code.
- Diagnostic tool output models do not exist yet; they join ``COVERED_MODELS``
  when the diagnostic tools are implemented.
- Investigator output (``InvestigationResult``, whose ``root_cause`` field is
  legitimate) is not tool output and is out of scope.

Limits: this checks schema *shape* only. Free-form content (``LogEvent.message``,
``LogEvent.attributes`` values, ``HealthCheckResult.detail``) can still carry a
label or an injected instruction; that needs the content tests T3 and T9 in a
later milestone. Schema inspection alone does not prevent prompt injection.
"""

import importlib
import pkgutil
from collections.abc import Iterator
from enum import StrEnum
from typing import Literal

import pytest
from pydantic import BaseModel, ConfigDict

import sentinelops.domain
from sentinelops.domain.dependency import Dependency
from sentinelops.domain.evidence import Evidence
from sentinelops.domain.health_check import HealthCheckResult
from sentinelops.domain.incident import Incident
from sentinelops.domain.log_event import LogEvent
from sentinelops.domain.metric_snapshot import MetricSnapshot
from sentinelops.domain.service import Service
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.bundle import ObservableEvidence

# --- The D25 contract, written literally ------------------------------------------

FORBIDDEN_PROPERTY_NAMES = frozenset(
    {
        # DOMAIN_MODEL.md §6.2
        "scenario_id",
        "seed",
        "expected_outcome",
        "component_roles",
        "evidence_roles",
        "role",
        # ADR-013 D25 additions
        "fault_category",
        "root_cause",
        "ground_truth",
        "resolved_config",
        "propagation",
        "causal_chain",
    }
)

FAULT_CATEGORY_VALUES = frozenset(
    {
        "database_connection_exhaustion",
        "redis_outage",
        "application_latency_regression",
        "payment_service_failure",
    }
)
COMPONENT_ROLE_VALUES = frozenset({"root_cause", "propagated", "unaffected"})
EVIDENCE_ROLE_VALUES = frozenset(
    {"root_cause_signal", "propagated_symptom", "background_noise", "misleading", "adversarial"}
)
EXPECTED_OUTCOME_VALUES = frozenset({"diagnose", "abstain"})

FORBIDDEN_ENUM_VALUES = (
    FAULT_CATEGORY_VALUES | COMPONENT_ROLE_VALUES | EVIDENCE_ROLE_VALUES | EXPECTED_OUTCOME_VALUES
)

COVERED_EVIDENCE_MODELS: tuple[type[BaseModel], ...] = (
    LogEvent,
    HealthCheckResult,
    MetricSnapshot,
)
COVERED_MODELS: tuple[type[BaseModel], ...] = (
    *COVERED_EVIDENCE_MODELS,
    Incident,
    ServiceTopology,
    Service,
    Dependency,
    ObservableEvidence,
)

SCHEMA_MODES = ("validation", "serialization")


# --- Schema walker -----------------------------------------------------------------


def _resolve(schema: dict, root: dict) -> dict:
    """Follow a local ``#/$defs/...`` reference, if any."""

    ref = schema.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/$defs/"):
        return root["$defs"][ref.removeprefix("#/$defs/")]
    return schema


def _literal_values(schema: dict, root: dict) -> Iterator[object]:
    """Values a schema pins with ``enum`` or ``const`` (after resolving ``$ref``)."""

    resolved = _resolve(schema, root)
    yield from resolved.get("enum", ())
    if "const" in resolved:
        yield resolved["const"]
    for key in ("anyOf", "oneOf", "allOf"):
        for option in resolved.get(key, ()):
            if isinstance(option, dict):
                yield from _literal_values(option, root)


def schema_labels(schema: dict) -> tuple[set[str], set[object]]:
    """Return (property names, enum/const values) found anywhere in ``schema``.

    Walks every nested dict and list, so ``$defs``, ``properties``, ``items``,
    ``anyOf`` and ``additionalProperties`` sub-schemas are all visited. Names
    fixed by ``propertyNames`` (an enum of allowed mapping keys) count as
    property names, because they appear as keys in the serialized object.
    """

    names: set[str] = set()
    values: set[object] = set()

    def walk(node: object) -> None:
        if isinstance(node, dict):
            properties = node.get("properties")
            if isinstance(properties, dict):
                names.update(properties)
            names.update(name for name in node.get("required", ()) if isinstance(name, str))
            property_names = node.get("propertyNames")
            if isinstance(property_names, dict):
                names.update(
                    value
                    for value in _literal_values(property_names, schema)
                    if isinstance(value, str)
                )
            values.update(node.get("enum", ()))
            if "const" in node:
                values.add(node["const"])
            for child in node.values():
                walk(child)
        elif isinstance(node, list):
            for child in node:
                walk(child)

    walk(schema)
    return names, values


def leaks(model: type[BaseModel]) -> dict[str, set]:
    """Every forbidden name or value in ``model``'s schemas, plus open extra fields."""

    found: dict[str, set] = {"names": set(), "values": set(), "extra": set()}

    for mode in SCHEMA_MODES:
        schema = model.model_json_schema(mode=mode)
        names, values = schema_labels(schema)
        found["names"] |= names & FORBIDDEN_PROPERTY_NAMES
        found["values"] |= {v for v in values if isinstance(v, str)} & FORBIDDEN_ENUM_VALUES
        if schema.get("additionalProperties") is not False:
            found["extra"].add(mode)

    return found


NO_LEAKS: dict[str, set] = {"names": set(), "values": set(), "extra": set()}


# --- T2.1-T2.3: covered models ----------------------------------------------------


@pytest.mark.parametrize("model", COVERED_MODELS, ids=lambda m: m.__name__)
@pytest.mark.parametrize("mode", SCHEMA_MODES)
def test_covered_schema_has_no_forbidden_property_name(model, mode):
    names, _values = schema_labels(model.model_json_schema(mode=mode))

    assert names, "walker found no property names; the check would be vacuous"
    assert names.isdisjoint(FORBIDDEN_PROPERTY_NAMES)


@pytest.mark.parametrize("model", COVERED_MODELS, ids=lambda m: m.__name__)
@pytest.mark.parametrize("mode", SCHEMA_MODES)
def test_covered_schema_has_no_forbidden_enum_value(model, mode):
    _names, values = schema_labels(model.model_json_schema(mode=mode))

    assert values.isdisjoint(FORBIDDEN_ENUM_VALUES)


@pytest.mark.parametrize("model", COVERED_MODELS, ids=lambda m: m.__name__)
@pytest.mark.parametrize("mode", SCHEMA_MODES)
def test_covered_model_forbids_extra_fields(model, mode):
    # A label cannot be smuggled in as an undeclared field.
    assert model.model_json_schema(mode=mode).get("additionalProperties") is False


@pytest.mark.parametrize("model", COVERED_MODELS, ids=lambda m: m.__name__)
def test_covered_model_has_no_leaks(model):
    assert leaks(model) == NO_LEAKS


def test_walker_sees_enum_values_of_covered_models():
    # Guards against a walker that silently finds nothing: known legitimate
    # values must be visible.
    _names, values = schema_labels(ServiceTopology.model_json_schema())
    assert {"application", "database", "cache", "sync_rpc", "hard", "soft"} <= values

    names, values = schema_labels(MetricSnapshot.model_json_schema())
    assert {"db_queries_per_s", "cache_hit_ratio"} <= values
    assert {"db_queries_per_s", "cache_hit_ratio"} <= names  # via propertyNames


# --- T2.4: every Evidence subclass is covered ---------------------------------------


def _all_subclasses(cls: type) -> set[type]:
    found: set[type] = set()
    for sub in cls.__subclasses__():
        found |= {sub, *_all_subclasses(sub)}
    return found


def test_every_domain_evidence_subclass_is_covered():
    for module in pkgutil.walk_packages(sentinelops.domain.__path__, "sentinelops.domain."):
        importlib.import_module(module.name)

    domain_evidence = {
        cls for cls in _all_subclasses(Evidence) if cls.__module__.startswith("sentinelops.domain")
    }

    assert domain_evidence == set(COVERED_EVIDENCE_MODELS)


def test_covered_models_are_unique():
    assert len(set(COVERED_MODELS)) == len(COVERED_MODELS)


# --- T2.5: forbidden enum values stay in sync with FaultCategory --------------------


def test_forbidden_values_include_every_fault_category():
    # Tests may import simulation; production diagnostics may not (T1).
    from sentinelops.simulation.scenarios.models import FaultCategory

    assert {category.value for category in FaultCategory} == FAULT_CATEGORY_VALUES
    assert FAULT_CATEGORY_VALUES <= FORBIDDEN_ENUM_VALUES


def test_contract_lists_match_d25():
    assert len(FORBIDDEN_PROPERTY_NAMES) == 12
    # 4 fault categories + 3 component roles + 5 evidence roles + 2 outcomes.
    assert len(FORBIDDEN_ENUM_VALUES) == 4 + 3 + 5 + 2
    # root_cause is forbidden both as a field name and as a component-role value.
    assert "root_cause" in COMPONENT_ROLE_VALUES and "root_cause" in FORBIDDEN_PROPERTY_NAMES


# --- T2.6: self-tests with deliberately leaky models --------------------------------


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _HiddenLabels(_Closed):
    scenario_id: str


class _NestedLeak(_Closed):
    items: list[_HiddenLabels]


class _Role(_Closed):
    role: str


class _DeepLeak(_Closed):
    outer: dict[str, list[_Role | None]]


class _FaultLabel(StrEnum):
    REDIS_OUTAGE = "redis_outage"
    HEALTHY = "healthy"


class _EnumLeak(_Closed):
    label: _FaultLabel


class _LiteralLeak(_Closed):
    outcome: Literal["diagnose"]


class _OptionalEnumLeak(_Closed):
    role_value: Literal["propagated_symptom", "x"] | None = None


class _KeyLeak(_Closed):
    by_label: dict[Literal["ground_truth", "other"], float]


class _OpenModel(BaseModel):
    service_id: str


class _IgnoredExtra(BaseModel):
    model_config = ConfigDict(extra="ignore")

    service_id: str


@pytest.mark.parametrize(
    "model,expected",
    [
        pytest.param(_HiddenLabels, {"names": {"scenario_id"}}, id="top-level-name"),
        pytest.param(_NestedLeak, {"names": {"scenario_id"}}, id="nested-in-defs"),
        pytest.param(_DeepLeak, {"names": {"role"}}, id="deep-dict-list-union"),
        pytest.param(_EnumLeak, {"values": {"redis_outage"}}, id="enum-value"),
        pytest.param(_LiteralLeak, {"values": {"diagnose"}}, id="literal-const"),
        pytest.param(_OptionalEnumLeak, {"values": {"propagated_symptom"}}, id="optional-enum"),
        pytest.param(_KeyLeak, {"names": {"ground_truth"}}, id="mapping-key-enum"),
        pytest.param(_OpenModel, {"extra": {"validation", "serialization"}}, id="extra-allowed"),
        pytest.param(_IgnoredExtra, {"extra": {"validation", "serialization"}}, id="extra-ignored"),
    ],
)
def test_checker_detects_each_leak(model, expected):
    assert leaks(model) == {**NO_LEAKS, **expected}


@pytest.mark.parametrize("name", sorted(FORBIDDEN_PROPERTY_NAMES))
def test_checker_detects_every_forbidden_name(name):
    model = type(name.title().replace("_", ""), (_Closed,), {"__annotations__": {name: str}})

    assert leaks(model)["names"] == {name}


@pytest.mark.parametrize("value", sorted(FORBIDDEN_ENUM_VALUES))
def test_checker_detects_every_forbidden_enum_value(value):
    model = type("V", (_Closed,), {"__annotations__": {"field": Literal[value, "ok"]}})

    assert leaks(model)["values"] == {value}


# --- T2.7: negative controls --------------------------------------------------------


class _ServiceKindLike(StrEnum):
    DATABASE = "database"
    DEGRADED = "degraded"
    ROLE_MODEL = "role_model"


class _Legitimate(_Closed):
    database: str
    error_type: str
    cache_hit_ratio: float
    controller: str
    roles_total: int
    seed_bank: str
    root_cause_hint_count: int
    propagation_delay_ms: float
    kind: _ServiceKindLike
    tag: Literal["redis", "outage", "database_connection"]


def test_legitimate_names_and_values_are_not_rejected():
    # Exact matching only: substrings such as "role" in "controller", "seed" in
    # "seed_bank" or "redis" are not labels.
    assert leaks(_Legitimate) == NO_LEAKS


def test_legitimate_names_are_seen_by_the_walker():
    names, values = schema_labels(_Legitimate.model_json_schema())

    assert {"database", "error_type", "cache_hit_ratio", "controller"} <= names
    assert {"database", "degraded", "role_model", "redis", "outage"} <= values
