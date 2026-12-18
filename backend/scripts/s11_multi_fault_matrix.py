"""S11 evaluation matrix: rules-v1 and graph-v2 on every simulated fault category.

Usage (from backend/; ``--ai`` needs Ollama running locally with the model pulled):

    ../.venv/bin/python scripts/s11_multi_fault_matrix.py [--ai] [--model qwen2.5:3b]
        [--repeats 3] [--report PATH]

For each scenario (redis outage, database connection exhaustion, application
latency regression, payment service failure) it simulates the incident, then
runs ``rules-v1`` once (deterministic) and, with ``--ai``, the rules-guided
``graph-v2`` (the dashboard's "AI investigator") ``--repeats`` times, the
scenarios interleaved per repeat. The investigators receive the sealed store,
the topology and the incident ID only; ``summary()`` is the S9 harness's, so
the fields mean the same as in the S9-S9.2 reports.

GroundTruth is read only after every investigation has returned. Per
scenario and investigator it reports: correct root cause, correct component,
evidence precision (share of supporting / cited IDs whose hidden role is
``root_cause_signal`` or ``propagated_symptom``), abstention, false diagnosis
(an accepted diagnosis that is wrong), failure, wall time, tool calls and
model calls. Written to ``evaluation/reports/s11_multi_fault_matrix.json``.

Local only: the model is the one already installed; nothing is downloaded.
"""

import argparse
import json
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND / "scripts"))

from compare_investigators import INCIDENT_ROLES, _mean, runner_rss_mb, summary  # noqa: E402
from conftest import approved_topology  # noqa: E402

from sentinelops.diagnostics import RulesInvestigationRequest, investigate_incident  # noqa: E402
from sentinelops.investigation import (  # noqa: E402
    ModelInvestigationRequest,
    OllamaChatModel,
    OllamaConfig,
    Strategy,
    investigate_with_model,
)
from sentinelops.simulation.run import simulate_scenario  # noqa: E402
from sentinelops.simulation.scenarios.loader import load_scenarios  # noqa: E402
from sentinelops.simulation.scenarios.registry import ScenarioRegistry  # noqa: E402

REPORT = BACKEND.parent / "evaluation" / "reports" / "s11_multi_fault_matrix.json"
HARNESS_KEYS = {  # added by this script, not by an investigator
    "scenario",
    "repeat",
    "correct",
    "correct_component",
    "false_diagnosis",
    "proposal_matches_truth",
    "cited_evidence_precision",
    "supporting_evidence_precision",
    "leaked_hidden",
}


def evaluate(run: dict, truth) -> dict:
    """The hidden-answer fields of one run (called after every run has returned)."""

    expected = truth.root_cause.model_dump(mode="json")
    roles = {i: r.value for i, r in truth.evidence_roles.items()}
    diagnosed = run["outcome"] == "diagnosed"
    run["correct"] = run["root_cause"] == expected
    run["correct_component"] = (
        run["root_cause"] is not None
        and run["root_cause"]["component_id"] == expected["component_id"]
    )
    run["false_diagnosis"] = diagnosed and not run["correct"]
    run["proposal_matches_truth"] = run["proposal"] == expected
    for field in ("cited_evidence_ids", "supporting_evidence_ids"):
        ids = run[field]
        hits = sum(1 for i in ids if roles.get(i) in INCIDENT_ROLES)
        run[field.replace("_ids", "_precision")] = round(hits / len(ids), 4) if ids else None
    # Only what the investigator produced: the harness's own "scenario" label (and the
    # evaluation fields above) would match the scenario ID by construction.
    produced = json.dumps({k: v for k, v in run.items() if k not in HARNESS_KEYS})
    run["leaked_hidden"] = any(
        secret in produced for secret in (truth.scenario_id, truth.store_fingerprint)
    )
    return run


