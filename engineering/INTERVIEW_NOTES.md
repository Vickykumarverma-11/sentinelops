# Interview Notes

## Metric contract reconciliation (ADR-013, M4–M5, 2026-12-04/05)

- **Designed numbers need a checkable derivation.**
  - The healthy database query rate (v2: 163.2) looked plausible but treated
    two cache callers differently.
  - Writing it as `rate × db_share + rate × cache_share × (1 − hit_ratio)` made
    the gap obvious. The corrected value (248.88) is now recomputed by a test.
  - When the documents allowed two consistent readings, the choice went back to
    the developer rather than being guessed.
- **TBD is not "not applicable".**
  - Undecided metadata was kept as an explicit state, and rejected in evidence
    until decided.
  - Once every cell was decided, a patched-registry test kept the TBD path covered.
- **Order of migration steps matters under a completeness rule.**
  - With "every applicable metric must be present" (D10), turning on new
    applicable metrics before the baseline has them breaks generation.
  - Those cells were moved to land together with the baseline.
- **Label-leakage tests need self-tests.**
  - A schema walker that finds nothing passes silently. The T2 test includes
    deliberately leaky models, negative controls with substrings like
    `controller` and `seed_bank`, and a mutation check.
  - Schema checks cover shape only. Free-form text needs content tests.

## Retiring legacy code safely (ADR-013 M6, 2026-12-05)

- **Inventory before deletion.**
  - Check every importer, data-file reader and packaging entry first. Map each
    old responsibility to its replacement or to the decision that dropped it.
  - Here there were no callers, so the "migrate callers" stage became empty and
    was merged into the retirement.
- **Guard tests written first, and seen failing.**
  - "Module cannot be imported" is checked in a fresh interpreter, because an
    in-process check can pass or fail because of the `sys.modules` cache.
  - Paths come from the test file, not the working directory.
  - Each guard has a sanity twin (for example, the same subprocess still finds a
    live module), so it cannot pass vacuously.
- **A lower test count can be correct.** Explain it as an equation
  (1372 − 66 + 16 = 1322) and show where the retired tests' behaviour is now covered.

## Configuration with a named default profile (ADR-013 M7, 2026-12-05)

- **Overrides on top of a versioned profile.**
  - A scenario lists only what differs from `propagation-profile-v1`.
  - The resolver writes out the complete result, so a run states exactly which
    parameters produced it, even after the profile changes.
- **"Omitted" is not "null".** An explicit `null` override is rejected, so
  there's one way to say "use the default".
- **Reject, don't clamp.** Out-of-range or contradictory values fail loudly. A
  silently adjusted value would make the simulated system behave in a way nobody
  configured.
- **A safety limit that belongs to one scenario must not become a default.**
  The profile has no ceiling at all, and a test scans production code for the
  literal 0.85.

## Redis outage propagation (ADR-013 M7 Stage 3, G1–G7, 2026-12-05)

- **Fallback requests are not the same as extra database queries.**
  - When redis fails, every cache read on a failing edge falls back:
    fallback/s = rate × share × failing fraction (48 for order, 64.8 for inventory).
  - Only the lost *hits* are new database reads. A miss already went to the
    database (D22), so added queries/s = fallback × hit ratio (33.6 + 58.32 = 91.92).
  - Counting every fallback as a new query would give 112.8 instead of 91.92
    added queries/s. Writing both formulas out made the difference explicit.
- **Connections come from Little's law, not a new constant.**
  - Active connections = query rate × time held (W).
  - W is taken from the healthy baseline itself (35 / 248.88 s), so no extra
    number is invented. The outage adds `ceil(91.92 × W) = 13` connections:
    48 active, utilisation 0.48.
  - *Assumptions:* every query holds a connection for the same average time,
    and that time doesn't grow under load. Wait time and latency are held at
    baseline by decision (D30, D31). It's a designed model, not a measurement.
