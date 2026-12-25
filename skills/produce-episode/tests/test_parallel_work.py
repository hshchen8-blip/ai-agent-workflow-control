import importlib.util
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("planner", Path(__file__).parents[1] / "scripts/plan_parallel_work.py")
planner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(planner)


class ParallelWorkTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        (self.base / "fixture_evidence.json").write_text('{"fixture":true}', encoding="utf-8")
        self.state = {"stages": {n: "COMPLETE" for n in ("SCRIPT", "VOICE", "DIRECTOR", "BLENDER_ASSEMBLY", "PRE_RENDER")},
                      "gates": {g: {"status": "APPROVED", "evidence_ref": "fixture_evidence.json"} for g in
                                ("SCRIPT_APPROVAL", "VOICE_APPROVAL", "TITLE_CONFIRMED", "VISUAL_APPROVAL", "LYRICS_APPROVAL", "SONG_REQUEST_APPROVAL", "SONG_SELECTION")}}

    def test_render_running_allows_independent_work(self):
        self.state["stages"]["BLENDER_RENDER"] = "RUNNING"
        out = planner.plan(self.state, self.base)
        self.assertTrue({"LYRICS", "VISUAL_PLAN", "SUBTITLE_PACKAGE", "AUDIO_PREP", "COVER", "COPY_DRAFT"} <= set(out["ready"]))
        self.assertNotIn("ASSEMBLY", out["ready"])

    def test_gpu_render_queued_but_remote_song_runs(self):
        self.state["stages"].update(BLENDER_RENDER="RUNNING", VISUAL_PLAN="COMPLETE", LYRICS="COMPLETE", MG_PLAN="COMPLETE")
        out = planner.plan(self.state, self.base)
        self.assertIn("SONG_GENERATE", out["ready"])
        self.assertIn("RESOURCE:LOCAL_GPU", out["waiting"]["VISUAL_RENDER"])
        self.assertIn("RESOURCE:LOCAL_GPU", out["waiting"]["MG_RENDER"])

    def test_lyrics_gate_blocks_only_song_branch(self):
        self.state["stages"].update(BLENDER_RENDER="RUNNING", LYRICS="COMPLETE")
        del self.state["gates"]["LYRICS_APPROVAL"]
        out = planner.plan(self.state, self.base)
        self.assertIn("GATE:LYRICS_APPROVAL", out["waiting"]["SONG_GENERATE"])
        self.assertIn("COVER", out["ready"])

    def test_no_approval_without_evidence(self):
        self.state["gates"]["SCRIPT_APPROVAL"]["evidence_ref"] = "missing.json"
        self.assertIn("GATE:SCRIPT_APPROVAL", planner.plan(self.state, self.base)["waiting"]["LYRICS"])

    def test_ready_gpu_jobs_are_reserved(self):
        self.state["stages"].update(VISUAL_PLAN="COMPLETE", MG_PLAN="COMPLETE")
        out = planner.plan(self.state, self.base)
        self.assertIn("BLENDER_RENDER", out["ready"])
        self.assertNotIn("MG_RENDER", out["ready"])
        self.assertNotIn("VISUAL_RENDER", out["ready"])

    def test_pre_render_stop_preserved(self):
        self.state["stop_before"] = "BLENDER_RENDER"
        out = planner.plan(self.state, self.base)
        self.assertNotIn("BLENDER_RENDER", out["ready"])
        self.assertNotIn("SONG_GENERATE", out["ready"])
        self.assertNotIn("COVER", out["ready"])

    def test_heavy_cpu_queued_during_render(self):
        self.state["stages"].update(BLENDER_RENDER="RUNNING", SONG_GENERATE="COMPLETE")
        out = planner.plan(self.state, self.base)
        self.assertIn("RESOURCE:RENDER_CPU_RESERVATION", out["waiting"]["SONG_ALIGN"])

    def test_blender_scene_write_queued_during_render(self):
        self.state["stages"].update(BLENDER_RENDER="RUNNING", BLENDER_ASSEMBLY="PENDING")
        out = planner.plan(self.state, self.base)
        self.assertIn("RESOURCE:BLENDER_READ", out["waiting"]["BLENDER_ASSEMBLY"])

    def test_stale_audio_never_reused_for_assembly(self):
        self.state["stages"].update(BLENDER_RENDER="COMPLETE", VISUAL_RENDER="COMPLETE", MG_RENDER="COMPLETE", SUBTITLE_PACKAGE="COMPLETE", AUDIO_MIX="STALE")
        self.assertIn("DEPENDENCY:AUDIO_MIX", planner.plan(self.state, self.base)["waiting"]["ASSEMBLY"])

    def test_unknown_status_and_override_rejected(self):
        self.state["stages"]["VOICE"] = "APPROVED"
        with self.assertRaises(ValueError):
            planner.plan(self.state, self.base)
        self.state["stages"]["VOICE"] = "COMPLETE"
        self.state["resource_overrides"] = {"VOICE": ["MAGIC_GPU"]}
        with self.assertRaises(ValueError):
            planner.plan(self.state, self.base)

    def test_script_waits_for_fact_freeze(self):
        self.state["stages"]["SCRIPT"] = "PENDING"
        out = planner.plan(self.state, self.base)
        self.assertIn("DEPENDENCY:FACT_FREEZE", out["waiting"]["SCRIPT"])

    def test_delivery_requires_all_existing_human_reviews(self):
        self.state["stages"].update(QC="COMPLETE", COVER="COMPLETE", COPY_FINAL="COMPLETE")
        out = planner.plan(self.state, self.base)
        self.assertTrue({"GATE:PROGRAM_APPROVAL", "GATE:COVER_APPROVAL", "GATE:COPY_APPROVAL"} <= set(out["waiting"]["DELIVERY"]))

    def test_render_waits_for_running_heavy_cpu_job(self):
        self.state["stages"]["AUDIO_MIX"] = "RUNNING"
        out = planner.plan(self.state, self.base)
        self.assertIn("RESOURCE:CPU_HEAVY", out["waiting"]["BLENDER_RENDER"])


if __name__ == "__main__":
    unittest.main()
