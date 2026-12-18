"""The incidents the API can investigate: exported sealed stores, loaded strictly.

**Directory format** (written by ``write_catalog``, read by ``IncidentCatalog.load``)::

    manifest.json            {"schema_version": 1, "incidents": [
                                {"incident_id": "INC-…", "store_file": "INC-….store.json",
                                 "sha256": "…"}]}
    topology.json            the domain ServiceTopology
    INC-XXXXXX.store.json    a store's canonical bytes (DOMAIN_MODEL.md §6.5)

Each store file holds exactly ``SealedEvidenceStore.canonical_bytes()``: the
incident and its observable evidence. No scenario ID, seed, category, role,
expected outcome or ground truth exists in that envelope (T2), and nothing
else is written. ``load_sealed_store`` re-validates every record, requires
canonical form and re-checks integrity; the manifest's SHA-256 is a trusted
reference that also detects a consistent edit of a store file. It is
server-side only and never returned by the API.

``scripts/export_incidents.py`` produces the directory from the simulator.
This module imports no ``simulation`` code.
"""

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from types import MappingProxyType

from pydantic import ValidationError

from sentinelops.domain.errors import DomainError
from sentinelops.domain.topology import ServiceTopology
from sentinelops.evidence.loader import load_sealed_store
from sentinelops.evidence.store import EvidenceStoreError, SealedEvidenceStore

MANIFEST_VERSION = 1
MANIFEST_FILE = "manifest.json"
TOPOLOGY_FILE = "topology.json"
_STORE_FILE = re.compile(r"^(INC-[0-9A-F]{6})\.store\.json$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class CatalogError(Exception):
    """The incident catalog cannot be loaded; the API refuses to start."""


class UnknownIncidentError(LookupError):
    def __init__(self, incident_id: str) -> None:
        super().__init__(incident_id)
        self.incident_id = incident_id


class IncidentCatalog:
    """Read-only incidents by ID, with the shared domain topology."""

    def __init__(self, *, topology: ServiceTopology, stores: Iterable[SealedEvidenceStore]) -> None:
        by_id: dict[str, SealedEvidenceStore] = {}
        for store in stores:
            if type(store) is not SealedEvidenceStore:
                raise TypeError("stores must be SealedEvidenceStore instances")
            if store.incident.id in by_id:
                raise CatalogError(f"duplicate incident {store.incident.id}")
            by_id[store.incident.id] = store
        self._topology = topology
        self._stores: Mapping[str, SealedEvidenceStore] = MappingProxyType(
            dict(sorted(by_id.items()))
        )

    @property
    def topology(self) -> ServiceTopology:
        return self._topology

    def incident_ids(self) -> tuple[str, ...]:
        return tuple(self._stores)

    def stores(self) -> tuple[SealedEvidenceStore, ...]:
        return tuple(self._stores.values())

    def get(self, incident_id: str) -> SealedEvidenceStore:
        try:
            return self._stores[incident_id]
        except KeyError:
            raise UnknownIncidentError(incident_id) from None

    def __len__(self) -> int:
        return len(self._stores)

    @classmethod
    def load(cls, directory: Path) -> "IncidentCatalog":
        """Load and verify every store listed in ``directory/manifest.json``."""

        if not directory.is_dir():
            raise CatalogError(
                "incident catalog directory not found; run scripts/export_incidents.py "
                "or set SENTINELOPS_INCIDENTS_DIR"
            )
        manifest = _read_json(directory / MANIFEST_FILE)
        if (
            not isinstance(manifest, dict)
            or set(manifest) != {"schema_version", "incidents"}
            or type(manifest["schema_version"]) is not int
            or manifest["schema_version"] != MANIFEST_VERSION
            or not isinstance(manifest["incidents"], list)
        ):
            raise CatalogError("manifest.json has an unsupported shape or schema_version")

        try:
            topology = ServiceTopology.model_validate_json((directory / TOPOLOGY_FILE).read_bytes())
        except (OSError, ValidationError, DomainError) as error:
            raise CatalogError(f"{TOPOLOGY_FILE} is missing or invalid") from error

        stores = []
        for index, entry in enumerate(manifest["incidents"]):
            stores.append(_load_entry(directory, entry, index, topology))
        return cls(topology=topology, stores=stores)


def _read_json(path: Path) -> object:
    try:
        return json.loads(path.read_bytes())
    except (OSError, ValueError) as error:
        raise CatalogError(f"{path.name} is missing or not valid JSON") from error


def _load_entry(
    directory: Path, entry: object, index: int, topology: ServiceTopology
) -> SealedEvidenceStore:
    where = f"manifest incidents[{index}]"
    if not isinstance(entry, dict) or set(entry) != {"incident_id", "store_file", "sha256"}:
        raise CatalogError(f"{where} must have exactly incident_id, store_file and sha256")
    name, incident_id, digest = entry["store_file"], entry["incident_id"], entry["sha256"]
    match = _STORE_FILE.fullmatch(name) if isinstance(name, str) else None
    # The file name is checked against a strict pattern, so a manifest cannot
    # point outside the directory (no separators, no "..").
    if match is None or match.group(1) != incident_id:
        raise CatalogError(f"{where}: store_file must be '<incident_id>.store.json'")
    if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
        raise CatalogError(f"{where}: sha256 must be 64 lowercase hex characters")
    try:
        data = (directory / name).read_bytes()
    except OSError as error:
        raise CatalogError(f"{where}: store file cannot be read") from error
    if hashlib.sha256(data).hexdigest() != digest:
        raise CatalogError(f"{where}: store file does not match its recorded sha256")
    try:
        store = load_sealed_store(data, topology=topology)
    except EvidenceStoreError as error:
        raise CatalogError(f"{where}: store file is not a valid sealed store") from error
    if store.incident.id != incident_id:
        raise CatalogError(f"{where}: store holds another incident")
    return store


def write_catalog(
    directory: Path, *, topology: ServiceTopology, stores: Iterable[SealedEvidenceStore]
) -> list[Path]:
    """Write a catalog directory (observable data only); returns the files written."""

    catalog = IncidentCatalog(topology=topology, stores=stores)
    directory.mkdir(parents=True, exist_ok=True)
    written = []
    entries = []
    for store in catalog.stores():
        data = store.canonical_bytes()
        path = directory / f"{store.incident.id}.store.json"
        path.write_bytes(data)
        written.append(path)
        entries.append(
            {
                "incident_id": store.incident.id,
                "store_file": path.name,
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        )
    topology_path = directory / TOPOLOGY_FILE
    topology_path.write_text(topology.model_dump_json(indent=2) + "\n", encoding="utf-8")
    manifest_path = directory / MANIFEST_FILE
    manifest = {"schema_version": MANIFEST_VERSION, "incidents": entries}
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return [manifest_path, topology_path, *written]
