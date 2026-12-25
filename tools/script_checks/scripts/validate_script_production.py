#!/usr/bin/env python3
"""script_checks 的 Framework Production Mode 确定性校验器（Phase 3B）。

本模块为 Script Skill 的正式生产模式提供最小 stdlib 校验，分两步：

  1. Production Gate —— 只有 EpisodeState == FACT_FROZEN，且 ApprovedEpisodePlan / FactFreeze
     合法、引用闭环一致、无 blocking_facts 时才 ALLOW_SCRIPTING；
     NEEDS_REVIEW / STALE_FACTS / BLOCKED / 缺失 / 引用不一致一律 SCRIPTING_NOT_ALLOWED。
  2. ScriptPackage 校验 —— upstream 引用闭环、Topic 顺序与 Anchor/Secondary 角色锁定、
     Fact 溯源（Fact Ledger 只能来自 FactFreeze）、Fact 变异检测（新增硬数字/日期、修饰词膨胀）、
     三文本事实一致性、Human Gate 不自动 SCRIPT_APPROVED。

原则：
  - 机器真值 enum（状态名、QC 标签、错误码）保持英文；docstring、报错说明、报告使用中文。
  - 本校验器只做确定性 enforcement；「脚本是否真的改了事实含义」仍是 LLM/Human 语义判断。
    这里的数字/日期/修饰词检查是「确定性 lint 启发式」，不是语义真值判定。

用法：
  python scripts/validate_script_production.py gate --input <production-input.json>
  python scripts/validate_script_production.py gate --plan <plan.json> --freeze <freeze.json> --state <state.json>
  python scripts/validate_script_production.py package --input <production-input.json> --package <script-package.json>
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

CONTRACT_VERSION = "1.0.0"
FRAMEWORK_VERSION = "1.0"

FORMATS = {"SINGLE_FOCUS", "DUAL_TOPIC", "TRIPLE_HIT", "MICRO_ROUNDUP"}
ROLES = {"ANCHOR", "SECONDARY", "QUICK_HIT"}
FREEZE_OK_STATUS = {"FROZEN"}
BLOCKING_STATES = {"NEEDS_REVIEW", "STALE_FACTS", "BLOCKED"}
CRITICALITIES = {"CRITICAL", "SUPPORTING", "CONTEXT"}
SCRIPT_STATUSES = {"draft", "fact_checked", "tts_ready", "production_ready"}
RECOMMENDED_STATUSES = {"draft", "fact_checked", "tts_ready"}

SCRIPT_PACKAGE_KEYS = {
    "contract_version",
    "episode_id",
    "script_package_id",
    "framework_version",
    "mode",
    "approved_plan_ref",
    "fact_freeze_ref",
    "candidate_refs",
    "fact_refs",
    "script_payload_schema",
    "script_payload",
    "created_at",
    "validation",
    "recommended_status",
    "handoff",
}
HANDOFF_KEYS = {"from_state", "to_state", "actor", "requires_human_approval", "stop_after_handoff", "script_package_ref"}

DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
TIME_RE = re.compile(r"(?<!\d)\d{1,2}:\d{2}(?!\d)")
NUM_RE = re.compile(r"(?<![A-Za-z0-9])\d+(?:[.,]\d+)?(?![A-Za-z0-9])")
LATIN_WEAK = re.compile(r"\b(mostly|partially|partly|largely|somewhat|some)\b", re.IGNORECASE)
LATIN_STRONG = re.compile(r"\b(completely|entirely|fully|perfectly|totally|every|all)\b", re.IGNORECASE)
ZH_WEAK = ("大部分", "部分", "基本", "大体", "多数")
ZH_STRONG = ("完全", "彻底", "全部", "所有", "完美")

FACT_QC_BLOCKING = {"FACT_ADDED_WITHOUT_FREEZE", "FACT_INFLATED", "FACT_CONTRADICTED"}


def read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def write_utf8(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def nonempty(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def normalize(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def hard_tokens(text: Any) -> set[str]:
    """提取事实承载型硬 token：日期、时间、独立数字（版本/金额/数量等）。"""
    if not isinstance(text, str):
        return set()
    tokens: set[str] = set()
    tokens.update(DATE_RE.findall(text))
    work = DATE_RE.sub(" ", text)
    times = TIME_RE.findall(work)
    tokens.update(times)
    work = TIME_RE.sub(" ", work)
    tokens.update(NUM_RE.findall(work))
    return tokens


def has_weak_modifier(text: Any) -> bool:
    if not isinstance(text, str):
        return False
    return bool(LATIN_WEAK.search(text)) or any(w in text for w in ZH_WEAK)


def has_strong_modifier(text: Any) -> bool:
    if not isinstance(text, str):
        return False
    return bool(LATIN_STRONG.search(text)) or any(w in text for w in ZH_STRONG)


def validate_plan(plan: Any, episode_id: str) -> list[str]:
    errors: list[str] = []
    if not isinstance(plan, dict):
        return ["PLAN_SHAPE: approved_episode_plan 必须是对象"]
    if plan.get("contract_version") != CONTRACT_VERSION:
        errors.append("PLAN_CONTRACT_VERSION: contract_version 必须为 1.0.0")
    if plan.get("episode_id") != episode_id:
        errors.append("PLAN_EPISODE_ID: approved_episode_plan.episode_id 与输入不一致")
    if not nonempty(plan.get("approved_plan_id")):
        errors.append("PLAN_ID: approved_plan_id 缺失")
    if not nonempty(plan.get("selected_proposal_ref")):
        errors.append("PLAN_PROPOSAL_REF: selected_proposal_ref 缺失")
    if plan.get("format") not in FORMATS:
        errors.append("PLAN_FORMAT: format 非法")
    approval = plan.get("approval")
    if not isinstance(approval, dict) or approval.get("decision") != "APPROVED":
        errors.append("PLAN_APPROVAL: approval.decision 必须为 APPROVED（Human 批准）")
    if not isinstance(approval, dict) or not nonempty(approval.get("approved_by")):
        errors.append("PLAN_APPROVAL_IDENTITY: approval.approved_by 缺失")
    if plan.get("plan_freeze_status") != "FROZEN":
        errors.append("PLAN_FREEZE_STATUS: plan_freeze_status 必须为 FROZEN")

    topics = plan.get("topics")
    if not isinstance(topics, list) or not topics:
        errors.append("PLAN_TOPICS: topics 必须为非空数组")
        topics = []
    seen: set[str] = set()
    roles: list[str] = []
    orders: list[int] = []
    for index, topic in enumerate(topics):
        loc = f"topics[{index}]"
        if not isinstance(topic, dict):
            errors.append(f"PLAN_TOPIC_SHAPE: {loc} 必须是对象")
            continue
        cid = topic.get("candidate_id")
        if not nonempty(cid):
            errors.append(f"PLAN_TOPIC_CANDIDATE: {loc}.candidate_id 缺失")
        elif cid in seen:
            errors.append(f"PLAN_TOPIC_DUPLICATE: {cid} 重复")
        else:
            seen.add(cid)
        role = topic.get("role")
        if role not in ROLES:
            errors.append(f"PLAN_TOPIC_ROLE: {loc}.role 非法")
        else:
            roles.append(role)
        order = topic.get("order")
        if isinstance(order, int) and not isinstance(order, bool) and order >= 1:
            orders.append(order)
        else:
            errors.append(f"PLAN_TOPIC_ORDER: {loc}.order 必须为 >=1 的整数")
    if plan.get("format") == "DUAL_TOPIC" and sorted(roles) != ["ANCHOR", "SECONDARY"]:
        errors.append("PLAN_ROLE_STRUCTURE: DUAL_TOPIC 需要恰好一个 ANCHOR 和一个 SECONDARY")
    if orders and sorted(orders) != list(range(1, len(topics) + 1)):
        errors.append("PLAN_ORDER_SEQUENCE: topics 顺序必须从 1 连续")
    return errors


def freeze_fact_claim(fact: dict) -> str:
    return fact.get("frozen_claim") or fact.get("claim") or ""


def validate_freeze(freeze: Any, episode_id: str) -> list[str]:
    errors: list[str] = []
    if not isinstance(freeze, dict):
        return ["FREEZE_SHAPE: fact_freeze 必须是对象"]
    if freeze.get("contract_version") != CONTRACT_VERSION:
        errors.append("FREEZE_CONTRACT_VERSION: contract_version 必须为 1.0.0")
    if freeze.get("episode_id") != episode_id:
        errors.append("FREEZE_EPISODE_ID: fact_freeze.episode_id 与输入不一致")
    if not nonempty(freeze.get("fact_freeze_id")):
        errors.append("FREEZE_ID: fact_freeze_id 缺失")
    if not nonempty(freeze.get("approved_plan_ref")):
        errors.append("FREEZE_PLAN_REF: approved_plan_ref 缺失")
    if freeze.get("freeze_status") not in FREEZE_OK_STATUS:
        errors.append(f"FREEZE_STATUS: freeze_status 必须为 FROZEN（当前为 {freeze.get('freeze_status')!r}）")
    blocking = freeze.get("blocking_facts")
    if blocking is None:
        blocking = []
    if blocking:
        errors.append("FREEZE_BLOCKING: blocking_facts 非空，禁止进入 Script")

    facts = freeze.get("facts")
    if not isinstance(facts, list) or not facts:
        errors.append("FREEZE_FACTS: facts 必须为非空数组")
        facts = []
    fact_ids: set[str] = set()
    candidate_ids: set[str] = set()
    for index, fact in enumerate(facts):
        loc = f"facts[{index}]"
        if not isinstance(fact, dict):
            errors.append(f"FREEZE_FACT_SHAPE: {loc} 必须是对象")
            continue
        fid = fact.get("fact_id")
        if not nonempty(fid):
            errors.append(f"FREEZE_FACT_ID: {loc}.fact_id 缺失")
        elif fid in fact_ids:
            errors.append(f"FREEZE_FACT_DUPLICATE: {fid} 重复")
        else:
            fact_ids.add(fid)
        cid = fact.get("candidate_id")
        if nonempty(cid):
            candidate_ids.add(cid)
        if not nonempty(freeze_fact_claim(fact)):
            errors.append(f"FREEZE_FACT_CLAIM: {loc} 缺少 frozen_claim/claim")
        if fact.get("freeze_status") != "FROZEN":
            errors.append(f"FREEZE_FACT_STATUS: {loc}.freeze_status 必须为 FROZEN")
        if fact.get("immutable_after_freeze") is not True:
            errors.append(f"FREEZE_FACT_IMMUTABLE: {loc}.immutable_after_freeze 必须为 true")
    return errors


def validate_state(state: Any, episode_id: str) -> list[str]:
    errors: list[str] = []
    if not isinstance(state, dict):
        return ["STATE_SHAPE: episode_state 必须是对象"]
    if state.get("episode_id") != episode_id:
        errors.append("STATE_EPISODE_ID: episode_state.episode_id 与输入不一致")
    current = state.get("state")
    if current == "FACT_FROZEN":
        pass
    elif current in BLOCKING_STATES:
        errors.append(f"STATE_NOT_SCRIPTABLE: 当前状态 {current!r} 禁止进入 Script（需 Human 处理）")
    else:
        errors.append(f"STATE_NOT_SCRIPTABLE: 当前状态 {current!r} 不是 FACT_FROZEN")
    return errors


def cross_checks(plan: dict, freeze: dict, state: dict, episode_id: str) -> list[str]:
    errors: list[str] = []
    if not isinstance(plan, dict) or not isinstance(freeze, dict):
        return errors
    if plan.get("approved_plan_id") != freeze.get("approved_plan_ref"):
        errors.append("CROSS_PLAN_FREEZE_REF: approved_plan_id 与 fact_freeze.approved_plan_ref 不一致")
    plan_topics = {t.get("candidate_id") for t in plan.get("topics", []) if isinstance(t, dict)}
    freeze_candidates = {f.get("candidate_id") for f in freeze.get("facts", []) if isinstance(f, dict)}
    if plan_topics != freeze_candidates:
        errors.append("CROSS_TOPIC_MISMATCH: ApprovedPlan 的 Topic 集合与 FactFreeze 的 fact 候选集合不一致")
    return errors


def gate_checks(plan: Any, freeze: Any, state: Any, episode_id: str) -> tuple[list[str], bool]:
    errors: list[str] = []
    errors.extend(validate_plan(plan, episode_id))
    errors.extend(validate_freeze(freeze, episode_id))
    errors.extend(validate_state(state, episode_id))
    if isinstance(plan, dict) and isinstance(freeze, dict) and isinstance(state, dict):
        errors.extend(cross_checks(plan, freeze, state, episode_id))
    return errors, not errors


def validate_payload_topics(plan: dict, episode: dict) -> list[str]:
    errors: list[str] = []
    if not isinstance(plan, dict) or not isinstance(episode, dict):
        return errors
    plan_topics = [(t.get("candidate_id"), t.get("role")) for t in sorted(plan.get("topics", []), key=lambda x: (x.get("order") if isinstance(x, dict) else 999))]
    ep_topics = [(t.get("id"), t.get("role")) for t in episode.get("topics", []) if isinstance(t, dict)]
    if ep_topics != plan_topics:
        errors.append("TOPIC_COMPOSITION: script_payload 的 topics 顺序/角色与 ApprovedEpisodePlan 不一致（禁止改序/换角/增删）")
    return errors


def validate_fact_traceability(package: dict, plan: dict, freeze: dict) -> tuple[list[str], list[str], list[str]]:
    """校验 Fact 溯源、Fact 变异、三文本一致性。返回 (errors, warnings, fact_qc_labels)。"""
    errors: list[str] = []
    warnings: list[str] = []
    labels: list[str] = []
    freeze_facts = {f.get("fact_id"): f for f in freeze.get("facts", []) if isinstance(f, dict)}
    freeze_evidence = {r for f in freeze.get("facts", []) if isinstance(f, dict) for r in f.get("evidence_refs", [])}
    episode = package.get("script_payload", {}).get("episode", {})

    sources = episode.get("source", {}).get("sources", []) if isinstance(episode.get("source"), dict) else []
    source_ids = {s.get("source_id") for s in sources if isinstance(s, dict)}
    for sid in source_ids:
        if sid not in freeze_evidence:
            errors.append(f"FACT_SOURCE_UNFROZEN: script source_id {sid!r} 不在 FactFreeze 的 evidence_refs 中（新增未冻结来源）")

    script_facts = episode.get("facts", [])
    script_fact_ids: set[str] = set()
    for index, fact in enumerate(script_facts if isinstance(script_facts, list) else []):
        loc = f"episode.facts[{index}]"
        if not isinstance(fact, dict):
            continue
        fid = fact.get("fact_id")
        if not nonempty(fid):
            errors.append(f"FACT_ID_MISSING: {loc}.fact_id 缺失")
            continue
        script_fact_ids.add(fid)
        frozen = freeze_facts.get(fid)
        if frozen is None:
            errors.append(f"FACT_ADDED_WITHOUT_FREEZE: {loc} fact_id {fid!r} 不在 FactFreeze 中（新增事实）")
            labels.append("FACT_ADDED_WITHOUT_FREEZE")
            continue
        if fact.get("source_id") not in frozen.get("evidence_refs", []):
            errors.append(f"FACT_SOURCE_TRACE: {loc}.source_id 未追溯到该冻结事实的 evidence_refs")
        frozen_claim = freeze_fact_claim(frozen)
        script_claim = fact.get("claim", "")
        added = hard_tokens(script_claim) - hard_tokens(frozen_claim)
        if added:
            errors.append(f"FACT_ADDED_WITHOUT_FREEZE: {loc} 引入 Freeze 中不存在的硬数字/日期 {sorted(added)}")
            labels.append("FACT_ADDED_WITHOUT_FREEZE")
        if has_weak_modifier(frozen_claim) and has_strong_modifier(script_claim) and not has_weak_modifier(script_claim):
            errors.append(f"FACT_INFLATED: {loc} 将 frozen 的弱限定（mostly/部分）膨胀为强限定（completely/完全）")
            labels.append("FACT_INFLATED")
        if normalize(script_claim) == normalize(frozen_claim):
            labels.append("FACT_SUPPORTED")
        else:
            labels.append("FACT_PARAPHRASED")

    critical_frozen = {fid for fid, f in freeze_facts.items() if f.get("criticality") == "CRITICAL"}
    missing_critical = critical_frozen - script_fact_ids
    if missing_critical:
        errors.append(f"FACT_OMITTED_CRITICAL: 遗漏 CRITICAL 冻结事实 {sorted(missing_critical)}")

    beat_refs: set[str] = set()
    beats = episode.get("beats", [])
    for index, beat in enumerate(beats if isinstance(beats, list) else []):
        if not isinstance(beat, dict):
            continue
        for ref in beat.get("fact_refs", []):
            if ref in freeze_facts:
                beat_refs.add(ref)
            else:
                errors.append(f"BEAT_FACT_REF_UNFROZEN: beats[{index}].fact_refs 引用未冻结事实 {ref!r}")
    unreferenced_critical = critical_frozen - beat_refs
    if unreferenced_critical:
        warnings.append(f"FACT_CRITICAL_NOT_USED: CRITICAL 冻结事实未进入任何 beat：{sorted(unreferenced_critical)}")

    # 三文本事实一致性
    for index, beat in enumerate(beats if isinstance(beats, list) else []):
        if not isinstance(beat, dict):
            continue
        locales = beat.get("locales", {})
        if not isinstance(locales, dict):
            continue
        for locale, layer in locales.items():
            if not isinstance(layer, dict):
                continue
            tokens = {k: hard_tokens(layer.get(k)) for k in ("Main_text", "voice_text", "subtitle_text")}
            numeric = {k: v for k, v in tokens.items() if v}
            if len(numeric) >= 2:
                values = list(numeric.values())
                if any(v != values[0] for v in values[1:]):
                    errors.append(f"THREE_TEXT_DRIFT: beats[{index}].locales.{locale} 的 Main/voice/subtitle 阿拉伯数字不一致 {numeric}")

    return errors, warnings, labels


def validate_script_package(package: Any, plan: dict, freeze: dict) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(package, dict):
        return ["PACKAGE_SHAPE: script_package 必须是对象"], warnings

    unknown = sorted(set(package) - SCRIPT_PACKAGE_KEYS)
    if unknown:
        errors.append(f"PACKAGE_UNKNOWN_FIELDS: {', '.join(unknown)}")
    missing = sorted(SCRIPT_PACKAGE_KEYS - {"recommended_status", "handoff"} - set(package))
    if missing:
        errors.append(f"PACKAGE_REQUIRED_FIELDS: {', '.join(missing)}")
    if package.get("contract_version") != CONTRACT_VERSION:
        errors.append("PACKAGE_CONTRACT_VERSION: contract_version 必须为 1.0.0")
    if package.get("episode_id") != plan.get("episode_id"):
        errors.append("PACKAGE_EPISODE_ID: script_package.episode_id 与 ApprovedEpisodePlan 不一致")
    if package.get("approved_plan_ref") != plan.get("approved_plan_id"):
        errors.append("PACKAGE_PLAN_REF: approved_plan_ref 与 approved_plan_id 不一致")
    if package.get("fact_freeze_ref") != freeze.get("fact_freeze_id"):
        errors.append("PACKAGE_FREEZE_REF: fact_freeze_ref 与 fact_freeze_id 不一致")

    plan_topics = {t.get("candidate_id") for t in plan.get("topics", []) if isinstance(t, dict)}
    freeze_facts = {f.get("fact_id") for f in freeze.get("facts", []) if isinstance(f, dict)}
    candidate_refs = package.get("candidate_refs")
    fact_refs = package.get("fact_refs")
    if set(candidate_refs or []) != plan_topics:
        errors.append("PACKAGE_CANDIDATE_REFS: candidate_refs 必须与 ApprovedEpisodePlan 的 Topic 集合一致")
    if set(fact_refs or []) != freeze_facts:
        errors.append("PACKAGE_FACT_REFS: fact_refs 必须与 FactFreeze 的 fact 集合一致")

    validation = package.get("validation")
    if not isinstance(validation, dict) or validation.get("schema") != "PASS" or validation.get("reference_closure") != "PASS":
        errors.append("PACKAGE_VALIDATION: validation.schema/reference_closure 必须为 PASS")

    payload = package.get("script_payload")
    if not isinstance(payload, dict) or not isinstance(payload.get("episode"), dict):
        errors.append("PACKAGE_PAYLOAD: script_payload.episode 缺失")
        return errors, warnings
    episode = payload["episode"]
    errors.extend(validate_payload_topics(plan, episode))
    if episode.get("status") == "production_ready":
        warnings.append("PACKAGE_STATUS: script 自标 production_ready 需下游真实 Fact/Asset/TTS/视觉 QC 证据，脚本阶段不应自行宣告")
    trace_errors, trace_warnings, labels = validate_fact_traceability(package, plan, freeze)
    errors.extend(trace_errors)
    warnings.extend(trace_warnings)

    # Human Gate：不得自动 SCRIPT_APPROVED
    recommended = package.get("recommended_status")
    if recommended is not None and recommended not in RECOMMENDED_STATUSES:
        errors.append(f"HUMAN_GATE: recommended_status 不得为 {recommended!r}（脚本不得自动批准）")
    if package.get("human_script_approval") is not None or package.get("approved") is True:
        errors.append("HUMAN_GATE: ScriptPackage 不得携带自动批准证据（human_script_approval / approved）")
    handoff = package.get("handoff")
    if not isinstance(handoff, dict):
        errors.append("HUMAN_GATE: handoff 缺失")
    else:
        if handoff.get("actor") != "HUMAN":
            errors.append("HUMAN_GATE: handoff.actor 必须为 HUMAN（脚本不得自行批准）")
        if handoff.get("requires_human_approval") is not True:
            errors.append("HUMAN_GATE: requires_human_approval 必须为 true")
        if handoff.get("stop_after_handoff") is not True:
            errors.append("HUMAN_GATE: stop_after_handoff 必须为 true")
        if handoff.get("from_state") != "SCRIPTING" or handoff.get("to_state") != "SCRIPT_APPROVED":
            errors.append("HUMAN_GATE: handoff 必须为 SCRIPTING -> SCRIPT_APPROVED（Human 关卡）")
    return errors, warnings


def load_bundle(path: Path) -> dict:
    data = read_json(path)
    if not isinstance(data, dict):
        raise ValueError("输入顶层必须是对象")
    return data


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    gate_p = sub.add_parser("gate", help="运行 Production Gate")
    gate_p.add_argument("--input", type=Path, help="production input bundle JSON")
    gate_p.add_argument("--plan", type=Path, help="ApprovedEpisodePlan JSON")
    gate_p.add_argument("--freeze", type=Path, help="FactFreeze JSON")
    gate_p.add_argument("--state", type=Path, help="EpisodeState JSON")

    package_p = sub.add_parser("package", help="校验 ScriptPackage")
    package_p.add_argument("--input", type=Path, help="production input bundle JSON")
    package_p.add_argument("--plan", type=Path, help="ApprovedEpisodePlan JSON")
    package_p.add_argument("--freeze", type=Path, help="FactFreeze JSON")
    package_p.add_argument("--package", type=Path, required=True, help="ScriptPackage JSON")
    args = parser.parse_args()

    try:
        if args.input is not None:
            bundle = load_bundle(args.input)
            plan = bundle.get("approved_episode_plan", {})
            freeze = bundle.get("fact_freeze", {})
            state = bundle.get("episode_state", {})
            episode_id = bundle.get("episode_id", "")
        else:
            plan = read_json(args.plan)
            freeze = read_json(args.freeze)
            if args.state is not None:
                state = read_json(args.state)
            else:
                state = {"episode_id": plan.get("episode_id", ""), "state": "FACT_FROZEN"}
            episode_id = plan.get("episode_id", "")
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: JSON_READ: {exc}")
        return 2

    if args.command == "gate":
        errors, allowed = gate_checks(plan, freeze, state, episode_id)
        for error in errors:
            print(f"ERROR: {error}")
        print(f"GATE_RESULT: {'ALLOW_SCRIPTING' if allowed else 'SCRIPTING_NOT_ALLOWED'}")
        print(f"SUMMARY: {len(errors)} error(s)")
        if not allowed:
            print("STOP_AFTER_HANDOFF: YES")
        return 0 if allowed else 1

    errors, allowed = gate_checks(plan, freeze, state, episode_id)
    if not allowed:
        for error in errors:
            print(f"ERROR: {error}")
        print("GATE_RESULT: SCRIPTING_NOT_ALLOWED")
        print("SUMMARY: gate 未通过，禁止校验/生成 ScriptPackage")
        print("STOP_AFTER_HANDOFF: YES")
        return 1

    package = read_json(args.package)
    perrors, pwarnings = validate_script_package(package, plan, freeze)
    for error in perrors:
        print(f"ERROR: {error}")
    for warning in pwarnings:
        print(f"WARNING: {warning}")
    print(f"SUMMARY: {len(perrors)} error(s), {len(pwarnings)} warning(s)")
    if perrors:
        return 1
    print("HANDOFF_STATE: SCRIPTING -> SCRIPT_APPROVED (HUMAN)")
    print("HUMAN_APPROVAL_REQUIRED: YES")
    print("STOP_AFTER_HANDOFF: YES")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
