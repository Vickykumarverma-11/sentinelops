"""T1: static import-boundary test (DOMAIN_MODEL.md §2.2, §6.2; ADR-003; ADR-013).

Every module under ``src/sentinelops`` is parsed with ``ast`` (never imported),
and every ``import`` / ``from ... import`` statement, including relative ones
and ones nested in functions or ``if TYPE_CHECKING:`` blocks, is checked
against the allowed-imports table below.

Rules are **allow-lists**: a layer may import only the project packages listed
for it (plus itself). Anything else is a violation, including packages that do
not exist yet. A module in a package the table does not cover is itself a
violation, so new code cannot slip past the rules unclassified.

Not covered (static analysis cannot see them): dynamic imports such as
``importlib.import_module(name)`` / ``__import__``, and attribute access on an
already-imported parent package. Runtime test T10 (DOMAIN_MODEL.md §6.2) is the
planned guard for those.
"""

import ast
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

import pytest

PACKAGE = "sentinelops"
PRODUCTION_PACKAGE_ROOT = Path(__file__).resolve().parents[1] / "src" / PACKAGE

# Pseudo-layer for the package's own ``sentinelops/__init__.py``.
ROOT_LAYER = "<package root>"

PROJECT_LAYERS = frozenset(
    {
        "domain",
        "evidence",
        "simulation",
        "diagnostics",
        "investigation",
        "remediation",
        "evaluation",
        "api",
    }
)

# DOMAIN_MODEL.md §2.2. Each layer may also import itself.
ALLOWED_PROJECT_IMPORTS: Mapping[str, frozenset[str]] = MappingProxyType(
    {
        "domain": frozenset({"domain"}),
        "evidence": frozenset({"domain", "evidence"}),
        "diagnostics": frozenset({"domain", "evidence", "diagnostics"}),
        # S9: the graph calls the diagnostic tools and the evidence validator
        # (AI_INVESTIGATOR.md §2 diagram: agent -> tool executor -> tools,
        # diagnosis -> validator). §2.2 forbids only simulation and evaluation.
        "investigation": frozenset({"domain", "evidence", "diagnostics", "investigation"}),
        "remediation": frozenset({"domain", "evidence", "remediation"}),
        "simulation": frozenset({"domain", "evidence", "simulation"}),
        "evaluation": PROJECT_LAYERS,
        "api": PROJECT_LAYERS,
        # The root ``__init__`` runs on every ``import sentinelops.<x>``. If it
        # imported a layer, importing ``domain`` would load that layer too,
        # defeating the T10 sys.modules isolation guarantee (§6.2).
        ROOT_LAYER: frozenset(),
    }
)

# Specific modules a layer may not import even though it may import their package.
FORBIDDEN_PROJECT_MODULES: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        # §2.2: api may import everything except simulation.ground_truth
        # "outside evaluation endpoints". No API module exists yet, so no
        # endpoint is exempt; an exemption needs a reviewed rule change.
        # M8.2: simulation.run holds a SimulationRun, which carries the hidden
        # resolved configuration and propagation record next to the observable
        # bundle, so api may not import it either.
        # S6.1: simulation.labelling applies the hidden evidence/component role
        # policy (Decisions 1-2), so api may not import it either.
        "api": (
            f"{PACKAGE}.simulation.ground_truth",
            f"{PACKAGE}.simulation.run",
            f"{PACKAGE}.simulation.labelling",
        ),
    }
)

RULE_DESCRIPTIONS: Mapping[str, str] = MappingProxyType(
    {
        "domain": "domain may import only the standard library, pydantic and domain itself",
        "evidence": "evidence may import only domain (and itself)",
        "diagnostics": (
            "diagnostics may import only domain and evidence (and itself), and outside "
            "the project only the standard library and pydantic"
        ),
        "investigation": (
            "investigation may import only domain, evidence and diagnostics (and itself), and "
            "outside the project only the standard library, pydantic and langgraph"
        ),
        "remediation": "remediation may import only domain and evidence (and itself)",
        "simulation": "simulation may import only domain and evidence (and itself)",
        "evaluation": "evaluation may import all project packages",
        "api": (
            "api may import all project packages except simulation.ground_truth, "
            "simulation.run and simulation.labelling (evaluation-endpoint exemption "
            "not yet defined)"
        ),
        ROOT_LAYER: "the sentinelops package root may not import any project package",
    }
)

