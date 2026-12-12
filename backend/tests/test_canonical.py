"""Canonical serialization and fingerprints (DOMAIN_MODEL.md §6.5, ADR-006)."""

import hashlib
import json
import math
import os
import subprocess
import sys
from collections import OrderedDict, defaultdict, namedtuple
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from enum import Enum, IntEnum
from fractions import Fraction
from pathlib import Path
from types import MappingProxyType, SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from sentinelops.domain.enums import HealthStatus, Severity
from sentinelops.domain.metric_name import MetricName
from sentinelops.evidence import canonical
from sentinelops.evidence.canonical import canonical_bytes, fingerprint
from sentinelops.simulation.run import run_cache_outage
from sentinelops.simulation.scenarios.loader import load_scenarios
from sentinelops.simulation.scenarios.registry import ScenarioRegistry

BACKEND_DIR = Path(__file__).resolve().parents[1]
SCENARIOS_DIR = BACKEND_DIR.parent / "simulation" / "scenarios"

T0 = datetime(2026, 12, 3, 10, 0, tzinfo=UTC)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --- Public API ----------------------------------------------------------------------


def test_public_api_is_exactly_two_functions():
    assert canonical.__all__ == ["canonical_bytes", "fingerprint"]


def test_module_uses_only_the_standard_library():
    source = Path(canonical.__file__).read_text(encoding="utf-8")
    imports = {
        line.split()[1].split(".")[0]
        for line in source.splitlines()
        if line.startswith(("import ", "from "))
    }
    assert imports == {"hashlib", "json", "math", "datetime", "enum"}


# --- Supported values: exact bytes ---------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, b"null"),
        (True, b"true"),
        (False, b"false"),
        (0, b"0"),
        (-17, b"-17"),
        (2**70, b"1180591620717411303424"),
        (1.5, b"1.5"),
        (0.1, b"0.1"),
        (20.0, b"20.0"),
        (248.88, b"248.88"),
        (1e16, b"1e+16"),
        (1e-7, b"1e-07"),
        (-2.5, b"-2.5"),
        ("", b'""'),
        ("plain", b'"plain"'),
        ('quote " and \\ backslash', b'"quote \\" and \\\\ backslash"'),
        ("line\nbreak\ttab", b'"line\\nbreak\\ttab"'),
        ([], b"[]"),
        ((), b"[]"),
        ({}, b"{}"),
    ],
    ids=repr,
)
def test_primitive_bytes(value, expected):
    assert canonical_bytes(value) == expected


def test_bool_is_not_written_as_an_integer():
    assert canonical_bytes([True, 1, False, 0]) == b"[true,1,false,0]"


def test_float_preserves_full_precision_without_rounding():
    value = 0.1 + 0.2  # 0.30000000000000004
    data = canonical_bytes(value)

    assert data == b"0.30000000000000004"
    assert float(data) == value


def test_floats_round_trip_exactly():
    values = [1 / 3, math.pi, 5e-324, 1.7976931348623157e308, 123456.789, 0.85]
    data = canonical_bytes(values)

    assert json.loads(data) == values


@pytest.mark.parametrize("value", [-0.0, 0.0])
def test_negative_zero_is_normalised(value):
    assert canonical_bytes(value) == b"0.0"
    assert canonical_bytes({"x": [value]}) == b'{"x":[0.0]}'


def test_negative_zero_and_zero_have_the_same_fingerprint():
    assert fingerprint({"v": -0.0}) == fingerprint({"v": 0.0})


def test_strenum_is_written_as_its_value():
    assert canonical_bytes(HealthStatus.UNHEALTHY) == b'"unhealthy"'
    assert canonical_bytes([Severity.SEV1, "sev1"]) == b'["sev1","sev1"]'


def test_strenum_keys_are_written_as_their_value():
    data = canonical_bytes({MetricName.ERROR_RATE: 0.01, MetricName.CACHE_HIT_RATIO: 0.9})

    assert data == b'{"cache_hit_ratio":0.9,"error_rate":0.01}'


def test_unicode_is_kept_as_utf8_not_escaped():
    value = {"msg": "café ☕ 日本 \U0001f600"}
    data = canonical_bytes(value)

    assert data == '{"msg":"café ☕ 日本 \U0001f600"}'.encode()
    assert b"\\u" not in data
    assert data.decode("utf-8") == '{"msg":"café ☕ 日本 \U0001f600"}'


