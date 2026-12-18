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

## Diagnostic tools that cannot see the answer (S7, 2026-12-17)

- **Tools observe; they do not conclude.** None of the six tools names a cause,
  a category or a faulty component. If a tool did, the agent would be graded
  on the tool's answer, not its reasoning, and the separate evidence validator
  would be checking the tool against itself.
- **Missing is a state, not a default.** "No check in this range" is
  `no_observation`, never `healthy`. The cheapest wrong answer in incident
  response is reading silence as health.
- **Allow-list the inputs at run time.** Type hints don't stop anyone passing
  the ground truth. Every tool checks `type(x) is SealedEvidenceStore` (not a
  duck-type, not a subclass) before reading anything, and a test feeds it the
  `GroundTruth`, the `SimulationOutput` and a look-alike.
- **Static and runtime boundaries catch different bugs.** An `importlib` load
  of a hidden module passes the AST import test and fails the fresh-interpreter
  `sys.modules` test. Both are needed, and planting each violation proved it.
- **Separate observed from calculated.** Metric reports carry the copied
  points and, in a different field, the statistics over them. Nothing is
  interpolated, and statistics never mix units.
- **Counting events is not counting occurrences.** In the redis fixture,
  18 summary lines stand for 259,190 cache failures (about 14,400 each). The tool sums integer attributes generically
  instead of hard-coding the simulator's attribute name.
- **Mutation testing finds weak assertions, not only missing tests.** A test
  commented "equal counts order by type" had groups of different sizes, so
  breaking that ordering changed nothing. One surviving mutant was equivalent
  (a redundant tie-break on already-sorted data), and the log says so instead
  of forcing a fake kill.

## A rules baseline that is allowed to say "I don't know" (S8, 2026-12-17)

- **Build the boring baseline first.** rules-v1 uses the same tools,
  validator and result contract the LLM investigator will use. It is not AI.
  It is the yardstick: an LLM that cannot beat six explicit rules on the
  same evidence has not earned its cost.
- **Validate claims, not IDs.** An evidence ID that exists proves nothing.
  The validator re-reads the record and checks that it says what the claim
  says (status, level, attribute, exact metric value, direction of change).
  A real ID with the wrong status is rejected as `claim_not_supported`.
- **Failed validation is a failure, not humility.** If the validator rejects
  a proposal, the outcome is `failed / validation_rejected`, never
  `abstained`. Abstention is a correct answer about the evidence; a rejected
  proposal is a defect in the investigator.
- **Confidence counts independent signals, not rules.** Two metric rules in
  one group count once, so adding rules cannot inflate the score. Full
  agreement gives 5/6, not 1.0, and the formula is stated as a heuristic,
  not a probability.
- **Anchor, then corroborate.** The cache's own checks must be unhealthy
  before anything else counts; callers, logs, metrics and database load
  corroborate. One unhealthy blip is not enough, and loud callers do not
  rescue a cache that was never seen down.
- **When the brief and the approved design disagree, say so.** Four
  conflicts were found (module location, failed versus abstained,
  unsupported category, trace duration). Each was resolved in favour of the
  approved documents and written down, not silently picked.
- **Test the hidden answer after the fact.** The investigator never receives
  the GroundTruth; the test reads it only after the record is returned. A
  forged claim injected through a rule proves the validator is a real gate:
  the run fails instead of diagnosing.

## A local AI investigator that is not allowed to be believed (S9, 2026-12-18)

- **The model proposes; code decides.** The LangGraph agent picks tools and
  writes a structured answer. Routing, limits, the tool allowlist and
  validation are plain Python. In every real run the 3B model reached the
  right hypothesis, yet every result was `failed / validation_rejected`
  because its claims did not match the records. That is the system working:
  a right answer for unverifiable reasons is not a diagnosis.
- **Hallucination looks like confident structure.** The model cited one real
  evidence ID seven times with seven different invented fields. A check
  that only verified "the ID exists" would have accepted it. Validating
  content, not references, is the whole point.