# Non-project imports allowed in domain (ADR-002: stdlib and pydantic only).
DOMAIN_EXTERNAL_ALLOWED = frozenset(sys.stdlib_module_names) | {"pydantic"}

# Layers whose third-party imports are allow-listed. S7: the diagnostic tools
# must stay usable without LangGraph, FastAPI or a model provider, so they get
# the same stdlib-and-pydantic list as domain. Other layers are unrestricted.
EXTERNAL_ALLOWED: Mapping[str, frozenset[str]] = MappingProxyType(
    {
        "domain": DOMAIN_EXTERNAL_ALLOWED,
        "diagnostics": DOMAIN_EXTERNAL_ALLOWED,
        # S9: LangGraph only. No LangChain integration, no model SDK, no HTTP
        # client: the local Ollama call uses urllib (stdlib).
        "investigation": DOMAIN_EXTERNAL_ALLOWED | {"langgraph"},
    }
)


@dataclass(frozen=True)
class ImportRef:
    """One imported name as written in a module."""

    path: str  # file, relative to the scanned package's parent
    importer: str  # importing module, e.g. sentinelops.domain.incident
    lineno: int
    module: str  # absolute module named by the statement
    name: str | None  # for ``from module import name``; None for ``import module``
    statement: str  # the statement as written (for messages)

    def candidates(self) -> tuple[str, ...]:
        """Dotted names this import may load: the module, and module.name if it is a submodule."""

        if self.name is None or self.name == "*":
            return (self.module,)

        return (self.module, f"{self.module}.{self.name}")


@dataclass(frozen=True)
class Violation:
    ref: ImportRef
    imported: str
    rule: str

    def __str__(self) -> str:
        return (
            f"{self.ref.path}:{self.ref.lineno}: {self.ref.importer} imports {self.imported} "
            f"via '{self.ref.statement}' -- violates: {self.rule}"
        )


def module_name_for(path: Path, package_root: Path) -> tuple[str, bool]:
    """Return ``(dotted module name, is_package)`` for a file under ``package_root``."""

    parts = path.relative_to(package_root.parent).with_suffix("").parts

    if parts[-1] == "__init__":
        return ".".join(parts[:-1]), True

    return ".".join(parts), False


def resolve_relative(importer: str, is_package: bool, level: int, module: str | None) -> str:
    """Resolve ``from <level dots><module> import ...`` to an absolute module name.

    The anchor is the importing module's package: the module itself for an
    ``__init__.py``, otherwise its parent. Each dot beyond the first goes up one
    package. Raises ``ValueError`` if that goes above the top-level package.
    """

    package_parts = importer.split(".") if is_package else importer.split(".")[:-1]

    if level - 1 >= len(package_parts):
        raise ValueError(f"relative import beyond top-level package in {importer}")

    base_parts = package_parts[: len(package_parts) - (level - 1)]

    return ".".join([*base_parts, *([module] if module else [])])


def _statement(node: ast.Import | ast.ImportFrom) -> str:
    names = ", ".join(
        alias.name if alias.asname is None else f"{alias.name} as {alias.asname}"
        for alias in node.names
    )

    if isinstance(node, ast.Import):
        return f"import {names}"

    return f"from {'.' * node.level}{node.module or ''} import {names}"


def collect_imports(source: str, path: str, importer: str, is_package: bool) -> list[ImportRef]:
    """Return every import in ``source``, with relative imports made absolute."""

    refs: list[ImportRef] = []

    for node in ast.walk(ast.parse(source, filename=path)):
        if isinstance(node, ast.Import):
            refs.extend(
                ImportRef(path, importer, node.lineno, alias.name, None, _statement(node))
                for alias in node.names
            )

        elif isinstance(node, ast.ImportFrom):
            if node.level:
                module = resolve_relative(importer, is_package, node.level, node.module)
            else:
                module = node.module or ""

            refs.extend(
                ImportRef(path, importer, node.lineno, module, alias.name, _statement(node))
                for alias in node.names
            )

    return sorted(refs, key=lambda ref: (ref.lineno, ref.module, ref.name or ""))


