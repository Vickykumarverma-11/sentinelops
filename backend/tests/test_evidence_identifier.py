import pytest
from pydantic import TypeAdapter, ValidationError

from sentinelops.domain.identifiers import EvidenceId

EVIDENCE_ID = TypeAdapter(EvidenceId)


@pytest.mark.parametrize(
    "value",
    [
        "INC-ABCDEF-LOG-0001",
        "INC-123456-MET-0002",
        "INC-7F3A2C-HC-0004",
        "INC-000000-LOG-9999",
    ],
)
def test_valid_evidence_ids_are_accepted(value):
    assert EVIDENCE_ID.validate_python(value) == value


@pytest.mark.parametrize(
    "value",
    [
        "",
        "INC-ABCDEF-XYZ-0001",
        "INC-ABCDEF-HC-001",
        "INC-ABCDEF-HC-00001",
        "inc-ABCDEF-HC-0001",
        "INC-abcdef-HC-0001",
        "INC-ABCDEF-hc-0001",
        "INC-ABCDEF-HC-00A1",
        "INC-ABCDEF-HC-0001 ",
        "INC-ABCDEF-HC-0001\n",
        "INC-ABCDEF-HC-0001-extra",
    ],
)
def test_invalid_evidence_ids_are_rejected(value):
    with pytest.raises(ValidationError):
        EVIDENCE_ID.validate_python(value)


@pytest.mark.parametrize(
    "value",
    [123, 1.5, True, None, b"INC-ABCDEF-HC-0001", ["INC-ABCDEF-HC-0001"]],
)
def test_non_string_evidence_ids_are_rejected(value):
    with pytest.raises(ValidationError):
        EVIDENCE_ID.validate_python(value)


def test_evidence_id_json_string_is_accepted():
    assert EVIDENCE_ID.validate_json('"INC-ABCDEF-HC-0001"') == "INC-ABCDEF-HC-0001"


@pytest.mark.parametrize("payload", ["123", "null", '["INC-ABCDEF-HC-0001"]'])
def test_evidence_id_json_non_string_is_rejected(payload):
    with pytest.raises(ValidationError):
        EVIDENCE_ID.validate_json(payload)
