"""Append-only evidence store and its sealed, fingerprinted form.

ADR-006; DOMAIN_MODEL.md §6.3 and §6.5.

**Lifecycle.** ``EvidenceStore(incident=..., topology=...)`` is a builder that
only accepts appends. ``seal()`` returns a distinct ``SealedEvidenceStore`` and
makes the builder permanently unusable: every later ``add`` or ``seal`` raises
``EvidenceStoreSealedError``. There are no update or delete operations on
either object.

**Validation.**

- Construction: ``incident`` is exactly an ``Incident`` with status ``open``
  (investigation lifecycle changes happen outside the store, on new
  ``Incident`` objects, so they can never change the fingerprint);
  ``topology`` is exactly a ``ServiceTopology``; ``reported_service_id`` is a
  topology service.
- ``add(item)``: ``item`` is exactly a ``MetricSnapshot``, ``LogEvent`` or
  ``HealthCheckResult`` (subclasses and the ``Evidence`` base are rejected);
  it belongs to the incident, lies inside the inclusive incident window, has
  an ID not yet used by any evidence type, and fits the topology
  (``evidence.validation``). A rejected item leaves the builder unchanged.
- ``seal()``: the evidence is sorted by ID and bundled as an
  ``ObservableEvidence``, which re-checks ownership, window, uniqueness and
  order with its existing validation.

**Canonical envelope (§6.5).** ``{"schema_version": 1, "incident": {...},
"evidence": [...]}``: the incident as created and every evidence item, sorted
by ID across all types, each as ``model_dump(mode="python")``, encoded with
``evidence.canonical.canonical_bytes``. The fingerprint is its SHA-256.
Nothing hidden is included: the incident and evidence models carry no
scenario, category or role (T2).

**Integrity.** ``SealedEvidenceStore.verify()`` re-encodes the *live* incident
and evidence objects and compares the bytes and fingerprint with those
recorded at sealing, so an in-memory change that bypasses ``frozen`` (for
example ``object.__setattr__`` on a nested model, or writing through to the
dict behind a read-only mapping) is detected. It also requires each
collection to still hold the same objects in the same order. It raises
``EvidenceIntegrityError`` and returns ``None`` when the store is intact.
This is tamper evidence, not a sandbox (DOMAIN_MODEL.md §7 R3): in-process
code can still replace the store's own recorded values.

**The sealed store** is a final ``__slots__`` class, not a Pydantic model: it
cannot be subclassed, constructed outside ``seal()``, changed, pickled, copied
or have its state read through ``__getstate__``. Its only serialization is
``canonical_bytes()``.
"""

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, NoReturn

from sentinelops.domain.enums import IncidentStatus
from sentinelops.domain.errors import DomainError
from sentinelops.domain.health_check import HealthCheckResult
from sentinelops.domain.incident import Incident
from sentinelops.domain.log_event import LogEvent
from sentinelops.domain.metric_snapshot import MetricSnapshot
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.bundle import ObservableEvidence
from sentinelops.evidence.canonical import canonical_bytes, fingerprint
from sentinelops.evidence.validation import (
    validate_health_check_topology,
    validate_log_event_topology,
    validate_metric_snapshot_topology,
)

__all__ = [
    "SCHEMA_VERSION",
    "EvidenceIntegrityError",
    "EvidenceRejectedError",
    "EvidenceStore",
    "EvidenceStoreError",
    "EvidenceStoreSealedError",
    "InvalidStoreIncidentError",
    "SealedEvidenceStore",
]

# DOMAIN_MODEL.md §6.5: bump on any change to the envelope or a model in it.
SCHEMA_VERSION = 1

StoredEvidence = MetricSnapshot | LogEvent | HealthCheckResult

_TOPOLOGY_VALIDATORS = MappingProxyType(
    {
        MetricSnapshot: validate_metric_snapshot_topology,
        LogEvent: validate_log_event_topology,
        HealthCheckResult: validate_health_check_topology,
    }
)

# Only ``EvidenceStore.seal`` holds this, so a SealedEvidenceStore cannot be
# built around unvalidated evidence or a made-up fingerprint.
_SEAL_TOKEN = object()


class EvidenceStoreError(DomainError):
    """Base class for evidence store rule violations."""


class EvidenceStoreSealedError(EvidenceStoreError):
    """The builder has been sealed; it accepts no further ``add`` or ``seal``."""


class InvalidStoreIncidentError(EvidenceStoreError):
    """The incident cannot open a store (not ``open``, or unknown reported service)."""


class EvidenceRejectedError(EvidenceStoreError):
    """An evidence item was rejected by ``add``; the builder is unchanged."""

    def __init__(self, evidence_id: str, reason: str) -> None:
        self.evidence_id = evidence_id
        super().__init__(f"Evidence {evidence_id} rejected: {reason}")


class EvidenceIntegrityError(EvidenceStoreError):
    """The live store content no longer matches its sealed fingerprint."""