- **Exact arithmetic with `Fraction`.**
  - Inputs enter as `Fraction(repr(x))`, so 0.30 is exactly 3/10. Values become
    floats only when the output models are built.
  - That lets the baseline check be exact (no tolerance) and keeps results
    identical everywhere. Mutation tests showed plain floats or binary
    `Fraction(float)` break 30–42 tests.
  - *Limitation:* the conversion to float at the end still has float rounding.
    The snapshot model's 1e-9 utilisation tolerance covers that.
- **The baseline and the configuration must agree.**
  - Propagation starts from healthy values. If the baseline's request rates,
    hit ratios, pool size or query total don't follow from the configuration,
    the outage numbers would be computed from an inconsistent world.
  - So a mismatch is rejected, even a 1e-7 difference.
  - *Limitation:* scenario-specific healthy baselines aren't supported yet.
- **Pool exhaustion is rejected, not simulated.**
  - Peak active ≥ the pool maximum (including exactly 100 %) is a
    configuration error, whether or not protection is on. A breached ceiling is
    also rejected, never clamped.
  - Exhaustion caused by fallback is the deferred cascade scenario. It needs a
    causal chain in ground truth before it can be generated honestly.
- **Hidden record versus observable effects.**
  - Propagation returns two things: generic metric effects (what a monitor
    would see, with no category or scenario label) and a hidden
    `PropagationRecord` (how much load each edge *caused*).
  - An observer only sees total database queries. The attribution is ground
    truth, kept for evaluation and never given to the investigator (T1 guards
    the import boundary).
- **Determinism and mutation testing.**
  - Fixture-to-snapshot output and the propagation record hash identically
    across `PYTHONHASHSEED` values. The hashes were re-run in the 2026-12-06
    audit.
  - 15 deliberate mutations (wrong formula, floor instead of ceil, `>=` to `>`,
    clamping and so on) were each caught. The mutation runs are from Stage 3
    and were not re-run in the audit.
  - *Lesson:* the first mutation harness reported every mutant as passing,
    because pytest's `pythonpath` loaded the real code instead of the mutated
    copy. A harness needs a sanity check that it is testing the copy.
- **Not covered by Stage 3:** test T7 (added in Stage 4), logs and health
  checks (so T7.3), latency effects, full `GroundTruth`, `SimulationOutput`, and
  propagation for other categories.

## Acceptance tests over properties, not values (ADR-013 M7 Stage 4, 2026-12-06)

