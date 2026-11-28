from typing import Annotated

from pydantic import BaseModel, ConfigDict, Strict, StringConstraints

from sentinelops.domain.enums import ServiceKind
from sentinelops.domain.identifiers import ServiceId

DISPLAY_NAME_MIN_LENGTH = 1
DISPLAY_NAME_MAX_LENGTH = 80


class Service(BaseModel):
    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
    )

    id: ServiceId
    # Strict(): lax mode would decode bytes/bytearray to str (cf. BUG-001).
    display_name: Annotated[
        str,
        Strict(),
        StringConstraints(min_length=DISPLAY_NAME_MIN_LENGTH, max_length=DISPLAY_NAME_MAX_LENGTH),
    ]
    kind: ServiceKind
