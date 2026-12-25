"""Read-only scheduling projection; never executes stages or approves human gates."""
import argparse
import json
from pathlib import Path


# Stage, dependencies, human gates, conservative actual-resource defaults.
STAGES = [
    ("SCRIPT", ("FACT_FREEZE",), ("PLAN_APPROVAL",), ("CPU_LIGHT",)),
    ("VOICE", ("SCRIPT",), ("SCRIPT_APPROVAL",), ("LOCAL_GPU",)),
    ("DIRECTOR", ("VOICE",), ("VOICE_APPROVAL",), ("CPU_LIGHT",)),
    ("BLENDER_ASSEMBLY", ("DIRECTOR",), (), ("BLENDER_WRITE", "CPU_HEAVY")),
    ("PRE_RENDER", ("BLENDER_ASSEMBLY",), (), ("CPU_LIGHT",)),
    ("BLENDER_RENDER", ("PRE_RENDER",), (), ("LOCAL_GPU", "BLENDER_READ")),
    ("VISUAL_PLAN", ("SCRIPT",), ("SCRIPT_APPROVAL",), ("CPU_LIGHT",)),
    ("VISUAL_RENDER", ("VISUAL_PLAN", "VOICE"), ("VOICE_APPROVAL", "VISUAL_APPROVAL"), ("LOCAL_GPU",)),
    ("LYRICS", ("SCRIPT",), ("SCRIPT_APPROVAL",), ("CPU_LIGHT",)),
    ("SONG_GENERATE", ("LYRICS",), ("LYRICS_APPROVAL", "SONG_REQUEST_APPROVAL"), ("REMOTE",)),
    ("SONG_ALIGN", ("SONG_GENERATE",), ("SONG_SELECTION",), ("CPU_HEAVY",)),
    ("MG_PLAN", ("SONG_ALIGN",), (), ("CPU_LIGHT",)),
    ("MG_RENDER", ("MG_PLAN",), (), ("LOCAL_GPU",)),
    ("SUBTITLE_PACKAGE", ("VOICE", "BLENDER_ASSEMBLY"), ("VOICE_APPROVAL",), ("CPU_LIGHT",)),
    ("AUDIO_PREP", ("VOICE", "DIRECTOR"), ("VOICE_APPROVAL",), ("CPU_LIGHT",)),
    ("AUDIO_MIX", ("AUDIO_PREP", "SONG_ALIGN"), (), ("CPU_HEAVY",)),
    ("COVER", ("SCRIPT",), ("SCRIPT_APPROVAL", "TITLE_CONFIRMED"), ("CPU_LIGHT",)),
    ("COPY_DRAFT", ("SCRIPT",), ("SCRIPT_APPROVAL",), ("CPU_LIGHT",)),
    ("ASSEMBLY", ("BLENDER_RENDER", "VISUAL_RENDER", "MG_RENDER", "SUBTITLE_PACKAGE", "AUDIO_MIX"), (), ("CPU_HEAVY",)),
    ("QC", ("ASSEMBLY",), (), ("CPU_HEAVY",)),
    ("COPY_FINAL", ("QC", "COPY_DRAFT"), (), ("CPU_LIGHT",)),
    ("DELIVERY", ("QC", "COVER", "COPY_FINAL"), ("PROGRAM_APPROVAL", "COVER_APPROVAL", "COPY_APPROVAL"), ("CPU_LIGHT",)),
]
NAMES = {row[0] for row in STAGES} | {"FACT_FREEZE"}
RESOURCES = {"CPU_LIGHT", "CPU_HEAVY", "LOCAL_GPU", "BLENDER_READ", "BLENDER_WRITE", "REMOTE"}
STATUSES = {"PENDING", "RUNNING", "COMPLETE", "FAILED", "STALE"}


