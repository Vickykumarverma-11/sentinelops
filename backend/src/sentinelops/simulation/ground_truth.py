"""Hidden ground truth of a scenario run (ADR-003; DOMAIN_MODEL.md §3.5, §6.1).

``PropagationRecord`` is the hidden causal record of the protected redis
fallback (§3.5). Since S11 (ADR-019) each other category has its own record:
``DatabaseExhaustionRecord``, ``LatencyRegressionRecord`` and
``PaymentFailureRecord``, each with per-service ``impacts``. A ``GroundTruth``
must carry the record of its category. ``GroundTruth`` (S5) holds everything
evaluation needs and the investigator must never see: the actual root cause,
the expected outcome, the component and evidence roles, the resolved
configuration, the propagation record, the scenario ID and the trusted
fingerprint of the sealed evidence store it labels.

``GroundTruth`` validates what it can on its own; ``validate_ground_truth``
checks it against the sealed store and the topology it describes. Neither is
evidence or tool output: diagnostics, investigation, remediation, evidence and
domain code must never import this module (T1), and the API may not either.
This is an architectural boundary enforced by import and isolation tests, not a
sandbox (DOMAIN_MODEL.md §7 R3).
"""

import json
import math
from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType
from typing import Annotated, Any, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    Strict,
    StringConstraints,
    model_validator,
)

from sentinelops.domain.identifiers import EvidenceId, ServiceId
from sentinelops.domain.root_cause import (
    RootCause,
    RootCauseCategory,
    validate_root_cause_component,
)
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.store import SealedEvidenceStore
from sentinelops.simulation.scenarios.config import (
    EdgeId,
    EdgeKey,
    FiniteFloat,
    UtilisationCeiling,
)
from sentinelops.simulation.scenarios.models import ExpectedOutcome, ScenarioId
from sentinelops.simulation.scenarios.resolver import ResolvedScenarioConfig

CACHE_EDGES = frozenset({EdgeId.E6, EdgeId.E7})

# Tolerance for "total equals the sum of the parts", the same as the snapshot's
# utilisation rule (DOMAIN_MODEL.md §5.6).
_SUM_TOLERANCE = 1e-9

NonNegative = Annotated[FiniteFloat, Field(ge=0.0)]
Ratio = Annotated[FiniteFloat, Field(ge=0.0, le=1.0)]


class EdgePropagation(BaseModel):
    """What one cache edge (E6 or E7) caused at the database, versus baseline."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    fallback_requests_per_s: NonNegative
    added_db_queries_per_s: NonNegative


def _cache_edges_only(
    value: Mapping[EdgeId, EdgePropagation],
) -> Mapping[EdgeId, EdgePropagation]:
    unexpected = sorted(edge_id.value for edge_id in value if edge_id not in CACHE_EDGES)

    if unexpected:
        raise ValueError(f"propagation is recorded only for cache edges; got {unexpected}")

    if not value:
        raise ValueError("at least one cache edge must be recorded")

    return MappingProxyType({edge_id: value[edge_id] for edge_id in sorted(value)})


def _serialize_edge_propagation(value: Mapping[EdgeId, EdgePropagation]) -> dict[str, dict]:
    return {edge_id.value: record.model_dump(mode="json") for edge_id, record in value.items()}


class PropagationRecord(BaseModel):
    """Hidden record of the fallback load a redis outage caused.

    An observer sees only the total database load; the part *caused by* the
    fallback is ground truth (DOMAIN_MODEL.md §3.5).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    edges: Annotated[
        Mapping[EdgeKey, EdgePropagation],
        AfterValidator(_cache_edges_only),
        PlainSerializer(_serialize_edge_propagation, return_type=dict),
    ]
    added_db_queries_per_s: NonNegative
    added_db_connections_active: Annotated[int, Strict(), Field(ge=0)]
    peak_db_connection_utilisation: Ratio
    db_connection_utilisation_ceiling: UtilisationCeiling | None = None

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        parts = math.fsum(record.added_db_queries_per_s for record in self.edges.values())

        if abs(self.added_db_queries_per_s - parts) > _SUM_TOLERANCE:
            raise ValueError(
                f"added_db_queries_per_s {self.added_db_queries_per_s} does not equal "
                f"the sum over edges {parts}"
            )

        ceiling = self.db_connection_utilisation_ceiling
        if ceiling is not None and self.peak_db_connection_utilisation > ceiling:
            # Reject, don't clamp (ADR-004 R1): a breaching run is never recorded.
            raise ValueError(
                f"peak utilisation {self.peak_db_connection_utilisation} exceeds "
                f"the ceiling {ceiling}"
            )

        return self


