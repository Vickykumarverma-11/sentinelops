"""End-to-end cache outage simulation run (M8.2, redis outage only).

``run_cache_outage`` chains the existing stages and returns a ``SimulationRun``:

1. check the topology against the approved edge endpoints and kinds;
2. resolve the scenario configuration (hidden);
3. compute the redis outage propagation (the failing fraction is applied once,
   there);
4. derive the incident ID from ``(scenario_id, seed)``;
5. plan the observable health-check specs (``health_specs.planner``, M8.3);
   a partial outage is rejected here, before anything is generated;
6. generate metric snapshots with the unchanged metric generator;
7. plan the observable log specs (``log_specs.planner``);
8. generate ``LogEvent``s with the unchanged M8.1 generator;
9. generate ``HealthCheckResult``s (``health.generator``, M8.3);
10. bundle the observable evidence (``evidence.bundle.ObservableEvidence``).

**Boundary.** ``SimulationRun.observable`` is the only part meant for
investigator-facing code. ``resolved_config``, ``propagation`` and
``log_profile`` are hidden simulation records, for evaluation and tests.
``SimulationRun`` is a plain, final ``__slots__`` class, deliberately **not** a
dataclass, NamedTuple or Pydantic model: Pydantic can serialise dataclasses and
NamedTuples (both halves together), while this class has no schema, no
``__dict__``, refuses ``dataclasses.asdict``, ``json.dumps``, pickling and
copying, and offers no combined serializer. Only
``run.observable.model_dump_json()`` serialises, and it holds domain types only.
The API layer may not import this module (T1).

**S6: sealed output.** ``simulate_cache_outage`` runs ``run_cache_outage``,
builds the incident from the scenario's approved metadata (``incident_title``,
``detected_at``, ``severity``, ``reported_service_id``; status ``open``), adds
every observable item to an ``EvidenceStore`` and seals it, labels the run
(``simulation.labelling``), builds the ``GroundTruth`` (``expected_outcome``
from the scenario), checks it with ``validate_ground_truth`` and returns
``SimulationOutput(store, ground_truth)`` (DOMAIN_MODEL.md §6.1). Only
``output.store`` goes to diagnostics. ``SimulationOutput`` is a final
``__slots__`` class like ``SimulationRun``: it has no combined serializer, so
the hidden truth never travels with the observable store; ``store.canonical_bytes()``
is the only observable serialization. It does not hold the ``SimulationRun``.

Criticality of edges is not checked: no production module defines it yet
(deferred, M8.2 decision 9).
"""

from datetime import timedelta
from typing import Any, NoReturn

from sentinelops.domain.enums import IncidentStatus
from sentinelops.domain.identifiers import generate_incident_id
from sentinelops.domain.incident import Incident
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.bundle import ObservableEvidence
from sentinelops.evidence.store import EvidenceStore, SealedEvidenceStore
from sentinelops.simulation.fault_labelling import (
    fault_root_cause,
    label_fault_components,
    label_fault_evidence,
)
from sentinelops.simulation.fault_propagation import (
    SUPPORTED_CATEGORIES as FAULT_CATEGORIES,
)
from sentinelops.simulation.fault_propagation import (
    FaultPropagation,
    compute_fault_propagation,
)
from sentinelops.simulation.ground_truth import (
    DatabaseExhaustionRecord,
    GroundTruth,
    LatencyRegressionRecord,
    PaymentFailureRecord,
    PropagationRecord,
    validate_ground_truth,
    validate_ground_truth_store,
)
from sentinelops.simulation.health.generator import generate_health_checks
from sentinelops.simulation.health_specs.observed import (
    HEALTH_PROFILE_V1,
    HealthProfile,
    plan_observed_health_checks,
)
from sentinelops.simulation.health_specs.planner import plan_cache_outage_health_checks
from sentinelops.simulation.labelling import (
    label_components,
    label_evidence,
    redis_outage_root_cause,
)
from sentinelops.simulation.log_specs.planner import plan_cache_outage_logs
from sentinelops.simulation.log_specs.profile import (
    LOG_PROFILE_V1,
    LogProfile,
    validate_profile_intervals,
)
from sentinelops.simulation.log_specs.streams import plan_stream_logs
from sentinelops.simulation.logs.generator import generate_log_events
from sentinelops.simulation.metrics.baseline import DEFAULT_HEALTHY_BASELINE, HealthyBaseline
from sentinelops.simulation.metrics.generator import (
    DEFAULT_SAMPLING_INTERVAL,
    generate_metric_snapshots,
)
from sentinelops.simulation.propagation import compute_redis_outage_propagation
from sentinelops.simulation.scenarios.config import (
    APPROVED_EDGE_ENDPOINTS,
    ScenarioConfigurationError,
)
from sentinelops.simulation.scenarios.models import FaultCategory, ScenarioDefinition
from sentinelops.simulation.scenarios.resolver import (
    ResolvedScenarioConfig,
    resolve_scenario_config,
)

