#!/usr/bin/env python3
"""script_checks Production Mode 集成测试（Phase 3B）。"""

from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL_DIR = HERE.parent
SCRIPTS_DIR = SKILL_DIR / "scripts"
FIXTURES = SKILL_DIR / "fixtures"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import validate_script_production as vsp  # noqa: E402


def load_json(path: Path):
    with path.open("r", encoding="utf-8-sig") as handle:
        return json.load(handle)


POSITIVE_INPUT = load_json(FIXTURES / "positive" / "production_input.json")
POSITIVE_PACKAGE = load_json(FIXTURES / "positive" / "script_package.json")
NEGATIVE_INPUT = load_json(FIXTURES / "negative" / "real06_script_production_input.json")


def positive_plan():
    return copy.deepcopy(POSITIVE_INPUT["approved_episode_plan"])


def positive_freeze():
    return copy.deepcopy(POSITIVE_INPUT["fact_freeze"])


def positive_state():
    return copy.deepcopy(POSITIVE_INPUT["episode_state"])


def positive_package():
    return copy.deepcopy(POSITIVE_PACKAGE)


class 生产门禁负向测试(unittest.TestCase):
    """规格 §51 A–H：必须拒绝的 Production Mode 输入。"""

    def test_A_REAL06_NEEDS_REVIEW_拒绝(self):
        """REAL-06 处于 NEEDS_REVIEW 必须拒绝进入 Script。"""
        plan = NEGATIVE_INPUT["approved_episode_plan"]
        freeze = NEGATIVE_INPUT["fact_freeze"]
        state = NEGATIVE_INPUT["episode_state"]
        errors, allowed = vsp.gate_checks(plan, freeze, state, NEGATIVE_INPUT["episode_id"])
        self.assertFalse(allowed)
        self.assertTrue(any("STATE_NOT_SCRIPTABLE" in e for e in errors))
        self.assertTrue(any("NEEDS_REVIEW" in e for e in errors))
        self.assertTrue(any("FREEZE_STATUS" in e for e in errors))
        self.assertTrue(any("FREEZE_BLOCKING" in e for e in errors))

    def test_B_STALE_FACTS_拒绝(self):
        plan = positive_plan()
        freeze = positive_freeze()
        state = positive_state()
        state["state"] = "STALE_FACTS"
        errors, allowed = vsp.gate_checks(plan, freeze, state, "ep_script_fixture_01")
        self.assertFalse(allowed)
        self.assertTrue(any("STALE_FACTS" in e for e in errors))

    def test_C_BLOCKED_拒绝(self):
        plan = positive_plan()
        freeze = positive_freeze()
        state = positive_state()
        state["state"] = "BLOCKED"
        errors, allowed = vsp.gate_checks(plan, freeze, state, "ep_script_fixture_01")
        self.assertFalse(allowed)
        self.assertTrue(any("BLOCKED" in e for e in errors))

    def test_D_缺失_FactFreeze_拒绝(self):
        plan = positive_plan()
        state = positive_state()
        errors, allowed = vsp.gate_checks(plan, None, state, "ep_script_fixture_01")
        self.assertFalse(allowed)
        self.assertTrue(any("FREEZE_SHAPE" in e for e in errors))

    def test_E_非法_freeze_status_拒绝(self):
        plan = positive_plan()
        freeze = positive_freeze()
        state = positive_state()
        freeze["freeze_status"] = "STALE"
        errors, allowed = vsp.gate_checks(plan, freeze, state, "ep_script_fixture_01")
        self.assertFalse(allowed)
        self.assertTrue(any("FREEZE_STATUS" in e for e in errors))

    def test_F_blocking_facts_非空_拒绝(self):
        plan = positive_plan()
        freeze = positive_freeze()
        state = positive_state()
        freeze["blocking_facts"] = ["FACT-001"]
        errors, allowed = vsp.gate_checks(plan, freeze, state, "ep_script_fixture_01")
        self.assertFalse(allowed)
        self.assertTrue(any("FREEZE_BLOCKING" in e for e in errors))

    def test_G_episode_id_不一致_拒绝(self):
        plan = positive_plan()
        freeze = positive_freeze()
        state = positive_state()
        freeze["episode_id"] = "ep_other"
        errors, allowed = vsp.gate_checks(plan, freeze, state, "ep_script_fixture_01")
        self.assertFalse(allowed)
        self.assertTrue(any("FREEZE_EPISODE_ID" in e for e in errors))

    def test_H_topic_不一致_拒绝(self):
        plan = positive_plan()
        freeze = positive_freeze()
        state = positive_state()
        for fact in freeze["facts"]:
            fact["candidate_id"] = "CAND-999"
        errors, allowed = vsp.gate_checks(plan, freeze, state, "ep_script_fixture_01")
        self.assertFalse(allowed)
        self.assertTrue(any("CROSS_TOPIC_MISMATCH" in e for e in errors))

    def test_plan_approval_缺失_拒绝(self):
        plan = positive_plan()
        freeze = positive_freeze()
        state = positive_state()
        plan["approval"]["decision"] = "PENDING"
        errors, allowed = vsp.gate_checks(plan, freeze, state, "ep_script_fixture_01")
        self.assertFalse(allowed)
        self.assertTrue(any("PLAN_APPROVAL" in e for e in errors))

    def test_plan_freeze_status_非_FROZEN_拒绝(self):
        plan = positive_plan()
        freeze = positive_freeze()
        state = positive_state()
        plan["plan_freeze_status"] = "UNFROZEN"
        errors, allowed = vsp.gate_checks(plan, freeze, state, "ep_script_fixture_01")
        self.assertFalse(allowed)
        self.assertTrue(any("PLAN_FREEZE_STATUS" in e for e in errors))


