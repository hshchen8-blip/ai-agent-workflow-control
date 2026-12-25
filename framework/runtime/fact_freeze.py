#!/usr/bin/env python3
"""Fact Freeze runtime (Phase 3A) — deterministic orchestrator.

Input bundle (machine truth):
  {
    "contract_version": "1.0.0",
    "episode_id": "...",
    "approved_plan": {...},
    "candidates": [...],
    "fact_set": [...],
    "freshness_assessment": {"assessments": [...]},
    "episode_state": {"state": "PLAN_APPROVED", ...}
  }

The LLM/human produces `fact_set` (which facts to freeze) and `freshness_assessment`
(semantic freshness classification per fact). This runtime only resolves references,
applies the deterministic freshness policy, seals the FactFreeze, validates the
Episode state transition, writes fact_freeze.json + fact_freeze.md, and stops.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from validate_fact_freeze import (
    CONTRACT_VERSION,
    FRAMEWORK_VERSION,
    STATE_FROM,
    STATE_TARGETS,
    STATE_GUARDS,
    build_facts,
    compute_overall_status,
    load_policy,
    read_json,
    render_report,
    validate_assessment,
    validate_candidates,
    validate_evidence_refs,
    validate_fact_freeze,
    validate_fact_set,
    validate_episode_state,
    validate_plan,
    write_utf8,
)


def build_freeze(
    bundle: dict[str, Any],
    policy: dict[str, tuple[str, bool, bool]],
    trigger_policy: dict[str, dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    errors: list[str] = []
    episode_id = bundle.get("episode_id")
    if not isinstance(episode_id, str) or not episode_id.strip():
        return {}, ["BUNDLE_EPISODE_ID: episode_id is required"]

    plan = bundle.get("approved_plan")
    errors.extend(validate_plan(plan, episode_id))
    if not isinstance(plan, dict):
        return {}, errors
    plan_topic_ids = {topic.get("candidate_id") for topic in plan.get("topics", []) if isinstance(topic, dict)}

    errors.extend(validate_episode_state(bundle.get("episode_state")))
    if errors:
        return {}, errors

    candidates, candidate_errors = validate_candidates(bundle.get("candidates"), plan_topic_ids)
    errors.extend(candidate_errors)

    fact_set, fact_errors = validate_fact_set(bundle.get("fact_set"), plan_topic_ids, candidates)
    errors.extend(fact_errors)
    if fact_errors:
        return {}, errors

    errors.extend(validate_evidence_refs(fact_set, candidates, bundle.get("evidence")))
    if errors:
        return {}, errors

    fact_ids = {fact["fact_id"] for fact in fact_set}
    assessment_by_fact, assessment_errors = validate_assessment(bundle.get("freshness_assessment"), fact_ids)
    errors.extend(assessment_errors)
    if assessment_errors:
        return {}, errors

    facts, blocking, warnings, build_errors = build_facts(
        fact_set, assessment_by_fact, policy, trigger_policy
    )
    errors.extend(build_errors)

    overall = compute_overall_status(blocking, facts)
    freeze_id = bundle.get("fact_freeze_id") or f"freeze_{episode_id}"
    plan_ref = plan.get("approved_plan_id")
    checked_at = max((fact["checked_at"] for fact in facts), default=bundle.get("checked_at", ""))

    output = {
        "contract_version": CONTRACT_VERSION,
        "framework_version": FRAMEWORK_VERSION,
        "episode_id": episode_id,
        "fact_freeze_id": freeze_id,
        "revision": bundle.get("revision", 1),
        "approved_plan_ref": plan_ref,
        "checked_at": checked_at,
        "freeze_status": overall,
        "facts": facts,
        "blocking_facts": blocking,
        "warnings": warnings,
        "state_handoff": {
            "from": STATE_FROM,
            "to": STATE_TARGETS[overall],
            "actor": "AGENT",
            "guard": STATE_GUARDS[overall],
            "stop_after_handoff": True,
        },
    }
    errors.extend(validate_fact_freeze(output))
    return output, errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input_bundle", type=Path, help="Fact Freeze input bundle JSON")
    parser.add_argument("--output-dir", type=Path, default=None, help="directory for fact_freeze.json/.md")
    parser.add_argument("--policy", type=Path, default=None, help="optional freshness policy JSON")
    parser.add_argument("--fact-freeze-id", type=str, default=None, help="override fact_freeze_id")
    args = parser.parse_args()

    try:
        bundle = read_json(args.input_bundle)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: JSON_READ: {exc}")
        return 2

    if args.fact_freeze_id:
        bundle["fact_freeze_id"] = args.fact_freeze_id

    policy, trigger_policy, policy_errors = load_policy(args.policy)
    if policy_errors:
        for error in policy_errors:
            print(f"ERROR: {error}")

    output, errors = build_freeze(bundle, policy, trigger_policy)
    for error in errors:
        print(f"ERROR: {error}")
    print(f"SUMMARY: {len(errors)} error(s)")
    if errors:
        return 1

    out_dir = args.output_dir or args.input_bundle.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    freeze_path = out_dir / "fact_freeze.json"
    report_path = out_dir / "fact_freeze.md"
    write_utf8(freeze_path, json.dumps(output, ensure_ascii=False, indent=2) + "\n")
    write_utf8(report_path, render_report(output))
    print(f"FREEZE_STATUS: {output['freeze_status']}")
    print(f"HANDOFF_STATE: {output['state_handoff']['to']}")
    print(f"FACT_FREEZE_JSON: {freeze_path}")
    print(f"FACT_FREEZE_MD: {report_path}")
    print("STOP_AFTER_HANDOFF: YES")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