def plan(state, base):
    statuses = state.get("stages", {})
    if set(statuses) - NAMES or any(v not in STATUSES for v in statuses.values()):
        raise ValueError("Unknown stage or invalid status")
    overrides = state.get("resource_overrides", {})
    if set(overrides) - NAMES:
        raise ValueError("Unknown resource override stage")
    for value in overrides.values():
        if not isinstance(value, list) or not value or set(value) - RESOURCES:
            raise ValueError("Invalid resources")
    stop = state.get("stop_before")
    if stop not in (None, "BLENDER_RENDER"):
        raise ValueError("Supported stop_before: null or BLENDER_RENDER")
    allow_heavy = state.get("allow_cpu_heavy_during_render", False)
    if not isinstance(allow_heavy, bool):
        raise ValueError("allow_cpu_heavy_during_render must be boolean")
    gates = state.get("gates", {})
    resources = {name: tuple(overrides.get(name, rs)) for name, _, _, rs in STAGES}
    # Render/write exclusivity cannot be removed by an override.
    resources["BLENDER_RENDER"] = tuple(set(resources["BLENDER_RENDER"]) | {"LOCAL_GPU", "BLENDER_READ"})
    resources["BLENDER_ASSEMBLY"] = tuple(set(resources["BLENDER_ASSEMBLY"]) | {"BLENDER_WRITE"})
    running = [name for name, status in statuses.items() if status == "RUNNING"]
    if "FACT_FREEZE" in running:
        raise ValueError("FACT_FREEZE is an upstream completed prerequisite, not a scheduled job")
    occupied = {r for name in running for r in resources[name]}
    render_running = statuses.get("BLENDER_RENDER") == "RUNNING"
    result = {"mode": "READ_ONLY_PROJECTION", "ready": [], "waiting": {}, "running": running, "occupied_resources": sorted(occupied)}
    for name, deps, required, _ in STAGES:
        status = statuses.get(name, "PENDING")
        if status in ("COMPLETE", "RUNNING"):
            continue
        reasons = []
        if status in ("FAILED", "STALE"):
            reasons.append("REPAIR_OR_REVALIDATE_REQUIRED")
        reasons.extend("DEPENDENCY:" + d for d in deps if statuses.get(d) != "COMPLETE")
        for gate in required:
            evidence = gates.get(gate, {})
            ref = evidence.get("evidence_ref") if isinstance(evidence, dict) else None
            if not isinstance(evidence, dict) or evidence.get("status") != "APPROVED" or not ref or not (base / ref).is_file():
                reasons.append("GATE:" + gate)
        if stop == "BLENDER_RENDER":
            # Preserve the user's pre-render stop, including unrelated later branches.
            permitted = {"SCRIPT", "VOICE", "DIRECTOR", "BLENDER_ASSEMBLY", "PRE_RENDER", "VISUAL_PLAN", "SUBTITLE_PACKAGE", "AUDIO_PREP"}
            if name not in permitted:
                reasons.append("USER_STOP_BEFORE_RENDER")
        rs = resources[name]
        conflicts = set(rs) & occupied & {"LOCAL_GPU", "CPU_HEAVY", "BLENDER_WRITE"}
        if "BLENDER_WRITE" in rs and "BLENDER_READ" in occupied:
            conflicts.add("BLENDER_READ")
        if "BLENDER_READ" in rs and "BLENDER_WRITE" in occupied:
            conflicts.add("BLENDER_WRITE")
        if "CPU_HEAVY" in rs and (render_running or "BLENDER_RENDER" in result["ready"]) and not allow_heavy:
            conflicts.add("RENDER_CPU_RESERVATION")
        if name == "BLENDER_RENDER" and "CPU_HEAVY" in occupied and not allow_heavy:
            conflicts.add("CPU_HEAVY")
        reasons.extend("RESOURCE:" + x for x in sorted(conflicts))
        if reasons:
            result["waiting"][name] = reasons
        else:
            result["ready"].append(name)
            occupied.update(rs)
    result["reserved_resources"] = sorted(occupied)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    try:
        result = plan(json.loads(args.state.read_text(encoding="utf-8")), args.state.resolve().parent)
        payload = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(payload, encoding="utf-8")
        print(payload)
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        parser.exit(1, f"Invalid scheduling snapshot: {exc}\n")


if __name__ == "__main__":
    main()
