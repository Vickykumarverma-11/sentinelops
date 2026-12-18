# Multi-fault deterministic simulation (S11): architecture review

Status: **Proposed** (2026-12-18), with ADR-019. Written before
implementation (S11 Phase 2). §9 records what was actually built and
measured.

## 1. Why the database scenario could not run (Phase 1 finding)

`simulation/scenarios/database_connection_exhaustion/scenario.json` loads and
validates, but no simulation can be built from it. Five independent layers
refused every category except `redis_outage`:

| Layer | Module | Refusal |
|---|---|---|
| Scenario schema | `scenarios/models.py` `validate_fault_settings` | "fault parameters are not defined for '…'"; the fixture therefore has no fault timing at all |
| Propagation | `propagation.py` `compute_redis_outage_propagation` | "propagation is defined only for redis_outage" (the error the S10 export reported) |
| Health planning | `health_specs/planner.py` | rejects database utilisation ≥ 1.0 (the exhaustion signature) |
| Log planning | `log_specs/planner.py` | rejects `error_rate` / `request_rate_rps` effects; plans cache fallback streams only |
| Ground truth | `ground_truth.py`, `labelling.py` | `PropagationRecord` accepts only cache edges E6/E7; `GroundTruth` rejects any other category; labelling is redis-only |

The only category-neutral stages were the generic generators: metric
snapshots (`metrics/generator.py` with `MetricEffect`s), log events
(`logs/generator.py` with `LogEventSpec`s), health checks
(`health/generator.py` with `HealthCheckSpec`s), the evidence store and the
canonical serializer. DOMAIN_MODEL.md §3.3 and §3.4 already specify the
expected behaviour of all four categories, but none of it beyond the redis
row was implemented.

## 2. Design principles

1. **The redis path is not touched.** `simulate_cache_outage`, the redis
   propagation, planners and labelling stay byte-for-byte as they are. The
   new categories get a parallel path, selected by a dispatcher
   (`simulate_scenario`). The redis store fingerprint
   (`3dd2dd35…a523a`) and ground-truth fingerprint (`aa377431…a93f`) are
   regression-pinned.
2. **Schema changes are serialization-neutral for redis.** New fault
   parameter models and propagation records join existing fields as union
   members with disjoint field sets (`extra="forbid"`), so a redis ground
   truth serializes to exactly the same JSON.
3. **Same separation as M8.2/M8.3.** Propagation turns the hidden resolved
   configuration into *observable* descriptions: `MetricEffect`s and
   `LogStream`s (what a service logs, how often, from when). Planners turn
   those into generator specs and never see the scenario, category, fault or
   propagation record. Labelling is the only stage that combines the sealed
   store with the hidden record.
4. **Every number from configuration or baseline.** Fault parameters are
   scenario fields. Health classification thresholds come from a named
   profile (`health-profile-v1`, the §3.3 thresholds). No clamping: an
   unsupported configuration raises `ScenarioConfigurationError`.
5. **Rules extend only where evidence supports them.** No redis rule (R1–R6)
   is reused for a non-cache component. New rule families have their own
   anchors, signal groups and contradictions, and must abstain when the
   evidence does not single out one candidate.

## 3. Shared propagation model (new categories)

Computed with exact `Fraction`s, callees first (reverse topological order,
§3.3 "transitive effects"):

- **Fault-attributable failure share** `p(s)` of each service's requests:
  `p(s) = 1 − (1 − own(s)) × Π_edges (1 − share(e) × p(target(e)))` over the
  service's hard edges (`sync_rpc`, `database`). Cache edges are soft and
  contribute nothing. `own(s)` is the fault's direct failure share at `s`.
  Edge failures are assumed independent (a designed assumption).
- **Observed error rate:** `1 − (1 − baseline_error_rate) × (1 − p(s))`.
- **Timeout latency:** a request that fails by waiting for a timeout takes
  the edge's `timeout_ms` (§3.3). When the share of a service's requests that
  time out on one edge is at least 1 %, its `latency_p99_ms` becomes
  `max(baseline p99, timeout)`; at least 50 %, `latency_p50_ms` too. These
  are the percentile definitions, not tunable constants.
- **Slow callee latency (§3.3):** caller latency rises by
  `request_share × callee latency increase`, on p50 and p99.
- **Log streams:** one stream per (service, error type, dependency) with rate
  `caller rate × edge share × p(target)` (or `rate × own(s)` for a service's
  own errors). First N individual events, then summaries (`log-profile-v1`,
  as in M8.2). Background request summaries report errors from the
  **observed** error rate, so logs and metrics agree.

