"""Focus preview: sharpness metrics, the session lease, the capture worker
handing the camera over and back, and `/ws/focus` end to end."""

from __future__ import annotations

import asyncio
import dataclasses
import json
import time

import cv2
import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from caelum.api.routes import focus as focus_route
from caelum.cameras.base import FocusSettings, roi_pixels
from caelum.cameras.mock_backend import MockCameraBackend
from caelum.capture.worker import CaptureWorker
from caelum.control.exposure import ExposureController
from caelum.control.storage_policy import StoragePolicy
from caelum.focus import session as focus_session
from caelum.focus.metrics import measure
from caelum.focus.session import FocusController, FocusRequest

from .test_capture_timing import _Config, _config, _RecordingSink, _Sky


def _star_field(sigma: float, seed: int = 1) -> np.ndarray:
    rng = np.random.default_rng(seed)
    image = rng.normal(20.0, 2.0, (400, 400)).astype(np.float32)
    stars = np.zeros_like(image)
    for y, x in [(60, 80), (200, 150), (300, 320), (120, 300), (330, 60)]:
        stars[y, x] = 150.0 * 2 * np.pi * sigma * sigma  # peak ~150
    stars = cv2.GaussianBlur(stars, (0, 0), sigma)
    return np.clip(image + stars, 0, 255).astype(np.uint8)


def test_hfd_grows_with_defocus():
    sharp = measure(_star_field(1.2))
    soft = measure(_star_field(3.0))
    assert sharp.stars >= 3 and soft.stars >= 3
    assert sharp.hfd_px is not None and soft.hfd_px is not None
    assert sharp.hfd_px < soft.hfd_px
    assert sharp.sharpness > soft.sharpness


def test_no_stars_no_hfd():
    flat = np.full((200, 200), 30, np.uint8)
    metrics = measure(flat)
    assert metrics.hfd_px is None and metrics.stars == 0


def test_roi_pixels_stays_inside():
    assert roi_pixels((0.9, 0.9, 0.5, 0.5), 100, 100) == (90, 90, 10, 10)
    assert roi_pixels((0.0, 0.0, 1.0, 1.0), 640, 480) == (0, 0, 640, 480)


def _request(**camera) -> FocusRequest:
    return FocusRequest(camera=FocusSettings(exposure_us=camera.pop("exposure_us", 1000), **camera))


def test_lease_ends_when_not_renewed():
    now = [0.0]
    controller = FocusController(clock=lambda: now[0])
    loop = asyncio.new_event_loop()
    try:
        lease = controller.claim(_request(), loop)
        assert controller.requested
        now[0] += focus_session.LEASE_TIMEOUT_S - 1
        lease.renew()
        now[0] += focus_session.LEASE_TIMEOUT_S - 1
        assert controller.requested
        now[0] += 2
        assert not controller.requested
        assert lease.ended
    finally:
        loop.close()


def test_newest_claim_takes_over():
    controller = FocusController()
    loop = asyncio.new_event_loop()
    try:
        first = controller.claim(_request(), loop)
        second = controller.claim(_request(exposure_us=5000), loop)
        assert first.ended and not second.ended
        token, request, changed = controller.take_request()
        assert token == second.token and request.camera.exposure_us == 5000 and changed
    finally:
        loop.close()


def _worker(sink: _RecordingSink) -> CaptureWorker:
    return CaptureWorker(
        camera_factory=lambda _cfg: MockCameraBackend(),
        config_manager=_Config(_config(0.2)),
        skystate_calculator=_Sky(),
        exposure_controller=ExposureController(),
        storage_policy=StoragePolicy(),
        frame_sink=sink,
    )


def _wait(condition, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


def test_worker_streams_focus_frames_in_memory_only_and_resumes():
    sink = _RecordingSink()
    worker = _worker(sink)
    loop = asyncio.new_event_loop()
    worker.start()
    try:
        _wait(lambda: len(sink.times) >= 1)
        lease = worker.focus.claim(_request(exposure_us=20_000, roi=(0.25, 0.25, 0.5, 0.5)), loop)
        _wait(lambda: (u := worker.focus.latest) is not None and u.seq >= 3)
        stored_during = len(sink.times)
        update = worker.focus.latest
        assert update.jpeg[:2] == b"\xff\xd8"
        assert (update.meta["width"], update.meta["height"]) == (160, 120)  # half the mock's 320x240
        assert worker.focus.status.state == "running"
        time.sleep(0.3)
        # Nothing reached the sink while focusing.
        assert len(sink.times) == stored_during
        lease.release()
        _wait(lambda: worker.focus.status.state == "ended")
        _wait(lambda: len(sink.times) > stored_during)
        assert worker.focus.latest is None
    finally:
        worker.request_stop()
        worker.join(2)
        loop.close()


def test_worker_clamps_focus_exposure():
    camera = MockCameraBackend()
    clamped = CaptureWorker._clamp_focus(camera, FocusSettings(exposure_us=60_000_000, analogue_gain=500.0))
    assert clamped.exposure_us == 5_000_000 and clamped.analogue_gain == 64.0
    assert dataclasses.replace(clamped, exposure_us=1).exposure_us == 1


@pytest.fixture
def focus_client():
    sink = _RecordingSink()
    worker = _worker(sink)
    app = FastAPI()
    app.include_router(focus_route.router)
    cfg = worker._config_manager.current
    app.state.config_manager = _Config(cfg.model_copy(update={"auth": cfg.auth.model_copy(update={"enabled": False})}))
    app.state.capture_worker = worker
    worker.start()
    try:
        with TestClient(app) as client:
            yield client, worker, sink
    finally:
        worker.request_stop()
        worker.join(2)


def test_ws_focus_streams_acked_frames(focus_client):
    client, worker, _sink = focus_client
    with client.websocket_connect("/ws/focus") as ws:
        ws.send_text(json.dumps({"type": "settings", "exposure_us": 10_000, "roi": [0, 0, 1, 1], "max_size": 200}))
        frames = []
        while len(frames) < 3:
            message = json.loads(ws.receive_text())
            if message["type"] != "frame":
                assert message["type"] == "status"
                continue
            jpeg = ws.receive_bytes()
            assert jpeg[:2] == b"\xff\xd8"
            assert message["width"] == 200 and message["age_ms"] is not None
            assert "hfd_px" in message["metrics"]
            frames.append(message["seq"])
            ws.send_text(json.dumps({"type": "ack", "seq": message["seq"]}))
        assert frames == sorted(frames) and len(set(frames)) == 3
    _wait(lambda: worker.focus.status.state == "ended")


def test_render_without_metrics():
    from caelum.cameras.base import FocusFrame

    frame = FocusFrame(
        luma=_star_field(1.5), exposure_us=1000, analogue_gain=1.0, exposure_end_monotonic_ns=0, roi=(0, 0, 1, 1)
    )
    update = focus_session.render(frame, dataclasses.replace(_request(), metrics=False))
    assert update.meta["metrics"] is None and update.jpeg[:2] == b"\xff\xd8"
    assert focus_session.render(frame, _request()).meta["metrics"]["stars"] >= 3


def test_ws_focus_rejects_bad_settings(focus_client):
    client, worker, _sink = focus_client
    with client.websocket_connect("/ws/focus") as ws:
        ws.send_text(json.dumps({"type": "settings", "exposure_us": 1000, "roi": [0.5, 0.5, 0, 1]}))
        assert json.loads(ws.receive_text())["type"] == "error"
    assert not worker.focus.requested
