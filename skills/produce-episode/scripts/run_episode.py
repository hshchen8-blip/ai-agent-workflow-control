"""whole-episode state-machine runner.

Owns run state, dependency/gate/resource scheduling, hashing, validators,
background jobs, stale propagation and per-stage records. It never writes
semantic content and never approves a Human Gate by itself: `approve` only
records evidence the main model received from the user in chat.

Subcommands: init, step, submit, launch, approve, reopen, status.
Every subcommand prints one JSON object; exit 0 ok, 1 usage/IO error, 2 guard refused.
"""
import argparse
import ctypes
import datetime as dt
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
PIPELINE = SKILL / "pipeline" / "episode_pipeline_v1.json"
RUN_VERSION = "1.0.0"
STATUSES = ("PENDING", "RUNNING", "COMPLETE", "FAILED", "STALE")
VALIDATOR_TIMEOUT = 600

_spec = importlib.util.spec_from_file_location("plan_parallel_work", SKILL / "scripts" / "plan_parallel_work.py")
planner = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(planner)


class Refused(Exception):
    """A guard refused the request; state is unchanged."""


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def sha_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def load_pipeline():
    data = json.loads(PIPELINE.read_text(encoding="utf-8"))
    graph = {s["id"]: (tuple(s["deps"]), tuple(s["gates"])) for s in data["upstream_stages"]}
    for name, deps, gates, _ in planner.STAGES:
        graph[name] = (deps, gates)
    if set(graph) != set(data["stages"]):
        raise ValueError("pipeline stages differ from plan_parallel_work.STAGES + upstream")
    for gate, spec in data["gates"].items():
        if set(spec["reviews"]) - set(graph):
            raise ValueError(f"gate {gate} reviews unknown stage")
    used = {g for _, gates in graph.values() for g in gates}
    if used - set(data["gates"]):
        raise ValueError(f"gates without binding: {sorted(used - set(data['gates']))}")
    return data, graph


