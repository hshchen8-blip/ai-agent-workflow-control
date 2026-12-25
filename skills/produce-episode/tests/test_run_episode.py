import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("run_episode", Path(__file__).parents[1] / "scripts/run_episode.py")
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)
REAL_LOAD = runner.load_pipeline


def stripped_pipeline(validators=None):
    def load():
        data, graph = REAL_LOAD()
        for name, st in data["stages"].items():
            st["validators"] = (validators or {}).get(name, [])
        return data, graph
    return load


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        runner.load_pipeline = stripped_pipeline()
        self.addCleanup(setattr, runner, "load_pipeline", REAL_LOAD)
        self.run_dir = self.root / "run"
        self.call("init", "--root", str(self.root), "--episode-id", "EP_TEST", "--run-dir", str(self.run_dir))

    def call(self, *argv, expect=0):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = runner.main(list(argv))
        self.assertEqual(code, expect, buf.getvalue())
        return json.loads(buf.getvalue())

    def r(self, *argv, expect=0):
        return self.call(argv[0], "--run", str(self.run_dir), *argv[1:], expect=expect)

    def write(self, name, text="x"):
        p = self.root / name
        p.write_text(text, encoding="utf-8")
        return name

    def advance_to_plan(self):
        self.r("submit", "COLLECTION", "--out", "candidates=" + self.write("cand.json"))
        self.r("submit", "PLANNING", "--out", "planner_input=" + self.write("pin.json"),
               "--out", "episode_proposals=" + self.write("props.json"))

    def approve(self, gate):
        ev = self.write(f"{gate}_ev.json", '{"user":"approved in chat"}')
        return self.r("approve", gate, "--evidence", str(self.root / ev))

    def test_starts_at_collection_only(self):
        step = self.r("step")
        self.assertEqual(step["ready"], ["COLLECTION"])
        self.assertIn("DEPENDENCY:COLLECTION", step["waiting"]["PLANNING"])

    def test_human_gate_blocks_until_approved(self):
        self.advance_to_plan()
        step = self.r("step")
        self.assertEqual([g["gate"] for g in step["awaiting_human"]], ["PLAN_APPROVAL"])
        self.assertIn("GATE:PLAN_APPROVAL", step["waiting"]["FACT_FREEZE"])
        self.r("submit", "FACT_FREEZE", "--out", "approved_plan=" + self.write("ap.json"),
               "--out", "fact_freeze=" + self.write("ff.json"),
               "--out", "script_production_input=" + self.write("spi.json"), expect=2)
        self.approve("PLAN_APPROVAL")
        self.assertIn("FACT_FREEZE", self.r("step")["ready"])

    def test_cannot_approve_incomplete_stage(self):
        ev = self.write("ev.json", "{}")
        self.r("approve", "SCRIPT_APPROVAL", "--evidence", str(self.root / ev), expect=2)

    def test_upstream_change_stales_gate_and_dependents(self):
        self.advance_to_plan()
        self.approve("PLAN_APPROVAL")
        self.r("submit", "FACT_FREEZE", "--out", "approved_plan=" + self.write("ap.json"),
               "--out", "fact_freeze=" + self.write("ff.json"),
               "--out", "script_production_input=" + self.write("spi.json"))
        time.sleep(0.01)
        self.write("props.json", "changed")
        self.r("step")
        status = self.r("status")
        self.assertTrue(status["stages"]["PLANNING"].startswith("STALE"))
        self.assertTrue(status["stages"]["FACT_FREEZE"].startswith("STALE"))
        self.assertEqual(status["gates"]["PLAN_APPROVAL"], "STALE")

    def test_after_freeze_uses_parallel_planner(self):
        self.advance_to_plan()
        self.approve("PLAN_APPROVAL")
        self.r("submit", "FACT_FREEZE", "--out", "approved_plan=" + self.write("ap.json"),
               "--out", "fact_freeze=" + self.write("ff.json"),
               "--out", "script_production_input=" + self.write("spi.json"))
        self.r("submit", "SCRIPT", "--out", "script_package=" + self.write("sp.json"))
        step = self.r("step")
        self.assertIn("GATE:SCRIPT_APPROVAL", step["waiting"]["VOICE"])
        self.approve("SCRIPT_APPROVAL")
        ready = set(self.r("step")["ready"])
        self.assertTrue({"VOICE", "LYRICS", "VISUAL_PLAN", "COPY_DRAFT"} <= ready)
        self.assertNotIn("COVER", ready)  # TITLE_CONFIRMED still pending

    def test_missing_slot_and_outside_root_refused(self):
        self.r("submit", "COLLECTION", "--out", "other=" + self.write("a.json"), expect=2)
        outside = Path(tempfile.gettempdir()) / "outside_test.json"
        outside.write_text("x", encoding="utf-8")
        self.addCleanup(outside.unlink)
        self.r("submit", "COLLECTION", "--out", f"candidates={outside}", expect=2)

    def test_validator_fail_and_pending(self):
        runner.load_pipeline = stripped_pipeline({"COLLECTION": [
            {"id": "always_fail", "argv": ["{PY}", "-c", "import sys; sys.exit(3)"]},
            {"id": "needs_missing", "argv": ["{PY}", "-c", "pass", "{COLLECTION.review}"]}]})
        out = self.r("submit", "COLLECTION", "--out", "candidates=" + self.write("c.json"))
        self.assertEqual(out["status"], "FAILED")
        self.assertEqual({c["id"]: c["result"] for c in out["checks"]}, {"always_fail": "FAIL", "needs_missing": "PENDING"})
        self.assertIn("COLLECTION", self.r("step")["repairable"])

    def test_stop_before_blocks_stage_and_dependents(self):
        self.r("status")
        state = json.loads((self.run_dir / "run_state.json").read_text(encoding="utf-8"))
        state["stop_before"] = "PLANNING"
        (self.run_dir / "run_state.json").write_text(json.dumps(state), encoding="utf-8")
        self.r("submit", "COLLECTION", "--out", "candidates=" + self.write("c.json"))
        self.assertEqual(self.r("step")["waiting"]["PLANNING"], ["USER_STOP_BEFORE:PLANNING"])

    def wait_job(self, stage):
        for _ in range(100):
            step = self.r("step")
            if stage not in step["running"]:
                return step
            time.sleep(0.1)
        self.fail("job did not finish")

    def test_background_job_success_and_failure(self):
        target = self.root / "cand_job.json"
        code = f"open(r'{target}','w').write('ok')"
        self.r("launch", "COLLECTION", "--expect", f"candidates={target}", "--", sys.executable, "-c", code)
        self.wait_job("COLLECTION")
        self.assertTrue(self.r("status")["stages"]["COLLECTION"].startswith("COMPLETE"))
        self.r("reopen", "COLLECTION", "--reason", "test")
        self.r("launch", "COLLECTION", "--expect", f"candidates={target}", "--", sys.executable, "-c", "import sys; sys.exit(4)")
        self.wait_job("COLLECTION")
        state = json.loads((self.run_dir / "run_state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["stages"]["COLLECTION"]["status"], "FAILED")
        self.assertEqual(state["stages"]["COLLECTION"]["revision"], 2)
        self.assertTrue((self.run_dir / "records" / "COLLECTION_r2.json").is_file())

    def test_pipeline_matches_scheduler(self):
        data, graph = REAL_LOAD()
        self.assertEqual(set(graph), set(data["stages"]))


if __name__ == "__main__":
    unittest.main()