# S11: a run's hidden propagation record is the redis fallback record or one of
# the three fault records (ADR-019).
_PROPAGATION_RECORDS = (
    PropagationRecord,
    DatabaseExhaustionRecord,
    LatencyRegressionRecord,
    PaymentFailureRecord,
)


class SimulationRun:
    """The observable evidence of a run and its hidden simulation records.

    Immutable after construction: attributes cannot be set, replaced or
    deleted, and ``__init__`` cannot be called a second time. The class cannot
    be subclassed. (As with frozen Pydantic models, ``object.__setattr__`` on
    the slot is not prevented by Python; project code never uses it, which the
    evidence mutation-safety scan enforces.)
    """

    __slots__ = ("_values",)

    def __init_subclass__(cls, **kwargs: Any) -> NoReturn:
        raise TypeError("SimulationRun cannot be subclassed")

    def __init__(
        self,
        *,
        observable: ObservableEvidence,
        resolved_config: ResolvedScenarioConfig,
        propagation: PropagationRecord,
        log_profile: LogProfile,
    ) -> None:
        for name, value, expected in (
            ("observable", observable, ObservableEvidence),
            ("resolved_config", resolved_config, ResolvedScenarioConfig),
            ("propagation", propagation, _PROPAGATION_RECORDS),
            ("log_profile", log_profile, LogProfile),
        ):
            if not isinstance(value, expected):
                names = (
                    " or ".join(t.__name__ for t in expected)
                    if isinstance(expected, tuple)
                    else expected.__name__
                )
                raise TypeError(f"{name} must be a {names}")

        # The only assignment ever accepted (see __setattr__).
        self._values = (observable, resolved_config, propagation, log_profile)

    def __setattr__(self, name: str, value: object) -> None:
        try:
            SimulationRun._values.__get__(self)
        except AttributeError:
            if name == "_values":
                super().__setattr__(name, value)
                return

        raise AttributeError("SimulationRun is immutable")

    def __delattr__(self, name: str) -> NoReturn:
        raise AttributeError("SimulationRun is immutable")

    def __reduce_ex__(self, protocol: object) -> NoReturn:
        raise TypeError("SimulationRun cannot be pickled or copied")

    def __repr__(self) -> str:
        # Never print hidden values, for example into logs.
        return f"SimulationRun(incident_id={self.observable.incident_id!r})"

    @property
    def observable(self) -> ObservableEvidence:
        """The observable evidence: the only part for investigator-facing code."""

        return self._values[0]

    @property
    def resolved_config(self) -> ResolvedScenarioConfig:
        """Hidden: the fully resolved scenario configuration."""

        return self._values[1]

    @property
    def propagation(
        self,
    ) -> (
        PropagationRecord
        | DatabaseExhaustionRecord
        | LatencyRegressionRecord
        | PaymentFailureRecord
    ):
        """Hidden: the causal propagation record."""

        return self._values[2]

    @property
    def log_profile(self) -> LogProfile:
        """Hidden: the log profile the run used (decision 7, documented deviation)."""

        return self._values[3]


def validate_approved_topology(topology: ServiceTopology) -> None:
    """Require exactly the approved E1–E7 endpoints and dependency kinds.

    The services must be exactly the edge endpoints, and the dependencies
    exactly the approved ``(caller, callee, kind)`` triples. Criticality is not
    checked (deferred, decision 9). Raises ``ScenarioConfigurationError``.
    """

    if not isinstance(topology, ServiceTopology):
        raise TypeError("topology must be a ServiceTopology")

    expected = sorted(
        (edge.source_id, edge.target_id, edge.kind.value)
        for edge in APPROVED_EDGE_ENDPOINTS.values()
    )
    actual = sorted(
        (dependency.source_id, dependency.target_id, dependency.kind.value)
        for dependency in topology.dependencies
    )

    if actual != expected:
        raise ScenarioConfigurationError(
            "topology dependencies do not match the approved edge endpoints and kinds"
        )

    expected_services = sorted({service for edge in expected for service in edge[:2]})
    actual_services = sorted(service.id for service in topology.services)

    if actual_services != expected_services:
        raise ScenarioConfigurationError(
            f"topology services {actual_services} do not match the approved services "
            f"{expected_services}"
        )