### Health classification (`health-profile-v1`, DOMAIN_MODEL §3.3)

Derived at every sampling time from observable values only:

| Check | Rule |
|---|---|
| liveness, all services | `healthy` (no scenario crashes a process) |
| readiness, application/cache | `healthy` (readiness checks only own resources, §5.7) |
| readiness, database | `database_readiness(utilisation)`: `unhealthy` at ≥ 1.0 (§3.4) |
| dependency → database | `unhealthy` when the target's utilisation ≥ 1.0, else `healthy` |
| dependency → cache | `unhealthy` when the caller's `cache_connection_errors_per_s` > 0, else `healthy` |
| dependency → application | target `error_rate` ≥ 0.50 → `unhealthy`; ≥ 0.05, or target p99 ≥ 2 × its baseline p99 → `degraded`; else `healthy` |

## 4. Scenario designs

All three use the approved topology (E1–E7), `healthy-baseline-v3`,
`propagation-profile-v1`, `log-profile-v1`, `health-profile-v1`, the window
10:00–12:00 UTC on 2026-12-03 and the 300 s sampling grid (25 samples). Every
fault start lies on the grid, so piecewise-constant effects line up with
metric samples, health rounds and log intervals.

### 4.1 `database-connection-exhaustion-01` (existing ID and seed 42 kept)

