import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from ylg.api import JobRequest, app


@pytest.mark.parametrize("polygon", [
    [[0, 0], [1, 1], [1, 0], [0, 1]],
    [[0, 0], [1, 0], [1, 1], [0.5, 0], [0, 1]],
    [[0, 0], [1, 0], [float("nan"), 1]],
    [[0, 0], [1.1, 0], [0, 1]],
    [[0, 0], [0.5, 0], [1, 0]],
])
def test_reject_invalid_zones(polygon):
    with pytest.raises(ValidationError):
        JobRequest(video_id="a" * 32, polygon=polygon)


def test_accept_concave_zone():
    request = JobRequest(video_id="a" * 32, polygon=[[0, 0], [1, 0], [1, 1], [0.5, 0.5], [0, 1]])
    assert len(request.polygon) == 5


def test_unknown_source_and_malformed_video_fail_cleanly():
    with TestClient(app) as client:
        assert client.post("/api/videos/sample", json={"sample_id": "does-not-exist"}).status_code == 404
        response = client.post("/api/videos", files={"file": ("broken.mp4", b"not a video", "video/mp4")})
        assert response.status_code == 422
        assert "видео" in response.json()["detail"]
        assert client.get("/api/health").json()["status"] == "ok"


def test_review_status_is_not_an_arbitrary_label():
    with TestClient(app) as client:
        response = client.patch("/api/jobs/" + "a" * 32 + "/events/event-0001", json={"status": "fine_issued"})
        assert response.status_code == 422


def test_cancel_queued_job_releases_slot_immediately(tmp_path, monkeypatch):
    import threading
    from ylg import api
    job_id = "b" * 32
    (tmp_path / job_id).mkdir()
    job = {"job_id": job_id, "status": "queued"}
    flag = threading.Event()
    monkeypatch.setattr(api, "OUTPUTS", tmp_path)
    monkeypatch.setattr(api, "JOBS", {job_id: job})
    monkeypatch.setattr(api, "CANCEL", {job_id: flag})
    with TestClient(app) as client:
        assert client.post(f"/api/jobs/{job_id}/cancel").json()["status"] == "cancelled"
        assert flag.is_set()
        assert not any(j["status"] in ("queued", "running") for j in api.JOBS.values())
        assert api.read_json(tmp_path / job_id / "job.json")["status"] == "cancelled"


def test_review_survives_reloading_job_from_disk(tmp_path, monkeypatch):
    from ylg import api
    job_id = "c" * 32
    (tmp_path / job_id).mkdir()
    job = {"job_id": job_id, "status": "completed", "result": {"events": [{"id": "event-0001", "status": "pending"}]}}
    monkeypatch.setattr(api, "OUTPUTS", tmp_path)
    monkeypatch.setattr(api, "JOBS", {job_id: job})
    with TestClient(app) as client:
        assert client.patch(f"/api/jobs/{job_id}/events/event-0001", json={"status": "rejected"}).status_code == 200
        api.JOBS.clear()
        assert client.get(f"/api/jobs/{job_id}").json()["result"]["events"][0]["status"] == "rejected"
        assert api.read_json(tmp_path / job_id / "result.json")["events"][0]["status"] == "rejected"


def make_preview_video(path, *, first_visible_seconds=1, duration=4):
    """A real CFR MP4: black lead-in followed by a visible high-contrast scene."""
    import cv2
    import numpy as np

    fps = 25
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (96, 64))
    assert writer.isOpened()
    try:
        black = np.zeros((64, 96, 3), dtype=np.uint8)
        visible = black.copy()
        visible[:, :48] = 180
        visible[16:48, 60:88] = 240
        for index in range(round(duration * fps)):
            writer.write(visible if first_visible_seconds is not None and index / fps >= first_visible_seconds else black)
    finally:
        writer.release()
    return path


def test_upload_selects_visible_preview_without_shifting_original_timeline(tmp_path, monkeypatch):
    import hashlib
    import cv2
    from ylg import api

    original = make_preview_video(tmp_path / "fade.mp4").read_bytes()
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    monkeypatch.setattr(api, "UPLOADS", uploads)
    with TestClient(app) as client:
        response = client.post("/api/videos", files={"file": ("fade.mp4", original, "video/mp4")})
        assert response.status_code == 200
        meta = response.json()
        assert 1 <= meta["preview_seconds"] <= 1.2
        assert meta["preview_frame_index"] == round(meta["preview_seconds"] * 25)
        assert meta["preview_warning"] is None
        assert meta["duration_seconds"] == 4
        assert meta["fps"] == 25
        assert meta["source_sha256"] == hashlib.sha256(original).hexdigest()
        assert client.get(meta["video_url"]).content == original
        stored = api.video_metadata(meta["video_id"])
        capture = cv2.VideoCapture(stored["path"])
        try:
            ok, first = capture.read()
            assert ok and first.mean() < 1  # source still starts with black at t=0
            assert capture.get(cv2.CAP_PROP_POS_MSEC) == 0
        finally:
            capture.release()
        preview = cv2.imread(str(uploads / meta["video_id"] / "preview.jpg"))
        assert preview is not None and preview.mean() > 50


@pytest.mark.parametrize("first_visible_seconds", [None, 3.2])
def test_preview_search_is_bounded_and_warns_if_no_visible_frame(tmp_path, monkeypatch, first_visible_seconds):
    import cv2
    from ylg import api

    source = make_preview_video(tmp_path / "dark.mp4", first_visible_seconds=first_visible_seconds)
    uploads = tmp_path / "uploads"
    monkeypatch.setattr(api, "UPLOADS", uploads)
    meta = api.register_video(source, source.name)
    assert meta["preview_seconds"] == 0
    assert meta["preview_frame_index"] == 0
    assert "не найден" in meta["preview_warning"]
    preview = cv2.imread(str(uploads / meta["video_id"] / "preview.jpg"))
    assert preview.mean() < 1
    assert meta["duration_seconds"] == 4


def test_already_visible_first_frame_keeps_its_timestamp_and_source_metadata(tmp_path, monkeypatch):
    from ylg import api

    source_path = make_preview_video(tmp_path / "visible.mp4", first_visible_seconds=0)
    monkeypatch.setattr(api, "UPLOADS", tmp_path / "uploads")
    attribution = {"id": "fixture", "author": "test-generated", "license": "test-only"}
    meta = api.register_video(source_path, source_path.name, source=attribution)
    assert meta["preview_seconds"] == 0
    assert meta["preview_frame_index"] == 0
    assert meta["preview_warning"] is None
    assert meta["source"] == attribution