class 生产门禁正向测试(unittest.TestCase):
    """规格 §52 I、J、K：合法 FACT_FROZEN 输入必须放行。"""

    def test_I_合法_FACT_FROZEN_放行(self):
        errors, allowed = vsp.gate_checks(positive_plan(), positive_freeze(), positive_state(), "ep_script_fixture_01")
        self.assertTrue(allowed, msg=errors)
        self.assertEqual(errors, [])

    def test_J_SINGLE_FOCUS_单一主题_放行(self):
        plan = positive_plan()
        plan["format"] = "SINGLE_FOCUS"
        plan["topics"] = [{"candidate_id": "CAND-001", "role": "ANCHOR", "order": 1, "target_seconds": 150}]
        freeze = positive_freeze()
        freeze["facts"] = [f for f in freeze["facts"] if f["candidate_id"] == "CAND-001"]
        errors, allowed = vsp.gate_checks(plan, freeze, positive_state(), "ep_script_fixture_01")
        self.assertTrue(allowed, msg=errors)

    def test_K_DUAL_TOPIC_角色与顺序锁定(self):
        plan = positive_plan()
        freeze = positive_freeze()
        package = positive_package()
        errors, warnings = vsp.validate_script_package(package, plan, freeze)
        self.assertEqual(errors, [], msg=errors)


