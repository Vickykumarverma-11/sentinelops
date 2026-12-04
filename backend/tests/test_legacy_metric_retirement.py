"""M6 retirement guards (ADR-013 D2, D9, migration step M6).

The simulation metric definitions system (``MetricDefinition``,
``MetricRegistry``, the JSON loader and both ``metric_definitions.json``
copies) was replaced by the domain metric registry and is retired. The
scenario fixture lives only in the top-level ``simulation/scenarios/``.

All paths are derived from this file's location, never from the working
directory.
"""

import json
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
SRC_DIR = BACKEND_DIR / "src"
CANONICAL_SCENARIOS_DIR = REPO_ROOT / "simulation" / "scenarios"

RETIRED_MODULES = (
    "sentinelops.simulation.metrics.definitions",
    "sentinelops.simulation.metrics.registry",
    "sentinelops.simulation.metrics.loader",
)

# Directories that are not part of the repository's content.
_SKIPPED_DIRS = frozenset(
    {".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".ruff_cache", "node_modules"}
)


def _repository_files(name: str) -> Iterator[Path]:
    """Every file called ``name`` under the repository root, tracked or not."""

    for directory, subdirs, files in os.walk(REPO_ROOT):
        subdirs[:] = [d for d in subdirs if d not in _SKIPPED_DIRS]
        if name in files:
            yield Path(directory) / name


def test_paths_point_at_this_repository():
    # Guards the path derivation itself, so the checks below cannot pass vacuously.
    assert (BACKEND_DIR / "pyproject.toml").is_file()
    assert (SRC_DIR / "sentinelops" / "simulation" / "metrics" / "generator.py").is_file()
    assert CANONICAL_SCENARIOS_DIR.is_dir()


# --- Retired modules ----------------------------------------------------------------


@pytest.mark.parametrize("module_name", RETIRED_MODULES)
def test_retired_module_source_is_gone(module_name):
    relative = Path(*module_name.split("."))
    assert not (SRC_DIR / relative.with_suffix(".py")).exists()
    assert not (SRC_DIR / relative).is_dir()


@pytest.mark.parametrize("module_name", RETIRED_MODULES)
def test_retired_module_cannot_be_imported_in_a_fresh_interpreter(module_name, tmp_path):
    # A fresh interpreter has no sys.modules cache; tmp_path as the working
    # directory makes the result independent of where pytest was started.
    code = (
        "import importlib.util, sys\n"
        f"sys.exit(0 if importlib.util.find_spec({module_name!r}) is None else 1)\n"
    )
    env = {**os.environ, "PYTHONPATH": str(SRC_DIR)}
    env.pop("PYTHONSTARTUP", None)

    result = subprocess.run(
        [sys.executable, "-c", code], cwd=tmp_path, env=env, capture_output=True, text=True
    )

    assert result.returncode == 0, f"{module_name} is still importable: {result.stderr}"


def test_fresh_interpreter_check_is_not_vacuous(tmp_path):
    # The same subprocess setup must still find a live sibling module.
    code = (
        "import importlib.util, sys\n"
        "sys.exit(0 if importlib.util.find_spec("
        "'sentinelops.simulation.metrics.generator') else 1)\n"
    )
    env = {**os.environ, "PYTHONPATH": str(SRC_DIR)}

    result = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, env=env)

    assert result.returncode == 0


@pytest.mark.parametrize("module_name", RETIRED_MODULES)
def test_retired_module_cannot_be_imported_in_process(module_name, monkeypatch):
    # Drop any cached entry so the import really searches the package.
    monkeypatch.delitem(sys.modules, module_name, raising=False)

    with pytest.raises(ModuleNotFoundError):
        __import__(module_name)


# --- Retired data files -------------------------------------------------------------


def test_no_metric_definitions_json_in_repository():
    assert list(_repository_files("metric_definitions.json")) == []


def test_top_level_simulation_metrics_directory_is_gone():
    assert not (REPO_ROOT / "simulation" / "metrics").exists()


# --- One canonical scenario fixture per scenario ------------------------------------


def test_scenario_fixtures_exist_only_in_top_level_simulation_scenarios():
    fixtures = sorted(_repository_files("scenario.json"))

    assert fixtures, "no scenario fixtures found; the check would be vacuous"
    for fixture in fixtures:
        assert fixture.is_relative_to(CANONICAL_SCENARIOS_DIR), fixture
        assert not fixture.is_relative_to(BACKEND_DIR), fixture


def test_no_packaged_scenario_json_under_backend_src():
    assert list(SRC_DIR.rglob("scenario.json")) == []


def test_each_scenario_id_has_exactly_one_fixture():
    fixtures = sorted(_repository_files("scenario.json"))
    scenario_ids = [
        json.loads(path.read_text(encoding="utf-8"))["scenario_id"] for path in fixtures
    ]

    assert CANONICAL_SCENARIOS_DIR / "database_connection_exhaustion" / "scenario.json" in fixtures
    assert len(scenario_ids) == len(set(scenario_ids)), scenario_ids