- **Prompt injection is handled by architecture, not by asking nicely.**
  Untrusted text sits in fences whose tag is a hash of the payload, and the
  payload is single-line JSON, so a log cannot close the fence. Tools are
  a six-name allowlist, limits are code, and the validator ignores
  persuasion. Tests use a worst-case model that obeys the injection.
  Nothing it asks for executes, and its "database failure" is never
  asserted.
- **Small-model failure modes are mundane.** They are context overflow
  (Ollama silently truncates), truncated JSON at the token limit, repeated
  calls, and a structured answer that contradicts the model's own
  explanation. Each became a bounded, recorded outcome instead of a crash
  or a silent wrong answer.
- **Your renderer is part of the model's eyesight.** Keeping the first N
  items of a list hid the outage: the first six checks were healthy. Showing
  head and tail fixed a blind spot that had nothing to do with the model.
- **Admit tuning on the test set.** Prompts were adjusted while running on
  the evaluated scenario. The changes were general, but this was recorded
  rather than presented as an unbiased benchmark.
- **Local-only is enforced, not intended.** The client refuses non-loopback
  URLs, ignores proxy variables and never calls pull. The run refuses if
  LangSmith tracing is switched on, and a test blocks every socket during a
  full investigation.

## Grounded claims: fixing hallucinated facts without loosening the gate (S9.1, 2026-12-18)

- **Change who writes facts, not how strictly they are checked.** The model
  now says "record X, its status, I read it as unhealthy". Code copies
  service, check type, target and timestamps from the record, and the
  unchanged validator judges the result. The schema has no field a fact
  could go in, which is stronger than catching wrong facts afterwards.
- **Keep one thing the model must commit to.** If the model only named an
  ID, any ID it had seen would become a faithful claim, and its
  understanding would go untested. Asserting the reading, checked and never
  copied, keeps it honest. On real runs this caught 30 misreadings of
  healthy checks as unhealthy.
- **All or nothing is a safety choice with a visible cost.** In one run
  the model had six correct claims and six misread ones. Dropping the bad
  ones would have produced an accepted, correct diagnosis, and it would
  also reward listing every ID with the reading you want. I kept the
  stricter rule, documented the cost, and offered partial acceptance only
  as a reviewed option.
- **Fixing one failure mode exposes the next.** The 3B model stopped
  inventing fields and started choosing the wrong records: the head of each
  list, before the outage. It even made up two IDs by counting on from the
  last one it saw. Those IDs existed, which is why "the ID exists" is not
  enough and "the investigator was shown this ID" is checked.
- **Report a null result as a result.** Acceptance stayed 0/3 in both
  modes. What improved is faithfulness and diagnosability, not outcomes,
  and the write-up says so.

## S9.2 — Rules-guided AI investigation

- **Why the LLM's role changed.**
  - Two milestones showed the 3B model could not reliably select evidence:
    0/3 accepted, with misreadings and made-up IDs.
  - Deterministic code already did that well, so the code now prepares
    candidates and record-derived facts, and the model reviews them.
  - The model's output still has to pass the same claim constructor and
    validator. The accepted-diagnosis path has one route: candidate
    evidence → LLM review → grounded claim construction → validator.
- **The model never names the root cause.**
  - It picks a candidate by ID, so it cannot turn an injected "it's the
    database" into a database diagnosis.
  - Routing reads only enums and deterministic gates.
- **Bounded and auditable.**
  - Bundles are capped, and whatever is left out is counted. Contradictions
    have their own bound.
  - Evidence requests are allowlisted, validated, recorded, and capped by
    the decoding schema itself.
  - A model lost mid-run leaves a failed record with the partial trace.
- **A measured null result, with a diagnosis of why.**
  - Acceptance was still 0/3. But the model's 16 claims per run would have
    validated every time; it lost only because its verdict ("insufficient")
    contradicted its own recommendation ("diagnosis").
  - I treated that inconsistency conservatively and did not tune further
    on the same scenario. I reported the contract redundancy as the next
    design question instead of claiming an improvement.
- **Honesty about what was tested.**
  - The real-model injection runs never actually showed graph-v2 the
    injected text, so I don't count them as evidence.
  - The scripted worst-case tests are the evidence.

## S10 — From research engine to working product (2026-12-18)

