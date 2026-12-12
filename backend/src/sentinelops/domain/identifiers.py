import hashlib
import re
from typing import Annotated

from pydantic import AfterValidator, Strict, StringConstraints

_EVIDENCE_ID_PATTERN = re.compile(r"^INC-[0-9A-F]{6}-(?:LOG|MET|HC)-[0-9]{4}$")

_INCIDENT_ID_PATTERN = re.compile(r"^INC-[0-9A-F]{6}$")

# Evidence IDs end in a 4-digit sequence number (DOMAIN_MODEL.md §5.5–5.7), so
# one incident can hold at most 9,999 evidence items of each type.
MAX_EVIDENCE_SEQUENCE = 9999

# DOMAIN_MODEL.md §5.1
SERVICE_ID_PATTERN = r"^[a-z][a-z0-9-]{1,39}$"


def generate_incident_id(scenario_id: str, seed: int) -> str:
    if not isinstance(scenario_id, str) or not scenario_id.strip():
        raise ValueError("scenario_id must be a non-empty string")

    if isinstance(seed, bool) or not isinstance(seed, int):
        raise TypeError("seed must be an integer")

    payload = f"{scenario_id}:{seed}".encode()
    digest = hashlib.sha256(payload).hexdigest()

    return f"INC-{digest[:6].upper()}"


def validate_incident_id(value: str) -> str:
    if not isinstance(value, str) or not _INCIDENT_ID_PATTERN.fullmatch(value):
        raise ValueError("Incident ID must match INC- followed by 6 uppercase hex characters")

    return value


def validate_evidence_id(value: str) -> str:
    if not isinstance(value, str) or not _EVIDENCE_ID_PATTERN.fullmatch(value):
        raise ValueError("Evidence ID must match INC-XXXXXX-(LOG|MET|HC)-NNNN")

    return value


# Validated identifier types for use as Pydantic model fields. They are plain
# ``str`` at runtime; validation happens when a model is constructed.
# Strict(): in its default lax mode Pydantic would decode ``bytes`` into ``str``;
# identifiers must arrive as real strings (JSON strings are still accepted).
IncidentId = Annotated[str, Strict(), AfterValidator(validate_incident_id)]
ServiceId = Annotated[str, Strict(), StringConstraints(pattern=SERVICE_ID_PATTERN)]
EvidenceId = Annotated[str, Strict(), AfterValidator(validate_evidence_id)]
