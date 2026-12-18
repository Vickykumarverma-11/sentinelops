# Challenges and Solutions

Problems met while building SentinelOps, what was tried, and what was
decided, including what did not work.

---

## 2026-12-18 — S9.1: a model that gets the answer right for the wrong reasons

### Challenge

In S9, `qwen2.5:3b` proposed the correct root cause in every real run, yet
every run failed validation. The model wrote its own claim fields. In one
run it cited one real dependency check (`HC-0420`) seven times, each with a
different invented service, target or check type. The validator rejected
all of them, correctly, but the investigator could never succeed.

### Options considered

1. **Loosen the validator** (for example, accept a claim if the ID exists).
   Rejected: the validator is the only thing standing between a model's
   guess and an asserted diagnosis.
2. **Let the model name only an evidence ID**, with code building the full
   claim. Rejected: every ID the model had seen would become a faithful
   claim, so the model's reading of the evidence would go untested.
3. **Chosen: reference plus reading.** The model names the record, the
   observation (one of four, taken from the existing evidence fields) and
   what it reads there (status, level or direction). Code checks the
   reading against the record and copies every fact. The validator is
   unchanged.

### Decisions inside the solution

- **All or nothing.** One refused proposal fails the whole answer, and the
  validator is not run.
  - Dropping bad proposals would let a model list every ID with the reading
    it wants and keep the lucky matches.
  - Cost: a run with six correct and six misread claims fails.
- **Duplicates and conflicts are refusals**, not de-duplication. Repeating a
  record was S9's exact failure pattern.
- **Refused construction ends `failed / validation_rejected`.**
  - It is not `invalid_model_output`: the answer parsed. It is not an
    abstention (R2).
  - This needed the R2 record invariant to accept a construction report as
    the audit trail, which is pending review.
- **The S9 mode is kept** (`ClaimMode.RESTATED`), so the two formats could
  be compared on the same data in the same session, not against old
  numbers.

### Outcome

- Measured on 3 real runs per mode:
  - acceptance was unchanged (0/3 in both modes);
  - faithfulness changed completely: no model-written fact reached a claim,
    and every error was named precisely.
- The new failure mode:
  - the model cites the first records of each list, which are pre-outage and
    healthy, and calls them unhealthy;
  - it also made up two IDs by counting on from the last one shown. Both
    existed, and both were refused as never shown.

### Lessons

- **Shrinking what the model writes is stronger than checking it
  afterwards,** but it does not make a weak reader read better.
- **An ID that exists is not an ID that was seen.** Counting on from a
  sequence produces real IDs.
- **Report a null outcome together with what did improve,** and say which
  is which.

## S9.2 — Making a 3B model useful by narrowing its role

### Challenge

After S9.1 the model no longer invented facts, but it read evidence badly.
It cited healthy pre-outage records as unhealthy and made up IDs. Asking it
to pick evidence out of hundreds of records was the wrong job for a 3B
model.

### Solution

- The deterministic rules engine picks the evidence and proposes
  candidates.
- The model sees a few dozen facts, each a copy of a stored record. It
  reviews them and may ask for up to 3 more observations.
- The root cause comes from the candidate, never from the model.

### Problems found along the way

- **The new trace fields changed rules-v1's bytes.** Adding optional fields
  to a shared model serialises them as `null` and `[]`. Solution: exclude
  them when unused, and pin the SHA-256 in a test.
- **The validator checks claims, not corroboration.** A model agreeing with
  a candidate backed by one signal group got an accepted diagnosis.
  Solution: when the rules abstained, agreement cannot override them.
- **Temperature 0 means a retry repeats the same mistake.** The model kept
  sending a request together with a contradictory verdict and claims.
  Solution: in a request turn, the decision fields are provisional and
  ignored.
- **A request budget in prose is not a budget.** After the limit the model
  kept requesting, until the iteration limit failed the run. Solution: once
  the budget is spent, the decoding schema offers only `conclude`.
- **Mixed decisions.** The model's final answer was "insufficient" with
  recommendation "diagnosis". Solution: a diagnosis needs both fields to
  agree; anything else is an abstention.

### Outcome

- Measured: 0 misread claims (S9.1: 30); 0 failed runs (S9.1: 3/3).
- Acceptance stayed 0/3: every run abstained.
- The evaluation-only counterfactual shows the claims would have validated
  in 3/3 runs.

### Lessons

- **Give a small model the job it can do.** Reading 24 prepared facts
  worked; selecting from 400 records did not.