- **Vertical slice first.** The rules investigator worked end to end
  (API → SQLite → dashboard) before AI. AI failure modes (model down at
  start, lost mid-run, busy) are explicit states, never a silent fallback to
  rules.
- **Isolation survived the API.** The API cannot run the simulator (import
  rule T1). It serves exported, canonical, digest-checked sealed stores. A
  canary scenario ID was run through every endpoint and the SQLite file, and
  no hidden value appeared.
- **"Diagnosed" means validated.** A diagnosis exists only on a
  validator-accepted result. The live AI run said `redis_outage` in its
  own words, but the result is honestly `abstained`.
- **Persisted records are untrusted on read.** Every read rebuilds the
  domain record, so a corrupted or tampered row is reported, not displayed.
- **Honest traces.** Event order is rebuilt only from recorded links
  (`trace_step_index`). Nothing is inferred, and raw model output is not
  shown as reasoning.
- **Boring tech where it fits.** stdlib `sqlite3`, one table, synchronous
  requests, `ChangeNotifier` in Flutter, and a single added package (`http`).

## S10.1 — Reliability of long-running AI runs (2026-12-18)

- **Accept, then poll.** The POST persists a queued run and returns 202 in
  about 3 ms. The client follows `poll_after_ms` and never holds a
  2.5-minute request open.
- **The database owns the lifecycle.** Each transition is a conditional
  UPDATE, invalid ones are refused, and "completed" happens in the same
  write as the result.
- **Durable versus not durable, stated plainly.** Results and partial
  traces survive a crash; in-flight work does not, and is recorded as
  interrupted instead of being resumed. This was verified live by sending
  SIGINT mid-run.
- **Idempotency across the stack.** One key per user action; the client
  reuses it only when the answer was lost. A UNIQUE column plus a
  submission lock means racing duplicates get the same run.
- **Observability without behaviour change.** Streaming the same graph
  gives a progress callback that cannot alter the result (tested).
- **E2E with zero new tools.** DevTools Protocol, Flutter semantics and
  real mouse events. It found a real accessibility bug.

## S11 — Multi-fault simulation and an honest AI result (2026-12-19)

- **Generalise by adding, not rewriting.** Redis keeps its code path, so
  its pinned fingerprints prove nothing moved. The new categories share one
  path with typed, refuse-don't-clamp configuration.
- **Ground truth per category.** Each category has its own hidden record
  type, and `GroundTruth` refuses a record that doesn't match its category.
  Evidence roles come from planned streams and effects, never from message
  text.
- **Validators must demand the signal.** The review found a latency
  regression could be accepted with no latency evidence (BUG-014). The fix
  tightens the gate; nothing was loosened.
- **Victims look like culprits.** In a database exhaustion the callers'
  latency and error rate rise too. The rules diagnose only when exactly one
  candidate survives its own contradictions.
- **The honest AI number is zero.** Keep the four stages apart:
  - **Candidate review:** qwen2.5:3b reviewed the correct candidate in 12 of
    12 runs.
  - **Model agreement:** it agreed with it in only 6 (latency and payment);
    on database and redis it disagreed and abstained (6 runs).
  - **Claim construction:** in the 6 agreeing runs it built claims.
  - **Validator acceptance:** 0 of those 6; every one lacked a required
    signal. Accepted diagnoses: 0 of 12.
  - No wrong diagnosis was accepted, but none was proposed either, so this
    run does not test the gate. The audit then showed the gate itself was
    unsound: it accepted wrong payment and latency diagnoses built from true
    but pre-onset healthy checks (BUG-015, fixed by making the healthy-check
    rules time-aware).
  - A prompt tweak was measured, found useless, and reverted.
- **A validator must check *when*, not only *what*.** A true healthy
  dependency check from before the fault says nothing about the fault. The
  S11 audit built wrong diagnoses entirely from true records and the
  validator accepted them (BUG-015). Now payment and latency count healthy
  dependency checks only from the earliest valid signal the claims cite.
  For the database the onset is the earliest unhealthy readiness or
  dependency record in the sealed store, so leaving out an earlier record
  cannot move it. Redis is unchanged.
- **Check your own instrumentation.** A "leak" in every run was the
  evaluation script matching its own label; the investigator's output was
  clean.
