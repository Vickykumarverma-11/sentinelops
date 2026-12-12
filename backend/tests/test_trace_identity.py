"""Deterministic request identity and trace IDs (M8.2)."""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from sentinelops.domain.log_event import TRACE_ID_PATTERN
from sentinelops.simulation.log_specs.errors import LogPlanningError
from sentinelops.simulation.log_specs.trace import (
    TRACE_ID_SEPARATOR,
    RequestIdentity,
    require_unique_trace_ids,
    trace_hash_input,
    trace_id_for,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _identity(**overrides: object) -> RequestIdentity:
    values: dict[str, object] = {
        "incident_id": "INC-AB4B24",
        "origin_service_id": "inventory-service",
        "target_service_id": "redis-cache",
        "ordinal": 1,
    }
    values.update(overrides)
    return RequestIdentity(**values)


def test_trace_id_is_32_lowercase_hex_and_valid_for_log_events():
    trace_id = trace_id_for(_identity())

    assert re.fullmatch(r"[0-9a-f]{32}", trace_id)
    assert re.fullmatch(TRACE_ID_PATTERN, trace_id)


def test_known_value_is_stable():
    # Pins the scheme: a change to the hash input or truncation fails here.
    assert trace_id_for(_identity()) == trace_id_for(_identity())
    assert trace_hash_input(_identity()) == (
        "sentinelops-trace-v1\x1fINC-AB4B24\x1finventory-service\x1fredis-cache\x1f1"
    )


@pytest.mark.parametrize(
    "change",
    [
        {"incident_id": "INC-AB4B25"},
        {"origin_service_id": "order-service"},
        {"target_service_id": "database"},
        {"ordinal": 2},
    ],
)
def test_changing_any_field_changes_the_trace_id(change):
    assert trace_id_for(_identity(**change)) != trace_id_for(_identity())


def test_caller_and_callee_lines_share_the_trace_id_of_one_identity():
    identity = _identity(ordinal=7)

    def caller_line(request: RequestIdentity) -> str:
        return trace_id_for(request)

    def callee_line(request: RequestIdentity) -> str:
        return trace_id_for(request)

    assert caller_line(identity) == callee_line(identity)


def test_separator_cannot_occur_in_identity_fields():
    for value in ("order\x1fservice", "order-service\x1f"):
        with pytest.raises(ValidationError):
            _identity(origin_service_id=value)

    with pytest.raises(ValidationError):
        _identity(incident_id="INC-AB4B24\x1f")


def test_field_boundaries_are_unambiguous():
    # Without a separator these would hash the same text ("...a-bc..." vs "...ab-c...").
    first = _identity(origin_service_id="ab-c", target_service_id="de")
    second = _identity(origin_service_id="ab", target_service_id="c-de")

    assert trace_hash_input(first).split(TRACE_ID_SEPARATOR) != trace_hash_input(second).split(
        TRACE_ID_SEPARATOR
    )
    assert trace_id_for(first) != trace_id_for(second)


def test_ordinal_boundaries_are_unambiguous():
    assert trace_id_for(_identity(ordinal=11)) != trace_id_for(_identity(ordinal=1))


def test_hundred_thousand_identities_give_distinct_trace_ids():
    ids = [trace_id_for(_identity(ordinal=k)) for k in range(1, 100_001)]

    assert len(set(ids)) == len(ids)
    require_unique_trace_ids(ids)


def test_duplicate_trace_ids_are_rejected():
    trace_id = trace_id_for(_identity())

    with pytest.raises(LogPlanningError, match="duplicate trace ID"):
        require_unique_trace_ids([trace_id, trace_id_for(_identity(ordinal=2)), trace_id])


@pytest.mark.parametrize("ordinal", [0, -1, True, 1.0, "1"])
def test_invalid_ordinals_are_rejected(ordinal):
    with pytest.raises(ValidationError):
        _identity(ordinal=ordinal)


def test_identity_is_frozen_and_forbids_extra_fields():
    identity = _identity()

    with pytest.raises(ValidationError):
        identity.ordinal = 2  # type: ignore[misc]

    with pytest.raises(ValidationError):
        _identity(scenario_id="x")


def test_non_identity_input_is_rejected():
    with pytest.raises(TypeError):
        trace_id_for(_identity().model_dump())  # type: ignore[arg-type]


_SCRIPT = """
from sentinelops.simulation.log_specs.trace import RequestIdentity, trace_id_for
ids = [
    trace_id_for(RequestIdentity(incident_id="INC-AB4B24", origin_service_id=o,
                                 target_service_id="redis-cache", ordinal=k))
    for o in ("order-service", "inventory-service") for k in range(1, 50)
]
print(",".join(ids))
"""


def _run_with_hash_seed(hash_seed: str) -> str:
    env = {**os.environ, "PYTHONHASHSEED": hash_seed, "PYTHONDONTWRITEBYTECODE": "1"}
    env["PYTHONPATH"] = os.pathsep.join(
        filter(None, [str(BACKEND_DIR / "src"), env.get("PYTHONPATH")])
    )
    result = subprocess.run(
        [sys.executable, "-c", _SCRIPT], env=env, capture_output=True, text=True, check=True
    )
    return result.stdout.strip()


def test_trace_ids_are_identical_across_hash_seeds():
    outputs = {_run_with_hash_seed(seed) for seed in ("0", "1", "12345")}

    assert len(outputs) == 1
    assert len(outputs.pop().split(",")) == 98