def test_nested_structure_exact_bytes():
    value = {
        "z": {"b": [1, (2, 3)], "a": None},
        "a": [{"y": True, "x": "é"}, ()],
        "m": T0,
    }

    assert canonical_bytes(value) == (
        b'{"a":[{"x":"\xc3\xa9","y":true},[]],"m":"2026-12-03T10:00:00.000000Z",'
        b'"z":{"a":null,"b":[1,[2,3]]}}'
    )


def test_list_and_tuple_encode_identically():
    assert canonical_bytes([1, "a", None]) == canonical_bytes((1, "a", None))


def test_list_order_is_preserved():
    assert canonical_bytes([3, 1, 2]) == b"[3,1,2]"
    assert canonical_bytes([3, 1, 2]) != canonical_bytes([1, 2, 3])


def test_dictionary_insertion_order_does_not_matter():
    forward = {"b": 1, "a": {"d": 2, "c": 3}}
    backward = {"a": {"c": 3, "d": 2}, "b": 1}

    assert list(forward) != list(backward)
    assert canonical_bytes(forward) == canonical_bytes(backward) == b'{"a":{"c":3,"d":2},"b":1}'


def test_keys_sort_by_code_point():
    data = canonical_bytes({"b": 1, "B": 2, "a": 3, "é": 4, "_": 5, "10": 6, "9": 7})

    assert data == '{"10":6,"9":7,"B":2,"_":5,"a":3,"b":1,"é":4}'.encode()


def test_output_is_compact():
    data = canonical_bytes({"a": [1, 2], "b": {"c": "d e"}})

    assert data == b'{"a":[1,2],"b":{"c":"d e"}}'
    assert b"\n" not in data


def test_shared_but_acyclic_references_are_allowed():
    shared = [1, 2]

    assert canonical_bytes({"a": shared, "b": shared}) == b'{"a":[1,2],"b":[1,2]}'


# --- Datetimes -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (T0, b'"2026-12-03T10:00:00.000000Z"'),
        (datetime(2026, 12, 3, 10, 0, 5, 7, tzinfo=UTC), b'"2026-12-03T10:00:05.000007Z"'),
        (datetime(2026, 1, 2, 3, 4, 5, 123456, tzinfo=UTC), b'"2026-01-02T03:04:05.123456Z"'),
        (datetime(999, 1, 1, tzinfo=UTC), b'"0999-01-01T00:00:00.000000Z"'),
        (
            datetime(2026, 12, 3, 10, tzinfo=timezone(timedelta(0))),
            b'"2026-12-03T10:00:00.000000Z"',
        ),
    ],
    ids=["whole-second", "micro-7", "micro-123456", "year-999", "zero-offset-timezone"],
)
def test_datetime_bytes(value, expected):
    assert canonical_bytes(value) == expected


def test_naive_datetime_is_rejected():
    with pytest.raises(ValueError, match=r'^\$\["t"\]: naive datetime'):
        canonical_bytes({"t": datetime(2026, 12, 3, 10, 0)})


@pytest.mark.parametrize(
    "tz",
    [
        timezone(timedelta(hours=5, minutes=30)),
        timezone(timedelta(hours=-1)),
        ZoneInfo("Asia/Kolkata"),
    ],
    ids=["+05:30", "-01:00", "Asia/Kolkata"],
)
def test_non_utc_offset_is_rejected(tz):
    with pytest.raises(ValueError, match="must be UTC"):
        canonical_bytes(datetime(2026, 12, 3, 10, 0, tzinfo=tz))


def test_date_is_not_a_datetime():
    with pytest.raises(TypeError):
        canonical_bytes(date(2026, 12, 3))


def test_datetime_subclass_is_rejected():
    class Stamp(datetime):
        pass

    with pytest.raises(TypeError):
        canonical_bytes(Stamp(2026, 12, 3, tzinfo=UTC))


# --- Rejected values -----------------------------------------------------------------


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf], ids=repr)
def test_non_finite_floats_are_rejected(value):
    with pytest.raises(ValueError, match="non-finite"):
        canonical_bytes(value)
    with pytest.raises(ValueError, match=r'^\$\["a"\]\[1\]: non-finite'):
        canonical_bytes({"a": [1.0, value]})


class Colour(Enum):
    RED = "red"


class Level(IntEnum):
    LOW = 1


class Text(str):
    pass


class Number(int):
    pass


Pair = namedtuple("Pair", "a b")


