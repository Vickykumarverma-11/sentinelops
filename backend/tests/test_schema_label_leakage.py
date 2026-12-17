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
- S8: the rules investigator's request and the ``ValidationReport``; and,
  with an allowance for the investigator's own claim (the ``root_cause`` field
  and the ``RootCauseCategory`` values), ``ProposedDiagnosis``,
  ``InvestigationResult``, ``InvestigationTrace`` and ``InvestigationRecord``
  (``CLAIM_MODELS``).
- S7: the request and report model of each of the six diagnostic tools. Nested
  models (``CheckSummary``, ``LogRecord``, ``MetricSeries``…) are covered
  through the ``$defs`` of the model that contains them;
  ``test_every_tool_model_is_covered`` keeps the list complete.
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
from sentinelops.diagnostics import (
    DependencyInspection,
    DependencyInspectionRequest,
    ErrorPatternReport,
    ErrorPatternRequest,
    IncidentDetails,
    IncidentDetailsRequest,
    LogQueryRequest,
    LogQueryResult,
    RulesInvestigationRequest,
    ServiceHealthReport,
    ServiceHealthRequest,
    ServiceMetricsReport,
    ServiceMetricsRequest,
)
from sentinelops.domain.claims import (
    HealthStatusProposal,
    LogLevelProposal,
    MetricChangeProposal,
    MetricValueProposal,
    ProposedDiagnosis,
)
from sentinelops.domain.dependency import Dependency
from sentinelops.domain.evidence import Evidence
from sentinelops.domain.health_check import HealthCheckResult
from sentinelops.domain.incident import Incident
from sentinelops.domain.investigation import (
    CandidateAnalysis,
    CandidateBundle,
    CandidateReview,
    ClaimConstructionReport,
    ConstructionRejection,
    EvidenceFact,
    GroupAssessment,
    InvestigationRecord,
    InvestigationResult,
    InvestigationTrace,
    OmittedFacts,
    RuleSummary,
    ValidationReport,
)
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
COVERED_TOOL_MODELS: tuple[type[BaseModel], ...] = (
    IncidentDetailsRequest,
    IncidentDetails,
    ServiceHealthRequest,
    ServiceHealthReport,
    LogQueryRequest,
    LogQueryResult,
    ServiceMetricsRequest,
    ServiceMetricsReport,
    DependencyInspectionRequest,
    DependencyInspection,
    ErrorPatternRequest,
    ErrorPatternReport,
)
COVERED_MODELS: tuple[type[BaseModel], ...] = (
    *COVERED_EVIDENCE_MODELS,
    Incident,
    ServiceTopology,
    Service,
    Dependency,
    ObservableEvidence,
    *COVERED_TOOL_MODELS,
    # S8: label-free investigation models.
    RulesInvestigationRequest,
    ValidationReport,
    # S9.1: what a model may propose about a record, and a refusal of it.
    HealthStatusProposal,
    LogLevelProposal,
    MetricValueProposal,
    MetricChangeProposal,
    ConstructionRejection,
    # S9.2: record-derived facts, rule summaries and the parsed review.
    EvidenceFact,
    RuleSummary,
    GroupAssessment,
    OmittedFacts,
    CandidateReview,
)

