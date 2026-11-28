"""Shared immutable base model for observable evidence."""

from typing import ClassVar, Self

from pydantic import BaseModel, ConfigDict, model_validator

from sentinelops.domain.datetimes import UtcDatetime
from sentinelops.domain.identifiers import EvidenceId, IncidentId, ServiceId


class Evidence(BaseModel):
    """Common fields and validation shared by all evidence types."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    EVIDENCE_TYPE: ClassVar[str | None] = None

    id: EvidenceId
    incident_id: IncidentId
    service_id: ServiceId
    timestamp: UtcDatetime

    @model_validator(mode="after")
    def validate_evidence_identity(self) -> Self:
        expected_prefix = f"{self.incident_id}-"

        if not self.id.startswith(expected_prefix):
            raise ValueError("Evidence ID must belong to the specified incident")

        expected_type = type(self).EVIDENCE_TYPE

        if expected_type is not None:
            expected_type_prefix = f"{expected_prefix}{expected_type}-"

            if not self.id.startswith(expected_type_prefix):
                raise ValueError(
                    f"{type(self).__name__} ID must use the {expected_type} evidence type"
                )

        return self