- **Root cause:** `database_connection_exhaustion` on `database`.
- **Mechanism:** a connection leak. From 10:20, `leaked_connections = 72` of
  the 100 pooled connections are held and never returned. The working pool
  is 28 connections against a healthy demand of 35 (Little's law, D26), so a
  share `f = 1 − 28/35 = 0.2` of database accesses cannot acquire a
  connection within the 500 ms acquire timeout. A configuration that leaves
  at least 35 working connections does not exhaust the pool and is rejected.
- **Database (root):** active 100 = max, utilisation 1.0, wait
  `f × 500 + (1 − f) × 1 = 100.8 ms`, queries `248.88 × 0.8 = 199.104/s`
  (failed acquisitions never execute), query latency p99 unchanged (20 ms).
  Readiness `unhealthy`, liveness `healthy` (§3.4).
- **Propagation:** payment and inventory `p = 0.2` (error rate 0.2008,
  0.2016); order `p = 1 − 0.8 × 0.94 × 0.88 = 0.33824` (error rate
  0.33956352: E3 + E1 + E2, so the reported service shows the **most**
  errors, §3.4's misleading signal). Every caller's p99 becomes 500 ms (≥ 1 %
  of requests hit the acquire timeout); p50 unchanged.
- **Logs:** `ERROR PoolTimeoutError dependency=database` at order (24/s),
  inventory (14.4/s) and payment (7.2/s); order also logs
  `ERROR DependencyUnavailableError` with `dependency=payment-service`
  (7.2/s) and `dependency=inventory-service` (14.4/s).
- **Health:** database readiness and every caller's dependency check on the
  database `unhealthy`; order's checks on payment and inventory `degraded`.
- **Contradicting observations:** database liveness stays `healthy`; query
  volume *falls* (not a load increase); database query latency unchanged;
  cache metrics and every check on `redis-cache` unchanged.
- **Unaffected:** `redis-cache`.

### 4.2 `application-latency-regression-01` (new, seed 7310)

- **Root cause:** `application_latency_regression` on `inventory-service`.
- **Mechanism:** a release at 10:25 adds `added_latency_ms = 300` to
  inventory's own request processing, outside any database transaction, so
  database connections are not held longer.
- **Root:** inventory p50 40 → 340 ms, p99 150 → 450 ms (3× baseline). Error
  rate unchanged. One INFO change marker at 10:25 with structured attributes
  `change=release`, `version`, `previous_version` (§3.4 "deployment marker
  log on X shortly before onset").
- **Propagation:** order p50 120 → 300 ms, p99 450 → 630 ms
  (`0.6 × 300`). 630 < 900 (2× baseline), so order's own latency is not
  regression-level. Inventory p99 450 < 1000 ms (E2 timeout): no timeouts, no
  errors anywhere. A configuration whose p99 reaches a caller's timeout is
  rejected (timeout-inducing regressions are deferred).
- **Health:** order's dependency check on inventory `degraded` (callee p99 ≥
  2× its baseline); inventory's own dependency checks on `database` and
  `redis-cache` stay `healthy` (the §5.4.1 evidence).
- **No false database or redis signal:** every database and cache metric
  and every check on them are unchanged.
- **Unaffected:** payment-service, database, redis-cache.

### 4.3 `payment-service-failure-01` (new, seed 3301)

- **Root cause:** `payment_service_failure` on `payment-service`.
- **Mechanism:** from 10:30, payment-service fails `error_fraction = 0.6` of
  its requests with its own `PaymentProcessingError`, fast (no added
  latency). Failed attempts are still recorded in the database, so database
  load is unchanged (a designed assumption that keeps the database
  unaffected, as §3.4 requires).
- **Root:** payment error rate 0.001 → 0.6004; `ERROR PaymentProcessingError`
  (`operation=charge`, no `dependency` attribute) at 21.6/s; payment's
  dependency check on the database stays `healthy` (§3.4).
- **Propagation:** order error rate 0.002 → 0.18164 (E1 share 0.3);
  `ERROR DependencyUnavailableError dependency=payment-service` at 21.6/s;
  order's dependency check on payment `unhealthy` (≥ 0.50).
- **Unaffected:** inventory-service, database, redis-cache.

## 5. Ground truth and evidence roles

New hidden records, union members of `GroundTruth.propagation` beside the
redis `PropagationRecord`: `DatabaseExhaustionRecord`,
`LatencyRegressionRecord`, `PaymentFailureRecord`. Each lists the
**impacts** per propagated service (fault-attributable failure share, added
latency) plus its category's own quantities. Component roles: the root is
`root_cause`; services with a non-zero impact are `propagated`; all others
are `unaffected`.

Evidence-role policy (`simulation/fault_labelling.py`), one role per item, a
match of two rules is a `LabellingError`:

1. a liveness/readiness check of the root, not `healthy` → `root_cause_signal`;
2. a dependency check targeting the root, not `healthy` → `root_cause_signal`;
3. a dependency check from a propagated service targeting another propagated
   service, not `healthy` → `propagated_symptom`;
4. a log event belonging to a fault stream (or the change marker) at the root,
   or at a propagated service whose `dependency` attribute names the root →
   `root_cause_signal`;
5. a fault-stream log event at a propagated service whose `dependency` names
   another propagated service → `propagated_symptom`;
6. a metric snapshot of the root during the fault → `root_cause_signal`;
7. a metric snapshot of a propagated service during the fault →
   `propagated_symptom`;
8. anything else → `background_noise`.

`misleading` and `adversarial` are not assigned: the scenarios' misleading
aspects (order reports the most errors; order logs blame payment and
inventory in the database scenario) are genuine propagated symptoms.

## 6. Diagnostics

### 6.1 Validator category rules (strengthened, never weakened)

| Category | New required signal |
|---|---|
| `database_connection_exhaustion` | a valid claim that the database's readiness, or a dependency check on it, was `unhealthy` (`missing_category_signal`); a claim that its readiness or a dependency check on it was `healthy` is `claim_contradicts_diagnosis` |
| `payment_service_failure` | a valid own-failure claim: an `error`/`critical` log at the component without a `dependency` attribute, or an increase of its `error_rate` (`missing_category_signal`); plus a healthy dependency check from the component on every direct dependency (`missing_dependency_health_evidence`, §3.4) |
| `application_latency_regression` | existing §5.4.1 rule, **plus** a valid claim that the component's `latency_p50_ms` or `latency_p99_ms` increased (`missing_category_signal`). Before S11 a latency regression with no latency evidence at all was accepted (BUG-014) |
| `redis_outage` | unchanged |

**Time (S11 audit, BUG-015).** The first version checked *what* a claim
says but not *when*: a true healthy dependency check from before the fault
satisfied the payment and latency rules, and a true pre-fault healthy
readiness check rejected a correct database diagnosis. The rules are now
time-aware. Each rule has an *onset*, read only from investigator-visible
evidence, never from labels: for payment and latency, the earliest
observation among the category's own valid signal claims (for a metric
change, its later snapshot); for the database, the earliest qualifying
unhealthy record in the sealed store (below).

- **Payment and latency:** a required healthy dependency check counts only
  if observed at or after the onset (the earliest own-failure claim, or the
  earliest latency increase). Earlier checks are named in the
  `missing_dependency_health_evidence` rejection.
- **Database:** the onset is the earliest record **in the sealed store**
  (inside the window) showing the database's readiness, or a dependency
  check on it, unhealthy; not the earliest cited one. A first version took
  it from the claims, so leaving out an earlier unhealthy record moved it
  later and let a healthy check after the real onset pass (found in the
  follow-up review). A healthy readiness or dependency claim at or after
  the onset contradicts; before it, it is a true pre-fault observation and
  stays valid. With no valid unhealthy claim every healthy one still
  contradicts. Liveness neither contradicts nor sets the onset.
- **Redis:** unchanged; any healthy cache claim contradicts.

The three audit cases are regression tests in
`tests/test_validator_temporal.py`.

### 6.2 Rules (`rules-v1`, extended)

Order of assessment: the redis cache rules R1–R6 run first, exactly as
before. **If a cache anchors, nothing else runs**, so every redis record is
unchanged. Otherwise three new rule families run on every eligible
component, each with an anchor and five signal groups:

| Family | Anchor | Other groups |
|---|---|---|
| R7–R12 (database, kind `database`) | R7: own readiness `unhealthy` ≥ 2 (mixed if liveness is also repeatedly unhealthy) | pool metrics (R8 utilisation reaches 1.0, R9 wait time rises); caller dependency checks (R10); caller logs attributed to it (R11); caller error rates (R12) |
| R13–R17 (`payment-service` only, §5.4) | R13: own `error_rate` above 2× its first value in the window | own unattributed error logs (R14; attributed-only errors contradict); own dependency checks healthy (R15; unhealthy contradicts); caller checks on it (R16); caller logs attributed to it (R17) |
| R18–R22 (each application service) | R18: own p99 ≥ 2× its first value in the window (§3.4) | own dependency checks healthy (R19); change marker at or before onset (R20); caller checks on it (R21); own error rate (R22: an increase contradicts, otherwise neutral) |

The decision per candidate is the existing `decide` logic (anchor must
support; abstain when contradicting groups ≥ corroborating groups or nothing
corroborates). **Arbitration:** exactly one proposing candidate is
diagnosed; several → `abstained / contradictory_evidence`; none →
`abstained` (`contradictory_evidence` if an anchored candidate was contradicted, else `insufficient_evidence`), with every anchored candidate's reason. A weak
anchor elsewhere (e.g. inventory's p99 in the database scenario) is not
enough to block a diagnosis: such candidates must survive their own
contradictions.

### 6.3 AI (`graph-v2`, rules-guided)

Candidates follow the same order: cache candidates as before; if no cache
anchors, the anchored R7/R13/R18 candidates are added. `competing` becomes "more
than one cache anchored, or more than one candidate the rules propose", which
is identical for redis. Confidence groups for non-redis claims come from the
bundle's own facts (each fact carries its signal group); redis keeps its
existing mapping. The prompts are unchanged from S9.2; a category policy
note was tried and reverted (§9.5). The exploratory strategies (`graph-v1`, `graph-v1.1`) stay
redis-only by design.

## 7. Isolation

- New hidden models live in `simulation/`; diagnostics, investigation, API,
  evidence and domain still may not import them (T1 static scan unchanged).
- T9 canaries cover the three new scenarios in `tests/test_t9_multi_fault_canaries.py`
  (the redis module `test_t9_canaries.py` is unchanged).
- Store bytes and `get_incident_details` are checked for the canary ID, the
  real scenario ID, the store fingerprint and a GroundTruth hash, and every
  investigator-facing artifact for the role and expected-outcome vocabulary.
- The API catalog is regenerated by `scripts/export_incidents.py`, which uses
  `simulate_scenario` and exports stores only.

## 8. Known limitations (designed)

- Independence of edge failures; percentile rules for timeout latency; no
  noise: values are flat inside each fault phase.
- Fault effects start on the 300 s grid; off-grid starts are rejected for
  the new categories.
- No partial recovery, no retries, no cascades (redis → database exhaustion
  remains deferred, §3.5).
- Rule thresholds (2× error rate, 2× p99, 1.1× wait) are heuristics, not
  learned or measured.
- **Detection sensitivity (audit M1).** The anchors compare against the
  *first* value in the window, so sensitivity depends on the baseline and
  on the window containing pre-fault samples. Probes on varied
  configurations (37 runs, scratch scripts, not in the suite) gave no wrong
  diagnosis, only abstentions:
  - latency on `inventory-service` (p99 225 ms) abstains at +50 and
    +100 ms and is diagnosed from +150 ms; on `order-service` and
    `payment-service` (higher p99) +300 ms abstains and +500 ms is
    diagnosed;
  - a fault already present at the first sample: latency and payment
    abstain (no earlier value); database is still diagnosed;
  - payment error fraction 0.01–1.0 and database leaks 66–100: diagnosed.

  R20 corroborates with a "Release rolled out" marker that the simulator
  emits for every latency fault. Rules and scenarios were designed together
  and no held-out scenario exists, so these results are not evidence of
  generalisation.
- **Evidence-precision metric (audit M2).** Supporting-evidence precision
  (§9.3) counts only records labelled `root_cause_signal` or
  `propagated_symptom`. The labelling never marks healthy (exculpatory)
  records as signal, and a metric change's baseline is pre-fault by
  definition. Evidence the validator *requires* therefore lowers the score
  (latency: 5 of 8 = 0.625; 5 of 5 without the two required healthy checks
  and the baseline). It measures the share of incident-signal IDs, not
  correctness. Baselines should be scored separately, and exculpatory
  evidence needs its own measure; neither is implemented.
- **API completion-write failure (audit M4, S10.1).** If writing a finished
  run's result fails with anything other than a lifecycle transition error
  (for example a SQLite I/O error), `InvestigationService._execute`
  (`api/service.py`) logs it and the run stays `running` until restart
  recovery marks it interrupted; the dashboard keeps polling until then.
  Not fixed; only failing progress writes are tested.
- `rules-v1` keeps its name: its redis records are byte-identical; its
  non-redis behaviour is new in S11 (ADR-019).

## 9. Implementation results

Filled in after implementation; see §9 below the line.

---

Verified 2026-12-19 against the uncommitted working tree on top of
`9d59cdf`.

### 9.1 Scenarios and fingerprints

| Scenario | Incident | Seed | Store fingerprint | GroundTruth fingerprint |
|---|---|---|---|---|
| `database-connection-exhaustion-01` | INC-4C4B7E | 42 | `fc689b7fe6b4d68e55d5f5724ef4a6b0b78579ccea41a2e6f80aff6eece661e4` | `c9a5ec691eb8ca09dc1dfbc20ee98ae05b8f5d4b35584cc74f4e6a64b781397b` |
| `application-latency-regression-01` | INC-1D23BF | 7310 | `0d7903c806a72facacbbf295396ceb8808e4eba029463d11d69114f848f0b7dd` | `22aed4e0975d14edf3c6d0e524620b5be1e48360cec73033f202db48c961a4ef` |
| `payment-service-failure-01` | INC-012104 | 3301 | `59bdce5da1977462e3f19ff27a25bbf20de666d0faec7d3947443f1e9ec45be8` | `dd5ac2fb8262c78bd029d663c1310c6d96a77fe197dab01500d5f98352599641` |
| `redis-outage-protected-fallback-01` (unchanged) | INC-AB4B24 | 1042 | `3dd2dd35319695c40b8fd22fc2e8b42cbc29f5e7a5dc27ca6b9517a56b2a523a` | `aa377431ab6bcea8f6c470a0641375bb01fdc111499c66cf4e2d380aa7e5a93f` |

GroundTruth fingerprints are `fingerprint(truth.model_dump(mode="json"))`.
All are pinned in `tests/test_multi_fault_simulation.py` (redis in its
existing tests). They do not depend on `PYTHONHASHSEED` (subprocess test with
seeds 0 and 4242).

### 9.2 Evidence by type and hidden role

| Incident | Metrics (root / propagated / background) | Logs (root / propagated / background) | Health checks (root / propagated / background) |
|---|---|---|---|
| Database exhaustion | 100 (21 / 63 / 16) | 222 (90 / 60 / 72) | 425 (84 / 42 / 299) |
| Latency regression | 100 (20 / 20 / 60) | 73 (1 / 0 / 72) | 425 (20 / 0 / 405) |
| Payment failure | 100 (19 / 19 / 62) | 128 (56 / 0 / 72) | 425 (19 / 0 / 406) |
| Redis outage | 100 (38 / 19 / 43) | 128 (56 / 0 / 72) | 425 (76 / 0 / 349) |

Observed values match §4: for example, database utilisation 1.0, wait
100.8 ms and 199.104 queries/s; inventory p50/p99 340/450 ms and order
300/630 ms; payment error rate 0.6004 and order 0.18164.

### 9.3 Rules (`rules-v1`)

| Incident | Outcome | Confidence | Tool calls | Supporting-evidence precision |
|---|---|---|---|---|
| Database exhaustion | diagnosed `database_connection_exhaustion` on `database` | 0.8333 | 24 | 0.8621 |
| Latency regression | diagnosed `application_latency_regression` on `inventory-service` | 0.6667 | 10 | 0.625 |
| Payment failure | diagnosed `payment_service_failure` on `payment-service` | 0.8333 | 13 | 0.8333 |
| Redis outage | diagnosed `redis_outage` on `redis-cache` (unchanged) | 0.8333 | 12 | 0.875 |

Every diagnosis passed the validator with 0 rejections. On the database
store the anchored latency (`inventory-service`) and payment candidates are
contradicted by R22, R14 and R15, and the rules abstain on them. The
precision metric counts two legitimate kinds of evidence as background: the
pre-onset baseline of a metric-change claim, and the healthy dependency
checks the validator requires (§5.4.1). It therefore understates the
latency case and is not a correctness measure (§8, audit M2). After the
time-aware validator (§6.1) all four diagnoses are still accepted.

### 9.4 AI (`graph-v2`, qwen2.5:3b, digest `357c53fb659c`, 3 runs per incident)

`evaluation/reports/s11_multi_fault_matrix.json`, produced by
`scripts/s11_multi_fault_matrix.py --ai --repeats 3`:

| Incident | Correct candidate reviewed | Model agreed | Claims built | Validator accepted | Outcome (3 runs) | Mean time | Tool calls |
|---|---|---|---|---|---|---|---|
| Database exhaustion | 3 | 0 | – | – | abstained / insufficient_evidence ×3 | 217.3 s | 27 |
| Latency regression | 3 | 3 | 3 | 0 (`missing_category_signal`) | failed / validation_rejected ×3 | 167.8 s | 13 |
| Payment failure | 3 | 3 | 3 | 0 (`missing_category_signal`, `missing_dependency_health_evidence`) | failed / validation_rejected ×3 | 143.8 s | 16 |
| Redis outage | 3 | 0 | – | – | abstained / insufficient_evidence ×3 (as in S9.2) | 154.7 s | 15 |

- **Stages, kept apart:** the correct candidate was *reviewed* in 12 of 12
  runs; the model *agreed* with it in 6 (latency, payment) and disagreed in
  6 (database, redis); it *built claims* in those 6; the validator
  *accepted* 0.
- **Accepted diagnoses:** 0 of 12. No wrong diagnosis was proposed, so
  these runs do not test the validator against wrong diagnoses. The audit
  then showed it accepted wrong diagnoses built from pre-onset evidence
  (BUG-015, fixed in §6.1). The matrix ran before that fix; the fix only
  tightens the gate, so it cannot raise the 0 accepted.
- **Rules versus AI:** 4 of 4 for the rules. **No AI improvement is
  claimed.**
- **Isolation:** no run's output contains a scenario ID or store
  fingerprint.
- **Correct abstention** is not measurable: every scenario expects a
  diagnosis.

### 9.5 Experiment, reverted: category policy note

The task message was given the validator's acceptance rule for each
non-redis candidate category. The result is in
`evaluation/reports/s11_policy_note_experiment.json`, with the same model
and 3 runs per incident:
- **Outcomes:** 0 of 12 accepted again. Database, payment and redis are
  unchanged.
- **Latency:** each run now ended after 2 model calls (≈32 s), with an
  unparseable first review and a format retry. In the retry the model
  proposed 7 claims. Four were right: the healthy checks from
  `inventory-service` on `database` and `redis-cache`, and the p50/p99
  increase. These alone would meet the latency rule. Three asserted
  "healthy" for `order-service`'s checks on `inventory-service`, which read
  "degraded". The claim constructor refused them
  (`interpretation_not_supported`), and by design one misread record fails
  the whole diagnosis. This was reproduced once more with the full trace.
- **Decision:** no measured benefit, so the prompt change was reverted. The
  shipped prompt is byte-identical to S9.2.

### 9.6 Tests

- **Python:** 3781 passed after the audit corrections (3763 before). New in S11:
  - `test_multi_fault_simulation.py` (29);
  - `test_multi_fault_diagnostics.py` (7, plus 6 audit branch tests: the
    arbitration tie, R7 `mixed`, non-cache `competing`, `_fault_groups`);
  - `test_validator_temporal.py` (12, audit H1: the three audit cases, the
    onset boundaries, the omitted-onset case and database liveness);
  - `test_t9_multi_fault_canaries.py` (18);
  - updates to pinned tests, each with a justification comment.
- **Ruff:** check and format clean.
- **Flutter:** analyze clean; 68 tests pass with the four-incident fixtures.
- **Other:** `scripts/export_incidents.py --check` is up to date, and
  `git diff --check` is clean.
