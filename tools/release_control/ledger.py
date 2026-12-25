"""Release ledger: approval checks, duplicate prevention and a locked state machine.

Service-specific upload and form handling is not part of this public version.
The caller supplies the hosts that a publication receipt may come from.
"""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from urllib.parse import urlparse

from common import approved_for, check_binding, read

ALLOWED = {
    "PREPARED": {"UPLOADING"},
    "UPLOADING": {"READY_FOR_REVIEW", "UNKNOWN"},
    "READY_FOR_REVIEW": {"SUBMITTING"},
    "SUBMITTING": {"SUBMITTED", "UNKNOWN"},
    "SUBMITTED": {"PUBLISHED", "REJECTED", "UNKNOWN"},
    # An ambiguous submission is reconciled from evidence, never sent again.
    "UNKNOWN": {"READY_FOR_REVIEW", "SUBMITTED", "PUBLISHED", "REJECTED"},
}
ACTIONS = {"UPLOADING": "upload", "SUBMITTING": "publish"}
ASSETS = ("video", "cover", "copy")


def fingerprint(data):
    raw = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def make_job(release_id, target):
    return {"job_id": fingerprint({"release_id": release_id, "target": target}),
            "release_id": release_id, "target": target}


def blocked_assets(target):
    """Name every asset that changed or lacks an approval for its exact hash."""
    return [kind for kind in ASSETS if not check_binding(target[kind])
            or not approved_for(target.get("approvals", {}).get(kind), [target[kind]])]


class Ledger:
    """Reserve each external action once; ambiguous submissions stay locked."""

    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=10, isolation_level=None)
        self.db.execute("CREATE TABLE IF NOT EXISTS jobs(job_id TEXT PRIMARY KEY, "
                        "duplicate_key TEXT UNIQUE, state TEXT NOT NULL, payload TEXT NOT NULL)")
        self.db.execute("CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, "
                        "job_id TEXT, state TEXT, evidence TEXT, created TEXT)")

    def close(self):
        self.db.close()

    def add(self, job):
        if make_job(job["release_id"], job["target"])["job_id"] != job["job_id"]:
            raise ValueError("Job payload changed")
        target = job["target"]
        key = fingerprint([target["channel"], target["account"], target["video"]["sha256"]])
        try:
            self.db.execute("INSERT INTO jobs VALUES(?,?,?,?)",
                            (job["job_id"], key, "PREPARED", json.dumps(job, ensure_ascii=False)))
        except sqlite3.IntegrityError:
            row = self.db.execute("SELECT job_id FROM jobs WHERE duplicate_key=?", (key,)).fetchone()
            if not row or row[0] != job["job_id"]:
                raise ValueError("Same video and account already queued") from None
        return job["job_id"]

    def get(self, job_id):
        row = self.db.execute("SELECT state,payload FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        if not row:
            raise ValueError("Unknown job")
        return row[0], json.loads(row[1])

    def transition(self, job_id, new_state, evidence, authorization=None):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            state, job = self.get(job_id)
            if new_state not in ALLOWED.get(state, set()):
                raise ValueError(f"Illegal or duplicate transition: {state} -> {new_state}")
            if not check_binding(evidence):
                raise ValueError("Evidence file changed")
            observed = read(evidence["path"])
            if observed.get("job_id") != job_id or observed.get("state") != new_state:
                raise ValueError("Evidence belongs to a different job or state")
            if new_state in ACTIONS:
                self._require_authorization(job, ACTIONS[new_state], authorization)
            if new_state in ("SUBMITTED", "PUBLISHED"):
                self._require_receipt(job, new_state, observed)
            self.db.execute("UPDATE jobs SET state=? WHERE job_id=?", (new_state, job_id))
            self.db.execute("INSERT INTO events(job_id,state,evidence,created) VALUES(?,?,?,?)",
                            (job_id, new_state, json.dumps(evidence),
                             datetime.now(timezone.utc).isoformat()))
            self.db.execute("COMMIT")
        except Exception:
            self.db.execute("ROLLBACK")
            raise

    @staticmethod
    def _require_authorization(job, action, authorization):
        blocked = blocked_assets(job["target"])
        if blocked:
            raise ValueError("Changed or unapproved assets: " + ", ".join(blocked))
        if not authorization or not check_binding(authorization):
            raise ValueError("Human authorization required")
        granted = read(authorization["path"])
        if not (granted.get("status") == "APPROVED" and granted.get("human_message")
                and granted.get("job_id") == job["job_id"] and granted.get("action") == action):
            raise ValueError("Authorization is for a different job or action")

    @staticmethod
    def _require_receipt(job, new_state, observed):
        url = urlparse(observed.get("url", ""))
        host = url.hostname or ""
        official = any(host == item or host.endswith("." + item) for item in job["target"]["hosts"])
        if url.scheme != "https" or not official or not observed.get("remote_id"):
            raise ValueError("Receipt ID and official HTTPS URL required")
        if new_state == "PUBLISHED" and observed.get("visibility") != "PUBLIC":
            raise ValueError("A submission under review is not published")
