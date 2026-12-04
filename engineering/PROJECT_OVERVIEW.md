# SentinelOps AI Lab

## Project Vision

Build an AI-powered Autonomous Production Reliability
Engineer that investigates simulated production incidents.

## Primary Objective

Demonstrate practical Applied AI Engineering through
evidence-based investigation, controlled tool execution,
root-cause analysis and measurable evaluation.

## Core Capabilities

- Distributed microservices simulation
- Incident detection
- Deterministic diagnostic baseline
- LangGraph-based AI investigation
- Diagnostic tool calling
- Evidence validation
- Human-approved remediation
- Prompt injection protection
- AI evaluation framework
- Execution tracing

## Technology Stack

- Python 3.13
- FastAPI
- LangGraph
- Ollama
- SQLite
- Flutter Web
- Pydantic
- Pytest
- Git

## Budget

Strictly ₹0.

All development and execution must use free local
tools and open-source technologies.

## Development Strategy

Build the deterministic simulator and rules-based
baseline before introducing an LLM.

## Development Target

15-day MVP development target.

## Current Status

Phase 1 (architecture and domain contracts) is approved. See
`docs/architecture/DOMAIN_MODEL.md` v0.3 and ADR-001 to ADR-013. Implementation
is part-way through the ADR-013 metric migration (M1–M6 implemented; M7
planned). The latest verified test results, with dates, are in
`engineering/TEST_RESULTS.md` (1322 tests passing at the M6 verification,
2026-12-05).

**Implemented and tested** (`backend/src/sentinelops/`):

- `Service`, `Dependency`, `ServiceTopology` (approved E1–E7 topology)
- `Incident` with UTC window validation and lifecycle transitions
- Identifier and datetime types; domain errors
- Evidence: shared `Evidence` base, `LogEvent`, `HealthCheckResult`,
  `MetricSnapshot` (`values: Mapping[MetricName, float]`)
- `MetricName` and the domain metric registry: units, validity bounds and
  applicability by service kind, all decided (ADR-013 D19–D21). This is the
  only metric contract: the old simulation metric definitions, registry and
  JSON loader were retired in M6
- Topology-aware validation of health checks and of metric snapshots
  (applicability, cache-dependency rule, missing and unexpected metrics)
- Scenario definitions, scenario registry and deterministic fixture loading
- Deterministic metric snapshot generation from a designed healthy baseline
  (`healthy-baseline-v3`) and generic metric effects
- Import-boundary test (T1) for the DOMAIN_MODEL §2.2 layer rules
- Schema leakage test (T2) for evidence and observable models

**Not implemented yet:**

- Scenario fault parameters (ADR-013 M7); healthy ranges for metrics (Q-M7,
  deferred to evidence validation)
- `RootCause`, `InvestigationResult`, `InvestigationTrace`
- Sealed evidence store and canonical serialization / fingerprint
- Log and health-check generation, `GroundTruth`
- Diagnostic tools, rules-based baseline and evidence validator
- LangGraph AI investigator
- Remediation, evaluation framework, API and UI

## Planned AI Investigator

Specified in `docs/architecture/AI_INVESTIGATOR.md` (ADR-012). Planned, not
implemented:

- One primary LangGraph investigator agent
- A locally hosted Ollama model, chosen after hardware benchmarking
- Six read-only diagnostic tools over simulated data
- Explicit state, conditional routing, bounded tool calls and iterations
- Structured diagnosis checked by a deterministic validator outside the LLM
- No access to hidden ground truth; evaluation compares results with it
