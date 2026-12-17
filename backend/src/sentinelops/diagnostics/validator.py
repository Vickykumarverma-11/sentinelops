"""Deterministic evidence validator (AI_INVESTIGATOR.md §6.2; DOMAIN_MODEL.md §5.4.1, §5.9).

``validate_diagnosis(proposal, store=..., topology=...)`` checks a
``ProposedDiagnosis`` against the sealed store and the topology and returns a
``ValidationReport``. It answers "is this claim supported by the observable
evidence and consistent with the domain rules?", never "is it correct?": only
evaluation, with the hidden ground truth, decides that. It calls no model and
reads no ground truth.

**Per claim** (each distinct claim once; an exact repeat is counted as a
duplicate and not validated again), in this order, stopping at the first
failure for that claim:

1. Each cited ID belongs to this incident (``foreign_incident_evidence``) and
   exists in the store (``unknown_evidence_id``).
2. Each cited item lies inside the incident window (``evidence_outside_window``).
3. The item has the type the claim needs (``evidence_type_mismatch``).
4. The item's content says what the claim says (``claim_not_supported``):
   exact service, check type, target and status; level, error type and string
   attributes; metric name and exact value; or a strict change between an
   earlier and a later snapshot of the same service.
5. The item concerns the diagnosed component (``unrelated_to_component``): the
   component itself, a dependency check on it, a direct dependent of it, or a
   dependency of a direct dependent (where fallback load lands).
6. No other observation of the same signal at the same time disagrees
   (``contradicted_claim``; the disagreeing IDs are listed as a contradiction).
7. For ``redis_outage``, the claim does not say the cache, or a dependency
   check on it, was healthy (``claim_contradicts_diagnosis``).

**Per diagnosis:** the component exists and fits the category (§5.4:
``unknown_component``, ``incompatible_component``); at least one claim is valid
(``no_supporting_evidence``); and the category's required signal is present:

- ``redis_outage``: a valid claim that the cache's liveness or readiness, or a
  dependency check on the cache, was ``unhealthy`` (``missing_category_signal``).
- ``application_latency_regression`` (§5.4.1): for every direct dependency of
  the component, a valid claim that the component's dependency check on it was
  ``healthy`` (``missing_dependency_health_evidence``). The metric path of
  §5.4.1 needs "normal bounds", still undefined (Q-M7), so it is not accepted.
- other categories: no category rule yet; only the general checks apply.

Any rejection makes the verdict ``rejected``; nothing invalid is dropped
silently. A valid evidence ID alone never counts as support.
"""

from collections import defaultdict

from sentinelops.diagnostics.context import require_store_and_topology
from sentinelops.domain.claims import (
    ChangeDirection,
    HealthObservationClaim,
    LogObservationClaim,
    MetricChangeClaim,
    MetricObservationClaim,
    ProposedDiagnosis,
)
from sentinelops.domain.enums import HealthCheckType, HealthStatus
from sentinelops.domain.errors import (
    IncompatibleRootCauseComponentError,
    UnknownRootCauseComponentError,
)
from sentinelops.domain.health_check import HealthCheckResult
from sentinelops.domain.investigation import (
    Contradiction,
    EvidenceCoverage,
    RejectionCode,
    ValidationRejection,
    ValidationReport,
    ValidationVerdict,
)
from sentinelops.domain.log_event import LogEvent
from sentinelops.domain.metric_snapshot import MetricSnapshot
from sentinelops.domain.root_cause import (
    RootCauseCategory,
    validate_root_cause_component,
)
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.store import SealedEvidenceStore

Claim = HealthObservationClaim | LogObservationClaim | MetricObservationClaim | MetricChangeClaim
Stored = MetricSnapshot | LogEvent | HealthCheckResult

_TYPE_FOR_CLAIM: dict[type, type] = {
    HealthObservationClaim: HealthCheckResult,
    LogObservationClaim: LogEvent,
    MetricObservationClaim: MetricSnapshot,
    MetricChangeClaim: MetricSnapshot,
}
_SELF_CHECKS = (HealthCheckType.LIVENESS, HealthCheckType.READINESS)


class _Rejected(Exception):
    def __init__(self, code: RejectionCode, message: str, evidence_ids: tuple[str, ...]) -> None:
        self.code = code
        self.message = message
        self.evidence_ids = evidence_ids


