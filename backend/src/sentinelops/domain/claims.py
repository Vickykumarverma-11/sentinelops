"""Evidence claims and the proposed diagnosis (DOMAIN_MODEL.md §5.9; AI_INVESTIGATOR.md §6).

A ``ProposedDiagnosis`` is a root cause plus the claims that support it. A
claim is not a bare evidence ID: it states *what* the cited evidence shows, so
the evidence validator can check the content, not only that the ID exists.

Claim types:

- ``HealthObservationClaim``: a check of a given type (and target, for
  dependency checks) of a service reported a given status.
- ``LogObservationClaim``: a service logged an event at a given level with a
  given error type and, optionally, given string attribute values.
- ``MetricObservationClaim``: a snapshot of a service recorded a given value
  for a metric.
- ``MetricChangeClaim``: between an earlier and a later snapshot of the same
  service, a metric strictly increased or decreased.

A claim says what one or two observations show. It never says that an
observation proves a root cause; that is decided by the rule set and checked
by the validator.

``ClaimProposal`` (S9.1) is the narrower form a model-based investigator
emits: an evidence ID, the observation it refers to and the model's reading
of it. The deterministic claim constructor turns it into one of the claims
above using only the stored record's facts.
"""

from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from sentinelops.domain.enums import HealthCheckType, HealthStatus, LogLevel
from sentinelops.domain.identifiers import EvidenceId, ServiceId
from sentinelops.domain.log_event import (
    ATTRIBUTE_KEY_MAX_LENGTH,
    ATTRIBUTE_STRING_VALUE_MAX_LENGTH,
    ERROR_TYPE_MAX_LENGTH,
    ERROR_TYPE_PATTERN,
)
from sentinelops.domain.metric_name import MetricName
from sentinelops.domain.root_cause import RootCause

MAX_CLAIMS = 200

_CONFIG = ConfigDict(frozen=True, extra="forbid", strict=True)


class _Claim(BaseModel):
    model_config = _CONFIG

    def evidence_ids(self) -> tuple[str, ...]:
        raise NotImplementedError


class HealthObservationClaim(_Claim):
    kind: Literal["health_observation"] = "health_observation"
    evidence_id: EvidenceId
    service_id: ServiceId
    check_type: HealthCheckType
    target_service_id: ServiceId | None = None
    status: HealthStatus

    def evidence_ids(self) -> tuple[str, ...]:
        return (self.evidence_id,)


class AttributeMatch(BaseModel):
    """One string attribute the cited log event must carry with exactly this value."""

    model_config = _CONFIG

    key: Annotated[str, StringConstraints(min_length=1, max_length=ATTRIBUTE_KEY_MAX_LENGTH)]
    value: Annotated[str, StringConstraints(max_length=ATTRIBUTE_STRING_VALUE_MAX_LENGTH)]


class LogObservationClaim(_Claim):
    kind: Literal["log_observation"] = "log_observation"
    evidence_id: EvidenceId
    service_id: ServiceId
    level: LogLevel
    error_type: (
        Annotated[
            str,
            StringConstraints(max_length=ERROR_TYPE_MAX_LENGTH, pattern=ERROR_TYPE_PATTERN),
        ]
        | None
    )
    attributes: tuple[AttributeMatch, ...] = ()

    @model_validator(mode="after")
    def _unique_keys(self) -> Self:
        keys = [match.key for match in self.attributes]
        if len(set(keys)) != len(keys):
            raise ValueError("attribute keys must not repeat")
        return self

    def evidence_ids(self) -> tuple[str, ...]:
        return (self.evidence_id,)


class MetricObservationClaim(_Claim):
    kind: Literal["metric_observation"] = "metric_observation"
    evidence_id: EvidenceId
    service_id: ServiceId
    metric_name: MetricName
    value: Annotated[float, Field(allow_inf_nan=False)]

    def evidence_ids(self) -> tuple[str, ...]:
        return (self.evidence_id,)


class ChangeDirection(StrEnum):
    INCREASED = "increased"
    DECREASED = "decreased"


class MetricChangeClaim(_Claim):
    kind: Literal["metric_change"] = "metric_change"
    baseline_evidence_id: EvidenceId  # the earlier snapshot
    evidence_id: EvidenceId  # the later snapshot
    service_id: ServiceId
    metric_name: MetricName
    direction: ChangeDirection

    @model_validator(mode="after")
    def _two_snapshots(self) -> Self:
        if self.baseline_evidence_id == self.evidence_id:
            raise ValueError("a metric change needs two different snapshots")
        return self

    def evidence_ids(self) -> tuple[str, ...]:
        return (self.baseline_evidence_id, self.evidence_id)