- **Enforce limits in the decoder, not the prompt.**
- **Redundant decision fields invite contradictions.** Ask for a decision
  once.

---

## 2026-12-18 — S10: putting an API in front of a sealed investigation engine

### Challenge

- **No simulator in the API.** The API needed incidents, but T1 forbids it
  from importing the module that runs the simulator, because that module
  also holds the hidden ground truth.
- **Repeated runs.** Domain investigation IDs are deterministic, so two runs
  of the same incident would collide.
- **The model's opinions.** The dashboard must show what the model said
  without ever looking like a diagnosis.

### Solution

- **Export, then load strictly.** A script outside the package writes only
  the sealed stores' canonical bytes. The API reads them with the existing
  strict loader, plus a digest check. A fresh-interpreter test proves no
  `sentinelops.simulation` module is loaded.
- **Separate run IDs.** Each request gets its own `RUN-…` ID; the domain ID
  is kept for reference.
- **Diagnosis only from accepted results.** The API's `diagnosis` field is
  filled only from a diagnosed `InvestigationResult`. Flutter refuses to
  parse a diagnosis on any other outcome. Model text appears only in the
  trace, labelled unvalidated.
- **Re-validate on read.** Stored records are rebuilt into
  `InvestigationRecord`, so a tampered row cannot bypass R2.

### Lessons

- An import rule is a design input: the API got a cleaner data path by
  obeying it, instead of exempting itself.
- Capturing UI fixtures from the real API, and validating them in the
  backend suite, gives contract tests in both directions at almost no cost.

---

## 2026-12-18 — S10.1: Long-running runs without a job queue

### Challenge

- **Survive long runs.** A 2.5-minute local-model run had to survive client
  timeouts, browser refreshes, crashes and restarts. Redis, Celery and any
  second service were excluded.
- **Prove it in a browser.** This had to be shown in a real browser with no
  Selenium or Playwright installed.

### Solution

- **SQLite as the state machine.** Each transition is one conditional
  UPDATE, and `completed` is written only together with the result. Worker
  threads do the work.
- **Honest durability.** Accepted runs, results and partial traces are
  durable; in-flight execution is not. Shutdown and startup record
  `interrupted` instead of pretending to resume.
- **Partial traces without touching the graph.** `stream()` is what
  `invoke()` runs, so a progress callback adds observability without
  changing behaviour. A test proves the result is identical with a failing
  callback.
- **Browser E2E with what was installed.** Chrome's DevTools Protocol over
  `websockets`, Flutter's semantics DOM to find widgets, and real
  `Input.dispatchMouseEvent` clicks and wheel scrolls.

### Lessons

- **Thread-pool exit semantics matter.** `ThreadPoolExecutor` joins its
  threads at exit, so a model call would have blocked Ctrl-C. Daemon
  threads, together with database-side interruption, give a prompt and
  honest shutdown (about 4 s, verified live).
- **Test the accessibility tree.** The browser test found that selectable
  values were invisible to screen readers (BUG-011). Widget tests could
  not show it, because they read the widget tree, not the accessibility
  tree.

## 2026-12-19 — S11: Three new fault categories without moving a redis byte

### Challenge

- **Five blocking layers.** The database scenario was blocked in
  validation, propagation, health, logs and labelling, and each layer had
  redis-specific semantics.
- **Pinned redis bytes.** The redis store and its GroundTruth fingerprints
  were pinned and had to stay byte-identical.
- **Anchors fire on victims too.** In the database incident, inventory's
  p99 and payment's error rate rise as well, so "the first candidate whose
  anchor fires" would be wrong.

### Solution

- **A parallel path, not a refactor.** `simulate_scenario` dispatches redis
  to the untouched code. The other categories share one new path: exact
  propagation, stream logs and health derived from observed values.
- **Refuse rather than clamp.** A leak that doesn't exhaust the pool, a
  regression reaching a caller's timeout, or an effect off the 300 s grid
  raises an error with a specific message.
- **Arbitrate on corroboration.** Each rule family must survive its own
  contradictions, and only a single candidate the rules propose is
  diagnosed. On the database store, R22 (errors rose too) and R14/R15
  (only attributed errors; its own database check fails) eliminate the
  victims.
- **Measure before keeping a prompt change.** A policy note that looked
  helpful produced no accepted diagnosis, so it was reverted.
- **Debug a leak alarm before believing it.** Every AI run was flagged
  "leaked". The trace showed the harness's own scenario label tripping its
  own check: a harness bug, not an isolation failure.
