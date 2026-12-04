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
