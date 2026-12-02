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

## Current Status (2026-12-02)

Phase 1 (architecture and domain contracts) is approved. See
`docs/architecture/DOMAIN_MODEL.md` v0.3 and ADR-001 to ADR-012.

**Implemented and tested** (`backend/src/sentinelops/`, 554 tests):

- `Service`, `Dependency`, `ServiceTopology` (approved E1–E7 topology)
- `Incident` with UTC window validation and lifecycle transitions
- Identifier and datetime types; domain errors
- Evidence: shared `Evidence` base, `LogEvent`, `HealthCheckResult`
- Topology-aware health-check validation

**Not implemented yet:**

- `MetricSnapshot`, `RootCause`, `InvestigationResult`, `InvestigationTrace`
- Sealed evidence store and canonical fingerprint
- Incident simulator, scenarios and `GroundTruth`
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