def aggregate(runs: list[dict]) -> dict:
    n = len(runs)
    return {
        "runs": n,
        "correct_root_cause_rate": sum(r["correct"] for r in runs) / n,
        "correct_component_rate": sum(r["correct_component"] for r in runs) / n,
        "accepted_diagnosis_rate": sum(r["outcome"] == "diagnosed" for r in runs) / n,
        "abstention_rate": sum(r["outcome"] == "abstained" for r in runs) / n,
        "false_diagnosis_rate": sum(r["false_diagnosis"] for r in runs) / n,
        "failure_rate": sum(r["outcome"] == "failed" for r in runs) / n,
        "outcomes": [
            r["outcome"]
            + (f"/{r['abstention_reason']}" if r["abstention_reason"] else "")
            + (f"/{r['failure_reason']}" if r["failure_reason"] else "")
            for r in runs
        ],
        "mean_supporting_precision": _mean(r["supporting_evidence_precision"] for r in runs),
        "mean_cited_precision": _mean(r["cited_evidence_precision"] for r in runs),
        "validated_evidence": [r["validated_evidence"] for r in runs],
        "confidence": [r["confidence"] for r in runs],
        "validation_rejections": sorted(c for r in runs for c in r["validation_rejections"]),
        "construction_rejections": sorted(c for r in runs for c in r["construction_rejections"]),
        "mean_seconds": round(sum(r["seconds"] for r in runs) / n, 2),
        "max_seconds": max(r["seconds"] for r in runs),
        "mean_model_seconds": round(sum(r["model_seconds"] for r in runs) / n, 2),
        "mean_tool_calls": round(sum(r["tool_calls"] for r in runs) / n, 2),
        "mean_model_calls": round(sum(r["model_calls"] for r in runs) / n, 2),
        "verdicts": [[v["verdict"] for v in r["reviews"]] for r in runs],
        "candidates": runs[0]["candidates"],
        "leaked_hidden": any(r["leaked_hidden"] for r in runs),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ai", action="store_true", help="also run graph-v2 (needs Ollama)")
    parser.add_argument("--model", default="qwen2.5:3b")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--report", type=Path, default=REPORT)
    args = parser.parse_args()

    topology = approved_topology()
    scenarios = load_scenarios(BACKEND.parent / "simulation" / "scenarios", ScenarioRegistry())
    outputs = {
        s.scenario_id: simulate_scenario(scenario=s, topology=topology) for s in scenarios.all()
    }
    stores = {sid: output.store for sid, output in outputs.items()}  # investigators get these

    runs: list[dict] = []
    for sid, store in stores.items():
        started = time.perf_counter()
        record = investigate_incident(
            RulesInvestigationRequest(incident_id=store.incident.id), store=store, topology=topology
        )
        runs.append({"scenario": sid, **summary(record, time.perf_counter() - started)})
        print(
            sid, runs[-1]["investigator"], runs[-1]["outcome"], runs[-1]["root_cause"], flush=True
        )

    model = None
    if args.ai:
        model = OllamaChatModel(OllamaConfig(model=args.model))
        for repeat in range(args.repeats):
            for sid, store in stores.items():
                started = time.perf_counter()
                record = investigate_with_model(
                    ModelInvestigationRequest(incident_id=store.incident.id),
                    store=store,
                    topology=topology,
                    model=model,
                    strategy=Strategy.RULES_GUIDED,
                )
                run = summary(record, time.perf_counter() - started)
                runs.append({"scenario": sid, "repeat": repeat, **run})
                print(sid, repeat, run["outcome"], run["root_cause"], run["seconds"], flush=True)
    rss = runner_rss_mb() if args.ai else None

    # --- Evaluation: only now is the hidden answer read. -------------------------------
    for run in runs:
        evaluate(run, outputs[run["scenario"]].ground_truth)
    for store in stores.values():
        store.verify()

    matrix: dict[str, dict] = {}
    for sid in stores:
        truth = outputs[sid].ground_truth
        matrix[sid] = {
            "category": truth.root_cause.category.value,
            "incident_id": stores[sid].incident.id,
            "store_fingerprint_prefix": stores[sid].fingerprint[:12],
            "investigators": {
                name: aggregate(mine)
                for name in sorted({r["investigator"] for r in runs})
                if (mine := [r for r in runs if r["scenario"] == sid and r["investigator"] == name])
            },
        }
    overall = {
        name: aggregate(mine)
        for name in sorted({r["investigator"] for r in runs})
        if (mine := [r for r in runs if r["investigator"] == name])
    }
    for value in overall.values():
        value.pop("candidates")

    report = {
        "scenarios": sorted(stores),
        "model": None
        if model is None
        else {
            "runtime": "ollama",
            "name": args.model,
            "digest": model.identity.digest,
            "temperature": model.config.temperature,
            "sampling_seed": model.config.sampling_seed,
            "context_tokens": model.config.context_tokens,
        },
        "ai_repeats": args.repeats if args.ai else 0,
        "ollama_runner_rss_mb_after_runs": rss,
        "evidence_precision": "share of supporting (validated) or cited IDs whose hidden role "
        "is root_cause_signal or propagated_symptom; computed after all runs",
        "false_diagnosis": "an accepted (validated) diagnosis whose root cause differs from the "
        "hidden one",
        "correct_abstention": "not measurable: every scenario expects a diagnosis; no "
        "abstain-labelled scenario exists",
        "tuning_disclosure": "rules R7-R22 and the S11 scenarios were designed together in S11, "
        "with the scenario evidence visible while writing the rules; the redis scenario was "
        "used for tuning in S9-S9.2. Results are not an unbiased benchmark and do not "
        "generalise beyond these four deterministic incidents.",
        "overall": overall,
        "matrix": matrix,
        "runs": runs,
    }
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2) + "\n")
    print(f"wrote {args.report}")


if __name__ == "__main__":
    main()
