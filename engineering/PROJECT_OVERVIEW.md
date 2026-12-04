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
is part-way through the ADR-013 metric migration (M1–M4 implemented; M5–M7
planned). The latest verified test results, with dates, are in
`engineering/TEST_RESULTS.md` (1226 tests passing at the M4 verification,
2026-12-04).

**Implemented and tested** (`backend/src/sentinelops/`):

- `Service`, `Dependency`, `ServiceTopology` (approved E1–E7 topology)
- `Incident` with UTC window validation and lifecycle transitions
- Identifier and datetime types; domain errors
- Evidence: shared `Evidence` base, `LogEvent`, `HealthCheckResult`,
  `MetricSnapshot` (`values: Mapping[MetricName, float]`)
- `MetricName` and the domain metric registry (units, validity bounds,
  applicability by service kind)
- Topology-aware validation of health checks and of metric snapshots
  (applicability, cache-dependency rule, missing and unexpected metrics)
- Scenario definitions, scenario registry and deterministic fixture loading
- Deterministic metric snapshot generation from a designed healthy baseline
  (`healthy-baseline-v2`) and generic metric effects
- Import-boundary test (T1) for the DOMAIN_MODEL §2.2 layer rules

**Not implemented yet:**

- Remaining metric metadata (ADR-013 M5: TBD applicability, units, upper
  bounds); retirement of the old simulation metric registry (M6); scenario
  fault parameters (M7)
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