class Run:
    def __init__(self, run_dir):
        self.dir = Path(run_dir).resolve()
        self.path = self.dir / "run_state.json"
        self.state = json.loads(self.path.read_text(encoding="utf-8"))
        self.root = Path(self.state["root"])
        self.pipeline, self.graph = load_pipeline()
        self.cache = self.state.setdefault("hash_cache", {})

    def save(self):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)

    def log(self, event, **fields):
        self.state["history"].append({"at": now(), "event": event, **fields})

    # ---- paths and hashing -------------------------------------------------
    def rel(self, path):
        p = Path(path)
        p = (p if p.is_absolute() else self.root / p).resolve()
        try:
            return p.relative_to(self.root).as_posix()
        except ValueError:
            raise Refused(f"path outside project root: {path}")

    def digest(self, rel):
        """sha256 of a file, or of a directory's sorted (relpath, sha) listing; cached by size+mtime."""
        p = self.root / rel
        if p.is_file():
            st = p.stat()
            key = f"{st.st_size}:{st.st_mtime_ns}"
            hit = self.cache.get(rel)
            if hit and hit[0] == key:
                return hit[1]
            value = sha_file(p)
            self.cache[rel] = [key, value]
            return value
        if p.is_dir():
            files = sorted(f for f in p.rglob("*") if f.is_file())
            if not files:
                return None
            h = hashlib.sha256()
            for f in files:
                sub = f.relative_to(self.root).as_posix()
                h.update(f"{sub}\0{self.digest(sub)}\n".encode())
            return "dir:" + h.hexdigest()
        return None

    # ---- state queries -----------------------------------------------------
    def stage(self, name):
        if name not in self.graph:
            raise Refused(f"unknown stage {name}")
        return self.state["stages"][name]

    def outputs_of(self, name):
        return {f"{name}.{slot}": o["sha256"] for slot, o in self.stage(name)["outputs"].items()}

    def dependents(self, name):
        out, todo = set(), [name]
        while todo:
            cur = todo.pop()
            for other, (deps, _) in self.graph.items():
                if cur in deps and other not in out:
                    out.add(other)
                    todo.append(other)
        return out

    def gate_ok(self, gate):
        g = self.state["gates"][gate]
        return g["status"] == "APPROVED" and (self.dir / g["evidence_ref"]).is_file()

    # ---- refresh: jobs, hashes, staleness ----------------------------------
    def refresh(self):
        notes = []
        for name, st in self.state["stages"].items():
            if st["status"] == "RUNNING" and st.get("job"):
                notes += self._collect_job(name, st)
        changed = True
        while changed:
            changed = False
            for name, st in self.state["stages"].items():
                if st["status"] != "COMPLETE":
                    continue
                reason = self._stale_reason(name, st)
                if reason:
                    st["status"] = "STALE"
                    st["blocked_reasons"] = [reason]
                    self.log("STALE", stage=name, reason=reason)
                    notes.append(f"{name} STALE: {reason}")
                    changed = True
        for gate, g in self.state["gates"].items():
            if g["status"] != "APPROVED":
                continue
            reviewed = self.pipeline["gates"][gate]["reviews"]
            current = {}
            for r in reviewed:
                current.update(self.outputs_of(r) if self.stage(r)["status"] == "COMPLETE" else {f"{r}.*": None})
            if current != g["bound"]:
                g["status"] = "STALE"
                self.log("GATE_STALE", gate=gate)
                notes.append(f"{gate} STALE: reviewed outputs changed; needs new human approval")
        return notes

    def _stale_reason(self, name, st):
        for slot, o in st["outputs"].items():
            if self.digest(o["path"]) != o["sha256"]:
                return f"OUTPUT_CHANGED:{slot}"
        deps, _ = self.graph[name]
        current = {}
        for d in deps:
            if self.stage(d)["status"] != "COMPLETE":
                return f"UPSTREAM_NOT_COMPLETE:{d}"
            current.update(self.outputs_of(d))
        if current != st["inputs"]:
            return "UPSTREAM_HASH_CHANGED"
        return None

    def _collect_job(self, name, st):
        job = st["job"]
        jdir = self.dir / job["dir"]
        result = jdir / "result.json"
        if not result.is_file():
            if pid_alive(job["pid"]):
                return []
            st["status"] = "FAILED"
            st["blocked_reasons"] = ["JOB_DIED_WITHOUT_RESULT"]
            self.log("JOB_DIED", stage=name, pid=job["pid"])
            self._write_record(name, st, execution="FAILED", exit_code=None)
            return [f"{name} FAILED: job died without result"]
        res = json.loads(result.read_text(encoding="utf-8"))
        job.update(result=res)
        if res.get("timed_out") or res.get("exit_code") != 0:
            st["status"] = "FAILED"
            st["blocked_reasons"] = [f"JOB_EXIT:{res.get('exit_code')}" + (" TIMEOUT" if res.get("timed_out") else "")]
            self.log("JOB_FAILED", stage=name, result=res)
            self._write_record(name, st, execution="FAILED", exit_code=res.get("exit_code"))
            return [f"{name} FAILED: {st['blocked_reasons'][0]}"]
        try:
            self._accept(name, job["expect"], execution="COMPLETED", exit_code=0)
        except Refused as exc:
            st["status"] = "FAILED"
            st["blocked_reasons"] = [f"JOB_OUTPUT_INVALID:{exc}"]
            self.log("JOB_FAILED", stage=name, reason=str(exc))
            return [f"{name} FAILED: {exc}"]
        return [f"{name} job finished -> {st['status']}"]

    # ---- scheduling --------------------------------------------------------
    def schedule(self):
        st = self.state
        snap_stages = {n: s["status"] for n, s in st["stages"].items()
                       if n in planner.NAMES and s["status"] != "PENDING"}
        if snap_stages.get("FACT_FREEZE") not in (None, "COMPLETE"):
            snap_stages.pop("FACT_FREEZE")  # planner only accepts FACT_FREEZE as a finished prerequisite
        gates = {g: {"status": "APPROVED", "evidence_ref": v["evidence_ref"]}
                 for g, v in st["gates"].items() if self.gate_ok(g)}
        stop = st.get("stop_before")
        projection = planner.plan({"stages": snap_stages, "gates": gates,
                                   "stop_before": stop if stop == "BLENDER_RENDER" else None,
                                   "allow_cpu_heavy_during_render": st.get("allow_cpu_heavy_during_render", False)},
                                  self.dir)
        ready, waiting = list(projection["ready"]), dict(projection["waiting"])
        for up in self.pipeline["upstream_stages"]:
            name, status = up["id"], st["stages"][up["id"]]["status"]
            if status in ("COMPLETE", "RUNNING"):
                continue
            reasons = ["REPAIR_OR_REVALIDATE_REQUIRED"] if status in ("FAILED", "STALE") else []
            reasons += [f"DEPENDENCY:{d}" for d in up["deps"] if st["stages"][d]["status"] != "COMPLETE"]
            reasons += [f"GATE:{g}" for g in up["gates"] if not self.gate_ok(g)]
            (waiting.__setitem__(name, reasons) if reasons else ready.append(name))
        if stop and stop != "BLENDER_RENDER":
            blocked = {stop} | self.dependents(stop)
            for name in [n for n in ready if n in blocked]:
                ready.remove(name)
                waiting[name] = [f"USER_STOP_BEFORE:{stop}"]
        # FAILED/STALE stages carry REPAIR reason but may be re-submitted once everything else is satisfied.
        repairable = [n for n, r in waiting.items() if r == ["REPAIR_OR_REVALIDATE_REQUIRED"]]
        return {"ready": ready, "repairable": repairable, "waiting": waiting,
                "running": [n for n, s in st["stages"].items() if s["status"] == "RUNNING"],
                "awaiting_human": self.awaiting_human()}

    def awaiting_human(self):
        out = []
        for gate, spec in self.pipeline["gates"].items():
            g = self.state["gates"][gate]
            if g["status"] != "APPROVED" and all(self.stage(r)["status"] == "COMPLETE" for r in spec["reviews"]):
                out.append({"gate": gate, "status": g["status"], "review": {r: self.stage(r)["outputs"] for r in spec["reviews"]}})
        return out

    def require_startable(self, name):
        sched = self.schedule()
        status = self.stage(name)["status"]
        if name in sched["ready"] or name in sched["repairable"]:
            return
        if status == "RUNNING" and not self.stage(name).get("job"):
            return
        raise Refused(f"{name} not startable: {sched['waiting'].get(name, status)}")

    def task_card(self, name):
        spec = self.pipeline["stages"][name]
        deps, gates = self.graph[name]
        upstream = {}
        for d in deps:
            upstream.update({f"{d}.{k}": v["path"] for k, v in self.stage(d)["outputs"].items()})
        return {"stage": name, "revision": self.stage(name)["revision"], "route": spec["route"],
                "required_slots": spec["required_slots"], "validators": [v["id"] for v in spec["validators"]],
                "upstream_outputs": upstream, "gates_satisfied": list(gates),
                "next": f"submit {name} --out <slot>=<path> ...  |  launch {name} --expect <slot>=<path> -- <argv>"}

    # ---- submit / validate / record ---------------------------------------
    def _resolve(self, token):
        def sub(m):
            key = m.group(1)
            if key == "PY":
                return sys.executable
            if key == "ROOT":
                return str(self.root)
            if key == "RUN":
                return str(self.dir)
            if key == "EPISODE":
                return self.state["episode_id"]
            stage, _, slot = key.partition(".")
            out = self.state["stages"].get(stage, {}).get("outputs", {}).get(slot)
            if not out:
                raise KeyError(key)
            return str(self.root / out["path"])
        return re.sub(r"\{([A-Z_]+(?:\.[a-z0-9_]+)?)\}", sub, token)

    def run_validators(self, name):
        checks = []
        for v in self.pipeline["stages"][name]["validators"]:
            try:
                argv = [self._resolve(t) for t in v["argv"]]
            except KeyError as exc:
                checks.append({"id": v["id"], "result": "PENDING", "reason": f"slot not submitted: {exc.args[0]}"})
                continue
            (self.dir / "checks").mkdir(exist_ok=True)
            log = self.dir / "checks" / f"{name}_r{self.stage(name)['revision']}_{v['id']}.log"
            try:
                proc = subprocess.run(argv, cwd=self.root, capture_output=True, text=True, encoding="utf-8",
                                      errors="replace", timeout=VALIDATOR_TIMEOUT)
                log.write_text(proc.stdout + "\n--- stderr ---\n" + proc.stderr, encoding="utf-8")
                result = "PASS" if proc.returncode == 0 else "FAIL"
                checks.append({"id": v["id"], "result": result, "exit_code": proc.returncode,
                               "evidence": log.relative_to(self.dir).as_posix()})
            except subprocess.TimeoutExpired:
                checks.append({"id": v["id"], "result": "FAIL", "reason": "TIMEOUT"})
        return checks

    def _accept(self, name, outs, execution, exit_code):
        st = self.stage(name)
        spec = self.pipeline["stages"][name]
        missing = set(spec["required_slots"]) - set(outs)
        if missing:
            raise Refused(f"missing required slots: {sorted(missing)}")
        recorded = {}
        for slot, path in outs.items():
            rel = self.rel(path)
            digest = self.digest(rel)
            if not digest:
                raise Refused(f"output missing or empty: {slot}={rel}")
            recorded[slot] = {"path": rel, "sha256": digest}
        deps, _ = self.graph[name]
        st["outputs"] = recorded
        st["inputs"] = {k: v for d in deps for k, v in self.outputs_of(d).items()}
        st["checks"] = self.run_validators(name)
        failed = [c["id"] for c in st["checks"] if c["result"] == "FAIL"]
        st["status"] = "FAILED" if failed else "COMPLETE"
        st["blocked_reasons"] = [f"VALIDATOR_FAIL:{x}" for x in failed]
        self.log("SUBMIT", stage=name, revision=st["revision"], status=st["status"])
        self._write_record(name, st, execution=execution, exit_code=exit_code)

    def _write_record(self, name, st, execution, exit_code):
        gates_for_next = [g for g, spec in self.pipeline["gates"].items() if name in spec["reviews"]]
        disposition = ("BLOCKED" if st["status"] == "FAILED" else
                       "AWAITING_HUMAN_REVIEW" if gates_for_next else "VALIDATED")
        job = st.get("job") or {}
        record = {
            "record_version": "0.1.0", "run_id": self.state["run_id"], "episode_id": self.state["episode_id"],
            "stage": name, "revision": st["revision"], "created_at": now(),
            "inputs": [{"id": k, "sha256": v} for k, v in st["inputs"].items()],
            "outputs": [{"id": k, **v} for k, v in st["outputs"].items()],
            "executor": {"runner": "produce-episode/scripts/run_episode.py", "runner_version": RUN_VERSION,
                         "runner_sha256": sha_file(Path(__file__)), "route": self.pipeline["stages"][name]["route"]},
            "command": job.get("argv"),
            "execution": execution, "exit_code": exit_code,
            "execution_log": (job.get("dir") + "/job.log") if job else None,
            "checks": st["checks"], "disposition": disposition,
            "human_evidence_refs": [self.state["gates"][g]["evidence_ref"] for g in self.graph[name][1] if self.gate_ok(g)],
            "blocked_reasons": st["blocked_reasons"], "pending_gates": gates_for_next,
            "stop_after_handoff": True,
            "execution_metrics": {"model": None, "tool_calls": None, "subagent_requests": 0,
                                  "fallback": None, "infrastructure_failure": None, "tokens": None, "cached_tokens": None},
        }
        (self.dir / "records").mkdir(exist_ok=True)
        path = self.dir / "records" / f"{name}_r{st['revision']}.json"
        path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        st["record"] = path.relative_to(self.dir).as_posix()