def run_cache_outage(
    *,
    scenario: ScenarioDefinition,
    topology: ServiceTopology,
    baseline: HealthyBaseline = DEFAULT_HEALTHY_BASELINE,
    log_profile: LogProfile = LOG_PROFILE_V1,
    sampling_interval: timedelta = DEFAULT_SAMPLING_INTERVAL,
) -> SimulationRun:
    """Run a redis outage scenario end to end; see the module docstring.

    Raises ``TypeError`` for wrong argument types, ``ScenarioConfigurationError``
    for a topology or configuration that is not supported (including any
    category other than ``redis_outage``), ``HealthPlanningError`` when health
    checks cannot be planned (including a partial outage, whose health
    semantics are deferred) and ``LogPlanningError`` when logs cannot be
    planned. Nothing is returned partially.
    """

    if not isinstance(scenario, ScenarioDefinition):
        raise TypeError("scenario must be a ScenarioDefinition")

    if not isinstance(log_profile, LogProfile):
        raise TypeError("log_profile must be a LogProfile")

    validate_approved_topology(topology)
    validate_profile_intervals(log_profile, sampling_interval)

    config = resolve_scenario_config(scenario)
    propagation = compute_redis_outage_propagation(config, baseline)
    incident_id = generate_incident_id(scenario.scenario_id, scenario.seed)

    health_specs = plan_cache_outage_health_checks(
        incident_id=incident_id,
        window_start=config.window_start,
        window_end=config.window_end,
        topology=topology,
        baseline=baseline,
        effects=propagation.effects,
        sampling_interval=sampling_interval,
    )
    snapshots = generate_metric_snapshots(
        incident_id=incident_id,
        window_start=config.window_start,
        window_end=config.window_end,
        topology=topology,
        baseline=baseline,
        interval=sampling_interval,
        effects=propagation.effects,
    )
    specs = plan_cache_outage_logs(
        incident_id=incident_id,
        window_start=config.window_start,
        window_end=config.window_end,
        topology=topology,
        baseline=baseline,
        effects=propagation.effects,
        profile=log_profile,
        sampling_interval=sampling_interval,
    )
    events = generate_log_events(
        incident_id=incident_id,
        window_start=config.window_start,
        window_end=config.window_end,
        topology=topology,
        specs=specs,
    )
    health_checks = generate_health_checks(
        incident_id=incident_id,
        window_start=config.window_start,
        window_end=config.window_end,
        topology=topology,
        specs=health_specs,
    )
    observable = ObservableEvidence(
        incident_id=incident_id,
        window_start=config.window_start,
        window_end=config.window_end,
        metric_snapshots=snapshots,
        log_events=events,
        health_checks=health_checks,
    )

    return SimulationRun(
        observable=observable,
        resolved_config=config,
        propagation=propagation.record,
        log_profile=log_profile,
    )


class SimulationOutput:
    """A sealed observable store and the hidden ``GroundTruth`` that labels it.

    Construction checks exact types and that both describe the same result
    (``validate_ground_truth_store``: store integrity, trusted fingerprint,
    incident window, exactly the store's evidence IDs, evidence/component
    role rules). Immutable, final, and refuses pickling and copying, like
    ``SimulationRun``. ``repr`` shows no hidden value.
    """

    __slots__ = ("_values",)

    def __init_subclass__(cls, **kwargs: Any) -> NoReturn:
        raise TypeError("SimulationOutput cannot be subclassed")

    def __init__(self, *, store: SealedEvidenceStore, ground_truth: GroundTruth) -> None:
        if type(store) is not SealedEvidenceStore:
            raise TypeError(f"store must be a SealedEvidenceStore, got {type(store).__name__}")

        if type(ground_truth) is not GroundTruth:
            raise TypeError(
                f"ground_truth must be a GroundTruth, got {type(ground_truth).__name__}"
            )

        validate_ground_truth_store(ground_truth, store=store)

        # The only assignment ever accepted (see __setattr__).
        self._values = (store, ground_truth)

    def __setattr__(self, name: str, value: object) -> None:
        try:
            SimulationOutput._values.__get__(self)
        except AttributeError:
            if name == "_values":
                super().__setattr__(name, value)
                return

        raise AttributeError("SimulationOutput is immutable")

    def __delattr__(self, name: str) -> NoReturn:
        raise AttributeError("SimulationOutput is immutable")

    def __reduce_ex__(self, protocol: object) -> NoReturn:
        raise TypeError("SimulationOutput cannot be pickled or copied")

    def __repr__(self) -> str:
        return f"SimulationOutput(incident_id={self.store.incident.id!r})"

    @property
    def store(self) -> SealedEvidenceStore:
        """The sealed observable store: the only part for diagnostics."""

        return self._values[0]

    @property
    def ground_truth(self) -> GroundTruth:
        """Hidden: the labels, for evaluation and tests only."""

        return self._values[1]