- **Spec-named tests assert properties over every sample.**
  - Stage 3 tests pinned exact values at chosen times. T7 asserts the §3.5
    properties ("higher than every pre-fault sample", "never above the
    ceiling") over the whole run.
  - Nothing about the scenario is written into the tests. The ceiling and fault
    start are read from the resolved configuration, and callers from the topology.
- **Guard against vacuous passes.**
  - Each split asserts that both sample sets are non-empty. A separate test
    checks that the inclusive final sample is included; dropping it was caught
    only by that test, not by T7.1.
- **Tests that pass on first run prove nothing yet.**
  - The behaviour already existed, so every T7 test was mutation-checked in a
    mirrored copy of the repository, with a sanity test that the copy was
    imported.
  - The required mutants were all caught. Each test is mapped to the mutants it
    catches, and the two without a production mutant are stated as such.
- **A self-test must call the code it vouches for.**
  - The first leakage self-test planted a label and checked `label in planted`:
    it tested Python's `in`, not the scan. Emptying the scan's label list would
    not have failed it.
  - After review the scan became one shared helper. The self-test plants each
    forbidden label and calls that helper, and pins the label set against an
    independently written list. Breaking the helper or dropping a label now
    fails it (checked by mutation).
- **Check the hidden record against what is observable.**
  - The record says what the fallback caused; the snapshots show only totals.
    Asserting that the observed increase equals the recorded added load (exact
    decimal arithmetic) catches a record and a simulation that drift apart.
- **Limitation of value-based leakage checks.**
  - "No metric value equals the ceiling" would also trip on a legitimate
    configuration whose ceiling equals the peak. It is a narrow check on the
    real fixture, not a general content test (T3).
  - Rather than drop utilisation from the comparison (which would hide a
    clamp to the ceiling), explicit preconditions rule out the legitimate
    collisions first, so a collision fails as a broken test assumption, not as
    a leak.

## Aggregating logs without losing the count (M8.2, ADR-014, 2026-12-12)

- **Counts come from a cumulative function, not from adding per-interval
  numbers.**
  - Rounding each interval separately drifts: 0.37 × 64.8 = 23.976/s gives
    7,192.8 per 300 s, and rounding every interval up overcounts.
  - `N(t) = ceil(v·(t − s))` with exact `Fraction` time is computed once per
    boundary; interval counts are differences, so they telescope to the total
    and alternate (7,193, 7,192) instead of drifting.
- **"First N individual, then summaries" needs one ordinal space.**
  - Ordinals never reset per interval. Each summary reports the interval
    count minus the individuals already inside it, and a summary whose
    remainder is zero is skipped. The test asserts individuals + summary =
    `N(b) − N(a)` for every interval.
- **Apply a fraction once.** The failing fraction is already inside the effect
  value; the planner never sees it, and a test checks the total differs from
  what applying it twice would give.
- **Don't invent evidence you cannot justify.** The baseline knows how many
  requests fail, not why. Background errors are aggregate counts only: no
  made-up error type, message or trace ID.
- **Reject, don't clamp.** Unsupported rates, mismatched effects and over-budget
  runs fail loudly. A clamp would produce plausible evidence that contradicts
  the metrics.
- **A frozen dataclass is not a security boundary.** Pydantic serialises
  dataclasses and NamedTuples, so a "frozen" run object holding hidden data
  can be dumped whole by an API response model. A plain `__slots__` class has
  no schema: `TypeAdapter`, `json`, `asdict`, pickle and copy all refuse it,
  and only the observable bundle serialises. A probe proved this before the
  design was fixed.
- **Write down deviations instead of drifting.** The spec says N is a scenario
  parameter; M8.2 puts it in a named profile. That is recorded in the spec
  itself and the ADR, with the reason and the path back.
- **The self-test lesson again.** The first M8.2 leakage self-test checked
  `label in planted` directly, the same mistake noted for M7 Stage 4. It now
  calls the shared scan for every planted label.

## Health checks without inventing evidence (M8.3, ADR-015, 2026-12-12)

- **A field's wording can contradict the spec it lives in.** §5.7 said
  `service_id` is "the service performing the check", yet §3.4 needs "redis
  liveness unhealthy" while redis is down. Rather than add a monitoring service
  or a reporter field, the clarification was approved explicitly: for
  liveness/readiness `service_id` is the observed service, the probe is
  external. No model change, no silent redefinition.
- **Reuse the domain rule, don't restate it.** The spec's model validator calls
  `HealthCheckResult.validate_check_fields` directly, and its field types come
  from `HealthCheckResult.model_fields`.
- **Derive, don't hard-code, the property you test.** Database readiness comes
  from observable utilisation (`unhealthy` only at `active == max`). A planner
  that wrote "healthy" would make T7.3 pass by construction; a unit test feeds
  utilisation 1.0 to prove the rule can fail.
- **Use observable data to recognise what you don't support.** A partial outage
  is detected from the observed hit ratio (non-zero) and rejected, instead of
  guessing a `degraded` meaning nobody approved.
- **Prove the old output survived.** Excluding the new field from the bundle
  JSON reproduces the previous milestone's digest exactly, a stronger check
  than "the old tests still pass".
- **Coverage is information.** Redis readiness is emitted (unhealthy) rather
  than dropped during the outage: a check that disappears only during an
  incident is itself a signal.