def _envelope(incident: Incident, evidence: tuple[StoredEvidence, ...]) -> dict[str, object]:
    return {
        "schema_version": SCHEMA_VERSION,
        "incident": incident.model_dump(mode="python"),
        "evidence": [item.model_dump(mode="python") for item in evidence],
    }


def _collections(observable: ObservableEvidence) -> tuple[StoredEvidence, ...]:
    """The bundle's three collections, concatenated in field order (not re-sorted)."""
    return (*observable.metric_snapshots, *observable.log_events, *observable.health_checks)


def _sorted_evidence(observable: ObservableEvidence) -> tuple[StoredEvidence, ...]:
    return tuple(sorted(_collections(observable), key=lambda item: item.id))


class EvidenceStore:
    """Append-only builder for one incident's evidence (see the module docstring)."""

    __slots__ = ("_incident", "_items", "_sealed", "_topology")

    def __init_subclass__(cls, **kwargs: Any) -> NoReturn:
        raise TypeError("EvidenceStore cannot be subclassed")

    def __init__(self, *, incident: Incident, topology: ServiceTopology) -> None:
        if type(incident) is not Incident:
            raise TypeError(f"incident must be an Incident, got {type(incident).__name__}")

        if type(topology) is not ServiceTopology:
            raise TypeError(f"topology must be a ServiceTopology, got {type(topology).__name__}")

        if incident.status is not IncidentStatus.OPEN:
            raise InvalidStoreIncidentError(
                f"incident {incident.id} must be open to start an evidence store, "
                f"not {incident.status.value}"
            )

        if all(service.id != incident.reported_service_id for service in topology.services):
            raise InvalidStoreIncidentError(
                f"incident {incident.id} reported service does not exist in topology: "
                f"{incident.reported_service_id}"
            )

        super().__setattr__("_incident", incident)
        super().__setattr__("_topology", topology)
        super().__setattr__("_items", {})
        super().__setattr__("_sealed", False)

    def __setattr__(self, name: str, value: object) -> NoReturn:
        raise AttributeError("EvidenceStore attributes cannot be set; use add()")

    def __delattr__(self, name: str) -> NoReturn:
        raise AttributeError("EvidenceStore attributes cannot be deleted")

    def __reduce_ex__(self, protocol: object) -> NoReturn:
        raise TypeError("EvidenceStore cannot be pickled or copied")

    def __repr__(self) -> str:
        state = "sealed" if self._sealed else "open"
        return (
            f"EvidenceStore(incident_id={self._incident.id!r}, items={len(self._items)}, {state})"
        )

    def __len__(self) -> int:
        return len(self._items)

    @property
    def incident(self) -> Incident:
        return self._incident

    def add(self, item: StoredEvidence) -> None:
        """Append one evidence item after validating it; see the module docstring.

        Raises ``EvidenceStoreSealedError`` after ``seal()``, ``TypeError`` for
        any other type, ``EvidenceRejectedError`` for a foreign incident, an
        out-of-window timestamp or a duplicate ID, and the topology errors of
        ``evidence.validation`` (``DomainError``s). Nothing is appended unless
        every check passes.
        """

        self._require_open()

        validate_topology = _TOPOLOGY_VALIDATORS.get(type(item))

        if validate_topology is None:
            raise TypeError(
                "evidence must be exactly a MetricSnapshot, LogEvent or HealthCheckResult, "
                f"got {type(item).__name__}"
            )

        incident = self._incident

        if item.incident_id != incident.id:
            raise EvidenceRejectedError(item.id, f"belongs to incident {item.incident_id}")

        if not incident.window_start <= item.timestamp <= incident.window_end:
            raise EvidenceRejectedError(item.id, "timestamp is outside the incident window")

        if item.id in self._items:
            raise EvidenceRejectedError(item.id, "duplicate evidence ID")

        validate_topology(item, self._topology)

        self._items[item.id] = item

    def seal(self) -> "SealedEvidenceStore":
        """Return the sealed store and close this builder for good.

        Raises ``EvidenceStoreSealedError`` if already sealed. If bundling
        fails, the builder stays open and unchanged.
        """

        self._require_open()

        items = sorted(self._items.values(), key=lambda item: item.id)
        incident = self._incident
        observable = ObservableEvidence(
            incident_id=incident.id,
            window_start=incident.window_start,
            window_end=incident.window_end,
            metric_snapshots=tuple(i for i in items if type(i) is MetricSnapshot),
            log_events=tuple(i for i in items if type(i) is LogEvent),
            health_checks=tuple(i for i in items if type(i) is HealthCheckResult),
        )
        envelope = _envelope(incident, _sorted_evidence(observable))
        sealed = SealedEvidenceStore(
            _SEAL_TOKEN,
            incident=incident,
            observable=observable,
            data=canonical_bytes(envelope),
            digest=fingerprint(envelope),
        )

        super().__setattr__("_sealed", True)

        return sealed

    def _require_open(self) -> None:
        if self._sealed:
            raise EvidenceStoreSealedError(
                f"evidence store for {self._incident.id} is sealed; it accepts no changes"
            )


