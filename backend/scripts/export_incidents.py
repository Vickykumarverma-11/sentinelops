"""Export the runnable simulated incidents as sealed stores for the API (S10).

Usage (from backend/):

    ../.venv/bin/python scripts/export_incidents.py [--out DIR] [--check]

Simulates every scenario with ``simulate_scenario`` (since S11 all four
categories; a scenario that cannot be simulated raises
``ScenarioConfigurationError`` and is reported as skipped) and writes, with
``sentinelops.api.catalog.write_catalog``:

- ``<incident_id>.store.json``: exactly ``SealedEvidenceStore.canonical_bytes()``;
- ``topology.json``: the approved domain topology;
- ``manifest.json``: incident IDs, file names and SHA-256 digests.

Like ``compare_investigators.py``, this script is the only place the
simulation and the API meet. ``SimulationOutput.ground_truth`` is never read
or written here: only ``output.store`` is exported. ``--check`` writes nothing
and exits 1 if the committed catalog differs from a fresh export.
"""

import argparse
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND / "src"))
sys.path.insert(0, str(BACKEND / "tests"))

from conftest import approved_topology  # noqa: E402

from sentinelops.api.catalog import write_catalog  # noqa: E402
from sentinelops.simulation.run import simulate_scenario  # noqa: E402
from sentinelops.simulation.scenarios.config import ScenarioConfigurationError  # noqa: E402
from sentinelops.simulation.scenarios.loader import load_scenarios  # noqa: E402
from sentinelops.simulation.scenarios.registry import ScenarioRegistry  # noqa: E402

SCENARIOS_DIR = BACKEND.parent / "simulation" / "scenarios"
DEFAULT_OUT = BACKEND.parent / "simulation" / "fixtures" / "incidents"


def export_stores(topology):
    """The sealed stores of every runnable scenario, and the scenarios skipped."""

    stores, skipped = [], []
    for scenario in load_scenarios(SCENARIOS_DIR, ScenarioRegistry()).all():
        try:
            output = simulate_scenario(scenario=scenario, topology=topology)
        except ScenarioConfigurationError as error:
            skipped.append((scenario.scenario_id, str(error)))
            continue
        stores.append(output.store)  # the store only; the ground truth stays here
    return stores, skipped


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()

    topology = approved_topology()
    stores, skipped = export_stores(topology)
    for scenario_id, reason in skipped:
        print(f"skipped {scenario_id}: {reason}")

    if args.check:
        with tempfile.TemporaryDirectory() as tmp:
            fresh = write_catalog(Path(tmp), topology=topology, stores=stores)
            stale = [
                p.name
                for p in fresh
                if not (args.out / p.name).is_file()
                or (args.out / p.name).read_bytes() != p.read_bytes()
            ]
        print("catalog is up to date" if not stale else f"catalog differs: {stale}")
        return 1 if stale else 0

    for path in write_catalog(args.out, topology=topology, stores=stores):
        print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