def layer_of(module: str) -> str | None:
    """Return the project layer of a dotted name, ROOT_LAYER for the bare package, else None."""

    parts = module.split(".")

    if parts[0] != PACKAGE:
        return None

    return parts[1] if len(parts) > 1 else ROOT_LAYER


def _is_forbidden(candidate: str, ref: ImportRef, importer_layer: str) -> bool:
    target_layer = layer_of(candidate)

    if target_layer is None:
        # Not a project module. Only the layers in EXTERNAL_ALLOWED restrict
        # external imports; checked on the statement's module, since ``name``
        # may be a plain attribute.
        allowed = EXTERNAL_ALLOWED.get(importer_layer)
        return (
            allowed is not None
            and candidate == ref.module
            and candidate.split(".")[0] not in allowed
        )

    if target_layer == ROOT_LAYER:
        # ``import sentinelops`` loads only the root, which may import nothing.
        return False

    if target_layer not in ALLOWED_PROJECT_IMPORTS[importer_layer]:
        return True

    return any(
        candidate == forbidden or candidate.startswith(f"{forbidden}.")
        for forbidden in FORBIDDEN_PROJECT_MODULES.get(importer_layer, ())
    )


def check_import(ref: ImportRef, importer_layer: str) -> Violation | None:
    """Return the violation caused by ``ref`` in a module of ``importer_layer``, if any.

    One imported name yields at most one violation, naming the first forbidden
    candidate (the module, then ``module.name``).
    """

    for candidate in ref.candidates():
        if _is_forbidden(candidate, ref, importer_layer):
            return Violation(ref, candidate, RULE_DESCRIPTIONS[importer_layer])

    return None


def analyse_package(package_root: Path) -> tuple[list[str], list[str]]:
    """Scan every module under ``package_root``.

    Returns ``(scanned module names, violation messages)``, both sorted.
    """

    scanned: list[str] = []
    messages: list[str] = []

    for path in sorted(package_root.rglob("*.py")):
        importer, is_package = module_name_for(path, package_root)
        relative_path = path.relative_to(package_root.parent).as_posix()
        layer = layer_of(importer)
        scanned.append(importer)

        if layer not in ALLOWED_PROJECT_IMPORTS:
            messages.append(
                f"{relative_path}: module {importer} is in package '{layer}', which is not "
                "covered by the import-boundary rules (DOMAIN_MODEL.md §2.2)"
            )
            continue

        source = path.read_text(encoding="utf-8")

        try:
            refs = collect_imports(source, relative_path, importer, is_package)
        except ValueError as exc:
            messages.append(f"{relative_path}: {exc}")
            continue

        for ref in refs:
            violation = check_import(ref, layer)
            if violation is not None:
                messages.append(str(violation))

    return scanned, messages


# --- T1 on production code --------------------------------------------------------


def test_production_code_respects_import_boundaries():
    scanned, violations = analyse_package(PRODUCTION_PACKAGE_ROOT)

    assert scanned, f"no modules found under {PRODUCTION_PACKAGE_ROOT}"
    assert violations == [], "Import-boundary violations:\n" + "\n".join(violations)


def test_scan_covers_every_production_module():
    scanned, _ = analyse_package(PRODUCTION_PACKAGE_ROOT)
    on_disk = sorted(PRODUCTION_PACKAGE_ROOT.rglob("*.py"))

    assert len(scanned) == len(on_disk)
    for expected in (
        "sentinelops",
        "sentinelops.domain.incident",
        "sentinelops.evidence.validation",
        "sentinelops.simulation.metrics.generator",
        "sentinelops.diagnostics.logs",
        "sentinelops.diagnostics.error_patterns",
        "sentinelops.diagnostics.validator",
        "sentinelops.diagnostics.rules",
        "sentinelops.diagnostics.investigator",
        "sentinelops.diagnostics.claim_construction",
        "sentinelops.diagnostics.candidates",
        "sentinelops.domain.claims",
        "sentinelops.domain.investigation",
        "sentinelops.investigation.graph",
        "sentinelops.investigation.ollama",
        "sentinelops.investigation.tools",
        "sentinelops.investigation.prompts",
        "sentinelops.investigation.investigator",
        "sentinelops.investigation.review",
    ):
        assert expected in scanned


