"""Trigger Integrity Hardening（Phase 3A-B.1）的确定性测试。

本文件验证 Fact Freeze Runtime 新增的 Current Trigger Integrity / Trigger Materiality
维度：系统必须区分「事实本身仍成立」和「候选的当前事件 Trigger 仍然成立」。

说明（机器真值 enum 保持英文；人类可读说明与测试用例名/注释使用中文）：
- TRIGGER_INTACT        —— 原事件触发仍被当前可靠证据支持。
- TRIGGER_REFINED       —— 原事件确存在，仅时间/数字/描述更精确。
- TRIGGER_INVALIDATED   —— 原候选声称的「当前事件」无法成立，但相关常青事实可能仍真。
- TRIGGER_UNVERIFIABLE  —— 当前无法获得足够证据确认原 Trigger 是否真实发生。
"""

from __future__ import annotations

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


def build_with_policy(bundle: dict, policy=None, trigger_policy=None):
    policy = policy or validate.default_policy()
    trigger_policy = trigger_policy or validate.default_trigger_policy()
    return runtime.build_freeze(bundle, policy, trigger_policy)


class 触发完整性测试(unittest.TestCase):
    """Trigger Integrity 各场景的确定性判定测试（用例 A–H）。"""

    def test_A_触发完整正常冻结(self):
        """A. 事件触发被确认 -> TRIGGER_INTACT -> 正常冻结。"""
        output, errors = build_with_policy(
            build_bundle("freshness_assessment_trigger_intact.json")
        )
        self.assertEqual([], errors, errors)
        self.assertEqual("FROZEN", output["freeze_status"])
        self.assertEqual("FACT_FROZEN", output["state_handoff"]["to"])
        self.assertTrue(
            all(fact["freeze_status"] == "FROZEN" for fact in output["facts"])
        )

    def test_B_触发精化允许确认更新(self):
        """B. 事件确认且日期更精确 -> TRIGGER_REFINED -> CONFIRMED_NEWER。"""
        output, errors = build_with_policy(
            build_bundle("freshness_assessment_trigger_refined.json")
        )
        self.assertEqual([], errors, errors)
        self.assertEqual("FROZEN", output["freeze_status"])
        for fact in output["facts"]:
            self.assertEqual("TRIGGER_REFINED", fact["trigger_status"])
            self.assertEqual("CONFIRMED_NEWER", fact["freshness_status"])

    def test_C_触发失效但常青事实存活进入复审(self):
        """C. 「新纪录」仅剩「当前纪录」支持 -> TRIGGER_INVALIDATED -> NEEDS_REVIEW，不得 FROZEN。"""
        output, errors = build_with_policy(
            build_bundle("freshness_assessment_trigger_invalidated.json")
        )
        self.assertEqual([], errors, errors)
        self.assertEqual("NEEDS_REVIEW", output["freeze_status"])
        self.assertEqual("NEEDS_REVIEW", output["state_handoff"]["to"])
        self.assertIn("FACT-001", output["blocking_facts"])
        fact_001 = next(f for f in output["facts"] if f["fact_id"] == "FACT-001")
        self.assertEqual("TRIGGER_INVALIDATED", fact_001["trigger_status"])
        self.assertEqual("NEEDS_REVIEW", fact_001["freeze_status"])
        # 常青事实本身仍被记录为真（frozen_claim 保留），但 trigger 已失效。
        self.assertIn("3:00 by Kuto1k", fact_001["frozen_claim"])

    def test_D_触发失效且依赖即时性进入过期事实(self):
        """D. TRIGGER_INVALIDATED + recency 核心 -> MATERIAL_CHANGE -> STALE_FACTS。"""
        output, errors = build_with_policy(
            build_bundle("freshness_assessment_trigger_invalidated_material.json")
        )
        self.assertEqual([], errors, errors)
        self.assertEqual("STALE", output["freeze_status"])
        self.assertEqual("STALE_FACTS", output["state_handoff"]["to"])
        fact_001 = next(f for f in output["facts"] if f["fact_id"] == "FACT-001")
        self.assertEqual("TRIGGER_INVALIDATED", fact_001["trigger_status"])
        self.assertTrue(fact_001["trigger_materiality"])
        self.assertEqual("STALE", fact_001["freeze_status"])

    def test_E_触发不可验证且关键阻塞(self):
        """E. TRIGGER_UNVERIFIABLE + CRITICAL -> BLOCKED。"""
        output, errors = build_with_policy(
            build_bundle("freshness_assessment_trigger_unverifiable_critical.json")
        )
        self.assertEqual([], errors, errors)
        self.assertEqual("BLOCKED", output["freeze_status"])
        self.assertEqual("BLOCKED", output["state_handoff"]["to"])
        self.assertIn("FACT-001", output["blocking_facts"])

    def test_F_触发不可验证但非关键仅告警(self):
        """F. TRIGGER_UNVERIFIABLE + 非关键 -> 告警，冻结继续。"""
        bundle = build_bundle("freshness_assessment_trigger_unverifiable_supporting.json")
        # 将 FACT-002 降级为 SUPPORTING，验证非关键路径。
        bundle["fact_set"][1]["criticality"] = "SUPPORTING"
        output, errors = build_with_policy(bundle)
        self.assertEqual([], errors, errors)
        self.assertEqual("FROZEN", output["freeze_status"])
        self.assertNotIn("FACT-002", output["blocking_facts"])
        self.assertTrue(any("TRIGGER_UNVERIFIABLE" in w for w in output["warnings"]))

    def test_G_事实002回归不受新规则误伤(self):
        """G. FACT-002 已确认 patch -> 不得误判 trigger 失效，仍 CONFIRMED_NEWER。"""
        output, errors = build_with_policy(
            build_bundle("freshness_assessment_trigger_intact.json")
        )
        self.assertEqual([], errors, errors)
        fact_002 = next(f for f in output["facts"] if f["fact_id"] == "FACT-002")
        self.assertEqual("TRIGGER_INTACT", fact_002["trigger_status"])
        self.assertEqual("FROZEN", fact_002["freeze_status"])

    def test_H_复审后运行时停止不得进入剧本(self):
        """H. NEEDS_REVIEW -> STOP，不得进入 SCRIPTING。"""
        output, errors = build_with_policy(
            build_bundle("freshness_assessment_trigger_invalidated.json")
        )
        self.assertEqual([], errors, errors)
        self.assertEqual("NEEDS_REVIEW", output["state_handoff"]["to"])
        self.assertTrue(output["state_handoff"]["stop_after_handoff"])
        # 强制改成 SCRIPTING 应被输出校验拒绝。
        output["state_handoff"]["to"] = "SCRIPTING"
        self.assertTrue(any("SCRIPTING" in e for e in validate.validate_fact_freeze(output)))

    def test_触发字段必须合法枚举(self):
        """非法 trigger_status 必须被 assessment 校验拒绝。"""
        bundle = build_bundle("freshness_assessment_trigger_intact.json")
        bundle["freshness_assessment"]["assessments"][0]["trigger_status"] = "NOT_A_STATUS"
        output, errors = build_with_policy(bundle)
        self.assertTrue(any("ASSESSMENT_TRIGGER_STATUS" in e for e in errors), errors)

    def test_输出校验拒绝失效触发被冻结(self):
        """TRIGGER_INVALIDATED 被强制冻结时，输出校验必须报一致性错误。"""
        output, errors = build_with_policy(
            build_bundle("freshness_assessment_trigger_invalidated.json")
        )
        self.assertEqual([], errors, errors)
        # 人为把 FACT-001 改成 FROZEN 并去掉 blocking，必须被拒绝。
        fact_001 = next(f for f in output["facts"] if f["fact_id"] == "FACT-001")
        fact_001["freeze_status"] = "FROZEN"
        fact_001["immutable_after_freeze"] = True
        output["blocking_facts"] = [b for b in output["blocking_facts"] if b != "FACT-001"]
        self.assertTrue(any("TRIGGER_CONSISTENCY" in e for e in validate.validate_fact_freeze(output)))


if __name__ == "__main__":
    unittest.main()