# --- S11: propagation records of the other categories (ADR-019) ----------------------


class ServiceImpact(BaseModel):
    """What a fault caused at one propagated service, versus its healthy baseline.

    ``failure_share`` is the fault-attributable share of the service's requests
    that fail; the added latencies are the rise of its p50 and p99. At least one
    of them is non-zero: a service with no impact is not propagated.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    failure_share: Ratio
    added_latency_p50_ms: NonNegative
    added_latency_p99_ms: NonNegative

    @model_validator(mode="after")
    def _non_zero(self) -> Self:
        if not (self.failure_share or self.added_latency_p50_ms or self.added_latency_p99_ms):
            raise ValueError("an impact must have a non-zero failure share or added latency")
        return self


def _frozen_impacts(value: Mapping[str, ServiceImpact]) -> Mapping[str, ServiceImpact]:
    return MappingProxyType({key: value[key] for key in sorted(value)})


def _serialize_impacts(value: Mapping[str, ServiceImpact]) -> dict[str, dict]:
    return {key: impact.model_dump(mode="json") for key, impact in value.items()}


Impacts = Annotated[
    Mapping[ServiceId, ServiceImpact],
    AfterValidator(_frozen_impacts),
    PlainSerializer(_serialize_impacts, return_type=dict),
]


class _FaultRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    impacts: Impacts

    def root_component(self) -> str:  # pragma: no cover - overridden
        raise NotImplementedError

    @model_validator(mode="after")
    def _root_not_propagated(self) -> Self:
        if self.root_component() in self.impacts:
            raise ValueError(f"the root component {self.root_component()} cannot be impacted")
        return self


class DatabaseExhaustionRecord(_FaultRecord):
    """Hidden record of a connection-leak exhaustion (ADR-019, MULTI_FAULT_SIMULATION §4.1).

    The working pool (``max − leaked``) is smaller than the healthy demand
    (baseline active connections), so ``acquisition_failure_share`` =
    ``1 − working / demand`` of database accesses cannot get a connection.
    """

    database_id: ServiceId
    leaked_connections: Annotated[int, Strict(), Field(ge=1)]
    working_connections: Annotated[int, Strict(), Field(ge=0)]
    connection_demand: Annotated[int, Strict(), Field(ge=1)]
    acquisition_failure_share: Annotated[FiniteFloat, Field(gt=0.0, le=1.0)]
    served_db_queries_per_s: NonNegative

    def root_component(self) -> str:
        return self.database_id

    @model_validator(mode="after")
    def _exhausted(self) -> Self:
        if self.working_connections >= self.connection_demand:
            raise ValueError("the working pool must be smaller than the demand (no exhaustion)")
        expected = 1 - self.working_connections / self.connection_demand
        if abs(self.acquisition_failure_share - expected) > _SUM_TOLERANCE:
            raise ValueError(
                f"acquisition_failure_share {self.acquisition_failure_share} does not equal "
                f"1 - working / demand = {expected}"
            )
        return self


class LatencyRegressionRecord(_FaultRecord):
    """Hidden record of an application latency regression (MULTI_FAULT_SIMULATION §4.2)."""

    component_id: ServiceId
    added_latency_ms: Annotated[FiniteFloat, Field(gt=0.0)]

    def root_component(self) -> str:
        return self.component_id


class PaymentFailureRecord(_FaultRecord):
    """Hidden record of a payment-service failure (MULTI_FAULT_SIMULATION §4.3)."""

    component_id: ServiceId
    error_fraction: Annotated[FiniteFloat, Field(gt=0.0, le=1.0)]

    def root_component(self) -> str:
        return self.component_id


FaultRecord = DatabaseExhaustionRecord | LatencyRegressionRecord | PaymentFailureRecord

# Which hidden record each category's ground truth carries.
_RECORD_BY_CATEGORY: dict[RootCauseCategory, type] = {
    RootCauseCategory.REDIS_OUTAGE: PropagationRecord,
    RootCauseCategory.DATABASE_CONNECTION_EXHAUSTION: DatabaseExhaustionRecord,
    RootCauseCategory.APPLICATION_LATENCY_REGRESSION: LatencyRegressionRecord,
    RootCauseCategory.PAYMENT_SERVICE_FAILURE: PaymentFailureRecord,
}


# --- GroundTruth (S5) ---------------------------------------------------------------


class ComponentRole(StrEnum):
    """A service's part in the incident (§6.1). ``propagated`` does not mean unhealthy."""

    ROOT_CAUSE = "root_cause"
    PROPAGATED = "propagated"
    UNAFFECTED = "unaffected"