def pid_alive(pid):
    if os.name == "nt":
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(handle)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def parse_pairs(pairs):
    out = {}
    for item in pairs or []:
        slot, sep, path = item.partition("=")
        if not sep or not re.fullmatch(r"[a-z0-9_]+", slot):
            raise Refused(f"bad slot=path: {item}")
        out[slot] = path
    return out


# ---- subcommands ------------------------------------------------------------
def cmd_init(a):
    pipeline, graph = load_pipeline()
    root = Path(a.root).resolve()
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", a.episode_id):
        raise Refused("episode_id must be [A-Za-z0-9_.-]+")
    run_dir = Path(a.run_dir).resolve() if a.run_dir else root / "outputs" / "Production_Runs" / a.episode_id
    if (run_dir / "run_state.json").exists():
        raise Refused(f"run already exists: {run_dir}")
    if a.stop_before and a.stop_before not in graph:
        raise Refused(f"unknown stop_before {a.stop_before}")
    run_dir.mkdir(parents=True, exist_ok=True)
    state = {
        "run_version": RUN_VERSION, "run_id": f"{a.episode_id}-{dt.datetime.now().strftime('%Y%m%dT%H%M%S')}",
        "episode_id": a.episode_id, "root": str(root), "created_at": now(),
        "pipeline_sha256": sha_file(PIPELINE), "stop_before": a.stop_before,
        "allow_cpu_heavy_during_render": False,
        "stages": {n: {"status": "PENDING", "revision": 1, "outputs": {}, "inputs": {}, "checks": [],
                       "blocked_reasons": [], "record": None, "job": None} for n in graph},
        "gates": {g: {"status": "PENDING", "evidence_ref": None, "bound": {}, "approved_at": None, "note": None}
                  for g in pipeline["gates"]},
        "hash_cache": {}, "history": [{"at": now(), "event": "INIT"}],
    }
    (run_dir / "run_state.json").write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"run_dir": str(run_dir), "run_id": state["run_id"]}


