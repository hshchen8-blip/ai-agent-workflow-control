"""Behavioral checks for fail-closed selection and immutable audit inputs."""
import importlib.util
import json
import shutil
import uuid
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1] / "scripts/preflight.py"
spec = importlib.util.spec_from_file_location("episode_preflight", MODULE)
pf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pf)


class PreflightTest(unittest.TestCase):
    def setUp(self):
        # tempfile's mode=0o700 creates inaccessible directories in this Windows sandbox.
        workspace = Path.cwd().resolve()
        self.root = workspace / "outputs/Production_Test/Skill_V0_1_Validation/Test_Workspace" / uuid.uuid4().hex
        self.root.mkdir(parents=True)
        def cleanup():
            if not self.root.resolve().is_relative_to(workspace):
                raise ValueError("test cleanup escaped workspace")
            shutil.rmtree(self.root)
        self.addCleanup(cleanup)
        self.assets = {}
        for role, folder in pf.ROLES.items():
            parent = self.root / "01_Characters" / folder / "06_3D_Model/04_Motion/Action_Library/approved"
            parent.mkdir(parents=True)
            asset = parent / "fixture.blend"
            asset.write_bytes(b"fixture, not a Blender execution proof")
            self.assets[role] = parent
            self.write(parent / "action_asset_library_v1.json", {"library_version": "test", "assets": [
                {"asset_id": "A", "file": "fixture.blend", "sha256": pf.sha256(asset), "status": "APPROVED_FOR_LIBRARY"}]})
        self.registry_path = self.root / "skills/direct-performance/registry/performance_registry.json"
        self.registry = {"registry_version": "test", "atomic_assets": [{"id": "R", "implementations": {
            role: {"availability": "AVAILABLE", "status": "APPROVED", "asset_id": "A", "rig_contract": {"compatible": True}}
            for role in pf.ROLES}}]}
        self.write(self.registry_path, self.registry)
        self.selection = {"roles": {"HOST_A": {"asset_ids": ["A"], "registry_ids": ["R"]}}}

    def write(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def codes(self, selection=None):
        return {f["code"] for f in pf.audit(self.root, selection)["findings"]}

    def test_valid_assets_do_not_grant_episode_readiness_or_modify_inputs(self):
        before = {p: pf.sha256(p) for p in self.root.rglob("*") if p.is_file()}
        report = pf.audit(self.root, self.selection)
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(report["episode_readiness"], "NOT_EVALUATED")
        self.assertEqual(before, {p: pf.sha256(p) for p in before})

    def test_tampered_selected_asset_blocks(self):
        (self.assets["HOST_A"] / "fixture.blend").write_bytes(b"changed")
        self.assertIn("HASH_MISMATCH", self.codes(self.selection))
        report = pf.audit(self.root, self.selection)
        self.assertEqual(report["status"], "BLOCKED")
        self.assertEqual(report["findings"][0]["severity"], "ERROR")

    def test_full_library_unavailable_role_warns(self):
        self.registry["atomic_assets"][0]["implementations"]["HOST_B"]["availability"] = "UNAVAILABLE"
        self.write(self.registry_path, self.registry)
        self.assertIn("NO_AVAILABLE_ROLE_IMPLEMENTATION", self.codes())
        report = pf.audit(self.root)
        self.assertEqual(report["status"], "WARNING")
        self.assertTrue(all(f["severity"] == "WARNING" for f in report["findings"]))

    def test_empty_unknown_and_duplicate_selection_rejected(self):
        for value in [{"roles": {}}, {"roles": {"OTHER": {}}},
                      {"roles": {"HOST_A": {"asset_ids": [], "registry_ids": ["R"]}}},
                      {"roles": {"HOST_A": {"asset_ids": ["A", "A"], "registry_ids": ["R"]}}}]:
            with self.assertRaises(ValueError):
                pf.audit(self.root, value)

    def test_unknown_registry_and_asset_block(self):
        self.selection["roles"]["HOST_A"] = {"asset_ids": ["UNKNOWN"], "registry_ids": ["UNKNOWN"]}
        self.assertEqual(self.codes(self.selection), {"UNKNOWN_ASSET", "UNKNOWN_REGISTRY_ID"})

    def test_selected_scope_does_not_hide_full_audit_warning(self):
        (self.assets["HOST_B"] / "fixture.blend").write_bytes(b"changed")
        self.assertEqual(pf.audit(self.root, self.selection)["status"], "PASS")
        self.assertIn("HASH_MISMATCH", self.codes())
        self.assertEqual(pf.audit(self.root)["status"], "WARNING")

    def test_path_escape_and_incompatible_rig_block(self):
        path = self.assets["HOST_A"] / "action_asset_library_v1.json"
        data = pf.read_json(path)
        data["assets"][0]["file"] = "../outside.blend"
        self.write(path, data)
        self.registry["atomic_assets"][0]["implementations"]["HOST_A"]["rig_contract"]["compatible"] = False
        self.write(self.registry_path, self.registry)
        self.assertTrue({"INVALID_ASSET_PATH", "RIG_CONTRACT_INCOMPATIBLE"} <= self.codes(self.selection))


if __name__ == "__main__":
    unittest.main()