def test_rule_table_covers_every_layer():
    assert set(ALLOWED_PROJECT_IMPORTS) == PROJECT_LAYERS | {ROOT_LAYER}
    assert set(RULE_DESCRIPTIONS) == set(ALLOWED_PROJECT_IMPORTS)
    assert set(FORBIDDEN_PROJECT_MODULES) <= set(ALLOWED_PROJECT_IMPORTS)


# --- Analyser self-tests on a synthetic package -----------------------------------


@pytest.fixture
def make_package(tmp_path):
    """Write ``{relative path: source}`` under tmp/sentinelops and return the root.

    Missing ``__init__.py`` files are created empty for every package directory.
    """

    def _make(files: Mapping[str, str]) -> Path:
        root = tmp_path / PACKAGE
        all_files = {"__init__.py": "", **files}

        for relative in list(all_files):
            for parent in Path(relative).parents:
                if parent != Path("."):
                    all_files.setdefault((parent / "__init__.py").as_posix(), "")

        for relative, source in all_files.items():
            target = root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(source, encoding="utf-8")

        return root

    return _make


def _violations(make_package, path: str, source: str) -> list[str]:
    _, violations = analyse_package(make_package({path: source}))
    return violations


@pytest.mark.parametrize(
    "path,source",
    [
        pytest.param(
            "domain/a.py", "from sentinelops.domain.enums import Severity", id="domain-self"
        ),
        pytest.param("domain/a.py", "import sentinelops.domain.enums", id="domain-self-import"),
        pytest.param("domain/a.py", "import sentinelops", id="domain-root"),
        pytest.param("domain/a.py", "from sentinelops import domain", id="domain-from-root"),
        pytest.param("evidence/a.py", "from sentinelops.domain import enums", id="evidence-domain"),
        pytest.param(
            "simulation/a.py", "from sentinelops.evidence import x", id="simulation-evidence"
        ),
        pytest.param(
            "simulation/a.py", "import sentinelops.domain.topology", id="simulation-domain"
        ),
        pytest.param(
            "simulation/health/generator.py",
            "from sentinelops.evidence.validation import validate_health_check_topology",
            id="sim-health-evidence-validation",
        ),
        pytest.param(
            "simulation/health_specs/planner.py",
            "from sentinelops.simulation.metrics.generator import sampling_timestamps",
            id="sim-health-specs-metrics",
        ),
        pytest.param("diagnostics/a.py", "from sentinelops.evidence import x", id="diag-evidence"),
        pytest.param("investigation/a.py", "from sentinelops.domain import x", id="inv-domain"),
        pytest.param("remediation/a.py", "from sentinelops.domain import x", id="rem-domain"),
        pytest.param(
            "evaluation/a.py", "from sentinelops.simulation import ground_truth", id="eval-gt"
        ),
        pytest.param("evaluation/a.py", "import sentinelops.investigation.graph", id="eval-inv"),
        pytest.param(
            "api/a.py", "from sentinelops.simulation import generator", id="api-simulation"
        ),
        pytest.param("api/a.py", "from sentinelops.evaluation import metrics", id="api-evaluation"),
        pytest.param(
            "api/a.py", "from sentinelops.simulation import ground_truths", id="api-gt-lookalike"
        ),
        pytest.param(
            "api/a.py", "from sentinelops.simulation import runner", id="api-run-lookalike"
        ),
        pytest.param(
            "api/a.py",
            "from sentinelops.simulation import labellings",
            id="api-labelling-lookalike",
        ),
        pytest.param(
            "simulation/run.py",
            "from sentinelops.simulation.labelling import label_evidence",
            id="sim-labelling",
        ),
        pytest.param(
            "simulation/a.py", "import sentinelops.simulation.labelling", id="sim-labelling-import"
        ),
        pytest.param(
            "api/a.py",
            "from sentinelops.evidence.bundle import ObservableEvidence",
            id="api-bundle",
        ),
    ],
)
def test_allowed_imports_pass(make_package, path, source):
    assert _violations(make_package, path, source) == []


