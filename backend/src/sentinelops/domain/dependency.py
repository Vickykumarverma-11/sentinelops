from pydantic import BaseModel, ConfigDict, model_validator

from sentinelops.domain.enums import Criticality, DependencyKind
from sentinelops.domain.identifiers import ServiceId


class Dependency(BaseModel):
    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
    )

    source_id: ServiceId
    target_id: ServiceId
    kind: DependencyKind
    criticality: Criticality

    @model_validator(mode="after")
    def validate_no_self_dependency(self):
        if self.source_id == self.target_id:
            raise ValueError("A service cannot depend on itself")

        return self
