"""Evidence-grounded claim construction (S9.1).

``construct_claims(root_cause, proposals, store=..., observed_evidence_ids=...)``
turns a model's ``ClaimProposal``s into domain claims using only the stored
records' facts, and returns a ``Construction``: the report (for the trace) and,
only if every proposal was accepted, the ``ProposedDiagnosis`` for the
validator. It calls no model and reads no ground truth.

Per proposal, in order, stopping at the first failure for that proposal:

1. Repeats: the same observation of the same record(s) again is a
   ``duplicate_proposal`` when the reading is the same and
   ``conflicting_proposals`` when it differs (the first one stands; the repeat
   is rejected and names it).
2. Every cited ID exists in the store (``unknown_evidence_id``) and was shown
   to the investigator (``evidence_not_observed``).
3. The observation applies to the record (``property_not_applicable``):
   ``health_status`` needs a health check, ``log_level`` a log event,
   ``metric_value`` a snapshot that has the metric, ``metric_change`` two
   snapshots of one service, the baseline strictly earlier, both with the
   metric.
4. The model's reading matches the record (``interpretation_not_supported``):
   asserted status, level or direction. A mismatch is never corrected.
5. The claim is built from the record: service, check type, target, status,
   level, error type, metric value and direction are copied from (or computed
   on) the stored items. Nothing factual comes from the model.

Any rejection means no claim is built at all; the caller ends the run as
``failed / validation_rejected`` with this report in the trace. With no
rejection, the claims go to ``validate_diagnosis`` unchanged, which checks
them again independently (content, relevance, contradictions, category
signal): construction makes claims faithful, never sufficient.
"""

from collections.abc import Iterable
from dataclasses import dataclass

from sentinelops.domain.claims import (
    ChangeDirection,
    HealthObservationClaim,
    HealthStatusProposal,
    LogLevelProposal,
    LogObservationClaim,
    MetricChangeClaim,
    MetricChangeProposal,
    MetricObservationClaim,
    MetricValueProposal,
    ProposedDiagnosis,
)
from sentinelops.domain.health_check import HealthCheckResult
from sentinelops.domain.investigation import (
    ClaimConstructionReport,
    ConstructionCode,
    ConstructionRejection,
)
from sentinelops.domain.log_event import LogEvent
from sentinelops.domain.metric_snapshot import MetricSnapshot
from sentinelops.domain.root_cause import RootCause
from sentinelops.evidence.store import SealedEvidenceStore

Proposal = HealthStatusProposal | LogLevelProposal | MetricValueProposal | MetricChangeProposal
Claim = HealthObservationClaim | LogObservationClaim | MetricObservationClaim | MetricChangeClaim

_PROPOSAL_TYPES = (
    HealthStatusProposal,
    LogLevelProposal,
    MetricValueProposal,
    MetricChangeProposal,
)


@dataclass(frozen=True)
class Construction:
    report: ClaimConstructionReport
    proposal: ProposedDiagnosis | None  # present iff the report has no rejection