@pytest.mark.parametrize(
    "path,source,imported",
    [
        pytest.param(
            "domain/a.py",
            "import sentinelops.evidence",
            "sentinelops.evidence",
            id="domain-evidence",
        ),
        pytest.param(
            "domain/a.py",
            "from sentinelops.simulation.x import Y",
            "sentinelops.simulation.x",
            id="domain-simulation",
        ),
        pytest.param(
            "domain/a.py",
            "from sentinelops import simulation",
            "sentinelops.simulation",
            id="domain-from-root",
        ),
        pytest.param(
            "domain/a.py",
            "from sentinelops.simulation import *",
            "sentinelops.simulation",
            id="domain-star",
        ),
        pytest.param(
            "evidence/a.py",
            "import sentinelops.simulation.metrics.models",
            "sentinelops.simulation.metrics.models",
            id="evidence-simulation",
        ),
        pytest.param(
            "evidence/a.py",
            "from sentinelops.evaluation import x",
            "sentinelops.evaluation",
            id="evidence-evaluation",
        ),
        pytest.param(
            "evidence/a.py",
            "from sentinelops.diagnostics import x",
            "sentinelops.diagnostics",
            id="evidence-diagnostics",
        ),
        pytest.param(
            "diagnostics/a.py",
            "from sentinelops.simulation.scenarios.models import FaultCategory",
            "sentinelops.simulation.scenarios.models",
            id="diag-simulation",
        ),
        pytest.param(
            "diagnostics/a.py",
            "import sentinelops.evaluation",
            "sentinelops.evaluation",
            id="diag-evaluation",
        ),
        pytest.param(
            "investigation/a.py",
            "from sentinelops.simulation import ground_truth",
            "sentinelops.simulation",
            id="inv-simulation",
        ),
        pytest.param(
            "investigation/a.py",
            "import sentinelops.evaluation.metrics",
            "sentinelops.evaluation.metrics",
            id="inv-evaluation",
        ),
        pytest.param(
            "remediation/a.py",
            "from sentinelops.simulation import x",
            "sentinelops.simulation",
            id="rem-simulation",
        ),
        pytest.param(
            "simulation/a.py",
            "from sentinelops.diagnostics import tools",
            "sentinelops.diagnostics",
            id="sim-diagnostics",
        ),
        pytest.param(
            "simulation/a.py",
            "import sentinelops.investigation",
            "sentinelops.investigation",
            id="sim-investigation",
        ),
        pytest.param(
            "simulation/a.py",
            "from sentinelops.evaluation import x",
            "sentinelops.evaluation",
            id="sim-evaluation",
        ),
        pytest.param(
            "simulation/a.py",
            "from sentinelops.utils import x",
            "sentinelops.utils",
            id="sim-unknown-layer",
        ),
        pytest.param(
            "api/a.py",
            "import sentinelops.simulation.ground_truth",
            "sentinelops.simulation.ground_truth",
            id="api-gt-import",
        ),
        pytest.param(
            "api/a.py",
            "from sentinelops.simulation.ground_truth import GroundTruth",
            "sentinelops.simulation.ground_truth",
            id="api-gt-from",
        ),
        pytest.param(
            "api/a.py",
            "from sentinelops.simulation import ground_truth",
            "sentinelops.simulation.ground_truth",
            id="api-gt-from-parent",
        ),
        pytest.param(
            "api/a.py",
            "import sentinelops.simulation.run",
            "sentinelops.simulation.run",
            id="api-run-import",
        ),
        pytest.param(
            "api/a.py",
            "from sentinelops.simulation.run import run_cache_outage",
            "sentinelops.simulation.run",
            id="api-run-from",
        ),
        pytest.param(
            "api/a.py",
            "from sentinelops.simulation import run",
            "sentinelops.simulation.run",
            id="api-run-from-parent",
        ),
        pytest.param(
            "api/a.py",
            "import sentinelops.simulation.labelling",
            "sentinelops.simulation.labelling",
            id="api-labelling-import",
        ),
        pytest.param(
            "api/a.py",
            "from sentinelops.simulation.labelling import label_evidence",
            "sentinelops.simulation.labelling",
            id="api-labelling-from",
        ),
        pytest.param(
            "api/a.py",
            "from sentinelops.simulation import labelling",
            "sentinelops.simulation.labelling",
            id="api-labelling-from-parent",
        ),
        pytest.param(
            "api/routes/a.py",
            "def handler():\n    from sentinelops.simulation.labelling import LabellingError\n",
            "sentinelops.simulation.labelling",
            id="api-labelling-nested-function",
        ),
        pytest.param(
            "__init__.py",
            "from sentinelops import domain",
            "sentinelops.domain",
            id="root-imports-layer",
        ),
    ],
)
def test_forbidden_imports_are_reported(make_package, path, source, imported):
    violations = _violations(make_package, path, source)

    assert len(violations) == 1, violations
    assert f" imports {imported} via " in violations[0]


