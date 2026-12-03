"""Registry for simulated service metric definitions."""

import math
from collections.abc import Mapping
from types import MappingProxyType

from sentinelops.simulation.metrics.definitions import (
    MetricDefinition,
    MetricValueType,
)
from sentinelops.simulation.metrics.models import MetricSnapshot


class MetricRegistryError(Exception):
    """Base exception for metric registry errors."""


class DuplicateMetricError(MetricRegistryError):
    """Raised when a metric is registered more than once."""

    def __init__(self, service_id: str, metric_name: str) -> None:
        self.service_id = service_id
        self.metric_name = metric_name
        super().__init__(f"Metric '{metric_name}' is already registered for service '{service_id}'")


class MetricNotFoundError(MetricRegistryError):
    """Raised when a metric definition cannot be found."""

    def __init__(self, service_id: str, metric_name: str) -> None:
        self.service_id = service_id
        self.metric_name = metric_name
        super().__init__(f"Metric '{metric_name}' is not registered for service '{service_id}'")


class MetricRegistrySealedError(MetricRegistryError):
    """Raised when registration is attempted after sealing."""


class MetricValueValidationError(MetricRegistryError):
    """Raised when a metric observation violates its definition."""


class MetricRegistry:
    """Register and retrieve immutable metric definitions."""

    def __init__(self) -> None:
        self._definitions: Mapping[tuple[str, str], MetricDefinition] = {}
        self._sealed = False

    def register(self, definition: MetricDefinition) -> None:
        if self._sealed:
            raise MetricRegistrySealedError("Cannot register metrics after registry is sealed")

        if not isinstance(definition, MetricDefinition):
            raise TypeError("definition must be a MetricDefinition")

        key = (definition.service_id, definition.name)

        if key in self._definitions:
            raise DuplicateMetricError(*key)

        self._definitions[key] = definition

    def register_many(self, definitions: list[MetricDefinition]) -> None:
        """Register multiple definitions atomically."""

        if self._sealed:
            raise MetricRegistrySealedError("Cannot register metrics after registry is sealed")

        if not isinstance(definitions, list):
            raise TypeError("definitions must be a list")

        staged: dict[tuple[str, str], MetricDefinition] = {}

        for definition in definitions:
            if not isinstance(definition, MetricDefinition):
                raise TypeError("Every definition must be a MetricDefinition")

            key = (definition.service_id, definition.name)

            if key in self._definitions or key in staged:
                raise DuplicateMetricError(*key)

            staged[key] = definition

        self._definitions = {
            **self._definitions,
            **staged,
        }

    def get(self, service_id: str, metric_name: str) -> MetricDefinition:
        key = (service_id, metric_name)

        try:
            return self._definitions[key]
        except KeyError:
            raise MetricNotFoundError(*key) from None

    def seal(self) -> None:
        if self._sealed:
            return

        self._definitions = MappingProxyType(dict(self._definitions))
        self._sealed = True

    @property
    def is_sealed(self) -> bool:
        return self._sealed

    def __len__(self) -> int:
        return len(self._definitions)

    def definitions_for_service(
        self,
        service_id: str,
    ) -> tuple[MetricDefinition, ...]:
        """Return registered metric definitions for a service."""

        return tuple(
            definition
            for (registered_service_id, _), definition in sorted(self._definitions.items())
            if registered_service_id == service_id
        )

    def validate_snapshot(self, snapshot: MetricSnapshot) -> None:
        """Validate a metric snapshot against registered definitions."""

        if not isinstance(snapshot, MetricSnapshot):
            raise TypeError("snapshot must be a MetricSnapshot")

        self.validate(
            service_id=snapshot.service_id,
            metrics=snapshot.metrics,
        )

    def validate(
        self,
        service_id: str,
        metrics: Mapping[str, int | float],
    ) -> None:
        """Validate metric observations against registered definitions."""

        if not isinstance(metrics, Mapping):
            raise MetricValueValidationError("metrics must be a dictionary")
        expected_definitions = self.definitions_for_service(service_id)

        if not expected_definitions:
            for metric_name in metrics:
                self.get(service_id, metric_name)

            raise MetricValueValidationError(
                f"No metrics are registered for service '{service_id}'"
            )

        expected_names = {definition.name for definition in expected_definitions}
        actual_names = set(metrics)

        missing = expected_names - actual_names
        unexpected = actual_names - expected_names

        if missing:
            raise MetricValueValidationError(
                f"Missing metrics for service '{service_id}': {sorted(missing)}"
            )

        if unexpected:
            raise MetricValueValidationError(
                f"Unexpected metrics for service '{service_id}': {sorted(unexpected)}"
            )
        for metric_name, value in metrics.items():
            definition = self.get(service_id, metric_name)

            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise MetricValueValidationError(f"Metric '{metric_name}' must be numeric")

            if isinstance(value, float) and not math.isfinite(value):
                raise MetricValueValidationError(f"Metric '{metric_name}' must be finite")

            if definition.value_type == MetricValueType.INTEGER and not isinstance(value, int):
                raise MetricValueValidationError(f"Metric '{metric_name}' must be an integer")

            if definition.value_type == MetricValueType.NUMBER and not isinstance(
                value, (int, float)
            ):
                raise MetricValueValidationError(f"Metric '{metric_name}' must be a number")

            if definition.minimum is not None and value < definition.minimum:
                raise MetricValueValidationError(f"Metric '{metric_name}' is below its minimum")

            if definition.maximum is not None and value > definition.maximum:
                raise MetricValueValidationError(f"Metric '{metric_name}' exceeds its maximum")