class Fact溯源与变异测试(unittest.TestCase):
    """规格 §52 L、M、N、O：Fact 溯源、变异、三文本一致性。"""

    def test_L_事实元素可溯源(self):
        plan = positive_plan()
        freeze = positive_freeze()
        package = positive_package()
        errors, warnings = vsp.validate_script_package(package, plan, freeze)
        self.assertEqual(errors, [], msg=errors)

    def test_M_修饰词膨胀_标记_FACT_INFLATED(self):
        plan = positive_plan()
        freeze = positive_freeze()
        package = positive_package()
        for fact in package["script_payload"]["episode"]["facts"]:
            if fact["fact_id"] == "FACT-002":
                fact["claim"] = "The game launched on 2026-08-06 and its first big patch completely fixed all problems."
        errors, warnings = vsp.validate_script_package(package, plan, freeze)
        self.assertTrue(any("FACT_INFLATED" in e for e in errors), msg=errors)

    def test_N_新增硬数字_标记_FACT_ADDED_WITHOUT_FREEZE(self):
        plan = positive_plan()
        freeze = positive_freeze()
        package = positive_package()
        for fact in package["script_payload"]["episode"]["facts"]:
            if fact["fact_id"] == "FACT-001":
                fact["claim"] = "The record stands at 3:00 and was beaten by 2 minutes."
        errors, warnings = vsp.validate_script_package(package, plan, freeze)
        self.assertTrue(any("FACT_ADDED_WITHOUT_FREEZE" in e for e in errors), msg=errors)

    def test_N2_新增未冻结事实_标记(self):
        plan = positive_plan()
        freeze = positive_freeze()
        package = positive_package()
        package["script_payload"]["episode"]["facts"].append({
            "fact_id": "FACT-999",
            "source_id": "SRC-001",
            "claim": "A brand new unfrozen claim.",
            "fact_status": "CONFIRMED",
            "fact_priority": "MUST",
        })
        errors, warnings = vsp.validate_script_package(package, plan, freeze)
        self.assertTrue(any("FACT_ADDED_WITHOUT_FREEZE" in e and "FACT-999" in e for e in errors), msg=errors)

    def test_O_三文本漂移_标记_THREE_TEXT_DRIFT(self):
        plan = positive_plan()
        freeze = positive_freeze()
        package = positive_package()
        beat = package["script_payload"]["episode"]["beats"][0]
        beat["locales"]["zh-CN"]["voice_text"] = "纪录现在停在 4:00。"
        errors, warnings = vsp.validate_script_package(package, plan, freeze)
        self.assertTrue(any("THREE_TEXT_DRIFT" in e for e in errors), msg=errors)

    def test_遗漏_CRITICAL_事实_标记(self):
        plan = positive_plan()
        freeze = positive_freeze()
        package = positive_package()
        package["script_payload"]["episode"]["facts"] = [
            f for f in package["script_payload"]["episode"]["facts"] if f["fact_id"] != "FACT-002"
        ]
        package["script_payload"]["episode"]["beats"] = [
            b for b in package["script_payload"]["episode"]["beats"] if b["topic_id"] != "CAND-002"
        ]
        errors, warnings = vsp.validate_script_package(package, plan, freeze)
        self.assertTrue(any("FACT_OMITTED_CRITICAL" in e for e in errors), msg=errors)


class HumanGate测试(unittest.TestCase):
    """规格 §52 P：脚本不得自动 SCRIPT_APPROVED。"""

    def test_P_不得自动_SCRIPT_APPROVED(self):
        plan = positive_plan()
        freeze = positive_freeze()
        package = positive_package()
        package["recommended_status"] = "production_ready"
        errors, warnings = vsp.validate_script_package(package, plan, freeze)
        self.assertTrue(any("HUMAN_GATE" in e for e in errors), msg=errors)

    def test_携带自动批准证据_拒绝(self):
        plan = positive_plan()
        freeze = positive_freeze()
        package = positive_package()
        package["approved"] = True
        errors, warnings = vsp.validate_script_package(package, plan, freeze)
        self.assertTrue(any("HUMAN_GATE" in e for e in errors), msg=errors)

    def test_handoff_actor_必须_HUMAN(self):
        plan = positive_plan()
        freeze = positive_freeze()
        package = positive_package()
        package["handoff"]["actor"] = "AGENT"
        errors, warnings = vsp.validate_script_package(package, plan, freeze)
        self.assertTrue(any("HUMAN_GATE" in e for e in errors), msg=errors)


if __name__ == "__main__":
    unittest.main(verbosity=2)