@pytest.mark.parametrize(
    "source",
    [
        "import json",
        "from collections.abc import Mapping",
        "from __future__ import annotations",
        "import pydantic",
        "from pydantic import BaseModel, Field",
        "from typing import TYPE_CHECKING",
    ],
)
def test_domain_allows_stdlib_and_pydantic(make_package, source):
    assert _violations(make_package, "domain/a.py", source) == []


@pytest.mark.parametrize(
    "source,imported",
    [
        ("import numpy", "numpy"),
        ("from fastapi import FastAPI", "fastapi"),
        ("import pydantic_core", "pydantic_core"),
        ("import langgraph.graph", "langgraph.graph"),
    ],
)
def test_domain_rejects_other_third_party(make_package, source, imported):
    violations = _violations(make_package, "domain/a.py", source)

    assert len(violations) == 1
    assert f" imports {imported} via " in violations[0]


@pytest.mark.parametrize("layer", ["domain", "diagnostics", "investigation"])
@pytest.mark.parametrize(
    "source,imported",
    [
        ("from langchain_core.tools import tool", "langchain_core.tools"),
        ("import langchain_ollama", "langchain_ollama"),
        ("import langsmith", "langsmith"),
        ("import requests", "requests"),
        ("import openai", "openai"),
        ("import anthropic", "anthropic"),
        ("import fastapi", "fastapi"),
        ("from starlette.requests import Request", "starlette.requests"),
        ("import httpx", "httpx"),
        ("import ollama", "ollama"),
        ("import numpy as np", "numpy"),
    ],
)
def test_restricted_layers_reject_frameworks_and_clients(make_package, layer, source, imported):
    violations = _violations(make_package, f"{layer}/a.py", source)

    assert len(violations) == 1
    assert f" imports {imported} via " in violations[0]


@pytest.mark.parametrize(
    "source",
    ["import json", "from collections import Counter", "import math", "from pydantic import Field"],
)
def test_diagnostics_allows_stdlib_and_pydantic(make_package, source):
    assert _violations(make_package, "diagnostics/a.py", source) == []


@pytest.mark.parametrize("layer", ["domain", "diagnostics"])
@pytest.mark.parametrize(
    "source,imported",
    [
        ("import langgraph", "langgraph"),
        ("from langgraph.graph import StateGraph", "langgraph.graph"),
    ],
)
def test_only_investigation_may_import_langgraph(make_package, layer, source, imported):
    violations = _violations(make_package, f"{layer}/a.py", source)

    assert len(violations) == 1
    assert f" imports {imported} via " in violations[0]


@pytest.mark.parametrize(
    "source",
    ["import langgraph", "from langgraph.graph import StateGraph", "import urllib.request"],
)
def test_investigation_allows_langgraph_and_stdlib(make_package, source):
    assert _violations(make_package, "investigation/a.py", source) == []


def test_investigation_may_use_diagnostics(make_package):
    ok = "from sentinelops.diagnostics.validator import validate_diagnosis\nimport urllib.request"
    assert _violations(make_package, "investigation/a.py", ok) == []


@pytest.mark.parametrize(
    "source",
    [
        "from sentinelops.simulation.ground_truth import GroundTruth",
        "import sentinelops.simulation.run",
        "from sentinelops.evaluation import x",
        "import sentinelops.api",
    ],
)
def test_investigation_may_not_import_hidden_layers(make_package, source):
    assert len(_violations(make_package, "investigation/a.py", source)) == 1


def test_restricted_layers_are_exactly_domain_diagnostics_investigation():
    assert set(EXTERNAL_ALLOWED) == {"domain", "diagnostics", "investigation"}
    assert set(EXTERNAL_ALLOWED) <= set(ALLOWED_PROJECT_IMPORTS)