# S8: models that carry the investigator's own root-cause claim. ``root_cause``
# (DOMAIN_MODEL.md §5.8, §5.9) and the ``RootCauseCategory`` values are the
# claim itself, so they are allowed here and nowhere else; every other label
# name and value stays forbidden.
CLAIM_MODELS: tuple[type[BaseModel], ...] = (
    ProposedDiagnosis,
    ClaimConstructionReport,  # S9.1: keeps the proposed root cause of a refused construction
    CandidateBundle,  # S9.2: a candidate is a root-cause hypothesis (category + component)
    CandidateAnalysis,
    InvestigationResult,
    InvestigationTrace,
    InvestigationRecord,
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


def test_every_tool_model_is_covered():
    # The six tools' request and return types (T2, S7).
    from typing import get_type_hints

    import sentinelops.diagnostics as diagnostics

    names = (
        "get_incident_details",
        "get_service_health",
        "query_service_logs",
        "get_service_metrics",
        "inspect_dependencies",
        "analyse_error_patterns",
    )
    hinted = set()
    for name in names:
        hints = get_type_hints(getattr(diagnostics, name))
        hinted |= {hints["request"], hints["return"]}

    assert hinted == set(COVERED_TOOL_MODELS)


def test_every_public_diagnostics_model_is_covered():
    # S8: every parameter and return model of every public diagnostics function
    # is covered, strictly or (for the investigator's own claim) with the
    # root-cause allowance.
    import inspect
    from typing import get_type_hints

    import sentinelops.diagnostics as diagnostics
    from sentinelops.evidence.store import SealedEvidenceStore

    functions = [getattr(diagnostics, n) for n in diagnostics.__all__]
    functions = [f for f in functions if inspect.isfunction(f)]
    models = set()
    for function in functions:
        for hint in get_type_hints(function).values():
            if isinstance(hint, type) and issubclass(hint, BaseModel):
                models.add(hint)
    models -= {ServiceTopology}  # covered above; the store is not a model
    assert SealedEvidenceStore not in models

    assert len(functions) == 8
    assert models <= set(COVERED_MODELS) | set(CLAIM_MODELS)


def test_nested_tool_models_are_walked():
    names, values = schema_labels(ServiceHealthReport.model_json_schema())
    assert {"latest_state", "status_counts", "response_time_ms"} <= names
    assert {"no_observation", "liveness", "dependency"} <= values

    names, _values = schema_labels(ErrorPatternReport.model_json_schema())
    assert {"repeated_attribute_values", "integer_attribute_totals", "shared_traces"} <= names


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


# --- T2.8 (S8): investigation models, with the root-cause claim allowance -------------

CLAIM_ALLOWED_NAMES = frozenset({"root_cause"})
CLAIM_ALLOWED_VALUES = FAULT_CATEGORY_VALUES


@pytest.mark.parametrize("model", CLAIM_MODELS, ids=lambda m: m.__name__)
def test_claim_models_leak_nothing_beyond_the_claim(model):
    found = leaks(model)

    assert found["names"] <= CLAIM_ALLOWED_NAMES
    assert found["values"] <= CLAIM_ALLOWED_VALUES
    assert found["extra"] == set()


@pytest.mark.parametrize("model", CLAIM_MODELS, ids=lambda m: m.__name__)
@pytest.mark.parametrize("mode", SCHEMA_MODES)
def test_claim_models_carry_no_role_or_expected_outcome(model, mode):
    names, values = schema_labels(model.model_json_schema(mode=mode))

    assert values.isdisjoint(COMPONENT_ROLE_VALUES | EVIDENCE_ROLE_VALUES)
    assert values.isdisjoint(EXPECTED_OUTCOME_VALUES)
    assert names.isdisjoint(FORBIDDEN_PROPERTY_NAMES - CLAIM_ALLOWED_NAMES)


def test_the_claim_allowance_is_used_and_needed():
    # Non-vacuous: the allowance covers exactly the claim, and the strict
    # check would reject these models.
    names, values = schema_labels(InvestigationResult.model_json_schema())

    assert "root_cause" in names
    assert FAULT_CATEGORY_VALUES <= values
    assert leaks(InvestigationResult)["names"] == {"root_cause"}
    assert "diagnosed" in values and "diagnose" not in values  # exact matching


def test_claim_models_are_not_in_the_strict_list():
    assert set(CLAIM_MODELS).isdisjoint(COVERED_MODELS)


# --- T2.9 (S9): AI investigator models ---------------------------------------------------

from sentinelops.investigation import ModelInvestigationRequest  # noqa: E402
from sentinelops.investigation.schemas import (  # noqa: E402
    AgentAction,
    DiagnosisOutput,
    GroundedDiagnosisOutput,
    ReviewOutput,
)
from sentinelops.investigation.state import InvestigationState  # noqa: E402

# S9.2: the review names a candidate by ID, never a category or component.
AI_STRICT_MODELS: tuple[type[BaseModel], ...] = (
    ModelInvestigationRequest,
    AgentAction,
    ReviewOutput,
)
# The model's final answer and the graph state carry the root-cause claim.
AI_CLAIM_MODELS: tuple[type[BaseModel], ...] = (
    DiagnosisOutput,
    GroundedDiagnosisOutput,
    InvestigationState,
)


@pytest.mark.parametrize("model", AI_STRICT_MODELS, ids=lambda m: m.__name__)
def test_ai_request_and_action_models_leak_nothing(model):
    found = leaks(model)

    assert found == {"names": set(), "values": set(), "extra": set()}


@pytest.mark.parametrize("model", AI_CLAIM_MODELS, ids=lambda m: m.__name__)
def test_ai_answer_and_state_leak_nothing_beyond_the_claim(model):
    found = leaks(model)

    assert found["names"] <= CLAIM_ALLOWED_NAMES
    assert found["values"] <= CLAIM_ALLOWED_VALUES
    assert found["extra"] == set()


@pytest.mark.parametrize("model", AI_CLAIM_MODELS, ids=lambda m: m.__name__)
@pytest.mark.parametrize("mode", SCHEMA_MODES)
def test_ai_answer_and_state_carry_no_roles_or_expected_outcome(model, mode):
    names, values = schema_labels(model.model_json_schema(mode=mode))

    assert values.isdisjoint(COMPONENT_ROLE_VALUES | EVIDENCE_ROLE_VALUES)
    assert values.isdisjoint(EXPECTED_OUTCOME_VALUES)
    assert names.isdisjoint(FORBIDDEN_PROPERTY_NAMES - CLAIM_ALLOWED_NAMES)
    # "seed" is a forbidden name: the model's sampling seed is named apart.
    assert "seed" not in names


def test_ai_state_schema_is_walked_into_the_trace_settings():
    names, _ = schema_labels(InvestigationState.model_json_schema())

    assert {"model_turns", "sampling_seed", "evidence_ids_seen", "hypotheses"} <= names