@pytest.mark.parametrize(
    "value",
    [
        b"bytes",
        bytearray(b"x"),
        Decimal("1.5"),
        Fraction(1, 3),
        1 + 2j,
        {1, 2},
        frozenset({1}),
        Colour.RED,
        Level.LOW,
        Text("x"),
        Number(3),
        Pair(1, 2),
        OrderedDict(a=1),
        defaultdict(int),
        MappingProxyType({"a": 1}),
        SimpleNamespace(a=1),
        object(),
        timedelta(seconds=1),
        T0.date(),
        len,
    ],
    ids=lambda v: type(v).__name__,
)
def test_unsupported_types_are_rejected(value):
    with pytest.raises(TypeError, match="unsupported type"):
        canonical_bytes(value)


def test_pydantic_models_are_not_accepted_directly(topology):
    with pytest.raises(TypeError, match="unsupported type"):
        canonical_bytes(topology)


def test_object_with_custom_repr_is_not_stringified():
    class Sneaky:
        def __repr__(self):
            return '"looks like a string"'

        def __str__(self):
            return "looks like a string"

    with pytest.raises(TypeError, match=r'^\$\["x"\]\[0\]: unsupported type'):
        canonical_bytes({"x": [Sneaky()]})


@pytest.mark.parametrize(
    "key",
    [1, 1.5, True, None, (1, 2), b"k", Colour.RED, Level.LOW, Text("k")],
    ids=repr,
)
def test_non_string_keys_are_rejected(key):
    with pytest.raises(TypeError, match="dictionary key of type"):
        canonical_bytes({key: 1})


def test_strenum_key_and_equal_string_key_are_one_key():
    # A StrEnum member equals and hashes like its value, so Python itself merges
    # the two keys; the encoder never sees a collision.
    value = {"error_rate": 1, MetricName.ERROR_RATE: 2}

    assert len(value) == 1
    assert canonical_bytes(value) == b'{"error_rate":2}'


def test_reference_cycles_are_rejected():
    items = [1]
    items.append(items)
    mapping = {}
    mapping["self"] = mapping

    with pytest.raises(ValueError, match=r"^\$\[1\]: reference cycle"):
        canonical_bytes(items)
    with pytest.raises(ValueError, match=r'^\$\["self"\]: reference cycle'):
        canonical_bytes(mapping)


def test_error_path_names_nested_location():
    with pytest.raises(TypeError, match=r'^\$\["values"\]\["a"\]\[2\]: unsupported type'):
        canonical_bytes({"values": {"a": [1, 2, b"x"]}})


def test_inputs_are_not_modified():
    value = {"b": [-0.0, {"z": 1, "a": 2}], "a": (T0,)}
    snapshot = repr(value)

    canonical_bytes(value)

    assert repr(value) == snapshot
    assert math.copysign(1.0, value["b"][0]) == -1.0


# --- Fingerprint ---------------------------------------------------------------------


def test_fingerprint_is_sha256_of_the_canonical_bytes():
    value = {"b": [1, 2.5], "a": "é"}

    assert fingerprint(value) == sha(canonical_bytes(value))
    assert fingerprint(value) == sha('{"a":"é","b":[1,2.5]}'.encode())


def test_fingerprint_known_values():
    assert fingerprint(None) == sha(b"null")
    assert fingerprint({}) == "44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a"
    assert fingerprint([]) == "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945"


def test_fingerprint_is_lowercase_hex_of_length_64():
    digest = fingerprint({"a": 1})

    assert len(digest) == 64
    assert digest == digest.lower()
    assert set(digest) <= set("0123456789abcdef")


@pytest.mark.parametrize(
    "changed",
    [
        {"a": 1, "b": [1, 2, 4], "c": T0},
        {"a": 2, "b": [1, 2, 3], "c": T0},
        {"a": 1, "b": [1, 3, 2], "c": T0},
        {"a": 1, "b": [1, 2, 3], "c": T0 + timedelta(microseconds=1)},
        {"a": 1.0, "b": [1, 2, 3], "c": T0},
        {"a": True, "b": [1, 2, 3], "c": T0},
        {"a": 1, "b": [1, 2, 3], "c": T0, "d": None},
        {"A": 1, "b": [1, 2, 3], "c": T0},
    ],
    ids=[
        "element",
        "value",
        "order",
        "microsecond",
        "int-vs-float",
        "int-vs-bool",
        "extra-null",
        "key-case",
    ],
)
def test_fingerprint_changes_with_content(changed):
    base = {"a": 1, "b": [1, 2, 3], "c": T0}

    assert fingerprint(changed) != fingerprint(base)