def cmd_step(a):
    run = Run(a.run)
    notes = run.refresh()
    sched = run.schedule()
    run.save()
    sched["task_cards"] = [run.task_card(n) for n in sched["ready"] + sched["repairable"]]
    sched["events"] = notes
    sched["done"] = run.state["stages"]["DELIVERY"]["status"] == "COMPLETE"
    return sched


def cmd_submit(a):
    run = Run(a.run)
    run.refresh()
    run.require_startable(a.stage)
    run._accept(a.stage, parse_pairs(a.out), execution=a.execution, exit_code=None)
    run.save()
    st = run.stage(a.stage)
    return {"stage": a.stage, "status": st["status"], "checks": st["checks"], "record": st["record"]}


def cmd_launch(a):
    run = Run(a.run)
    run.refresh()
    run.require_startable(a.stage)
    argv = a.argv
    if not argv:
        raise Refused("missing command after --")
    expect = parse_pairs(a.expect)
    missing = set(run.pipeline["stages"][a.stage]["required_slots"]) - set(expect)
    if missing:
        raise Refused(f"--expect must cover required slots: {sorted(missing)}")
    for path in expect.values():
        run.rel(path)
    st = run.stage(a.stage)
    jrel = f"jobs/{a.stage}_r{st['revision']}_{dt.datetime.now().strftime('%Y%m%dT%H%M%S')}"
    jdir = run.dir / jrel
    jdir.mkdir(parents=True)
    (jdir / "job.json").write_text(json.dumps({"argv": argv, "cwd": str(run.root), "timeout": a.timeout},
                                              ensure_ascii=False, indent=2), encoding="utf-8")
    kwargs = {"creationflags": 0x00000008 | 0x00000200} if os.name == "nt" else {"start_new_session": True}
    proc = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "_job", str(jdir)],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs)
    st.update(status="RUNNING", blocked_reasons=[],
              job={"dir": jrel, "pid": proc.pid, "argv": argv, "expect": expect, "timeout": a.timeout, "started_at": now()})
    run.log("LAUNCH", stage=a.stage, pid=proc.pid, argv=argv)
    run.save()
    return {"stage": a.stage, "status": "RUNNING", "pid": proc.pid, "job_dir": str(jdir)}