def simulate_cache_outage(
    *,
    scenario: ScenarioDefinition,
    topology: ServiceTopology,
    baseline: HealthyBaseline = DEFAULT_HEALTHY_BASELINE,
    log_profile: LogProfile = LOG_PROFILE_V1,
    sampling_interval: timedelta = DEFAULT_SAMPLING_INTERVAL,
) -> SimulationOutput:
    """Run, seal, label and validate a redis outage scenario (S6; module docstring).

    Raises what ``run_cache_outage``, ``EvidenceStore``, ``simulation.labelling``,
    ``GroundTruth`` and ``validate_ground_truth`` raise; nothing is caught.
    """

    run = run_cache_outage(
        scenario=scenario,
        topology=topology,
        baseline=baseline,
        log_profile=log_profile,
        sampling_interval=sampling_interval,
    )
    observable = run.observable

    incident = Incident(
        id=observable.incident_id,
        title=scenario.incident_title,
        severity=scenario.severity,
        status=IncidentStatus.OPEN,
        reported_service_id=scenario.reported_service_id,
        detected_at=scenario.detected_at,
        window_start=observable.window_start,
        window_end=observable.window_end,
    )
    builder = EvidenceStore(incident=incident, topology=topology)
    for item in (*observable.metric_snapshots, *observable.log_events, *observable.health_checks):
        builder.add(item)
    store = builder.seal()

    root_cause = redis_outage_root_cause(run.resolved_config)
    ground_truth = GroundTruth(
        scenario_id=scenario.scenario_id,
        root_cause=root_cause,
        expected_outcome=scenario.expected_outcome,
        component_roles=label_components(
            root_cause=root_cause,
            config=run.resolved_config,
            propagation=run.propagation,
            topology=topology,
        ),
        evidence_roles=label_evidence(
            store=store,
            root_cause=root_cause,
            config=run.resolved_config,
            propagation=run.propagation,
        ),
        resolved_config=run.resolved_config,
        propagation=run.propagation,
        store_fingerprint=store.fingerprint,
    )
    validate_ground_truth(ground_truth, store=store, topology=topology)

    return SimulationOutput(store=store, ground_truth=ground_truth)


# --- S11: the database, latency and payment faults (ADR-019) ---------------------------


def _run_fault(
    *,
    scenario: ScenarioDefinition,
    topology: ServiceTopology,
    baseline: HealthyBaseline,
    log_profile: LogProfile,
    health_profile: HealthProfile,
    sampling_interval: timedelta,
) -> tuple[SimulationRun, FaultPropagation]:
    if not isinstance(scenario, ScenarioDefinition):
        raise TypeError("scenario must be a ScenarioDefinition")
    if not isinstance(log_profile, LogProfile):
        raise TypeError("log_profile must be a LogProfile")
    if scenario.fault_category not in FAULT_CATEGORIES:
        raise ScenarioConfigurationError(
            f"run_fault_scenario does not handle '{scenario.fault_category.value}'"
        )

    validate_approved_topology(topology)
    validate_profile_intervals(log_profile, sampling_interval)

    config = resolve_scenario_config(scenario)
    propagation = compute_fault_propagation(config, baseline)
    incident_id = generate_incident_id(scenario.scenario_id, scenario.seed)
    window = {"window_start": config.window_start, "window_end": config.window_end}

    health_specs = plan_observed_health_checks(
        incident_id=incident_id,
        topology=topology,
        baseline=baseline,
        effects=propagation.effects,
        sampling_interval=sampling_interval,
        profile=health_profile,
        **window,
    )
    snapshots = generate_metric_snapshots(
        incident_id=incident_id,
        topology=topology,
        baseline=baseline,
        interval=sampling_interval,
        effects=propagation.effects,
        **window,
    )
    log_specs = plan_stream_logs(
        incident_id=incident_id,
        topology=topology,
        baseline=baseline,
        effects=propagation.effects,
        streams=propagation.streams,
        events=propagation.events,
        profile=log_profile,
        sampling_interval=sampling_interval,
        **window,
    )
    events = generate_log_events(
        incident_id=incident_id, topology=topology, specs=log_specs, **window
    )
    health_checks = generate_health_checks(
        incident_id=incident_id, topology=topology, specs=health_specs, **window
    )
    observable = ObservableEvidence(
        incident_id=incident_id,
        metric_snapshots=snapshots,
        log_events=events,
        health_checks=health_checks,
        **window,
    )
    run = SimulationRun(
        observable=observable,
        resolved_config=config,
        propagation=propagation.record,
        log_profile=log_profile,
    )
    return run, propagation


