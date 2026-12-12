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

Criticality of edges is not checked: no production module defines it yet
(deferred, M8.2 decision 9).
"""

from datetime import timedelta
from typing import Any, NoReturn

from sentinelops.domain.identifiers import generate_incident_id
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.bundle import ObservableEvidence
from sentinelops.simulation.ground_truth import PropagationRecord
from sentinelops.simulation.health.generator import generate_health_checks
from sentinelops.simulation.health_specs.planner import plan_cache_outage_health_checks
from sentinelops.simulation.log_specs.planner import plan_cache_outage_logs
from sentinelops.simulation.log_specs.profile import (
    LOG_PROFILE_V1,
    LogProfile,
    validate_profile_intervals,
)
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
from sentinelops.simulation.scenarios.models import ScenarioDefinition
from sentinelops.simulation.scenarios.resolver import (
    ResolvedScenarioConfig,
    resolve_scenario_config,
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
            ("propagation", propagation, PropagationRecord),
            ("log_profile", log_profile, LogProfile),
        ):
            if not isinstance(value, expected):
                raise TypeError(f"{name} must be a {expected.__name__}")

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
    def propagation(self) -> PropagationRecord:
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
