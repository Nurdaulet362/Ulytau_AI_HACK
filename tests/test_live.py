import subprocess

import pytest
from fastapi.testclient import TestClient

from ylg.api import app
from ylg.live import classify_source, input_args, mask_source, ready_segments, segment_command
from ylg.pipeline import ffmpeg_executable


def test_password_is_masked_everywhere():
    masked = mask_source("rtsp://admin:S3cret@10.0.0.5:554/Streaming/Channels/101")
    assert "S3cret" not in masked
    assert masked == "rtsp://admin:***@10.0.0.5:554/Streaming/Channels/101"
    assert mask_source("https://cam.example/live.m3u8") == "https://cam.example/live.m3u8"


@pytest.mark.parametrize("source", ["rtsp://10.0.0.5/s", "rtsps://cam/s", "https://cam/x.m3u8", "webcam"])
def test_accepted_sources(source):
    assert classify_source(source) in {"url", "webcam"}


@pytest.mark.parametrize("source", ["/etc/passwd", "ftp://cam/x", "rtsp://", "javascript:alert(1)", ""])
def test_rejected_sources(source):
    with pytest.raises(ValueError):
        classify_source(source)


def test_rtsp_uses_tcp_and_segments_are_cfr(tmp_path):
    args = input_args("rtsp://10.0.0.5/s", 25)
    assert args[:2] == ["-rtsp_transport", "tcp"]
    command = segment_command("ffmpeg", "rtsp://10.0.0.5/s", tmp_path / "seg_%05d.mp4", 30, 25)
    assert "-fps_mode" in command and command[command.index("-fps_mode") + 1] == "cfr"
    assert command[command.index("-segment_time") + 1] == "30"


def test_last_segment_is_not_ready_while_capturing(tmp_path):
    for name in ("seg_000_00000.mp4", "seg_000_00001.mp4"):
        (tmp_path / name).write_bytes(b"x")
    assert [p.name for p in ready_segments(tmp_path, True)] == ["seg_000_00000.mp4"]
    assert len(ready_segments(tmp_path, False)) == 2


def test_api_rejects_local_paths_and_bad_dwell():
    with TestClient(app) as client:
        assert client.post("/api/live/preview", json={"source": "file:/etc/passwd"}).status_code == 422
        assert client.post("/api/live/preview", json={"source": "/etc/passwd"}).status_code == 422
        response = client.post("/api/live/sessions", json={
            "source": "rtsp://10.0.0.5/s", "polygon": [[0, 0], [1, 0], [1, 1]],
            "dwell_seconds": 40, "segment_seconds": 30})
        assert response.status_code == 422
        assert client.get("/api/live/sessions").json() == {"sessions": []}
        assert client.get("/live").status_code == 200


def test_segments_from_stream_have_regular_timestamps(tmp_path):
    """Real FFmpeg segmenting produces CFR files accepted by the pipeline check."""
    import cv2

    ffmpeg = ffmpeg_executable()
    if not ffmpeg:
        pytest.skip("ffmpeg unavailable")
    source = tmp_path / "source.mp4"
    subprocess.run([ffmpeg, "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=30",
                    "-t", "4.5", "-pix_fmt", "yuv420p", str(source)], check=True)
    command = segment_command(ffmpeg, "file:" + str(source), tmp_path / "seg_000_%05d.mp4", 2, 10)
    command.remove("-re")
    command[command.index("-stream_loop") + 1] = "0"
    subprocess.run(command, check=True, timeout=60)
    segments = sorted(tmp_path.glob("seg_000_*.mp4"))
    assert len(segments) >= 2
    capture = cv2.VideoCapture(str(segments[0]))
    stamps = []
    while capture.read()[0]:
        stamps.append(capture.get(cv2.CAP_PROP_POS_MSEC) / 1000)
    capture.release()
    assert capture is not None and round(len(stamps) / 10) == 2
    assert all(abs(t - i / 10) < 0.006 for i, t in enumerate(stamps))