EvidenceClaim = Annotated[
    HealthObservationClaim | LogObservationClaim | MetricObservationClaim | MetricChangeClaim,
    Field(discriminator="kind"),
]


class ProposedDiagnosis(BaseModel):
    """An investigator's claim as proposed, before validation (§5.9).

    Claims may be empty or repeated: the validator, not this model, decides
    what they support, so an invalid proposal can still be recorded and
    rejected (R2).
    """

    model_config = _CONFIG

    root_cause: RootCause
    claims: Annotated[tuple[EvidenceClaim, ...], Field(max_length=MAX_CLAIMS)]

    def cited_evidence_ids(self) -> tuple[str, ...]:
        """Every evidence ID the claims cite, sorted and without repeats."""

        return tuple(sorted({i for claim in self.claims for i in claim.evidence_ids()}))


# --- Evidence-grounded claim proposals (S9.1) --------------------------------------------------
#
# What a model may say about one record. The model names a record (by an ID it
# was shown), the observation it is talking about, and what it believes that
# observation reads. It never supplies the record's facts: service, check type,
# target, error type, timestamps and metric values all come from
# the stored record when the deterministic constructor builds the claim
# (diagnostics.claim_construction). Each proposal type maps to exactly one claim
# type above, and each observation to a field of an evidence model:
#
#   health_status  HealthCheckResult.status      -> HealthObservationClaim
#   log_level      LogEvent.level                -> LogObservationClaim (no attributes)
#   metric_value   MetricSnapshot.values[name]   -> MetricObservationClaim
#   metric_change  two MetricSnapshot.values     -> MetricChangeClaim
#
# The asserted status / level / direction is checked against the record, never
# copied from the model: a mismatch is a rejection, not a correction.

MAX_PROPOSALS = 20


class _Proposal(BaseModel):
    model_config = _CONFIG

    def evidence_ids(self) -> tuple[str, ...]:
        raise NotImplementedError

    def key(self) -> tuple[str, ...]:
        """What the proposal is about; two proposals with one key are duplicates."""
        raise NotImplementedError

    def assertion(self) -> str | None:
        """The model's reading of the record, or ``None`` if it asserts nothing."""
        raise NotImplementedError


class HealthStatusProposal(_Proposal):
    observation: Literal["health_status"] = "health_status"
    evidence_id: EvidenceId
    asserted_status: HealthStatus

    def evidence_ids(self) -> tuple[str, ...]:
        return (self.evidence_id,)

    def key(self) -> tuple[str, ...]:
        return (self.observation, self.evidence_id)

    def assertion(self) -> str | None:
        return self.asserted_status.value


class LogLevelProposal(_Proposal):
    observation: Literal["log_level"] = "log_level"
    evidence_id: EvidenceId
    asserted_level: LogLevel

    def evidence_ids(self) -> tuple[str, ...]:
        return (self.evidence_id,)

    def key(self) -> tuple[str, ...]:
        return (self.observation, self.evidence_id)

    def assertion(self) -> str | None:
        return self.asserted_level.value


class MetricValueProposal(_Proposal):
    observation: Literal["metric_value"] = "metric_value"
    evidence_id: EvidenceId
    metric_name: MetricName

    def evidence_ids(self) -> tuple[str, ...]:
        return (self.evidence_id,)

    def key(self) -> tuple[str, ...]:
        return (self.observation, self.evidence_id, self.metric_name.value)

    def assertion(self) -> str | None:
        return None


class MetricChangeProposal(_Proposal):
    observation: Literal["metric_change"] = "metric_change"
    baseline_evidence_id: EvidenceId  # the earlier snapshot
    evidence_id: EvidenceId  # the later snapshot
    metric_name: MetricName
    asserted_direction: ChangeDirection

    @model_validator(mode="after")
    def _two_snapshots(self) -> Self:
        if self.baseline_evidence_id == self.evidence_id:
            raise ValueError("a metric change needs two different snapshots")
        return self

    def evidence_ids(self) -> tuple[str, ...]:
        return (self.baseline_evidence_id, self.evidence_id)

    def key(self) -> tuple[str, ...]:
        return (
            self.observation,
            self.baseline_evidence_id,
            self.evidence_id,
            self.metric_name.value,
        )

    def assertion(self) -> str | None:
        return self.asserted_direction.value


ClaimProposal = Annotated[
    HealthStatusProposal | LogLevelProposal | MetricValueProposal | MetricChangeProposal,
    Field(discriminator="observation"),
]
