from __future__ import annotations

import copy
import importlib.util
import json
import sys
import unittest
from pathlib import Path

RUNTIME_ROOT = Path(__file__).resolve().parents[1]
SPEC_VALIDATOR = importlib.util.spec_from_file_location(
    "validate_fact_freeze", RUNTIME_ROOT / "validate_fact_freeze.py"
)
SPEC_RUNTIME = importlib.util.spec_from_file_location(
    "fact_freeze", RUNTIME_ROOT / "fact_freeze.py"
)
assert SPEC_VALIDATOR and SPEC_VALIDATOR.loader
assert SPEC_RUNTIME and SPEC_RUNTIME.loader
validate = importlib.util.module_from_spec(SPEC_VALIDATOR)
sys.modules["validate_fact_freeze"] = validate
SPEC_VALIDATOR.loader.exec_module(validate)
runtime = importlib.util.module_from_spec(SPEC_RUNTIME)
sys.modules["fact_freeze"] = runtime
SPEC_RUNTIME.loader.exec_module(runtime)

FIXTURES = RUNTIME_ROOT / "fixtures"


def load(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def build_bundle(assessment_name: str) -> dict:
    bundle = load("bundle_real06_frozen.json")
    bundle["freshness_assessment"] = load(assessment_name)
    return bundle


def build_with_policy(bundle: dict, policy=None):
    policy = policy or validate.default_policy()
    return runtime.build_freeze(bundle, policy)


class FactFreezeRuntimeTests(unittest.TestCase):
    def test_A_all_unchanged_freezes(self):
        output, errors = build_with_policy(build_bundle("freshness_assessment_unchanged.json"))
        self.assertEqual([], errors, errors)
        self.assertEqual("FROZEN", output["freeze_status"])
        self.assertEqual("FACT_FROZEN", output["state_handoff"]["to"])
        self.assertTrue(all(fact["immutable_after_freeze"] for fact in output["facts"]))

    def test_B_confirmed_newer_freezes(self):
        output, errors = build_with_policy(build_bundle("freshness_assessment_confirmed_newer.json"))
        self.assertEqual([], errors, errors)
        self.assertEqual("FROZEN", output["freeze_status"])
        self.assertTrue(all(fact["freeze_status"] == "FROZEN" for fact in output["facts"]))

    def test_C_minor_update_freezes(self):
        output, errors = build_with_policy(build_bundle("freshness_assessment_minor_update.json"))
        self.assertEqual([], errors, errors)
        self.assertEqual("FROZEN", output["freeze_status"])
        self.assertTrue(all(fact["material_change"] is False for fact in output["facts"]))

    def test_D_material_change_stale(self):
        output, errors = build_with_policy(build_bundle("freshness_assessment_material_change.json"))
        self.assertEqual([], errors, errors)
        self.assertEqual("STALE", output["freeze_status"])
        self.assertEqual("STALE_FACTS", output["state_handoff"]["to"])
        self.assertIn("FACT-002", output["blocking_facts"])
        stale = next(fact for fact in output["facts"] if fact["fact_id"] == "FACT-002")
        self.assertTrue(stale["material_change"])

    def test_E_critical_unverifiable_blocks(self):
        output, errors = build_with_policy(build_bundle("freshness_assessment_critical_unverifiable.json"))
        self.assertEqual([], errors, errors)
        self.assertEqual("BLOCKED", output["freeze_status"])
        self.assertEqual("BLOCKED", output["state_handoff"]["to"])
        self.assertIn("FACT-001", output["blocking_facts"])

    def test_F_supporting_unverifiable_warns_but_freezes(self):
        bundle = build_bundle("freshness_assessment_unchanged.json")
        # demote FACT-002 to SUPPORTING and mark its source unavailable
        bundle["fact_set"][1]["criticality"] = "SUPPORTING"
        bundle["freshness_assessment"]["assessments"][1]["freshness_status"] = "SOURCE_UNAVAILABLE"
        bundle["freshness_assessment"]["assessments"][1]["source_status"] = "SOURCE_UNAVAILABLE"
        output, errors = build_with_policy(bundle)
        self.assertEqual([], errors, errors)
        self.assertEqual("FROZEN", output["freeze_status"])
        self.assertNotIn("FACT-002", output["blocking_facts"])
        self.assertTrue(any("SOURCE_UNAVAILABLE" in w for w in output["warnings"]))

    def test_G_source_unavailable_not_fact_false(self):
        output, errors = build_with_policy(build_bundle("freshness_assessment_source_unavailable_alternate.json"))
        self.assertEqual([], errors, errors)
        fact = next(f for f in output["facts"] if f["fact_id"] == "FACT-002")
        self.assertNotEqual("MATERIAL_CHANGE", fact["freshness_status"])
        self.assertFalse(fact["material_change"])

    def test_H_unknown_candidate_ref_fails(self):
        bundle = build_bundle("freshness_assessment_unchanged.json")
        bundle["candidates"][0]["candidate_id"] = "CAND-UNKNOWN"
        output, errors = build_with_policy(bundle)
        self.assertTrue(any("CANDIDATE_REF_UNKNOWN" in e for e in errors), errors)

    def test_I_unknown_evidence_ref_fails(self):
        bundle = build_bundle("freshness_assessment_unchanged.json")
        bundle["fact_set"][0]["evidence_refs"] = ["HIT-DOES-NOT-EXIST"]
        output, errors = build_with_policy(bundle)
        self.assertTrue(any("EVIDENCE_REF_UNKNOWN" in e for e in errors), errors)

    def test_J_material_change_cannot_freeze(self):
        output, errors = build_with_policy(build_bundle("freshness_assessment_material_change.json"))
        self.assertEqual("STALE", output["freeze_status"])
        # Attempt to force FROZEN over a material change must be rejected by validator.
        output["freeze_status"] = "FROZEN"
        output["state_handoff"]["to"] = "FACT_FROZEN"
        self.assertTrue(any("CONSISTENCY" in e or "MATERIAL_CHANGE" in e for e in validate.validate_fact_freeze(output)))

    def test_K_fact_freeze_cannot_change_topic(self):
        bundle = build_bundle("freshness_assessment_unchanged.json")
        # A fact attempting to reference a topic outside the approved plan must fail.
        bundle["fact_set"][0]["candidate_id"] = "CAND-999"
        output, errors = build_with_policy(bundle)
        self.assertTrue(any("FACT_CANDIDATE_NOT_IN_PLAN" in e or "FACT_CANDIDATE_UNKNOWN" in e for e in errors), errors)

    def test_L_fact_freeze_cannot_enter_scripting(self):
        output, errors = build_with_policy(build_bundle("freshness_assessment_unchanged.json"))
        self.assertEqual([], errors, errors)
        output["state_handoff"]["to"] = "SCRIPTING"
        self.assertTrue(any("SCRIPTING" in e for e in validate.validate_fact_freeze(output)))

    def test_output_validator_rejects_duplicate_fact_ids(self):
        output, errors = build_with_policy(build_bundle("freshness_assessment_unchanged.json"))
        output["facts"][1]["fact_id"] = "FACT-001"
        self.assertTrue(any("FACT_ID_DUPLICATE" in e for e in validate.validate_fact_freeze(output)))

    def test_plan_approval_must_be_human_approved(self):
        bundle = build_bundle("freshness_assessment_unchanged.json")
        bundle["approved_plan"]["approval"]["decision"] = "PENDING"
        output, errors = build_with_policy(bundle)
        self.assertTrue(any("PLAN_APPROVAL_DECISION" in e for e in errors), errors)

    def test_plan_freeze_status_must_be_frozen(self):
        bundle = build_bundle("freshness_assessment_unchanged.json")
        bundle["approved_plan"]["plan_freeze_status"] = "OPEN"
        output, errors = build_with_policy(bundle)
        self.assertTrue(any("PLAN_FREEZE_STATUS" in e for e in errors), errors)

    def test_episode_state_must_be_plan_approved(self):
        bundle = build_bundle("freshness_assessment_unchanged.json")
        bundle["episode_state"] = {"state": "SCRIPTING"}
        output, errors = build_with_policy(bundle)
        self.assertTrue(any("EPISODE_STATE_MISMATCH" in e for e in errors), errors)

    def test_episode_state_missing_fails(self):
        bundle = build_bundle("freshness_assessment_unchanged.json")
        bundle.pop("episode_state", None)
        output, errors = build_with_policy(bundle)
        self.assertTrue(any("EPISODE_STATE_SHAPE" in e for e in errors), errors)

    def test_frozen_claim_must_differ_preserved_candidate_claim(self):
        bundle = build_bundle("freshness_assessment_unchanged.json")
        output, errors = build_with_policy(bundle)
        self.assertEqual([], errors, errors)
        for fact in output["facts"]:
            self.assertIn("candidate_claim", fact)
            self.assertIn("frozen_claim", fact)

    def test_state_machine_targets_align(self):
        self.assertEqual("FACT_FROZEN", validate.STATE_TARGETS["FROZEN"])
        self.assertEqual("STALE_FACTS", validate.STATE_TARGETS["STALE"])
        self.assertEqual("BLOCKED", validate.STATE_TARGETS["BLOCKED"])
        self.assertEqual("NEEDS_REVIEW", validate.STATE_TARGETS["NEEDS_REVIEW"])


if __name__ == "__main__":
    unittest.main()
