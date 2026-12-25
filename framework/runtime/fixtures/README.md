# Fact Freeze runtime fixtures

These fixtures are deterministic, offline test inputs for the Fact Freeze runtime.
They do not represent real human approval or real freshness verification.

- `test_approved_plan.json` — an `ApprovedEpisodePlan` fixture. The `approval.approved_by`
  value is `TEST_FIXTURE` and the file is explicitly labeled as a test input; it is not a
  fabricated production approval and must never be used to cross the Human Gate.
- `real06_candidates.json` — the REAL-06 `editorial_candidates.json` projected into the
  Framework `EditorialCandidate` compatibility shape (IDs/claims/evidence preserved; no
  new facts invented).
- `fact_set.json` — the fact set to freeze for the REAL-06 DUEL_TOPIC plan.
- `freshness_assessment_*.json` — LLM/human semantic freshness outputs for scenarios A–L.

The REAL-06 grounded bundle is `bundle_real06_frozen.json`; the other bundles drive the
specific deterministic scenario tests in `tests/test_fact_freeze.py`.