def cmd_job(a):
    """Detached wrapper: run the command with a hard timeout and write result.json."""
    jdir = Path(a.job_dir)
    job = json.loads((jdir / "job.json").read_text(encoding="utf-8"))
    started = now()
    timed_out, code = False, None
    with open(jdir / "job.log", "wb") as logf:
        try:
            proc = subprocess.Popen(job["argv"], cwd=job["cwd"], stdout=logf, stderr=subprocess.STDOUT)
            try:
                code = proc.wait(timeout=job["timeout"])
            except subprocess.TimeoutExpired:
                timed_out = True
                proc.kill()
                code = proc.wait()
        except OSError as exc:
            logf.write(f"launch error: {exc}\n".encode())
            code = -1
    (jdir / "result.json").write_text(json.dumps({"exit_code": code, "timed_out": timed_out,
                                                  "started_at": started, "ended_at": now()}), encoding="utf-8")
    return None


def cmd_approve(a):
    run = Run(a.run)
    run.refresh()
    if a.gate not in run.state["gates"]:
        raise Refused(f"unknown gate {a.gate}")
    reviewed = run.pipeline["gates"][a.gate]["reviews"]
    bound = {}
    for r in reviewed:
        if run.stage(r)["status"] != "COMPLETE":
            raise Refused(f"cannot approve {a.gate}: {r} is {run.stage(r)['status']}")
        bound.update(run.outputs_of(r))
    src = Path(a.evidence)
    if not src.is_file() or src.stat().st_size == 0:
        raise Refused("evidence file missing or empty")
    (run.dir / "evidence").mkdir(exist_ok=True)
    dst = run.dir / "evidence" / f"{a.gate}_{dt.datetime.now().strftime('%Y%m%dT%H%M%S')}{src.suffix}"
    shutil.copyfile(src, dst)
    run.state["gates"][a.gate] = {"status": "APPROVED", "evidence_ref": dst.relative_to(run.dir).as_posix(),
                                  "evidence_sha256": sha_file(dst), "bound": bound,
                                  "approved_at": now(), "note": a.note}
    run.log("APPROVE", gate=a.gate, evidence=dst.name)
    run.save()
    return {"gate": a.gate, "status": "APPROVED", "bound": bound}