# --- Real evidence (model_dump(mode="python")) ---------------------------------------


@pytest.fixture
def observable(topology):
    scenario = load_scenarios(SCENARIOS_DIR, ScenarioRegistry()).get(
        "redis-outage-protected-fallback-01"
    )
    return run_cache_outage(scenario=scenario, topology=topology).observable


def _evidence(observable):
    return (*observable.metric_snapshots, *observable.log_events, *observable.health_checks)


def test_every_fixture_evidence_item_serialises(observable):
    # The read-only mappings (MetricSnapshot.values, LogEvent.attributes) reach
    # the encoder as plain dicts through the domain serializers (risk R8).
    items = _evidence(observable)

    assert len(items) == 100 + 128 + 425
    for item in items:
        data = canonical_bytes(item.model_dump(mode="python"))
        parsed = json.loads(data)
        expected = item.model_dump(mode="json")
        assert parsed.pop("timestamp") == item.timestamp.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        expected.pop("timestamp")
        assert parsed == expected


def test_fixture_evidence_exact_bytes(observable):
    metric = observable.metric_snapshots[0].model_dump(mode="python")
    check = observable.health_checks[0].model_dump(mode="python")

    assert canonical_bytes(check) == (
        b'{"check_type":"liveness","detail":null,"id":"INC-AB4B24-HC-0001",'
        b'"incident_id":"INC-AB4B24","response_time_ms":null,"service_id":"database",'
        b'"status":"healthy","target_service_id":null,"timestamp":"2026-12-03T10:00:00.000000Z"}'
    )
    assert canonical_bytes(metric) == (
        b'{"id":"INC-AB4B24-MET-0001","incident_id":"INC-AB4B24","service_id":"database",'
        b'"timestamp":"2026-12-03T10:00:00.000000Z","values":{"db_connection_utilisation":0.35,'
        b'"db_connection_wait_ms":1.0,"db_connections_active":35.0,"db_connections_max":100.0,'
        b'"db_queries_per_s":248.88,"latency_p99_ms":20.0}}'
    )


def test_read_only_mapping_itself_is_rejected(observable):
    # Passing the model's live MappingProxyType (not its dump) is refused.
    with pytest.raises(TypeError, match=r"unsupported type builtins\.mappingproxy"):
        canonical_bytes({"values": observable.metric_snapshots[0].values})


def test_serialising_evidence_does_not_change_existing_json(observable):
    before = observable.model_dump_json()

    for item in _evidence(observable):
        canonical_bytes(item.model_dump(mode="python"))

    assert observable.model_dump_json() == before


# --- Determinism across PYTHONHASHSEED -----------------------------------------------

_SCRIPT = """
import hashlib, sys
from datetime import UTC, datetime
from sentinelops.domain.metric_name import MetricName
from sentinelops.evidence.canonical import canonical_bytes, fingerprint

# Built from sets, whose iteration order depends on the hash seed.
names = {f"key-{n}" for n in range(200)}
metrics = {name: float(index) / 7 for index, name in enumerate(sorted(MetricName))}
value = {
    "mapping": {name: [name, len(name), -0.0] for name in names},
    "enum_keys": metrics,
    "list": sorted(names),
    "when": datetime(2026, 12, 3, 10, 0, 0, 1, tzinfo=UTC),
}
data = canonical_bytes(value)
sys.stdout.write(hashlib.sha256(data).hexdigest() + " " + fingerprint(value))
"""


def _run_with_hash_seed(hash_seed: str) -> str:
    env = {**os.environ, "PYTHONHASHSEED": hash_seed, "PYTHONDONTWRITEBYTECODE": "1"}
    env["PYTHONPATH"] = os.pathsep.join(
        filter(None, [str(BACKEND_DIR / "src"), env.get("PYTHONPATH")])
    )
    result = subprocess.run(
        [sys.executable, "-c", _SCRIPT], env=env, capture_output=True, text=True, check=True
    )
    return result.stdout


def test_bytes_are_identical_across_hash_seeds():
    outputs = {seed: _run_with_hash_seed(seed) for seed in ("0", "7", "99999")}

    assert len(set(outputs.values())) == 1
    digest, reported = outputs["0"].split()
    assert digest == reported
