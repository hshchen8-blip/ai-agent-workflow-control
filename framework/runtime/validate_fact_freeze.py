#!/usr/bin/env python3
"""Deterministic validation for the Fact Freeze runtime (Phase 3A).

Responsibilities (Python = deterministic):
  - ApprovedEpisodePlan authority checks (approval record, plan_freeze_status).
  - Candidate / evidence / fact reference closure.
  - Freshness classification -> materiality derivation.
  - Freshness policy application (per-fact and overall freeze status).
  - FactFreeze output validation and Episode state transition checks.

Semantic judgment (which freshness_status to assign, what frozen_claim wording to
use, whether a change is MINOR_UPDATE vs MATERIAL_CHANGE) belongs to the LLM/human
and arrives here as the freshness_assessment input. This module never performs that
judgment and never mutates upstream artifacts.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

CONTRACT_VERSION = "1.0.0"
FRAMEWORK_VERSION = "1.0"

FRESHNESS_STATUSES = {
    "UNCHANGED",
    "CONFIRMED_NEWER",
    "MINOR_UPDATE",
    "MATERIAL_CHANGE",
    "UNVERIFIABLE",
    "SOURCE_UNAVAILABLE",
    "CONFLICT",
}
CRITICALITIES = {"CRITICAL", "SUPPORTING", "CONTEXT"}
FREEZE_STATUSES = {"FROZEN", "STALE", "BLOCKED", "NEEDS_REVIEW"}
FACT_FREEZE_STATUSES = {"FROZEN", "STALE", "UNVERIFIED", "BLOCKED", "NEEDS_REVIEW"}
SOURCE_STATUSES = {
    "AVAILABLE",
    "SOURCE_UNAVAILABLE",
    "FETCH_FAILED",
    "CONFLICT",
    "NOT_CHECKED",
}
ROLES = {"ANCHOR", "SECONDARY", "QUICK_HIT"}
TRIGGER_STATUSES = {
    "TRIGGER_INTACT",
    "TRIGGER_REFINED",
    "TRIGGER_INVALIDATED",
    "TRIGGER_UNVERIFIABLE",
}

# Episode state machine truth (mirrors contracts/episode-state-machine.json).
STATE_FROM = "PLAN_APPROVED"
STATE_TARGETS = {
    "FROZEN": "FACT_FROZEN",
    "STALE": "STALE_FACTS",
    "BLOCKED": "BLOCKED",
    "NEEDS_REVIEW": "NEEDS_REVIEW",
}
STATE_GUARDS = {
    "FROZEN": "freshness_current_and_fact_freeze_valid",
    "STALE": "material_fact_change_detected",
    "BLOCKED": "deterministic_blocker_recorded",
    "NEEDS_REVIEW": "human_judgment_required",
}


def read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def write_utf8(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def nonempty_string(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def default_policy() -> dict[str, tuple[str, bool, bool]]:
    """Return the built-in freshness policy (same semantics as freshness_policy.json)."""
    return {
        "UNCHANGED": ("FROZEN", False, False),
        "CONFIRMED_NEWER": ("FROZEN", False, False),
        "MINOR_UPDATE": ("FROZEN", False, False),
        "MATERIAL_CHANGE": ("STALE", True, True),
        "UNVERIFIABLE": ("UNVERIFIED", False, False),
        "SOURCE_UNAVAILABLE": ("UNVERIFIED", False, False),
        "CONFLICT": ("NEEDS_REVIEW", False, True),
    }


def default_trigger_policy() -> dict[str, dict[str, Any]]:
    """Return the built-in Trigger Integrity policy (same semantics as the
    trigger_status_rules section in freshness_policy.json).

    Trigger Integrity is a separate axis from Fact Truth: a fact can still be true
    while the current-event trigger that justified the candidate is no longer valid.
    The policy is deliberately minimal and deterministic; the semantic judgment of
    which trigger_status / trigger_materiality applies is LLM/human, never Python.
    """
    return {
        "TRIGGER_INTACT": {
            "mode": "INHERIT",
            "blocking": False,
        },
        "TRIGGER_REFINED": {
            "mode": "INHERIT",
            "blocking": False,
        },
        "TRIGGER_INVALIDATED": {
            "mode": "FORCE_NEEDS_REVIEW",
            "blocking": True,
        },
        "TRIGGER_UNVERIFIABLE": {
            "mode": "CRITICALITY_GATED",
            "blocking": False,
        },
    }


def resolve_trigger_outcome(
    item: dict[str, Any],
    criticality: str,
    trigger_policy: dict[str, dict[str, Any]],
) -> tuple[str | None, bool, str | None]:
    """Derive the deterministic Trigger Integrity consequence for one assessment.

    Returns ``(forced_freeze_status, force_blocking, warning)``. A
    ``forced_freeze_status`` of ``None`` means the freshness-derived status is kept.
    This never rewrites the trigger or the claim; it only maps a classified
    ``trigger_status`` (an LLM/human judgment) to its deterministic state consequence.
    """
    trigger_status = item.get("trigger_status")
    if trigger_status is None:
        return None, False, None
    fact_id = item.get("fact_id", "?")
    trigger_materiality = bool(item.get("trigger_materiality", False))
    rule = trigger_policy.get(trigger_status, {})
    mode = rule.get("mode", "INHERIT")
    if mode == "INHERIT":
        return None, False, None
    if mode == "FORCE_NEEDS_REVIEW":
        if trigger_materiality:
            return "STALE", True, (
                f"{fact_id}: TRIGGER_INVALIDATED with trigger_materiality=true; the "
                "episode depends on the now-invalid current-event framing, so this is a "
                "material editorial change and must enter STALE_FACTS for human review."
            )
        return "NEEDS_REVIEW", True, (
            f"{fact_id}: TRIGGER_INVALIDATED; the fact may still be true but the "
            "current-event trigger is not, so automatic freeze is forbidden. "
            "Human editorial re-approval is required before any evergreen reframing."
        )
    if mode == "CRITICALITY_GATED":
        if criticality == "CRITICAL":
            return "BLOCKED", True, (
                f"{fact_id}: TRIGGER_UNVERIFIABLE for a CRITICAL fact; freeze is "
                "blocked until the trigger is verified or routed to human review."
            )
        return None, False, (
            f"{fact_id}: TRIGGER_UNVERIFIABLE for a non-critical fact; "
            "freeze continues with warning."
        )
    return None, False, None


def validate_plan(plan: Any, episode_id: str) -> list[str]:
    errors: list[str] = []
    if not isinstance(plan, dict):
        return ["PLAN_SHAPE: approved_plan must be an object"]
    if plan.get("contract_version") != CONTRACT_VERSION:
        errors.append("PLAN_CONTRACT_VERSION: approved_plan.contract_version must be 1.0.0")
    if not nonempty_string(plan.get("episode_id")):
        errors.append("PLAN_EPISODE_ID: approved_plan.episode_id is required")
    elif plan["episode_id"] != episode_id:
        errors.append("PLAN_EPISODE_ID_MISMATCH: approved_plan.episode_id differs from bundle")
    if not nonempty_string(plan.get("approved_plan_id")):
        errors.append("PLAN_ID: approved_plan.approved_plan_id is required")
    if not nonempty_string(plan.get("selected_proposal_ref")):
        errors.append("PLAN_PROPOSAL_REF: selected_proposal_ref is required")
    if plan.get("plan_freeze_status") != "FROZEN":
        errors.append("PLAN_FREEZE_STATUS: plan_freeze_status must be FROZEN before Fact Freeze")

    approval = plan.get("approval")
    if not isinstance(approval, dict):
        errors.append("PLAN_APPROVAL_SHAPE: approval must be an object")
    else:
        if approval.get("decision") != "APPROVED":
            errors.append("PLAN_APPROVAL_DECISION: approval.decision must be APPROVED")
        if not nonempty_string(approval.get("approved_by")):
            errors.append("PLAN_APPROVAL_BY: approval.approved_by is required")
        if not nonempty_string(approval.get("approved_at")):
            errors.append("PLAN_APPROVAL_AT: approval.approved_at is required")

    topics = plan.get("topics")
    if not isinstance(topics, list) or not topics:
        errors.append("PLAN_TOPICS: approved_plan.topics must be a non-empty array")
        topics = []
    seen: set[str] = set()
    for index, topic in enumerate(topics):
        loc = f"approved_plan.topics[{index}]"
        if not isinstance(topic, dict):
            errors.append(f"PLAN_TOPIC_SHAPE: {loc} must be an object")
            continue
        candidate_id = topic.get("candidate_id")
        if not nonempty_string(candidate_id):
            errors.append(f"PLAN_TOPIC_CANDIDATE: {loc}.candidate_id is required")
        elif candidate_id in seen:
            errors.append(f"PLAN_TOPIC_DUPLICATE: {loc} repeats {candidate_id}")
        else:
            seen.add(candidate_id)
        if topic.get("role") not in ROLES:
            errors.append(f"PLAN_TOPIC_ROLE: {loc}.role is invalid")
        order = topic.get("order")
        if not isinstance(order, int) or isinstance(order, bool) or order < 1:
            errors.append(f"PLAN_TOPIC_ORDER: {loc}.order must be a positive integer")
    return errors


def validate_episode_state(episode_state: Any) -> list[str]:
    """The runtime must consume the current Episode state and only proceed from the
    single legal Fact Freeze entry point (PLAN_APPROVED). Any other state is a
    deterministic state mismatch and must fail, never be silently ignored."""
    errors: list[str] = []
    if not isinstance(episode_state, dict):
        return ["EPISODE_STATE_SHAPE: episode_state must be an object"]
    state = episode_state.get("state")
    if not nonempty_string(state):
        return ["EPISODE_STATE_VALUE: episode_state.state is required"]
    if state != STATE_FROM:
        errors.append(
            f"EPISODE_STATE_MISMATCH: episode_state.state must be {STATE_FROM}, got {state}"
        )
    return errors


def validate_candidates(candidates: Any, plan_topic_ids: set[str]) -> tuple[dict[str, Any], list[str]]:
    errors: list[str] = []
    by_id: dict[str, Any] = {}
    if not isinstance(candidates, list):
        return by_id, ["CANDIDATES_SHAPE: candidates must be an array"]
    seen: set[str] = set()
    for index, candidate in enumerate(candidates):
        loc = f"candidates[{index}]"
        if not isinstance(candidate, dict):
            errors.append(f"CANDIDATE_SHAPE: {loc} must be an object")
            continue
        candidate_id = candidate.get("candidate_id")
        if not nonempty_string(candidate_id):
            errors.append(f"CANDIDATE_ID: {loc}.candidate_id is required")
            continue
        if candidate_id in seen:
            errors.append(f"CANDIDATE_ID_DUPLICATE: {candidate_id}")
            continue
        seen.add(candidate_id)
        by_id[candidate_id] = candidate
    for topic_id in plan_topic_ids:
        if topic_id not in by_id:
            errors.append(f"CANDIDATE_REF_UNKNOWN: plan references missing candidate {topic_id}")
    return by_id, errors


def known_evidence_ids(candidates: dict[str, Any]) -> set[str]:
    """Collect producer-owned evidence IDs visible on the approved candidates."""
    ids: set[str] = set()
    for candidate in candidates.values():
        for ref in candidate.get("source_evidence_refs", []) or []:
            if nonempty_string(ref):
                ids.add(ref)
        trigger = candidate.get("current_trigger")
        if isinstance(trigger, dict):
            hit_id = trigger.get("hit_id")
            if nonempty_string(hit_id):
                ids.add(hit_id)
        for ref in candidate.get("event_cluster_refs", []) or []:
            if nonempty_string(ref):
                ids.add(ref)
    return ids


def validate_evidence_refs(
    fact_set: list[dict[str, Any]],
    candidates: dict[str, Any],
    extra_evidence: Any,
) -> list[str]:
    """Every fact evidence ref must resolve to a producer-owned evidence ID or an
    explicit evidence entry supplied in the bundle."""
    errors: list[str] = []
    known = known_evidence_ids(candidates)
    if isinstance(extra_evidence, list):
        for item in extra_evidence:
            if isinstance(item, dict) and nonempty_string(item.get("evidence_id")):
                known.add(item["evidence_id"])
    for fact in fact_set:
        for ref in fact.get("evidence_refs", []):
            if nonempty_string(ref) and ref not in known:
                errors.append(
                    f"EVIDENCE_REF_UNKNOWN: fact {fact.get('fact_id')} references unknown evidence {ref}"
                )
    return errors


def validate_fact_set(
    fact_set: Any,
    plan_topic_ids: set[str],
    candidates: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[str]]:
    errors: list[str] = []
    facts: list[dict[str, Any]] = []
    if not isinstance(fact_set, list) or not fact_set:
        return facts, ["FACT_SET_SHAPE: fact_set must be a non-empty array"]
    seen: set[str] = set()
    for index, fact in enumerate(fact_set):
        loc = f"fact_set[{index}]"
        if not isinstance(fact, dict):
            errors.append(f"FACT_SHAPE: {loc} must be an object")
            continue
        fact_id = fact.get("fact_id")
        if not nonempty_string(fact_id):
            errors.append(f"FACT_ID: {loc}.fact_id is required")
            continue
        if fact_id in seen:
            errors.append(f"FACT_ID_DUPLICATE: {fact_id}")
            continue
        seen.add(fact_id)
        candidate_id = fact.get("candidate_id")
        if not nonempty_string(candidate_id):
            errors.append(f"FACT_CANDIDATE: {loc}.candidate_id is required")
        elif candidate_id not in plan_topic_ids:
            errors.append(f"FACT_CANDIDATE_NOT_IN_PLAN: {loc} references {candidate_id} outside approved plan")
        elif candidate_id not in candidates:
            errors.append(f"FACT_CANDIDATE_UNKNOWN: {loc} references missing candidate {candidate_id}")
        if fact.get("criticality") not in CRITICALITIES:
            errors.append(f"FACT_CRITICALITY: {loc}.criticality must be CRITICAL/SUPPORTING/CONTEXT")
        if not nonempty_string(fact.get("candidate_claim")):
            errors.append(f"FACT_CANDIDATE_CLAIM: {loc}.candidate_claim is required")
        evidence_refs = fact.get("evidence_refs")
        if not isinstance(evidence_refs, list) or not evidence_refs or any(not nonempty_string(ref) for ref in evidence_refs):
            errors.append(f"FACT_EVIDENCE_REFS: {loc}.evidence_refs must be a non-empty string array")
        facts.append(fact)
    return facts, errors


def validate_assessment(assessment: Any, fact_ids: set[str]) -> tuple[dict[str, dict[str, Any]], list[str]]:
    errors: list[str] = []
    by_fact: dict[str, dict[str, Any]] = {}
    if not isinstance(assessment, dict):
        return by_fact, ["ASSESSMENT_SHAPE: freshness_assessment must be an object"]
    assessments = assessment.get("assessments")
    if not isinstance(assessments, list) or not assessments:
        return by_fact, ["ASSESSMENT_ITEMS: freshness_assessment.assessments must be a non-empty array"]
    seen: set[str] = set()
    for index, item in enumerate(assessments):
        loc = f"assessments[{index}]"
        if not isinstance(item, dict):
            errors.append(f"ASSESSMENT_ITEM_SHAPE: {loc} must be an object")
            continue
        fact_id = item.get("fact_id")
        if not nonempty_string(fact_id):
            errors.append(f"ASSESSMENT_FACT_ID: {loc}.fact_id is required")
            continue
        if fact_id in seen:
            errors.append(f"ASSESSMENT_FACT_DUPLICATE: {fact_id}")
            continue
        seen.add(fact_id)
        if fact_id not in fact_ids:
            errors.append(f"ASSESSMENT_FACT_UNKNOWN: {loc} references missing fact {fact_id}")
        if item.get("freshness_status") not in FRESHNESS_STATUSES:
            errors.append(f"ASSESSMENT_STATUS: {loc}.freshness_status is invalid")
        if not nonempty_string(item.get("frozen_claim")):
            errors.append(f"ASSESSMENT_FROZEN_CLAIM: {loc}.frozen_claim is required")
        if item.get("source_status") not in SOURCE_STATUSES:
            errors.append(f"ASSESSMENT_SOURCE_STATUS: {loc}.source_status is invalid")
        if not nonempty_string(item.get("checked_at")):
            errors.append(f"ASSESSMENT_CHECKED_AT: {loc}.checked_at is required")
        trigger_status = item.get("trigger_status")
        if trigger_status is not None and trigger_status not in TRIGGER_STATUSES:
            errors.append(
                f"ASSESSMENT_TRIGGER_STATUS: {loc}.trigger_status must be one of "
                f"{sorted(TRIGGER_STATUSES)}"
            )
        trigger_materiality = item.get("trigger_materiality")
        if trigger_materiality is not None and not isinstance(trigger_materiality, bool):
            errors.append(f"ASSESSMENT_TRIGGER_MATERIALITY: {loc}.trigger_materiality must be boolean")
        trigger_evidence_refs = item.get("trigger_evidence_refs")
        if trigger_evidence_refs is not None:
            if (
                not isinstance(trigger_evidence_refs, list)
                or any(not nonempty_string(ref) for ref in trigger_evidence_refs)
            ):
                errors.append(
                    f"ASSESSMENT_TRIGGER_EVIDENCE_REFS: {loc}.trigger_evidence_refs must be a string array"
                )
        by_fact[fact_id] = item
    missing = fact_ids - set(by_fact)
    if missing:
        errors.append(f"ASSESSMENT_INCOMPLETE: missing assessment for facts {sorted(missing)}")
    return by_fact, errors


def build_facts(
    fact_set: list[dict[str, Any]],
    assessment_by_fact: dict[str, dict[str, Any]],
    policy: dict[str, tuple[str, bool, bool]],
    trigger_policy: dict[str, dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[str], list[str], list[str]]:
    """Merge fact_set + assessment and apply deterministic policy.

    Returns (facts, blocking_facts, warnings, errors). Semantic materiality is already
    encoded in each assessment's freshness_status; this function derives the
    material_change boolean and per-fact freeze_status deterministically.
    """
    if trigger_policy is None:
        trigger_policy = default_trigger_policy()
    facts: list[dict[str, Any]] = []
    blocking: list[str] = []
    warnings: list[str] = []
    errors: list[str] = []
    for fact in fact_set:
        fact_id = fact["fact_id"]
        item = assessment_by_fact[fact_id]
        freshness = item["freshness_status"]
        per_fact_status, material_change, _blocking_by_status = policy[freshness]

        criticality = fact["criticality"]
        if freshness == "MATERIAL_CHANGE":
            blocking.append(fact_id)
            warnings.append(
                f"{fact_id}: MATERIAL_CHANGE detected; candidate_claim vs frozen_claim differ materially "
                "and the approved plan cannot be frozen without human re-selection."
            )
        elif freshness == "CONFLICT":
            blocking.append(fact_id)
        elif freshness in {"UNVERIFIABLE", "SOURCE_UNAVAILABLE"}:
            if criticality == "CRITICAL":
                blocking.append(fact_id)
                per_fact_status = "BLOCKED"
            else:
                warnings.append(
                    f"{fact_id}: {freshness} for non-critical fact; freeze continues with warning."
                )

        trigger_status = item.get("trigger_status")
        forced_status, force_blocking, trigger_warning = resolve_trigger_outcome(
            item, criticality, trigger_policy
        )
        if trigger_warning:
            warnings.append(trigger_warning)
        if forced_status is not None:
            per_fact_status = forced_status
        if force_blocking:
            blocking.append(fact_id)

        fact_out = {
            "fact_id": fact_id,
            "candidate_id": fact["candidate_id"],
            "criticality": criticality,
            "candidate_claim": fact["candidate_claim"],
            "frozen_claim": item["frozen_claim"],
            "freshness_status": freshness,
            "material_change": material_change,
            "evidence_refs": list(fact["evidence_refs"]),
            "source_status": item.get("source_status", "NOT_CHECKED"),
            "checked_at": item["checked_at"],
            "freeze_status": per_fact_status,
            "immutable_after_freeze": per_fact_status == "FROZEN",
        }
        if fact.get("entity_ref"):
            fact_out["entity_ref"] = fact["entity_ref"]
        if trigger_status is not None:
            fact_out["trigger_status"] = trigger_status
        if item.get("trigger_materiality") is not None:
            fact_out["trigger_materiality"] = item["trigger_materiality"]
        if item.get("trigger_evidence_refs"):
            fact_out["trigger_evidence_refs"] = list(item["trigger_evidence_refs"])
        if item.get("trigger_reasoning_summary"):
            fact_out["trigger_reasoning_summary"] = item["trigger_reasoning_summary"]
        if item.get("primary_evidence_ref"):
            fact_out["primary_evidence_ref"] = item["primary_evidence_ref"]
        if item.get("notes"):
            fact_out["notes"] = item["notes"]
        facts.append(fact_out)
    return facts, blocking, warnings, errors


def compute_overall_status(blocking_facts: list[str], facts: list[dict[str, Any]]) -> str:
    """Determine the overall freeze_status from the set of blocking facts."""
    if not blocking_facts:
        return "FROZEN"
    by_id = {fact["fact_id"]: fact for fact in facts}
    per_fact_statuses = {
        by_id[fact_id]["freeze_status"] for fact_id in blocking_facts if fact_id in by_id
    }
    if "STALE" in per_fact_statuses:
        return "STALE"
    if "NEEDS_REVIEW" in per_fact_statuses:
        return "NEEDS_REVIEW"
    return "BLOCKED"


def validate_fact_freeze(output: Any) -> list[str]:
    """Validate an already-built FactFreeze output object."""
    errors: list[str] = []
    if not isinstance(output, dict):
        return ["OUTPUT_SHAPE: top level must be an object"]
    if output.get("contract_version") != CONTRACT_VERSION:
        errors.append("OUTPUT_CONTRACT_VERSION: contract_version must be 1.0.0")
    if output.get("framework_version") != FRAMEWORK_VERSION:
        errors.append("OUTPUT_FRAMEWORK_VERSION: framework_version must be 1.0")
    if not nonempty_string(output.get("episode_id")):
        errors.append("OUTPUT_EPISODE_ID: episode_id is required")
    if not nonempty_string(output.get("fact_freeze_id")):
        errors.append("OUTPUT_FREEZE_ID: fact_freeze_id is required")
    if not nonempty_string(output.get("approved_plan_ref")):
        errors.append("OUTPUT_PLAN_REF: approved_plan_ref is required")
    if not nonempty_string(output.get("checked_at")):
        errors.append("OUTPUT_CHECKED_AT: checked_at is required")
    if output.get("freeze_status") not in FREEZE_STATUSES:
        errors.append("OUTPUT_FREEZE_STATUS: freeze_status is invalid")

    facts = output.get("facts")
    if not isinstance(facts, list) or not facts:
        errors.append("OUTPUT_FACTS: facts must be a non-empty array")
        facts = []
    fact_ids: set[str] = set()
    for index, fact in enumerate(facts):
        loc = f"facts[{index}]"
        if not isinstance(fact, dict):
            errors.append(f"FACT_SHAPE: {loc} must be an object")
            continue
        fact_id = fact.get("fact_id")
        if not nonempty_string(fact_id):
            errors.append(f"FACT_ID: {loc}.fact_id is required")
        elif fact_id in fact_ids:
            errors.append(f"FACT_ID_DUPLICATE: {fact_id}")
        else:
            fact_ids.add(fact_id)
        if fact.get("criticality") not in CRITICALITIES:
            errors.append(f"FACT_CRITICALITY: {loc}.criticality is invalid")
        if fact.get("freshness_status") not in FRESHNESS_STATUSES:
            errors.append(f"FACT_FRESHNESS: {loc}.freshness_status is invalid")
        if fact.get("freeze_status") not in FACT_FREEZE_STATUSES:
            errors.append(f"FACT_FREEZE_STATUS: {loc}.freeze_status is invalid")
        if not isinstance(fact.get("material_change"), bool):
            errors.append(f"FACT_MATERIAL_CHANGE: {loc}.material_change must be boolean")
        material_change = fact.get("material_change", False)
        freshness = fact.get("freshness_status")
        if freshness == "MATERIAL_CHANGE" and material_change is not True:
            errors.append(f"FACT_MATERIAL_CHANGE_MISMATCH: {loc} MATERIAL_CHANGE requires material_change=true")
        if freshness != "MATERIAL_CHANGE" and material_change is not False:
            errors.append(f"FACT_MATERIAL_CHANGE_MISMATCH: {loc} non-MATERIAL_CHANGE requires material_change=false")
        if material_change and fact.get("freeze_status") in {"FROZEN", "UNVERIFIED"}:
            errors.append(f"FACT_FREEZE_CONSISTENCY: {loc} material_change=true cannot be FROZEN")
        if fact.get("freeze_status") == "FROZEN" and fact.get("immutable_after_freeze") is not True:
            errors.append(f"FACT_IMMUTABLE: {loc} FROZEN fact requires immutable_after_freeze=true")
        if fact.get("freeze_status") != "FROZEN" and fact.get("immutable_after_freeze") is not False:
            errors.append(f"FACT_IMMUTABLE: {loc} non-FROZEN fact requires immutable_after_freeze=false")
        if not isinstance(fact.get("evidence_refs"), list) or not fact.get("evidence_refs"):
            errors.append(f"FACT_EVIDENCE_REFS: {loc}.evidence_refs must be non-empty array")
        if not nonempty_string(fact.get("candidate_claim")):
            errors.append(f"FACT_CANDIDATE_CLAIM: {loc}.candidate_claim is required")
        if not nonempty_string(fact.get("frozen_claim")):
            errors.append(f"FACT_FROZEN_CLAIM: {loc}.frozen_claim is required")
        trigger_status = fact.get("trigger_status")
        if trigger_status is not None and trigger_status not in TRIGGER_STATUSES:
            errors.append(f"FACT_TRIGGER_STATUS: {loc}.trigger_status is invalid")
        trigger_materiality = fact.get("trigger_materiality")
        if trigger_materiality is not None and not isinstance(trigger_materiality, bool):
            errors.append(f"FACT_TRIGGER_MATERIALITY: {loc}.trigger_materiality must be boolean")
        if trigger_status == "TRIGGER_INVALIDATED" and trigger_materiality is True:
            if fact.get("freeze_status") not in {"STALE", "NEEDS_REVIEW"}:
                errors.append(
                    f"FACT_TRIGGER_CONSISTENCY: {loc} TRIGGER_INVALIDATED with "
                    "trigger_materiality=true requires freeze_status=STALE or NEEDS_REVIEW"
                )
        elif trigger_status == "TRIGGER_INVALIDATED" and fact.get("freeze_status") != "NEEDS_REVIEW":
            errors.append(
                f"FACT_TRIGGER_CONSISTENCY: {loc} TRIGGER_INVALIDATED requires freeze_status=NEEDS_REVIEW"
            )
        if trigger_status == "TRIGGER_UNVERIFIABLE" and trigger_materiality is False:
            if fact.get("freeze_status") == "FROZEN":
                errors.append(
                    f"FACT_TRIGGER_CONSISTENCY: {loc} TRIGGER_UNVERIFIABLE CRITICAL must not be FROZEN"
                )

    blocking = output.get("blocking_facts")
    if not isinstance(blocking, list):
        errors.append("OUTPUT_BLOCKING: blocking_facts must be an array")
        blocking = []
    elif any(fact_id not in fact_ids for fact_id in blocking):
        errors.append("OUTPUT_BLOCKING_REF: blocking_facts references unknown fact")

    overall = output.get("freeze_status")
    material_present = any(fact.get("freshness_status") == "MATERIAL_CHANGE" for fact in facts)
    trigger_material_present = any(
        fact.get("trigger_status") == "TRIGGER_INVALIDATED"
        and fact.get("trigger_materiality") is True
        for fact in facts
    )
    stale_justified = material_present or trigger_material_present
    if overall == "STALE" and not stale_justified:
        errors.append(
            "OUTPUT_STATUS_CONSISTENCY: freeze_status=STALE requires a MATERIAL_CHANGE "
            "fact or a TRIGGER_INVALIDATED fact with trigger_materiality=true"
        )
    if material_present and overall != "STALE":
        errors.append("OUTPUT_STATUS_CONSISTENCY: MATERIAL_CHANGE fact requires freeze_status=STALE")
    if trigger_material_present and overall != "STALE":
        errors.append(
            "OUTPUT_STATUS_CONSISTENCY: TRIGGER_INVALIDATED with trigger_materiality=true "
            "requires freeze_status=STALE"
        )

    handoff = output.get("state_handoff")
    if not isinstance(handoff, dict):
        errors.append("OUTPUT_HANDOFF: state_handoff must be an object")
    else:
        if handoff.get("from") != STATE_FROM:
            errors.append(f"OUTPUT_HANDOFF_FROM: state_handoff.from must be {STATE_FROM}")
        expected_to = STATE_TARGETS.get(overall)
        if expected_to and handoff.get("to") != expected_to:
            errors.append(f"OUTPUT_HANDOFF_TO: freeze_status={overall} requires state_handoff.to={expected_to}")
        if handoff.get("to") == "SCRIPTING":
            errors.append("OUTPUT_HANDOFF_SCRIPTING: Fact Freeze must not enter SCRIPTING")
        if handoff.get("actor") != "AGENT":
            errors.append("OUTPUT_HANDOFF_ACTOR: state_handoff.actor must be AGENT")
        expected_guard = STATE_GUARDS.get(overall)
        if expected_guard and handoff.get("guard") != expected_guard:
            errors.append(f"OUTPUT_HANDOFF_GUARD: freeze_status={overall} requires guard={expected_guard}")
        if handoff.get("stop_after_handoff") is not True:
            errors.append("OUTPUT_HANDOFF_STOP: stop_after_handoff must be true")
    return errors


def render_report(output: dict[str, Any]) -> str:
    lines = [
        "# Fact Freeze Report",
        "",
        f"- Episode: `{output['episode_id']}`",
        f"- Fact Freeze: `{output['fact_freeze_id']}` (revision {output['revision']})",
        f"- Approved Plan: `{output['approved_plan_ref']}`",
        f"- Checked at: `{output['checked_at']}`",
        f"- Freeze status: `{output['freeze_status']}`",
        f"- Next state: `{output['state_handoff']['to']}`",
        f"- Stop after handoff: **{output['state_handoff']['stop_after_handoff']}**",
        "",
        "## Facts checked",
        "",
    ]
    for fact in output["facts"]:
        lines.append(
            f"- `{fact['fact_id']}` ({fact['criticality']}, candidate `{fact['candidate_id']}`): "
            f"freshness=`{fact['freshness_status']}`, freeze=`{fact['freeze_status']}`, "
            f"material_change={str(fact['material_change']).lower()}"
        )
        if fact.get("trigger_status"):
            lines.append(
                f"  - Trigger integrity: `{fact['trigger_status']}` "
                f"(materiality={str(fact.get('trigger_materiality', False)).lower()})"
            )
        lines.append(f"  - Candidate claim: {fact['candidate_claim']}")
        lines.append(f"  - Frozen claim: {fact['frozen_claim']}")
    lines.extend(["", "## Blocking facts", ""])
    if output["blocking_facts"]:
        for fact_id in output["blocking_facts"]:
            lines.append(f"- `{fact_id}`")
    else:
        lines.append("- None")
    lines.extend(["", "## Warnings", ""])
    if output["warnings"]:
        for warning in output["warnings"]:
            lines.append(f"- {warning}")
    else:
        lines.append("- None")
    lines.extend(
        [
            "",
            "## Handoff",
            "",
            "Fact Freeze stops after this handoff. It never reselects topics, never mutates the "
            "ApprovedEpisodePlan, never rewrites candidate claims, and never enters SCRIPTING.",
            "",
        ]
    )
    return "\n".join(lines)


def load_policy(
    policy_path: Path | None,
) -> tuple[dict[str, tuple[str, bool, bool]], dict[str, dict[str, Any]], list[str]]:
    errors: list[str] = []
    if policy_path is None:
        return default_policy(), default_trigger_policy(), errors
    try:
        raw = read_json(policy_path)
    except (OSError, json.JSONDecodeError) as exc:
        return default_policy(), default_trigger_policy(), [f"POLICY_READ: {exc}"]
    rules = raw.get("freshness_status_rules", {})
    policy: dict[str, tuple[str, bool, bool]] = {}
    for status in FRESHNESS_STATUSES:
        rule = rules.get(status)
        if not isinstance(rule, dict):
            errors.append(f"POLICY_MISSING_RULE: no freshness rule for {status}")
            continue
        freeze_status = rule.get("per_fact_freeze_status")
        material_change = bool(rule.get("material_change", False))
        blocking = status in {"MATERIAL_CHANGE", "CONFLICT"}
        policy[status] = (freeze_status, material_change, blocking)

    trigger_rules = raw.get("trigger_status_rules", {})
    trigger_policy = default_trigger_policy()
    for trigger_status, rule in trigger_rules.items():
        if trigger_status not in TRIGGER_STATUSES:
            errors.append(f"POLICY_UNKNOWN_TRIGGER_RULE: unknown trigger_status {trigger_status}")
            continue
        if not isinstance(rule, dict):
            errors.append(f"POLICY_TRIGGER_RULE_SHAPE: {trigger_status} rule must be an object")
            continue
        mode = rule.get("mode")
        if mode not in {"INHERIT", "FORCE_NEEDS_REVIEW", "CRITICALITY_GATED"}:
            errors.append(f"POLICY_TRIGGER_MODE: {trigger_status} mode is invalid")
            continue
        trigger_policy[trigger_status] = {
            "mode": mode,
            "blocking": bool(rule.get("blocking", False)),
        }
    return policy, trigger_policy, errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fact_freeze", type=Path, help="fact_freeze.json to validate")
    args = parser.parse_args()
    try:
        output = read_json(args.fact_freeze)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: JSON_READ: {exc}")
        return 2
    errors = validate_fact_freeze(output)
    for error in errors:
        print(f"ERROR: {error}")
    print(f"SUMMARY: {len(errors)} error(s)")
    if errors:
        return 1
    print(f"FREEZE_STATUS: {output.get('freeze_status')}")
    print(f"HANDOFF_STATE: {output.get('state_handoff', {}).get('to')}")
    print("STOP_AFTER_HANDOFF: YES")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
