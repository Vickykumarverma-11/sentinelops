"""Shared helpers for the S10 API tests: catalogs built from the simulator, model doubles."""

from pathlib import Path

from ai_doubles import IDENTITY, ScriptedModel
from conftest import approved_topology
from fastapi.testclient import TestClient
from test_diagnostics import SCENARIO_ID, SCENARIOS_DIR

from sentinelops.api.app import create_app
from sentinelops.api.catalog import write_catalog
from sentinelops.api.settings import Settings
from sentinelops.investigation import ModelUnavailableError
from sentinelops.simulation.run import simulate_cache_outage, simulate_scenario
from sentinelops.simulation.scenarios.loader import load_scenarios
from sentinelops.simulation.scenarios.registry import ScenarioRegistry

INCIDENT = "INC-AB4B24"


def simulate(scenario_id: str = SCENARIO_ID):
    scenario = load_scenarios(SCENARIOS_DIR, ScenarioRegistry()).get(SCENARIO_ID)
    if scenario_id != SCENARIO_ID:
        scenario = scenario.model_copy(update={"scenario_id": scenario_id})
    return simulate_cache_outage(scenario=scenario, topology=approved_topology())


def simulate_all():
    """S11: every scenario, as ``scripts/export_incidents.py`` simulates them."""

    scenarios = load_scenarios(SCENARIOS_DIR, ScenarioRegistry()).all()
    return [simulate_scenario(scenario=s, topology=approved_topology()) for s in scenarios]


def build_catalog(directory: Path, output) -> Path:
    write_catalog(directory, topology=approved_topology(), stores=[output.store])
    return directory


class UnavailableModel:
    """A model whose runtime is not running: ``check_available`` raises."""

    identity = IDENTITY

    def check_available(self) -> None:
        raise ModelUnavailableError("Ollama is not reachable at http://127.0.0.1:11434")

    def chat(self, messages, *, response_schema, timeout_s):
        raise AssertionError("an unavailable model must not be called")


def settings(tmp_path: Path, catalog_dir: Path, **overrides) -> Settings:
    return Settings(database_path=tmp_path / "runs.db", incidents_dir=catalog_dir, **overrides)


def client(tmp_path: Path, catalog_dir: Path, model_factory=None, **kwargs) -> TestClient:
    factory = model_factory or (lambda: ScriptedModel([]))
    return TestClient(create_app(settings(tmp_path, catalog_dir), factory), **kwargs)
