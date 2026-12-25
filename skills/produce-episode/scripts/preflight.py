"""Read-only asset/registry audit; never grants whole-episode readiness."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROLES = {"HOST_A": "Host_A", "HOST_B": "Host_B"}
CHECKS_NOT_RUN = ["upstream_schema_and_reference_closure", "script_human_approval",
                  "master_and_scene_version", "blender_evaluated_motion", "voice_and_media",
                  "output_timebase", "assembly_executor", "visual_and_listening_review"]


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def within(root, relative):
    if not isinstance(relative, str) or not relative.strip():
        raise ValueError("empty or non-string path")
    p = (root / relative).resolve()
    if not p.is_relative_to(root.resolve()):
        raise ValueError("path outside allowed root")
    return p


def unique(paths, label):
    paths = list(paths)
    if len(paths) != 1:
        raise ValueError(f"{label}: expected one file, found {len(paths)}")
    return paths[0]


def selection_roles(selection):
    if not isinstance(selection, dict) or set(selection) != {"roles"}:
        raise ValueError("selection must contain only roles")
    roles = selection["roles"]
    if not isinstance(roles, dict) or not roles or set(roles) - set(ROLES):
        raise ValueError("selection roles must be a nonempty HOST_A/HOST_B map")
    for role, item in roles.items():
        if not isinstance(item, dict) or set(item) != {"asset_ids", "registry_ids"}:
            raise ValueError(f"{role}: asset_ids and registry_ids required")
        for key in item:
            ids = item[key]
            if (not isinstance(ids, list) or not ids or
                    any(not isinstance(i, str) or not i.strip() for i in ids) or
                    len(set(ids)) != len(ids)):
                raise ValueError(f"{role}.{key}: nonempty unique string IDs required")
    return roles


def audit(root, selection=None):
    root = root.resolve()
    selected = selection_roles(selection) if selection is not None else None
    roles = selected.keys() if selected else ROLES.keys()
    registry_path = root / "skills/direct-performance/registry/performance_registry.json"
    registry = read_json(registry_path)
    atomic = registry["atomic_assets"]
    findings, libraries, availability, fingerprints = [], {}, {}, []

    def fail(code, role, identifier, **detail):
        findings.append(dict(code=code, role=role, id=identifier,
                             severity="ERROR" if selected else "WARNING", **detail))

    def fingerprint(path):
        fingerprints.append({"path": path.relative_to(root).as_posix(), "sha256": sha256(path)})

    fingerprint(registry_path)
    registry_ids = [a["id"] for a in atomic]
    for identifier, count in Counter(registry_ids).items():
        if count > 1:
            fail("DUPLICATE_REGISTRY_ID", None, identifier)
    registry_map = {a["id"]: a for a in atomic}
    for role in roles:
        parent = root / "01_Characters" / ROLES[role]
        manifest_path = unique(parent.glob("06_3D*/04_Motion*/Action_Library*/approved/action_asset_library_v1.json"), role)
        manifest = read_json(manifest_path)
        fingerprint(manifest_path)
        assets = manifest["assets"]
        ids = [a["asset_id"] for a in assets]
        for identifier, count in Counter(ids).items():
            if count > 1:
                fail("DUPLICATE_ASSET_ID", role, identifier)
        asset_map = {a["asset_id"]: a for a in assets}
        requested = selected[role]["asset_ids"] if selected else ids
        hashes_checked = 0
        for identifier in requested:
            asset = asset_map.get(identifier)
            if asset is None:
                fail("UNKNOWN_ASSET", role, identifier)
                continue
            if asset.get("status") not in {"APPROVED", "APPROVED_FOR_LIBRARY"}:
                fail("ASSET_NOT_APPROVED", role, identifier)
            try:
                path = within(manifest_path.parent, asset.get("file"))
            except ValueError as error:
                fail("INVALID_ASSET_PATH", role, identifier, detail=str(error))
                continue
            if not path.is_file():
                fail("ASSET_MISSING", role, identifier)
                continue
            expected = asset.get("sha256")
            actual = sha256(path)
            hashes_checked += 1
            fingerprints.append({"path": path.relative_to(root).as_posix(), "sha256": actual, "id": identifier})
            if not isinstance(expected, str) or len(expected) != 64 or any(c not in "0123456789abcdefABCDEF" for c in expected):
                fail("HASH_MISSING_OR_INVALID", role, identifier)
            elif actual != expected.lower():
                fail("HASH_MISMATCH", role, identifier, expected=expected.lower(), actual=actual)
        libraries[role] = {"version": manifest.get("library_version", manifest.get("version")),
                           "catalog_count": len(assets), "selected_count": len(requested),
                           "hashes_checked": hashes_checked}
        usable = []
        for item in atomic:
            implementation = item.get("implementations", {}).get(role, {})
            if implementation.get("availability") == "AVAILABLE" and implementation.get("status") in {"APPROVED", "FROZEN"}:
                usable.append(item["id"])
        availability[role] = {"usable_count": len(usable), "total_count": len(atomic)}
        if selected:
            for identifier in selected[role]["registry_ids"]:
                item = registry_map.get(identifier)
                if item is None:
                    fail("UNKNOWN_REGISTRY_ID", role, identifier)
                    continue
                if identifier not in usable:
                    fail("ROLE_IMPLEMENTATION_UNAVAILABLE", role, identifier)
                    continue
                impl = item["implementations"][role]
                if impl.get("rig_contract", {}).get("compatible") is not True:
                    fail("RIG_CONTRACT_INCOMPATIBLE", role, identifier)
                aid = impl.get("asset_id") or impl.get("source", {}).get("asset_id")
                if aid and aid not in requested:
                    fail("IMPLEMENTATION_ASSET_NOT_SELECTED", role, identifier, asset_id=aid)
        elif not usable:
            fail("NO_AVAILABLE_ROLE_IMPLEMENTATION", role, role)
    return {"report_version": "0.1.0", "scope": "SELECTED_ASSETS" if selected else "ALL_LIBRARIES",
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "status": ("BLOCKED" if selected else "WARNING") if findings else "PASS",
            "episode_readiness": "NOT_EVALUATED",
            "registry_version": registry.get("registry_version"), "libraries": libraries,
            "availability": availability, "findings": findings, "input_fingerprints": fingerprints,
            "checks_not_run": CHECKS_NOT_RUN, "stop_after_handoff": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[3])
    parser.add_argument("--selection", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        out = args.out.resolve()
        output_root = (args.root.resolve() / "outputs/Production_Test").resolve()
        if not out.is_relative_to(output_root) or out.suffix.lower() != ".json":
            raise ValueError("output must be a JSON under outputs/Production_Test")
        if out.exists():
            raise ValueError("report exists; choose a new run/revision path")
        report = audit(args.root, read_json(args.selection) if args.selection else None)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("x", encoding="utf-8") as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        print(json.dumps({"status": report["status"], "episode_readiness": report["episode_readiness"],
                          "finding_counts": dict(Counter(f["code"] for f in report["findings"])),
                          "report": str(out)}, ensure_ascii=False))
        return 2 if report["status"] == "BLOCKED" else 0
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(json.dumps({"status": "ERROR", "detail": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
