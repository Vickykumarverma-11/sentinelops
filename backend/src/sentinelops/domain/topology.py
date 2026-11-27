from collections import defaultdict
from collections.abc import Iterable

from pydantic import BaseModel, ConfigDict, model_validator

from sentinelops.domain.dependency import Dependency
from sentinelops.domain.enums import ServiceKind
from sentinelops.domain.identifiers import ServiceId
from sentinelops.domain.service import Service


class ServiceTopology(BaseModel):
    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
    )

    services: tuple[Service, ...]
    dependencies: tuple[Dependency, ...]

    @model_validator(mode="after")
    def validate_topology(self):
        service_by_id = {service.id: service for service in self.services}

        if len(service_by_id) != len(self.services):
            raise ValueError("Service IDs must be unique")

        seen_edges: set[tuple[str, str]] = set()

        for dependency in self.dependencies:
            source_id = dependency.source_id
            target_id = dependency.target_id

            if source_id not in service_by_id:
                raise ValueError(f"Unknown dependency source: {source_id}")

            if target_id not in service_by_id:
                raise ValueError(f"Unknown dependency target: {target_id}")

            edge = (source_id, target_id)

            if edge in seen_edges:
                raise ValueError(f"Duplicate dependency edge: {source_id} -> {target_id}")

            seen_edges.add(edge)

            target_kind = service_by_id[target_id].kind

            expected_target_kind = {
                "sync_rpc": ServiceKind.APPLICATION,
                "database": ServiceKind.DATABASE,
                "cache": ServiceKind.CACHE,
            }[dependency.kind.value]

            if target_kind != expected_target_kind:
                raise ValueError(
                    f"Dependency kind '{dependency.kind.value}' requires a "
                    f"'{expected_target_kind.value}' target, but '{target_id}' "
                    f"is '{target_kind.value}'"
                )

        self._validate_acyclic_graph(service_by_id, self.dependencies)

        return self

    @staticmethod
    def _validate_acyclic_graph(
        service_by_id: dict[str, Service],
        dependencies: Iterable[Dependency],
    ) -> None:
        adjacency: dict[str, list[str]] = defaultdict(list)

        for dependency in dependencies:
            adjacency[dependency.source_id].append(dependency.target_id)

        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(service_id: str) -> None:
            if service_id in visiting:
                raise ValueError("Service topology must be acyclic")

            if service_id in visited:
                return

            visiting.add(service_id)

            for target_id in adjacency[service_id]:
                visit(target_id)

            visiting.remove(service_id)
            visited.add(service_id)

        for service_id in service_by_id:
            visit(service_id)

    def _validate_service_id(self, service_id: ServiceId) -> None:
        if service_id not in {service.id for service in self.services}:
            raise ValueError(f"Unknown service ID: {service_id}")

    def dependencies_of(self, service_id: ServiceId) -> tuple[Dependency, ...]:
        self._validate_service_id(service_id)

        return tuple(
            dependency for dependency in self.dependencies if dependency.source_id == service_id
        )

    def dependents_of(self, service_id: ServiceId) -> tuple[Dependency, ...]:
        self._validate_service_id(service_id)

        return tuple(
            dependency for dependency in self.dependencies if dependency.target_id == service_id
        )

    def transitive_dependents(self, service_id: ServiceId) -> frozenset[ServiceId]:
        self._validate_service_id(service_id)

        result: set[ServiceId] = set()
        frontier = [service_id]

        while frontier:
            current_id = frontier.pop()

            for dependency in self.dependents_of(current_id):
                dependent_id = dependency.source_id

                if dependent_id not in result:
                    result.add(dependent_id)
                    frontier.append(dependent_id)

        return frozenset(result)
