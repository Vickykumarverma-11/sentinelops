import json
from pathlib import Path

import pytest

from sentinelops.simulation.metrics.definitions import (
    MetricDefinition,
    MetricValueType,
)
from sentinelops.simulation.metrics.loader import (
    MetricDefinitionFileError,
    MetricDefinitionSchemaError,
    load_metric_definitions,
)
from sentinelops.simulation.metrics.registry import (
    DuplicateMetricError,
    MetricRegistry,
)


def _valid_metric(
    name="connection_utilisation",
    service_id="database",
):
    return {
        "name": name,
        "service_id": service_id,
        "value_type": "number",
        "unit": "ratio",
        "minimum": 0,
        "maximum": 1,
    }


def _write_document(tmp_path: Path, document: object) -> Path:
    path = tmp_path / "metric_definitions.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def _valid_document(metrics=None):
    return {
        "version": 1,
        "metrics": metrics if metrics is not None else [_valid_metric()],
    }


def test_loads_all_configured_metric_definitions():
    path = Path(__file__).parents[1] / "src/sentinelops/simulation/metrics/metric_definitions.json"
    registry = MetricRegistry()

    load_metric_definitions(path, registry)

    assert len(registry) == 15
    assert registry.get("database", "connection_utilisation").unit == "ratio"
    assert registry.is_sealed is False


def test_missing_file_raises_file_error(tmp_path):
    registry = MetricRegistry()

    with pytest.raises(MetricDefinitionFileError):
        load_metric_definitions(tmp_path / "missing.json", registry)

    assert len(registry) == 0


def test_invalid_json_raises_file_error(tmp_path):
    path = tmp_path / "invalid.json"
    path.write_text("{invalid json", encoding="utf-8")
    registry = MetricRegistry()

    with pytest.raises(MetricDefinitionFileError):
        load_metric_definitions(path, registry)

    assert len(registry) == 0


@pytest.mark.parametrize(
    "document",
    [
        [],
        {"version": 1},
        {"metrics": []},
        {"version": 1, "metrics": [], "unexpected": True},
        {"version": 2, "metrics": []},
        {"version": True, "metrics": []},
        {"version": 1, "metrics": {}},
    ],
)
def test_invalid_document_schema_is_rejected(tmp_path, document):
    path = _write_document(tmp_path, document)
    registry = MetricRegistry()

    with pytest.raises(MetricDefinitionSchemaError):
        load_metric_definitions(path, registry)

    assert len(registry) == 0


def test_invalid_metric_definition_is_rejected(tmp_path):
    document = _valid_document(
        [
            _valid_metric(),
            {
                "name": "invalid_metric",
                "service_id": "database",
                "value_type": "number",
                # Missing required unit.
            },
        ]
    )
    path = _write_document(tmp_path, document)
    registry = MetricRegistry()

    with pytest.raises(MetricDefinitionSchemaError, match="index 1"):
        load_metric_definitions(path, registry)

    assert len(registry) == 0


def test_duplicate_definitions_in_file_are_rejected_atomically(tmp_path):
    metric = _valid_metric()
    document = _valid_document([metric, metric])
    path = _write_document(tmp_path, document)
    registry = MetricRegistry()

    with pytest.raises(DuplicateMetricError):
        load_metric_definitions(path, registry)

    assert len(registry) == 0


def test_existing_duplicate_is_rejected_without_partial_registration(tmp_path):
    document = _valid_document(
        [
            _valid_metric(),
            _valid_metric("query_latency_ms", "database"),
        ]
    )
    path = _write_document(tmp_path, document)
    registry = MetricRegistry()

    existing = MetricDefinition(
        name="connection_utilisation",
        service_id="database",
        value_type=MetricValueType.NUMBER,
        unit="ratio",
        minimum=0,
        maximum=1,
    )
    registry.register(existing)

    with pytest.raises(DuplicateMetricError):
        load_metric_definitions(path, registry)

    assert len(registry) == 1
    assert registry.get("database", "connection_utilisation") == existing


def test_empty_metrics_document_loads_successfully(tmp_path):
    path = _write_document(tmp_path, _valid_document([]))
    registry = MetricRegistry()

    load_metric_definitions(path, registry)

    assert len(registry) == 0
