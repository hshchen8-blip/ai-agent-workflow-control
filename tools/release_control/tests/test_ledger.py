import pytest

from common import binding, write
from ledger import Ledger, blocked_assets, make_job


@pytest.fixture
def case(tmp_path):
    target = {"channel": "video-service", "account": "owner", "hosts": ["video.example"], "approvals": {}}
    for kind in ("video", "cover", "copy"):
        file = tmp_path / kind
        file.write_text(kind, encoding="utf-8")
        target[kind] = binding(file)
        approval = tmp_path / f"{kind}_approval.json"
        write(approval, {"status": "APPROVED", "human_message": "Approved", "assets": [target[kind]]})
        target["approvals"][kind] = str(approval)
    job = make_job("release-1", target)
    ledger = Ledger(tmp_path / "ledger.db")
    ledger.add(job)

    def record(name, **values):
        path = tmp_path / f"{name}.json"
        write(path, {"job_id": job["job_id"], **values})
        return binding(path)

    def step(state, action=None, **values):
        permission = action and record("permit_" + action, status="APPROVED", human_message="Go", action=action)
        ledger.transition(job["job_id"], state, record(state, state=state, **values), permission)

    yield ledger, job, step, tmp_path
    ledger.close()


RECEIPT = {"url": "https://www.video.example/watch/1", "remote_id": "1"}


def submit(step):
    step("UPLOADING", "upload")
    step("READY_FOR_REVIEW")
    step("SUBMITTING", "publish")


def test_full_release(case):
    ledger, job, step, _ = case
    submit(step)
    step("SUBMITTED", **RECEIPT)
    step("PUBLISHED", visibility="PUBLIC", **RECEIPT)
    assert ledger.get(job["job_id"])[0] == "PUBLISHED"


def test_same_video_and_account_cannot_be_queued_twice(case):
    ledger, job, _, _ = case
    assert ledger.add(job) == job["job_id"]
    with pytest.raises(ValueError, match="already queued"):
        ledger.add(make_job("release-2", job["target"]))


def test_changed_payload_is_rejected(case):
    ledger, job, _, _ = case
    with pytest.raises(ValueError, match="payload changed"):
        ledger.add({**job, "target": {**job["target"], "account": "other"}})


@pytest.mark.parametrize("kind", ["video", "cover", "copy"])
def test_changed_asset_loses_its_approval(case, kind):
    ledger, job, step, root = case
    (root / kind).write_text("edited", encoding="utf-8")
    assert blocked_assets(job["target"]) == [kind]
    with pytest.raises(ValueError, match=kind):
        step("UPLOADING", "upload")
    assert ledger.get(job["job_id"])[0] == "PREPARED"


def test_upload_permission_does_not_allow_publishing(case):
    _, _, step, _ = case
    with pytest.raises(ValueError, match="Human authorization"):
        step("UPLOADING")
    step("UPLOADING", "upload")
    step("READY_FOR_REVIEW")
    with pytest.raises(ValueError, match="different job or action"):
        step("SUBMITTING", "upload")


def test_unknown_submission_cannot_be_sent_again(case):
    _, _, step, _ = case
    submit(step)
    step("UNKNOWN")
    with pytest.raises(ValueError, match="Illegal or duplicate"):
        step("SUBMITTING", "publish")


@pytest.mark.parametrize("receipt", [
    {**RECEIPT, "url": "https://video.example.attacker.invalid/1"},
    {**RECEIPT, "url": "http://video.example/1"},
    {"url": RECEIPT["url"]},
])
def test_receipt_must_come_from_the_service(case, receipt):
    _, _, step, _ = case
    submit(step)
    with pytest.raises(ValueError, match="official HTTPS"):
        step("SUBMITTED", **receipt)


def test_submission_under_review_is_not_published(case):
    _, _, step, _ = case
    submit(step)
    step("SUBMITTED", **RECEIPT)
    with pytest.raises(ValueError, match="not published"):
        step("PUBLISHED", visibility="PRIVATE", **RECEIPT)
