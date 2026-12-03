"""Load metric definitions from a JSON configuration file."""

import json
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from sentinelops.simulation.metrics.definitions import MetricDefinition
from sentinelops.simulation.metrics.registry import MetricRegistry


class MetricDefinitionLoaderError(Exception):
    """Base exception for metric definition loading errors."""


class MetricDefinitionFileError(MetricDefinitionLoaderError):
    """Raised when a metric definition file cannot be read or parsed."""


class MetricDefinitionSchemaError(MetricDefinitionLoaderError):
    """Raised when the metric definition document has an invalid structure."""


def load_metric_definitions(
    definitions_path: Path,
    registry: MetricRegistry,
) -> None:
    """Load and atomically register metric definitions from a JSON file."""

    if not isinstance(definitions_path, Path):
        raise TypeError("definitions_path must be a Path")

    if not isinstance(registry, MetricRegistry):
        raise TypeError("registry must be a MetricRegistry")

    try:
        raw_data: Any = json.loads(definitions_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise MetricDefinitionFileError(
            f"Could not read metric definitions file: {definitions_path}"
        ) from exc
    except json.JSONDecodeError as exc:
        raise MetricDefinitionFileError(
            f"Invalid JSON in metric definitions file: {definitions_path}"
        ) from exc

    if not isinstance(raw_data, dict):
        raise MetricDefinitionSchemaError("Metric definition document must be a JSON object")

    if set(raw_data) != {"version", "metrics"}:
        raise MetricDefinitionSchemaError("Document must contain exactly 'version' and 'metrics'")

    if type(raw_data["version"]) is not int or raw_data["version"] != 1:
        raise MetricDefinitionSchemaError("Unsupported metric definition document version")

    raw_metrics = raw_data["metrics"]

    if not isinstance(raw_metrics, list):
        raise MetricDefinitionSchemaError("'metrics' must be a list")

    definitions: list[MetricDefinition] = []

    for index, raw_metric in enumerate(raw_metrics):
        try:
            definitions.append(MetricDefinition.model_validate(raw_metric))
        except (ValidationError, TypeError, ValueError) as exc:
            raise MetricDefinitionSchemaError(
                f"Invalid metric definition at index {index}: {exc}"
            ) from exc

    registry.register_many(definitions)