def validate_diagnosis(
    proposal: ProposedDiagnosis,
    *,
    store: SealedEvidenceStore,
    topology: ServiceTopology,
    observed_evidence_ids: frozenset[str] | None = None,
) -> ValidationReport:
    """Validate every claim of ``proposal`` and the diagnosis itself; see the module docstring.

    ``observed_evidence_ids`` (S9, AI_INVESTIGATOR.md §4): the IDs the
    investigator was actually shown. When given, a claim citing an existing
    ID outside it is rejected as ``evidence_not_observed``: a guessed ID is
    not evidence even when the guess is right. ``None`` skips the check.

    Raises ``TypeError`` for a non-allow-listed argument type and
    ``TopologyMismatchError`` if the topology does not cover the store.
    """

    if type(proposal) is not ProposedDiagnosis:
        raise TypeError(f"proposal must be a ProposedDiagnosis, got {type(proposal).__name__}")
    if observed_evidence_ids is not None and type(observed_evidence_ids) is not frozenset:
        raise TypeError("observed_evidence_ids must be a frozenset or None")

    require_store_and_topology(store, topology)
    return _Validation(proposal, store, topology, observed_evidence_ids).run()


class _Validation:
    def __init__(
        self,
        proposal: ProposedDiagnosis,
        store: SealedEvidenceStore,
        topology: ServiceTopology,
        observed: frozenset[str] | None,
    ) -> None:
        self.proposal = proposal
        self.observed = observed
        self.store = store
        self.topology = topology
        self.incident = store.incident
        self.component = proposal.root_cause.component_id
        self.category = proposal.root_cause.category
        self.rejections: list[ValidationRejection] = []
        self.contradictions: list[Contradiction] = []
        # One pass over the store builds the indexes the contradiction checks need.
        self.checks_at: dict[tuple, list[HealthCheckResult]] = defaultdict(list)
        for check in store.health_checks:
            key = (check.service_id, check.check_type, check.target_service_id, check.timestamp)
            self.checks_at[key].append(check)
        self.snapshots_at: dict[tuple, list[MetricSnapshot]] = defaultdict(list)
        for snapshot in store.metric_snapshots:
            self.snapshots_at[(snapshot.service_id, snapshot.timestamp)].append(snapshot)

    # --- top level -------------------------------------------------------------------

    def run(self) -> ValidationReport:
        component_known = self._check_component()

        seen: set[Claim] = set()
        valid: list[Claim] = []
        rejected_ids: set[str] = set()
        duplicates = 0
        rejected_claims = 0

        for index, claim in enumerate(self.proposal.claims):
            if claim in seen:
                duplicates += 1
                continue
            seen.add(claim)
            try:
                self._check_claim(index, claim, component_known)
            except _Rejected as failure:
                rejected_claims += 1
                rejected_ids.update(claim.evidence_ids())
                self.rejections.append(
                    ValidationRejection(
                        code=failure.code,
                        message=failure.message,
                        evidence_ids=failure.evidence_ids,
                        claim_index=index,
                    )
                )
            else:
                valid.append(claim)

        if not valid:
            self._reject_diagnosis(
                RejectionCode.NO_SUPPORTING_EVIDENCE, "no claim is supported by the evidence"
            )
        elif component_known:
            self._check_category(valid)

        valid_ids = sorted({i for claim in valid for i in claim.evidence_ids()})
        valid_items = [self.store.get(i) for i in valid_ids]

        return ValidationReport(
            verdict=ValidationVerdict.REJECTED if self.rejections else ValidationVerdict.ACCEPTED,
            rejections=tuple(self.rejections),
            contradictions=tuple(self.contradictions),
            valid_evidence_ids=tuple(valid_ids),
            rejected_evidence_ids=tuple(sorted(rejected_ids - set(valid_ids))),
            coverage=EvidenceCoverage(
                cited_claims=len(self.proposal.claims),
                unique_claims=len(seen),
                duplicate_claims=duplicates,
                valid_claims=len(valid),
                rejected_claims=rejected_claims,
                evidence_types=tuple(sorted({item.EVIDENCE_TYPE for item in valid_items})),
                service_ids=tuple(sorted({item.service_id for item in valid_items})),
            ),
        )

    def _reject_diagnosis(self, code: RejectionCode, message: str) -> None:
        self.rejections.append(
            ValidationRejection(code=code, message=message, evidence_ids=(), claim_index=None)
        )

    # --- diagnosis-level checks ----------------------------------------------------------

    def _check_component(self) -> bool:
        try:
            validate_root_cause_component(self.proposal.root_cause, self.topology)
        except UnknownRootCauseComponentError:
            self._reject_diagnosis(
                RejectionCode.UNKNOWN_COMPONENT,
                f"component {self.component} is not in the topology",
            )
            return False
        except IncompatibleRootCauseComponentError:
            self._reject_diagnosis(
                RejectionCode.INCOMPATIBLE_COMPONENT,
                f"component {self.component} is not permitted for category {self.category.value}",
            )
        return True

    def _check_category(self, valid: list[Claim]) -> None:
        health = [c for c in valid if type(c) is HealthObservationClaim]

        if self.category is RootCauseCategory.REDIS_OUTAGE:
            if not any(
                c.status is HealthStatus.UNHEALTHY and self._about_component(c) for c in health
            ):
                self._reject_diagnosis(
                    RejectionCode.MISSING_CATEGORY_SIGNAL,
                    f"no valid claim shows {self.component} or a dependency check on it unhealthy",
                )

        elif self.category is RootCauseCategory.APPLICATION_LATENCY_REGRESSION:
            missing = [
                edge.target_id
                for edge in sorted(
                    self.topology.dependencies_of(self.component), key=lambda e: e.target_id
                )
                if not any(
                    c.check_type is HealthCheckType.DEPENDENCY
                    and c.service_id == self.component
                    and c.target_service_id == edge.target_id
                    and c.status is HealthStatus.HEALTHY
                    for c in health
                )
            ]
            if missing:
                self._reject_diagnosis(
                    RejectionCode.MISSING_DEPENDENCY_HEALTH_EVIDENCE,
                    f"no valid healthy dependency check from {self.component} to {missing}",
                )

    def _about_component(self, claim: HealthObservationClaim) -> bool:
        if claim.check_type is HealthCheckType.DEPENDENCY:
            return claim.target_service_id == self.component
        return claim.service_id == self.component and claim.check_type in _SELF_CHECKS

    # --- per-claim checks -----------------------------------------------------------------

    def _check_claim(self, index: int, claim: Claim, component_known: bool) -> None:
        items = [self._lookup(evidence_id) for evidence_id in claim.evidence_ids()]

        for item in items:
            if not self.incident.window_start <= item.timestamp <= self.incident.window_end:
                raise _Rejected(
                    RejectionCode.EVIDENCE_OUTSIDE_WINDOW,
                    f"{item.id} is outside the incident window",
                    (item.id,),
                )

        expected = _TYPE_FOR_CLAIM[type(claim)]
        for item in items:
            if type(item) is not expected:
                raise _Rejected(
                    RejectionCode.EVIDENCE_TYPE_MISMATCH,
                    f"{claim.kind} claim cites {item.id}, a {type(item).__name__}",
                    (item.id,),
                )

        mismatches = _content_mismatches(claim, items)
        if mismatches:
            raise _Rejected(
                RejectionCode.CLAIM_NOT_SUPPORTED,
                f"evidence does not show the claimed {', '.join(mismatches)}",
                claim.evidence_ids(),
            )

        if component_known:
            for item in items:
                if not self._relates(item):
                    raise _Rejected(
                        RejectionCode.UNRELATED_TO_COMPONENT,
                        f"{item.id} ({item.service_id}) does not concern {self.component}",
                        (item.id,),
                    )

        conflicting = self._conflicting(claim, items)
        if conflicting:
            self.contradictions.append(
                Contradiction(
                    claim_index=index,
                    claimed_evidence_ids=claim.evidence_ids(),
                    contradicting_evidence_ids=conflicting,
                    message="another observation of the same signal at the same time disagrees",
                )
            )
            raise _Rejected(
                RejectionCode.CONTRADICTED_CLAIM,
                f"contradicted by {list(conflicting)}",
                conflicting,
            )

        if (
            self.category is RootCauseCategory.REDIS_OUTAGE
            and type(claim) is HealthObservationClaim
            and claim.status is HealthStatus.HEALTHY
            and self._about_component(claim)
        ):
            self.contradictions.append(
                Contradiction(
                    claim_index=index,
                    claimed_evidence_ids=claim.evidence_ids(),
                    contradicting_evidence_ids=claim.evidence_ids(),
                    message=f"the cited observation shows {self.component} healthy",
                )
            )
            raise _Rejected(
                RejectionCode.CLAIM_CONTRADICTS_DIAGNOSIS,
                f"{claim.evidence_id} shows {self.component} healthy, against an outage",
                claim.evidence_ids(),
            )

    def _lookup(self, evidence_id: str) -> Stored:
        if not evidence_id.startswith(f"{self.incident.id}-"):
            raise _Rejected(
                RejectionCode.FOREIGN_INCIDENT_EVIDENCE,
                f"{evidence_id} belongs to another incident",
                (evidence_id,),
            )
        try:
            item = self.store.get(evidence_id)
        except KeyError:
            raise _Rejected(
                RejectionCode.UNKNOWN_EVIDENCE_ID,
                f"{evidence_id} is not in the evidence store",
                (evidence_id,),
            ) from None
        if self.observed is not None and evidence_id not in self.observed:
            raise _Rejected(
                RejectionCode.EVIDENCE_NOT_OBSERVED,
                f"{evidence_id} exists but was never shown to the investigator",
                (evidence_id,),
            )
        return item

    def _relates(self, item: Stored) -> bool:
        component = self.component
        if item.service_id == component:
            return True
        if type(item) is HealthCheckResult and item.target_service_id == component:
            return True
        dependents = {edge.source_id for edge in self.topology.dependents_of(component)}
        if item.service_id in dependents:
            return True
        return any(
            edge.target_id == item.service_id
            for dependent in dependents
            for edge in self.topology.dependencies_of(dependent)
        )

    def _conflicting(self, claim: Claim, items: list[Stored]) -> tuple[str, ...]:
        found: set[str] = set()

        if type(claim) is HealthObservationClaim:
            (check,) = items
            key = (check.service_id, check.check_type, check.target_service_id, check.timestamp)
            found = {other.id for other in self.checks_at[key] if other.status is not claim.status}

        elif type(claim) in (MetricObservationClaim, MetricChangeClaim):
            for snapshot in items:
                value = snapshot.values[claim.metric_name]
                found |= {
                    other.id
                    for other in self.snapshots_at[(snapshot.service_id, snapshot.timestamp)]
                    if other.id != snapshot.id
                    and claim.metric_name in other.values
                    and other.values[claim.metric_name] != value
                }

        return tuple(sorted(found))


