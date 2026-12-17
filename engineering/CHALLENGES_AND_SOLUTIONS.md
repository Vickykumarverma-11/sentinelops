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