class EvidenceRole(StrEnum):
    """An evidence item's part in the incident (§6.1); one role per whole item."""

    ROOT_CAUSE_SIGNAL = "root_cause_signal"
    PROPAGATED_SYMPTOM = "propagated_symptom"
    BACKGROUND_NOISE = "background_noise"
    MISLEADING = "misleading"
    ADVERSARIAL = "adversarial"


# Roles that claim the item shows the incident, so it cannot come from an
# unaffected component.
_INCIDENT_EVIDENCE_ROLES = frozenset(
    {EvidenceRole.ROOT_CAUSE_SIGNAL, EvidenceRole.PROPAGATED_SYMPTOM}
)

Sha256Hex = Annotated[str, Strict(), StringConstraints(pattern=r"^[0-9a-f]{64}$")]


def _frozen_sorted(value: Mapping[str, Any]) -> Mapping[str, Any]:
    # A sorted copy behind a read-only view: later changes to the caller's
    # input cannot reach the model, and the model cannot be changed through it.
    return MappingProxyType({key: value[key] for key in sorted(value)})


def _plain_mapping(value: Mapping[str, Any]) -> dict[str, Any]:
    return dict(value)


ComponentRoles = Annotated[
    Mapping[ServiceId, Annotated[ComponentRole, Strict()]],
    AfterValidator(_frozen_sorted),
    PlainSerializer(_plain_mapping, return_type=dict[str, ComponentRole]),
]
EvidenceRoles = Annotated[
    Mapping[EvidenceId, Annotated[EvidenceRole, Strict()]],
    AfterValidator(_frozen_sorted),
    PlainSerializer(_plain_mapping, return_type=dict[str, EvidenceRole]),
]


class GroundTruthMismatchError(Exception):
    """A ``GroundTruth`` does not describe the given sealed store and topology."""