def _content_mismatches(claim: Claim, items: list[Stored]) -> list[str]:
    """Names of the claimed fields the evidence does not show (empty: supported)."""

    if type(claim) is HealthObservationClaim:
        (check,) = items
        return [
            name
            for name, ok in (
                ("service", check.service_id == claim.service_id),
                ("check type", check.check_type is claim.check_type),
                ("target", check.target_service_id == claim.target_service_id),
                ("status", check.status is claim.status),
            )
            if not ok
        ]

    if type(claim) is LogObservationClaim:
        (event,) = items
        wrong = [
            name
            for name, ok in (
                ("service", event.service_id == claim.service_id),
                ("level", event.level is claim.level),
                ("error type", event.error_type == claim.error_type),
            )
            if not ok
        ]
        for match in claim.attributes:
            value = event.attributes.get(match.key)
            if type(value) is not str or value != match.value:
                wrong.append(f"attribute {match.key}")
        return wrong

    if type(claim) is MetricObservationClaim:
        (snapshot,) = items
        if snapshot.service_id != claim.service_id:
            return ["service"]
        if claim.metric_name not in snapshot.values:
            return ["metric"]
        return [] if snapshot.values[claim.metric_name] == claim.value else ["value"]

    baseline, later = items
    if baseline.service_id != claim.service_id or later.service_id != claim.service_id:
        return ["service"]
    if claim.metric_name not in baseline.values or claim.metric_name not in later.values:
        return ["metric"]
    if not baseline.timestamp < later.timestamp:
        return ["order (baseline must be earlier)"]
    before, after = baseline.values[claim.metric_name], later.values[claim.metric_name]
    holds = after > before if claim.direction is ChangeDirection.INCREASED else after < before
    return [] if holds else ["direction"]