class SealedEvidenceStore:
    """Immutable, fingerprinted evidence of one incident; only ``EvidenceStore.seal`` creates it."""

    __slots__ = ("_values",)

    def __init_subclass__(cls, **kwargs: Any) -> NoReturn:
        raise TypeError("SealedEvidenceStore cannot be subclassed")

    def __init__(
        self,
        token: object,
        *,
        incident: Incident,
        observable: ObservableEvidence,
        data: bytes,
        digest: str,
    ) -> None:
        if token is not _SEAL_TOKEN:
            raise TypeError("SealedEvidenceStore is created only by EvidenceStore.seal()")

        try:
            SealedEvidenceStore._values.__get__(self)
        except AttributeError:
            pass
        else:
            raise AttributeError("SealedEvidenceStore is immutable")

        evidence = _sorted_evidence(observable)
        index: Mapping[str, StoredEvidence] = MappingProxyType({item.id: item for item in evidence})
        layout = _collections(observable)
        super().__setattr__(
            "_values", (incident, observable, evidence, index, data, digest, layout)
        )

    def __setattr__(self, name: str, value: object) -> NoReturn:
        raise AttributeError("SealedEvidenceStore is immutable")

    def __delattr__(self, name: str) -> NoReturn:
        raise AttributeError("SealedEvidenceStore is immutable")

    def __reduce_ex__(self, protocol: object) -> NoReturn:
        raise TypeError("SealedEvidenceStore cannot be pickled or copied; use canonical_bytes()")

    def __reduce__(self) -> NoReturn:
        raise TypeError("SealedEvidenceStore cannot be pickled or copied; use canonical_bytes()")

    def __copy__(self) -> NoReturn:
        raise TypeError("SealedEvidenceStore cannot be copied")

    def __deepcopy__(self, memo: object) -> NoReturn:
        raise TypeError("SealedEvidenceStore cannot be copied")

    def __getstate__(self) -> NoReturn:
        raise TypeError("SealedEvidenceStore state is not exposed; use canonical_bytes()")

    def __repr__(self) -> str:
        return (
            f"SealedEvidenceStore(incident_id={self.incident.id!r}, "
            f"items={len(self._values[2])}, fingerprint={self.fingerprint[:12]!r})"
        )

    @property
    def incident(self) -> Incident:
        """The incident as created (status ``open``)."""
        return self._values[0]

    @property
    def observable(self) -> ObservableEvidence:
        """The evidence as the validated ``ObservableEvidence`` bundle."""
        return self._values[1]

    @property
    def metric_snapshots(self) -> tuple[MetricSnapshot, ...]:
        return self._values[1].metric_snapshots

    @property
    def log_events(self) -> tuple[LogEvent, ...]:
        return self._values[1].log_events

    @property
    def health_checks(self) -> tuple[HealthCheckResult, ...]:
        return self._values[1].health_checks

    @property
    def evidence_ids(self) -> tuple[str, ...]:
        """Every evidence ID, sorted."""
        return tuple(item.id for item in self._values[2])

    @property
    def fingerprint(self) -> str:
        """SHA-256 hex digest of ``canonical_bytes()``, recorded at sealing."""
        return self._values[5]

    def get(self, evidence_id: str) -> StoredEvidence:
        """Return the evidence item with this ID; ``KeyError`` if there is none."""

        if not isinstance(evidence_id, str):
            raise TypeError("evidence_id must be a str")

        return self._values[3][evidence_id]

    def canonical_bytes(self) -> bytes:
        """The canonical envelope bytes recorded at sealing (§6.5)."""
        return self._values[4]

    def verify(self) -> None:
        """Re-encode the live content and require the sealed bytes and fingerprint.

        Raises ``EvidenceIntegrityError`` if anything reachable from the
        store's incident or evidence changed since sealing.
        """

        incident, observable, evidence, index, data, digest, layout = self._values

        live = _collections(observable)

        # Identity, not equality, and in the sealed order: the same objects must
        # still be in the same places of the same collections.
        if (
            len(live) != len(layout)
            or any(a is not b for a, b in zip(live, layout, strict=True))
            or len(index) != len(evidence)
            or any(index.get(item.id) is not item for item in evidence)
        ):
            raise EvidenceIntegrityError(
                f"evidence store for {incident.id}: evidence collections changed since sealing"
            )

        try:
            envelope = _envelope(incident, evidence)
            live_bytes = canonical_bytes(envelope)
            live_digest = fingerprint(envelope)
        except (TypeError, ValueError) as error:
            raise EvidenceIntegrityError(
                f"evidence store for {incident.id} can no longer be encoded: {error}"
            ) from error

        if live_bytes != data or live_digest != digest:
            raise EvidenceIntegrityError(
                f"evidence store for {incident.id} does not match its sealed fingerprint "
                f"{digest[:12]}"
            )