class _Refused(Exception):
    def __init__(self, code: ConstructionCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def construct_claims(
    root_cause: RootCause,
    proposals: Iterable[Proposal],
    *,
    store: SealedEvidenceStore,
    observed_evidence_ids: frozenset[str],
) -> Construction:
    if type(root_cause) is not RootCause:
        raise TypeError("root_cause must be a RootCause")
    if type(store) is not SealedEvidenceStore:
        raise TypeError("store must be a SealedEvidenceStore")
    if type(observed_evidence_ids) is not frozenset:
        raise TypeError("observed_evidence_ids must be a frozenset of evidence IDs")
    proposals = tuple(proposals)
    if any(type(p) not in _PROPOSAL_TYPES for p in proposals):
        raise TypeError("proposals must be ClaimProposal instances")

    known = frozenset(store.evidence_ids)
    first: dict[tuple[str, ...], int] = {}
    claims: list[Claim] = []
    rejections: list[ConstructionRejection] = []

    for index, proposal in enumerate(proposals):
        key = proposal.key()
        if key in first:
            earlier = first[key]
            same = proposals[earlier].assertion() == proposal.assertion()
            rejections.append(
                ConstructionRejection(
                    code=ConstructionCode.DUPLICATE_PROPOSAL
                    if same
                    else ConstructionCode.CONFLICTING_PROPOSALS,
                    message=(
                        f"repeats proposal {earlier}"
                        if same
                        else f"reads the same observation as proposal {earlier} differently "
                        f"({proposals[earlier].assertion()} vs {proposal.assertion()})"
                    ),
                    evidence_ids=_ids(proposal),
                    proposal_index=index,
                    related_index=earlier,
                )
            )
            continue
        first[key] = index
        try:
            claims.append(_build(proposal, store, known, observed_evidence_ids))
        except _Refused as refused:
            rejections.append(
                ConstructionRejection(
                    code=refused.code,
                    message=refused.message[:500],
                    evidence_ids=_ids(proposal),
                    proposal_index=index,
                )
            )

    report = ClaimConstructionReport(
        root_cause=root_cause, proposals=proposals, rejections=tuple(rejections)
    )
    if rejections:
        return Construction(report=report, proposal=None)
    return Construction(
        report=report, proposal=ProposedDiagnosis(root_cause=root_cause, claims=tuple(claims))
    )


def _ids(proposal: Proposal) -> tuple[str, ...]:
    return tuple(sorted(set(proposal.evidence_ids())))


def _fetch(evidence_id: str, store, known: frozenset[str], observed: frozenset[str]):
    if evidence_id not in known:
        raise _Refused(
            ConstructionCode.UNKNOWN_EVIDENCE_ID, f"{evidence_id} is not a record of this incident"
        )
    if evidence_id not in observed:
        raise _Refused(
            ConstructionCode.EVIDENCE_NOT_OBSERVED,
            f"{evidence_id} exists but was never shown to the investigator",
        )
    return store.get(evidence_id)


def _not_applicable(message: str) -> _Refused:
    return _Refused(ConstructionCode.PROPERTY_NOT_APPLICABLE, message)


def _misread(message: str) -> _Refused:
    return _Refused(ConstructionCode.INTERPRETATION_NOT_SUPPORTED, message)


def _build(proposal: Proposal, store, known, observed) -> Claim:
    if type(proposal) is HealthStatusProposal:
        check = _fetch(proposal.evidence_id, store, known, observed)
        if type(check) is not HealthCheckResult:
            raise _not_applicable(f"health_status needs a health check; {check.id} is not one")
        if check.status is not proposal.asserted_status:
            raise _misread(
                f"{check.id} reads {check.status.value}, not {proposal.asserted_status.value}"
            )
        return HealthObservationClaim(
            evidence_id=check.id,
            service_id=check.service_id,
            check_type=check.check_type,
            target_service_id=check.target_service_id,
            status=check.status,
        )

    if type(proposal) is LogLevelProposal:
        event = _fetch(proposal.evidence_id, store, known, observed)
        if type(event) is not LogEvent:
            raise _not_applicable(f"log_level needs a log event; {event.id} is not one")
        if event.level is not proposal.asserted_level:
            raise _misread(
                f"{event.id} was logged at {event.level.value}, not {proposal.asserted_level.value}"
            )
        return LogObservationClaim(
            evidence_id=event.id,
            service_id=event.service_id,
            level=event.level,
            error_type=event.error_type,
            attributes=(),
        )

    if type(proposal) is MetricValueProposal:
        snapshot = _snapshot(proposal.evidence_id, proposal, store, known, observed)
        return MetricObservationClaim(
            evidence_id=snapshot.id,
            service_id=snapshot.service_id,
            metric_name=proposal.metric_name,
            value=snapshot.values[proposal.metric_name],
        )

    baseline = _snapshot(proposal.baseline_evidence_id, proposal, store, known, observed)
    later = _snapshot(proposal.evidence_id, proposal, store, known, observed)
    if baseline.service_id != later.service_id:
        raise _not_applicable(f"{baseline.id} and {later.id} are snapshots of different services")
    if not baseline.timestamp < later.timestamp:
        raise _not_applicable(f"{baseline.id} is not earlier than {later.id}")
    before = baseline.values[proposal.metric_name]
    after = later.values[proposal.metric_name]
    if after == before:
        raise _misread(f"{proposal.metric_name.value} did not change between the two snapshots")
    direction = ChangeDirection.INCREASED if after > before else ChangeDirection.DECREASED
    if direction is not proposal.asserted_direction:
        raise _misread(
            f"{proposal.metric_name.value} {direction.value}, it did not "
            f"{proposal.asserted_direction.value[:-1]}"
        )
    return MetricChangeClaim(
        baseline_evidence_id=baseline.id,
        evidence_id=later.id,
        service_id=later.service_id,
        metric_name=proposal.metric_name,
        direction=direction,
    )


def _snapshot(evidence_id, proposal, store, known, observed) -> MetricSnapshot:
    snapshot = _fetch(evidence_id, store, known, observed)
    if type(snapshot) is not MetricSnapshot:
        raise _not_applicable(
            f"{proposal.observation} needs a metric snapshot; {evidence_id} is not one"
        )
    if proposal.metric_name not in snapshot.values:
        raise _not_applicable(f"{evidence_id} has no {proposal.metric_name.value} value")
    return snapshot
