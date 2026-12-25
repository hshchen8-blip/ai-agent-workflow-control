"""Deterministic file bindings shared by localization and publication."""
import hashlib
import json
from pathlib import Path


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def sha(path):
    result = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def binding(path):
    path = Path(path).resolve()
    return {"path": str(path), "sha256": sha(path)}


def check_binding(item):
    path = Path(item["path"])
    return path.is_file() and sha(path) == item["sha256"]


def approved_for(approval, assets):
    """Accept existing project evidence shapes, bound to exact asset hashes."""
    if not approval or not Path(approval).is_file():
        return False
    data = read(approval)
    if data.get("status") != "APPROVED" or not (data.get("human_message") or data.get("user_message")):
        return False
    rows = data.get("assets", []) + data.get("deliveries", [])
    accepted = {(str(Path(r["path"]).resolve()), r["sha256"]) for r in rows}
    return all(check_binding(a) and (str(Path(a["path"]).resolve()), a["sha256"]) in accepted for a in assets)