class GroundTruth(BaseModel):
    """Hidden truth of one simulation run; see the module docstring.

    Fields: ``scenario_id``, ``root_cause``, ``expected_outcome``,
    ``component_roles`` (service → role), ``evidence_roles`` (evidence ID →
    role), ``resolved_config``, ``propagation`` and ``store_fingerprint`` (the
    SHA-256 of the sealed store's canonical bytes). Frozen; the role mappings
    are sorted read-only copies.

    Checked here, without the store:

    - the root-cause category equals ``resolved_config.fault_category``;
    - ``propagation`` is the record type of that category (the redis fallback
      ``PropagationRecord``, or since S11 a ``DatabaseExhaustionRecord``,
      ``LatencyRegressionRecord`` or ``PaymentFailureRecord``); for the S11
      records, the root component is the record's, and the ``propagated``
      components are exactly the record's impacted services;
    - exactly one component has role ``root_cause``, and it is
      ``root_cause.component_id``;
    - every evidence ID belongs to one incident;
    - ``diagnose`` needs at least one ``root_cause_signal`` item.

    ``validate_ground_truth`` checks the rest against the store and topology.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    scenario_id: ScenarioId
    root_cause: RootCause
    expected_outcome: Annotated[ExpectedOutcome, Strict()]
    component_roles: ComponentRoles
    evidence_roles: EvidenceRoles
    resolved_config: ResolvedScenarioConfig
    propagation: PropagationRecord | FaultRecord
    store_fingerprint: Sha256Hex

    @classmethod
    def model_validate_json(cls, json_data: str | bytes | bytearray, **kwargs: Any) -> Self:
        """Validate JSON, rejecting duplicate object keys at any depth.

        Pydantic's JSON parser keeps the last of two equal keys, which would
        silently drop a role; this raises ``ValueError`` instead.
        """

        def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
            keys = [key for key, _ in pairs]
            duplicates = sorted({key for key in keys if keys.count(key) > 1})
            if duplicates:
                raise ValueError(f"duplicate JSON object keys: {duplicates}")
            return dict(pairs)

        json.loads(json_data, object_pairs_hook=unique)

        return super().model_validate_json(json_data, **kwargs)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        category = self.root_cause.category

        if category.value != self.resolved_config.fault_category.value:
            raise ValueError(
                f"root cause category {category.value} does not match the resolved "
                f"configuration's fault category {self.resolved_config.fault_category.value}"
            )

        expected_record = _RECORD_BY_CATEGORY[category]
        if type(self.propagation) is not expected_record:
            raise ValueError(
                f"ground truth for {category.value} needs a {expected_record.__name__}, "
                f"got {type(self.propagation).__name__}"
            )

        if isinstance(self.propagation, _FaultRecord):
            if self.propagation.root_component() != self.root_cause.component_id:
                raise ValueError(
                    f"the propagation record's root component "
                    f"{self.propagation.root_component()!r} is not the root cause's "
                    f"{self.root_cause.component_id!r}"
                )
            propagated = sorted(
                service_id
                for service_id, role in self.component_roles.items()
                if role is ComponentRole.PROPAGATED
            )
            if propagated != sorted(self.propagation.impacts):
                raise ValueError(
                    f"propagated components {propagated} must be exactly the impacted "
                    f"services {sorted(self.propagation.impacts)}"
                )

        roots = sorted(
            service_id
            for service_id, role in self.component_roles.items()
            if role is ComponentRole.ROOT_CAUSE
        )

        if roots != [self.root_cause.component_id]:
            raise ValueError(
                f"exactly one component must have role root_cause, namely "
                f"{self.root_cause.component_id!r}; got {roots}"
            )

        incidents = sorted({evidence_id.rsplit("-", 2)[0] for evidence_id in self.evidence_roles})

        if len(incidents) > 1:
            raise ValueError(f"evidence roles span more than one incident: {incidents}")

        if self.expected_outcome is ExpectedOutcome.DIAGNOSE and (
            EvidenceRole.ROOT_CAUSE_SIGNAL not in self.evidence_roles.values()
        ):
            raise ValueError("expected outcome diagnose needs at least one root_cause_signal")

        return self


def validate_ground_truth(
    ground_truth: GroundTruth,
    *,
    store: SealedEvidenceStore,
    topology: ServiceTopology,
) -> None:
    """Require ``ground_truth`` to describe exactly this sealed store and topology.

    Raises ``TypeError`` for wrong argument types (exact types only),
    ``EvidenceIntegrityError`` if the store's live content no longer matches
    its own fingerprint, the ``RootCauseTopologyError`` subclasses (§5.4) for a
    root cause the topology does not permit, and ``GroundTruthMismatchError``
    otherwise, checked in this order:

    1. ``store.fingerprint`` equals the trusted ``store_fingerprint`` (a store
       whose content was changed, even validly and canonically, has a different
       fingerprint and is rejected here);
    2. the incident window equals the resolved configuration's window;
    3. ``component_roles`` names exactly the topology's services;
    4. ``evidence_roles`` names exactly the store's evidence IDs;
    5. no ``root_cause_signal`` or ``propagated_symptom`` item comes from an
       ``unaffected`` component, and no ``propagated_symptom`` from the root
       component.

    The exact evidence-role policy of a category (e.g. which redis-outage
    items are signals) is applied by the labelling step that builds the
    ``GroundTruth``, not re-derived here.
    """

    if type(ground_truth) is not GroundTruth:
        raise TypeError(f"ground_truth must be a GroundTruth, got {type(ground_truth).__name__}")

    if type(store) is not SealedEvidenceStore:
        raise TypeError(f"store must be a SealedEvidenceStore, got {type(store).__name__}")

    if type(topology) is not ServiceTopology:
        raise TypeError(f"topology must be a ServiceTopology, got {type(topology).__name__}")

    _check_store_binding(ground_truth, store)

    validate_root_cause_component(ground_truth.root_cause, topology)

    services = {service.id for service in topology.services}
    labelled = set(ground_truth.component_roles)

    if labelled != services:
        raise GroundTruthMismatchError(
            f"component roles must name exactly the topology services: unknown "
            f"{sorted(labelled - services)}, unlabelled {sorted(services - labelled)}"
        )

    _check_evidence_binding(ground_truth, store)


def validate_ground_truth_store(ground_truth: GroundTruth, *, store: SealedEvidenceStore) -> None:
    """The store-only part of ``validate_ground_truth`` (S6, for ``SimulationOutput``).

    The same checks and errors as ``validate_ground_truth`` without the
    topology: exact types, ``store.verify()``, fingerprint, incident window,
    evidence IDs, and the evidence-role/component-role rules. A labelled item
    from a component with no role is a ``GroundTruthMismatchError``.
    """

    if type(ground_truth) is not GroundTruth:
        raise TypeError(f"ground_truth must be a GroundTruth, got {type(ground_truth).__name__}")

    if type(store) is not SealedEvidenceStore:
        raise TypeError(f"store must be a SealedEvidenceStore, got {type(store).__name__}")

    _check_store_binding(ground_truth, store)
    _check_evidence_binding(ground_truth, store)


def _check_store_binding(ground_truth: GroundTruth, store: SealedEvidenceStore) -> None:
    """Integrity, trusted fingerprint and incident window (steps 0–2)."""

    store.verify()

    if store.fingerprint != ground_truth.store_fingerprint:
        raise GroundTruthMismatchError(
            f"store fingerprint {store.fingerprint[:12]} does not match the trusted "
            f"fingerprint {ground_truth.store_fingerprint[:12]}"
        )

    config = ground_truth.resolved_config
    incident = store.incident

    if (incident.window_start, incident.window_end) != (config.window_start, config.window_end):
        raise GroundTruthMismatchError(
            "the store's incident window does not match the resolved configuration's window"
        )


def _check_evidence_binding(ground_truth: GroundTruth, store: SealedEvidenceStore) -> None:
    """Evidence IDs and evidence-role/component-role rules (steps 4–5)."""

    evidence_ids = set(store.evidence_ids)
    labelled = set(ground_truth.evidence_roles)

    if labelled != evidence_ids:
        unknown = sorted(labelled - evidence_ids)
        missing = sorted(evidence_ids - labelled)
        raise GroundTruthMismatchError(
            f"evidence roles must name exactly the store's evidence: not in the store "
            f"{unknown[:5]}{'…' if len(unknown) > 5 else ''} ({len(unknown)}), unlabelled "
            f"{missing[:5]}{'…' if len(missing) > 5 else ''} ({len(missing)})"
        )

    for evidence_id, role in ground_truth.evidence_roles.items():
        component = store.get(evidence_id).service_id
        component_role = ground_truth.component_roles.get(component)

        if component_role is None:
            # Unreachable after validate_ground_truth's topology checks (every
            # stored item's service is a topology service); reachable from
            # validate_ground_truth_store, which has no topology.
            raise GroundTruthMismatchError(
                f"{evidence_id} comes from component {component}, which has no role"
            )

        if role in _INCIDENT_EVIDENCE_ROLES and component_role is ComponentRole.UNAFFECTED:
            raise GroundTruthMismatchError(
                f"{evidence_id} is labelled {role.value} but comes from unaffected "
                f"component {component}"
            )

        if role is EvidenceRole.PROPAGATED_SYMPTOM and component_role is ComponentRole.ROOT_CAUSE:
            raise GroundTruthMismatchError(
                f"{evidence_id} is labelled propagated_symptom but comes from the root-cause "
                f"component {component}"
            )
