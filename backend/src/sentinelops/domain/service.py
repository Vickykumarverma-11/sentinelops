from pydantic import BaseModel, ConfigDict, Field

from sentinelops.domain.enums import ServiceKind
from sentinelops.domain.identifiers import ServiceId


class Service(BaseModel):
    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
    )

    id: ServiceId
    display_name: str = Field(min_length=1, max_length=80)
    kind: ServiceKind