def cmd_reopen(a):
    run = Run(a.run)
    st = run.stage(a.stage)
    if st["status"] == "RUNNING":
        raise Refused("stage is RUNNING; wait for the job result first")
    st.update(status="PENDING", revision=st["revision"] + 1, outputs={}, inputs={}, checks=[],
              blocked_reasons=[f"REOPENED:{a.reason}"], record=None, job=None)
    run.log("REOPEN", stage=a.stage, reason=a.reason)
    notes = run.refresh()
    run.save()
    return {"stage": a.stage, "revision": st["revision"], "events": notes}


def cmd_status(a):
    run = Run(a.run)
    st = run.state
    return {"episode_id": st["episode_id"], "stop_before": st["stop_before"],
            "stages": {n: f"{s['status']} r{s['revision']}" for n, s in st["stages"].items()},
            "gates": {g: v["status"] for g, v in st["gates"].items()}}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("init")
    s.add_argument("--root", required=True)
    s.add_argument("--episode-id", required=True)
    s.add_argument("--run-dir")
    s.add_argument("--stop-before")
    for name in ("step", "status"):
        sub.add_parser(name).add_argument("--run", required=True)
    s = sub.add_parser("submit")
    s.add_argument("--run", required=True)
    s.add_argument("stage")
    s.add_argument("--out", action="append", required=True, metavar="SLOT=PATH")
    s.add_argument("--execution", choices=("COMPLETED", "NOT_RUN"), default="COMPLETED")
    s = sub.add_parser("launch")
    s.add_argument("--run", required=True)
    s.add_argument("stage")
    s.add_argument("--expect", action="append", required=True, metavar="SLOT=PATH")
    s.add_argument("--timeout", type=int, default=6 * 3600)
    s = sub.add_parser("approve")
    s.add_argument("--run", required=True)
    s.add_argument("gate")
    s.add_argument("--evidence", required=True)
    s.add_argument("--note")
    s = sub.add_parser("reopen")
    s.add_argument("--run", required=True)
    s.add_argument("stage")
    s.add_argument("--reason", required=True)
    sub.add_parser("_job").add_argument("job_dir")
    argv = list(sys.argv[1:] if argv is None else argv)
    tail = []
    if "--" in argv:  # job command is everything after the first bare "--"
        cut = argv.index("--")
        argv, tail = argv[:cut], argv[cut + 1:]
    a = p.parse_args(argv)
    a.argv = tail
    handler = {"init": cmd_init, "step": cmd_step, "submit": cmd_submit, "launch": cmd_launch, "_job": cmd_job,
               "approve": cmd_approve, "reopen": cmd_reopen, "status": cmd_status}[a.cmd]
    try:
        result = handler(a)
    except Refused as exc:
        print(json.dumps({"refused": str(exc)}, ensure_ascii=False))
        return 2
    except (OSError, ValueError, KeyError) as exc:
        print(json.dumps({"error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
        return 1
    if result is not None:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