@pytest.mark.parametrize("layer", ["evidence", "simulation", "evaluation", "api"])
def test_third_party_imports_are_not_restricted_outside_domain(make_package, layer):
    assert _violations(make_package, f"{layer}/a.py", "import numpy\nfrom fastapi import X") == []


def test_api_reaching_labelling_through_another_api_module_is_reported(make_package):
    # T1 checks every module's direct imports, so an api -> api -> labelling
    # chain is reported at the api module that imports labelling.
    root = make_package(
        {
            "api/routes.py": "from sentinelops.api.helpers import roles\n",
            "api/helpers.py": "from sentinelops.simulation.labelling import label_evidence\n",
            "simulation/labelling.py": "",
        }
    )

    _, violations = analyse_package(root)

    assert len(violations) == 1, violations
    assert "api/helpers.py" in violations[0]
    assert " imports sentinelops.simulation.labelling via " in violations[0]


def test_nested_and_type_checking_imports_are_detected(make_package):
    source = (
        "from typing import TYPE_CHECKING\n"
        "if TYPE_CHECKING:\n"
        "    from sentinelops.simulation import x\n"
        "def f():\n"
        "    import sentinelops.evaluation\n"
    )

    violations = _violations(make_package, "domain/a.py", source)

    assert len(violations) == 2
    assert ":3: " in violations[0] and ":5: " in violations[1]


def test_strings_and_comments_are_not_imports(make_package):
    source = (
        "# import sentinelops.simulation\n"
        "TEXT = 'from sentinelops.evaluation import x'\n"
        "MODULE = 'sentinelops.simulation.ground_truth'\n"
    )

    assert _violations(make_package, "domain/a.py", source) == []


# --- Relative imports ---------------------------------------------------------------


@pytest.mark.parametrize(
    "importer,is_package,level,module,expected",
    [
        pytest.param("sentinelops.domain.a", False, 1, None, "sentinelops.domain", id="module-dot"),
        pytest.param(
            "sentinelops.domain.a",
            False,
            1,
            "enums",
            "sentinelops.domain.enums",
            id="module-dot-name",
        ),
        pytest.param(
            "sentinelops.domain.a",
            False,
            2,
            "simulation",
            "sentinelops.simulation",
            id="module-two-dots",
        ),
        pytest.param(
            "sentinelops.domain", True, 1, "enums", "sentinelops.domain.enums", id="init-dot-name"
        ),
        pytest.param(
            "sentinelops.domain", True, 2, "evidence", "sentinelops.evidence", id="init-two-dots"
        ),
        pytest.param(
            "sentinelops.simulation.metrics.x",
            False,
            2,
            "scenarios.models",
            "sentinelops.simulation.scenarios.models",
            id="nested",
        ),
        pytest.param(
            "sentinelops.simulation.metrics.x", False, 3, None, "sentinelops", id="to-root"
        ),
    ],
)
def test_resolve_relative(importer, is_package, level, module, expected):
    assert resolve_relative(importer, is_package, level, module) == expected


@pytest.mark.parametrize(
    "importer,is_package,level",
    [
        ("sentinelops.domain.a", False, 3),
        ("sentinelops.domain", True, 3),
        ("sentinelops", True, 2),
    ],
)
def test_resolve_relative_beyond_top_level_raises(importer, is_package, level):
    with pytest.raises(ValueError, match="beyond top-level package"):
        resolve_relative(importer, is_package, level, None)