def run_fault_scenario(
    *,
    scenario: ScenarioDefinition,
    topology: ServiceTopology,
    baseline: HealthyBaseline = DEFAULT_HEALTHY_BASELINE,
    log_profile: LogProfile = LOG_PROFILE_V1,
    health_profile: HealthProfile = HEALTH_PROFILE_V1,
    sampling_interval: timedelta = DEFAULT_SAMPLING_INTERVAL,
) -> SimulationRun:
    """Run a database, latency or payment scenario end to end (S11, ADR-019).

    The same stages as ``run_cache_outage`` with the category-neutral planners:
    ``fault_propagation`` → ``health_specs.observed`` → metric generator →
    ``log_specs.streams`` → log and health generators. Raises
    ``ScenarioConfigurationError`` for ``redis_outage`` (use
    ``run_cache_outage``) and what the stages raise; nothing partial is returned.
    """

    run, _ = _run_fault(
        scenario=scenario,
        topology=topology,
        baseline=baseline,
        log_profile=log_profile,
        health_profile=health_profile,
        sampling_interval=sampling_interval,
    )
    return run


def simulate_fault_scenario(
    *,
    scenario: ScenarioDefinition,
    topology: ServiceTopology,
    baseline: HealthyBaseline = DEFAULT_HEALTHY_BASELINE,
    log_profile: LogProfile = LOG_PROFILE_V1,
    health_profile: HealthProfile = HEALTH_PROFILE_V1,
    sampling_interval: timedelta = DEFAULT_SAMPLING_INTERVAL,
) -> SimulationOutput:
    """Run, seal, label and validate a database, latency or payment scenario."""

    run, propagation = _run_fault(
        scenario=scenario,
        topology=topology,
        baseline=baseline,
        log_profile=log_profile,
        health_profile=health_profile,
        sampling_interval=sampling_interval,
    )
    store = _seal(scenario, run.observable, topology)
    root_cause = fault_root_cause(run.resolved_config, propagation)
    ground_truth = GroundTruth(
        scenario_id=scenario.scenario_id,
        root_cause=root_cause,
        expected_outcome=scenario.expected_outcome,
        component_roles=label_fault_components(
            root_cause=root_cause, propagation=propagation, topology=topology
        ),
        evidence_roles=label_fault_evidence(
            store=store,
            root_cause=root_cause,
            config=run.resolved_config,
            propagation=propagation,
        ),
        resolved_config=run.resolved_config,
        propagation=run.propagation,
        store_fingerprint=store.fingerprint,
    )
    validate_ground_truth(ground_truth, store=store, topology=topology)
    return SimulationOutput(store=store, ground_truth=ground_truth)


def _seal(
    scenario: ScenarioDefinition, observable: ObservableEvidence, topology: ServiceTopology
) -> SealedEvidenceStore:
    """The same incident and sealing as ``simulate_cache_outage`` (S6)."""

    incident = Incident(
        id=observable.incident_id,
        title=scenario.incident_title,
        severity=scenario.severity,
        status=IncidentStatus.OPEN,
        reported_service_id=scenario.reported_service_id,
        detected_at=scenario.detected_at,
        window_start=observable.window_start,
        window_end=observable.window_end,
    )
    builder = EvidenceStore(incident=incident, topology=topology)
    for item in (*observable.metric_snapshots, *observable.log_events, *observable.health_checks):
        builder.add(item)
    return builder.seal()


def simulate_scenario(
    *,
    scenario: ScenarioDefinition,
    topology: ServiceTopology,
    baseline: HealthyBaseline = DEFAULT_HEALTHY_BASELINE,
    log_profile: LogProfile = LOG_PROFILE_V1,
    sampling_interval: timedelta = DEFAULT_SAMPLING_INTERVAL,
) -> SimulationOutput:
    """Simulate any supported scenario: the redis path for ``redis_outage``, else S11's.

    The redis path is exactly ``simulate_cache_outage``, so redis outputs and
    fingerprints do not depend on this dispatcher.
    """

    if not isinstance(scenario, ScenarioDefinition):
        raise TypeError("scenario must be a ScenarioDefinition")
    simulate = (
        simulate_cache_outage
        if scenario.fault_category is FaultCategory.REDIS_OUTAGE
        else simulate_fault_scenario
    )
    return simulate(
        scenario=scenario,
        topology=topology,
        baseline=baseline,
        log_profile=log_profile,
        sampling_interval=sampling_interval,
    )