@pytest.mark.parametrize(
    "path,source,imported",
    [
        pytest.param(
            "domain/a.py",
            "from ..simulation import models",
            "sentinelops.simulation",
            id="dotdot-from-module",
        ),
        pytest.param(
            "domain/a.py", "from .. import simulation", "sentinelops.simulation", id="dotdot-name"
        ),
        pytest.param(
            "domain/__init__.py",
            "from ..evaluation import x",
            "sentinelops.evaluation",
            id="dotdot-from-init",
        ),
        pytest.param(
            "evidence/sub/a.py",
            "from ...simulation.metrics import models",
            "sentinelops.simulation.metrics",
            id="three-dots",
        ),
        pytest.param(
            "simulation/metrics/a.py",
            "from ...diagnostics import tools",
            "sentinelops.diagnostics",
            id="sim-to-diag",
        ),
        pytest.param(
            "api/a.py",
            "from ..simulation import ground_truth",
            "sentinelops.simulation.ground_truth",
            id="api-gt-relative",
        ),
        pytest.param(
            "api/a.py",
            "from ..simulation import run",
            "sentinelops.simulation.run",
            id="api-run-relative",
        ),
        pytest.param(
            "api/a.py",
            "from ..simulation import labelling",
            "sentinelops.simulation.labelling",
            id="api-labelling-relative",
        ),
        pytest.param(
            "api/a.py",
            "from ..simulation.labelling import label_components",
            "sentinelops.simulation.labelling",
            id="api-labelling-relative-module",
        ),
    ],
)
def test_forbidden_relative_imports_are_reported(make_package, path, source, imported):
    violations = _violations(make_package, path, source)

    assert len(violations) == 1, violations
    assert f" imports {imported} via " in violations[0]


@pytest.mark.parametrize(
    "path,source",
    [
        pytest.param("domain/a.py", "from . import enums", id="dot-sibling"),
        pytest.param("domain/a.py", "from .enums import Severity", id="dot-module"),
        pytest.param("domain/__init__.py", "from .enums import Severity", id="init-dot"),
        pytest.param(
            "simulation/metrics/a.py", "from ..scenarios.models import X", id="sim-sibling-pkg"
        ),
        pytest.param("simulation/metrics/a.py", "from ...domain import enums", id="sim-to-domain"),
    ],
)
def test_allowed_relative_imports_pass(make_package, path, source):
    assert _violations(make_package, path, source) == []


def test_relative_import_beyond_top_level_is_reported(make_package):
    violations = _violations(make_package, "domain/a.py", "from .... import x")

    assert len(violations) == 1
    assert "beyond top-level package" in violations[0]


# --- Coverage and error reporting -------------------------------------------------


def test_module_outside_known_layers_is_reported(make_package):
    violations = _violations(make_package, "utils/helpers.py", "")

    assert any("sentinelops.utils.helpers" in v and "not covered" in v for v in violations)


def test_top_level_module_outside_layers_is_reported(make_package):
    violations = _violations(make_package, "cli.py", "import json")

    assert violations == [
        "sentinelops/cli.py: module sentinelops.cli is in package 'cli', which is not "
        "covered by the import-boundary rules (DOMAIN_MODEL.md §2.2)"
    ]


def test_violation_message_names_file_line_modules_statement_and_rule(make_package):
    violations = _violations(
        make_package,
        "evidence/store.py",
        "import json\n\nfrom sentinelops.simulation.ground_truth import GroundTruth as GT\n",
    )

    assert violations == [
        "sentinelops/evidence/store.py:3: sentinelops.evidence.store imports "
        "sentinelops.simulation.ground_truth via "
        "'from sentinelops.simulation.ground_truth import GroundTruth as GT' "
        "-- violates: evidence may import only domain (and itself)"
    ]


def test_multiple_names_are_checked_individually(make_package):
    violations = _violations(
        make_package, "api/a.py", "from sentinelops.simulation import generator, ground_truth"
    )

    assert len(violations) == 1
    assert "sentinelops.simulation.ground_truth" in violations[0]


def test_violations_are_sorted_and_deterministic(make_package):
    root = make_package(
        {
            "evidence/b.py": "import sentinelops.simulation",
            "domain/a.py": "import sentinelops.evaluation\nimport sentinelops.simulation",
        }
    )

    first = analyse_package(root)
    second = analyse_package(root)

    assert first == second
    assert [v.split(":")[0] for v in first[1]] == [
        "sentinelops/domain/a.py",
        "sentinelops/domain/a.py",
        "sentinelops/evidence/b.py",
    ]


def test_module_name_for(tmp_path):
    root = tmp_path / PACKAGE

    assert module_name_for(root / "__init__.py", root) == ("sentinelops", True)
    assert module_name_for(root / "domain" / "__init__.py", root) == ("sentinelops.domain", True)
    assert module_name_for(root / "domain" / "incident.py", root) == (
        "sentinelops.domain.incident",
        False,
    )
