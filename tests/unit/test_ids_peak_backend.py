"""`IdsPeakBackend` against a fake IDS peak SDK that behaves the way the
U3-34L0XCP-C was measured to (tests/fake_ids_peak.py): the control flow —
sensor modes, restart per capture, buffers — not the hardware."""

from __future__ import annotations

import numpy as np
import pytest

from caelum.cameras import ids_peak_backend
from caelum.cameras.base import CameraStalled, CaptureRequest
from caelum.cameras.ids_peak_backend import IdsPeakBackend, choose_pixel_format, parse_pixel_format
from caelum.config.schema import CameraConfig
from tests import fake_ids_peak
from tests.fake_ids_peak import HEIGHT, WIDTH, Camera, FakeSdk


def _install(monkeypatch, sdk: FakeSdk) -> FakeSdk:
    monkeypatch.setattr(ids_peak_backend, "ids_peak", sdk)
    monkeypatch.setattr(ids_peak_backend, "ids_peak_ipl", sdk)
    monkeypatch.setattr(ids_peak_backend, "ids_peak_ipl_extension", sdk)
    monkeypatch.setenv("GENICAM_GENTL64_PATH", "/fake/cti")
    monkeypatch.setenv("GENICAM_GENTL32_PATH", "/fake/cti")
    # Nothing in the fake takes time; don't wait five seconds for a frame
    # that is never coming.
    monkeypatch.setattr(ids_peak_backend, "_READOUT_MARGIN_S", 0.05)
    return sdk


@pytest.fixture
def sdk(monkeypatch) -> FakeSdk:
    return _install(monkeypatch, FakeSdk())


def _open(**camera_cfg) -> IdsPeakBackend:
    backend = IdsPeakBackend(CameraConfig(backend="ids_peak", wb_red_gain=1.0, wb_blue_gain=1.0, **camera_cfg))
    backend.open()
    return backend


# ---- pixel formats -------------------------------------------------------------


def test_pixel_formats_are_parsed():
    assert parse_pixel_format("BayerRG12g24IDS") == ("BayerRG12", 12, "RGGB")
    assert parse_pixel_format("BayerGB10g40IDS") == ("BayerGB10", 10, "GBRG")
    assert parse_pixel_format("BayerBG12p") == ("BayerBG12", 12, "BGGR")
    assert parse_pixel_format("BayerGR8") == ("BayerGR8", 8, "GRBG")
    assert parse_pixel_format("Mono12") == ("Mono12", 12, None)
    assert parse_pixel_format("RGB8") is None
    assert parse_pixel_format("BayerRG12g24IDS_I_A_B") is None  # ClearHDR's interleaved double frame


def test_the_deepest_raw_format_is_chosen():
    assert choose_pixel_format(["BayerRG8", "BayerRG10g40IDS", "BayerRG12g24IDS", "RGB8"]) == "BayerRG12g24IDS"
    assert choose_pixel_format(["BayerRG12g24IDS", "BayerRG12"]) == "BayerRG12g24IDS"
    assert choose_pixel_format(["Mono8", "Mono10"]) == "Mono10"
    assert choose_pixel_format(["RGB8", "YUV422_8"]) is None


# ---- open ------------------------------------------------------------------------


def test_open_reports_the_union_of_both_sensor_modes(sdk):
    backend = _open()
    caps = backend.capabilities
    assert caps.model == "U3-34LxXCP-C"
    assert caps.max_resolution == (WIDTH, HEIGHT)
    assert caps.exposure_us == (55, 120_030_000)
    assert caps.analogue_gain == (1.0, 31.6)
    assert caps.raw and caps.colour_gains
    # Probed LongExposure, then left in Default — set up for captures.
    camera = sdk.camera
    assert camera.loads == ["LongExposure", "Default"]
    assert camera.loaded_set == "Default"
    assert camera.pixel_format == "BayerRG12g24IDS"
    assert (camera.trigger_mode, camera.trigger_source) == ("On", "Software")
    assert camera.gain_selector == "AnalogAll"
    assert not camera.acquiring
    assert backend.frame_layout() == ((HEIGHT, WIDTH, 3), (HEIGHT, WIDTH * 2))


def test_camera_is_picked_by_serial_number(monkeypatch):
    sdk = _install(monkeypatch, FakeSdk(Camera(serial="111"), Camera(serial="222", model="other")))
    backend = _open(sensor_id="222")
    assert backend.capabilities.model == "other"
    backend.close()
    with pytest.raises(RuntimeError, match="serial number '333'.*#111.*#222"):
        _open(sensor_id="333")
    assert sdk.library_opens == 0


def test_a_camera_held_by_another_program_is_reported_as_such(monkeypatch):
    sdk = _install(monkeypatch, FakeSdk(Camera(openable=False)))
    with pytest.raises(RuntimeError, match="another program.*udev"):
        _open()
    assert sdk.library_opens == 0  # the failed open left nothing behind


def test_missing_gentl_producers_are_named(sdk, monkeypatch):
    monkeypatch.delenv("GENICAM_GENTL64_PATH")
    monkeypatch.delenv("GENICAM_GENTL32_PATH")
    monkeypatch.setattr(ids_peak_backend, "_gentl_directories", lambda: [])
    with pytest.raises(RuntimeError, match="IDS peak SDK is not installed.*ids_u3vgentl.cti.*/opt/ids-peak"):
        _open()


def test_gentl_path_is_filled_in_only_when_unset(monkeypatch):
    monkeypatch.setattr(ids_peak_backend, "_gentl_directories", lambda: ["/opt/ids-peak/lib/x/ids-peak/cti"])
    monkeypatch.setenv("GENICAM_GENTL64_PATH", "/mine")
    monkeypatch.setenv("GENICAM_GENTL32_PATH", "/mine")
    ids_peak_backend._setup_gentl_path()
    import os

    assert os.environ["GENICAM_GENTL64_PATH"] == "/mine"
    monkeypatch.delenv("GENICAM_GENTL64_PATH")
    monkeypatch.delenv("GENICAM_GENTL32_PATH")
    ids_peak_backend._setup_gentl_path()
    assert "/opt/ids-peak/lib/x/ids-peak/cti" in (
        os.environ.get("GENICAM_GENTL64_PATH"), os.environ.get("GENICAM_GENTL32_PATH")
    )


def test_missing_bindings_say_what_to_install(monkeypatch):
    monkeypatch.setattr(ids_peak_backend, "ids_peak", None)
    monkeypatch.delenv("CAELUM_RELEASES_DIR", raising=False)
    with pytest.raises(RuntimeError, match="pip install ids_peak ids_peak_ipl"):
        IdsPeakBackend(CameraConfig(backend="ids_peak"))


def test_a_managed_install_adds_missing_bindings_itself(monkeypatch, tmp_path):
    """Selecting the backend in the web UI of an installation made for
    another camera: the bindings are an extra the installer never added."""
    from caelum.update import releases

    sdk = _install(monkeypatch, FakeSdk())
    monkeypatch.setattr(ids_peak_backend, "ids_peak", None)
    monkeypatch.setattr(ids_peak_backend, "_last_install_attempt", None)
    monkeypatch.setenv("CAELUM_RELEASES_DIR", str(tmp_path))
    installed: list[str] = []
    succeed = False

    def install_extra(extra, _log):
        installed.append(extra)
        if not succeed:
            raise releases.UpdateError("pip exited with status 1")

    def load_bindings() -> bool:
        if succeed:
            monkeypatch.setattr(ids_peak_backend, "ids_peak", sdk)
        return succeed

    monkeypatch.setattr(releases, "install_extra", install_extra)
    monkeypatch.setattr(ids_peak_backend, "_load_bindings", load_bindings)

    # No network, say: the failure is reported with what to do by hand ...
    with pytest.raises(RuntimeError, match="pip exited with status 1.*pip install ids_peak"):
        IdsPeakBackend(CameraConfig(backend="ids_peak"))
    # ... and the capture loop's retries don't run pip again every few seconds.
    with pytest.raises(RuntimeError, match="installing them failed"):
        IdsPeakBackend(CameraConfig(backend="ids_peak"))
    assert installed == ["ids"]

    succeed = True
    monkeypatch.setattr(ids_peak_backend, "_last_install_attempt", None)  # the retry interval has passed
    backend = IdsPeakBackend(CameraConfig(backend="ids_peak"))
    backend.open()
    assert installed == ["ids", "ids"] and backend.capabilities.model == "U3-34LxXCP-C"


# ---- capture ---------------------------------------------------------------------


def test_capture_delivers_the_sensor_data_and_an_rgb_frame(sdk):
    backend = _open()
    backend.set_controls(200_000, 2.0)
    frame = backend.capture_frame()

    assert (frame.exposure_us, frame.analogue_gain) == (200_000, 2.0)
    assert frame.camera_model == "U3-34LxXCP-C"
    assert frame.raw_stream_config == {"format": "SRGGB12", "size": [WIDTH, HEIGHT], "stride": WIDTH * 2}
    assert frame.raw_bayer.dtype == np.uint8 and frame.raw_bayer.shape == (HEIGHT, WIDTH * 2)
    np.testing.assert_array_equal(frame.raw_bayer.view("<u2"), fake_ids_peak.mosaic(200_000, 2.0, 12))
    assert frame.image.dtype == np.uint8 and frame.image.shape == (HEIGHT, WIDTH, 3)
    # The fake scene is red: twice the signal on the red sites.
    red, green, blue = (int(v) for v in frame.image[HEIGHT // 2, WIDTH // 2])
    assert red > green == blue > 0

    meta = frame.camera_metadata
    assert meta["Make"] == "IDS"
    assert meta["SensorMode"] == "Default"
    assert meta["ColourGains"] == [1.0, 1.0]
    assert meta["SensorBlackLevels"] == [8 * 16] * 4  # 8 DN at 12 bits, as PiDNG wants it: in 16
    assert meta["SensorTemperature"] == 41.5
    # The exposure started one exposure before the frame arrived.
    assert frame.exposure_start_monotonic_ns == frame.sensor_timestamp_ns - 200_000_000
    assert set(backend.last_timings_ms) == {"start", "frame", "copy", "stop", "develop"}


def test_every_capture_restarts_the_acquisition(sdk):
    """Written while acquiring, exposure and gain would only show a frame
    later — so the camera is stopped between captures, and each frame is
    the first one after a start."""
    backend = _open()
    camera = sdk.camera
    for exposure_us, gain in ((1_000, 1.0), (50_000, 4.0), (50_000, 4.0), (900_000, 1.5)):
        backend.set_controls(exposure_us, gain)
        frame = backend.capture_frame()
        assert camera.delivered[-1][:2] == (exposure_us, gain)
        assert (frame.exposure_us, frame.analogue_gain) == (exposure_us, gain)
        # Stopped, unlocked, and the buffers given back.
        assert not camera.acquiring and camera.locked == 0
        assert not sdk.stream.started and sdk.stream.announced == []
    assert camera.writes_while_acquiring == []
    assert camera.triggers == 4  # one frame per capture, nothing sent that nobody wanted


def test_exposure_selects_the_sensor_mode(sdk):
    backend = _open()
    camera = sdk.camera
    camera.loads.clear()

    def capture(exposure_us: int) -> str:
        backend.set_controls(exposure_us, 3.0)
        frame = backend.capture_frame()
        assert frame.exposure_us == exposure_us
        assert camera.delivered[-1] == (exposure_us, 3.0, "BayerRG12g24IDS", camera.loaded_set)
        return frame.camera_metadata["SensorMode"]

    assert capture(500_000) == "Default"
    assert capture(1_500_000) == "Default"  # both modes have it: stay
    assert capture(30_000_000) == "LongExposure"
    # The user set put everything back to factory values; all of it is set again.
    assert (camera.trigger_mode, camera.trigger_source, camera.gain_selector) == ("On", "Software", "AnalogAll")
    assert capture(1_500_000) == "LongExposure"  # stay here too
    assert capture(120_000_000) == "LongExposure"
    assert capture(20_000) == "Default"
    assert camera.loads == ["LongExposure", "Default"]  # one load per change of mode, none in between


def test_out_of_range_requests_are_clamped_and_recorded(sdk):
    backend = _open()
    frame = backend.capture(CaptureRequest(exposure_us=600_000_000, analogue_gain=100.0))
    assert frame.exposure_us == 120_030_000
    assert frame.analogue_gain == 31.6
    assert frame.capture_settings["clamped"] == ["exposure_us", "analogue_gain"]
    assert frame.capture_settings["applied"]["raw"] is True


def test_frames_are_written_into_the_callers_buffers(sdk):
    backend = _open()
    backend.set_controls(100_000, 1.0)
    rgb_shape, raw_shape = backend.frame_layout()
    rgb = np.zeros(rgb_shape, dtype=np.uint8)
    raw = np.zeros(raw_shape, dtype=np.uint8)
    frame = backend.capture_frame_into(rgb, raw)
    # The very objects: that is how the capture loop knows nothing needs copying.
    assert frame.image is rgb and frame.raw_bayer is raw
    np.testing.assert_array_equal(raw.view("<u2"), fake_ids_peak.mosaic(100_000, 1.0, 12))
    assert rgb.any()

    # Buffers of the wrong shape are left alone and the frame brings its own.
    small = np.zeros((2, 2, 3), dtype=np.uint8)
    frame = backend.capture_frame_into(small, np.zeros((2, 4), dtype=np.uint8))
    assert frame.image is not small and frame.image.shape == rgb_shape
    assert frame.raw_bayer.shape == raw_shape


def test_white_balance_is_applied_on_the_host_and_recorded(sdk):
    backend = _open()
    backend.set_controls(100_000, 1.0)
    neutral = backend.capture_frame()
    backend.set_white_balance(0.5, 2.0)
    balanced = backend.capture_frame()
    assert balanced.camera_metadata["ColourGains"] == [0.5, 2.0]
    centre = (HEIGHT // 2, WIDTH // 2)
    assert balanced.image[centre][0] < neutral.image[centre][0]
    assert balanced.image[centre][2] > neutral.image[centre][2]
    # The sensor data is not touched by it.
    np.testing.assert_array_equal(balanced.raw_bayer, neutral.raw_bayer)

    # Per-capture gains win, and go away again.
    backend.set_request_colour_gains((1.5, 1.25))
    assert backend.capture_frame().camera_metadata["ColourGains"] == [1.5, 1.25]
    backend.set_request_colour_gains(None)
    assert backend.capture_frame().camera_metadata["ColourGains"] == [0.5, 2.0]


def test_no_frame_is_a_stall_and_leaves_the_camera_stopped(sdk):
    backend = _open()
    backend.set_controls(1_000, 1.0)
    sdk.camera.deliver = False
    with pytest.raises(CameraStalled, match="No frame"):
        backend.capture_frame()
    assert not sdk.camera.acquiring and sdk.camera.locked == 0
    # And works again once frames come.
    sdk.camera.deliver = True
    assert backend.capture_frame().exposure_us == 1_000


def test_incomplete_frames_are_taken_again(sdk):
    backend = _open()
    backend.set_controls(1_000, 1.0)
    sdk.camera.incomplete = 2
    frame = backend.capture_frame()
    assert sdk.camera.triggers == 3
    np.testing.assert_array_equal(frame.raw_bayer.view("<u2"), fake_ids_peak.mosaic(1_000, 1.0, 12))

    sdk.camera.incomplete = 10
    with pytest.raises(CameraStalled, match="incomplete"):
        backend.capture_frame()
    assert not sdk.camera.acquiring


def test_stale_frames_in_the_queue_are_dropped(sdk):
    backend = _open()
    backend.set_controls(1_000, 1.0)
    backend.capture_frame()
    sdk.camera.exposure = 77_000.0  # behind the backend's back
    original_start = sdk.stream.StartAcquisition

    def start_with_a_leftover():
        original_start()
        sdk.camera.acquiring = True
        sdk.camera.live = (5.0 * 1000, 1.0)
        sdk.camera.expose()  # a frame nobody asked for
        sdk.camera.acquiring = False

    sdk.stream.StartAcquisition = start_with_a_leftover
    frames_before = len(sdk.camera.delivered)
    frame = backend.capture_frame()
    assert len(sdk.camera.delivered) == frames_before + 2
    # The leftover was not handed out as this capture's frame.
    np.testing.assert_array_equal(frame.raw_bayer.view("<u2"), fake_ids_peak.mosaic(77_000, 1.0, 12))


def test_a_camera_without_user_sets_or_trigger_runs_free(monkeypatch):
    sdk = _install(monkeypatch, FakeSdk(Camera(user_sets=(), has_trigger=False)))
    backend = _open()
    assert backend.capabilities.exposure_us == (55, 1_999_000)
    assert sdk.camera.loads == []
    backend.set_controls(40_000, 2.0)
    frame = backend.capture_frame()
    assert frame.exposure_us == 40_000
    assert frame.camera_metadata["SensorMode"] is None
    assert sdk.camera.delivered[-1][:2] == (40_000, 2.0)


def test_close_releases_the_library_and_reopen_works(sdk):
    backend = _open()
    assert sdk.library_opens == 1
    backend.close()
    backend.close()  # harmless twice
    assert sdk.library_opens == 0
    backend.configure(CameraConfig(backend="ids_peak"))  # closed: nothing to reopen
    assert sdk.library_opens == 0
    backend.open()
    backend.configure(CameraConfig(backend="ids_peak", wb_red_gain=2.0))
    assert sdk.library_opens == 1
    backend.set_controls(1_000, 1.0)
    assert backend.capture_frame().camera_metadata["ColourGains"][0] == 2.0


def test_registry_builds_the_backend(sdk):
    from caelum.cameras.registry import create_camera_backend

    assert isinstance(create_camera_backend(CameraConfig(backend="ids_peak")), IdsPeakBackend)


def test_frames_go_into_a_dng_as_they_are(sdk):
    """The sensor data is laid out like picamera2's unpacked raw stream, so
    the DNG writer takes an IDS frame without knowing about IDS."""
    pytest.importorskip("pidng")
    from caelum.storage import dng_reader, dng_writer
    from tests.tiff_tags import read_ifd0

    backend = _open()
    backend.set_white_balance(1.8, 1.6)
    backend.set_controls(30_000_000, 2.0)
    frame = backend.capture_frame()
    data = dng_writer.build_dng(
        frame.raw_bayer, frame.raw_stream_config, frame.camera_metadata, captured_at=frame.captured_at,
        exposure_us=frame.exposure_us, analogue_gain=frame.analogue_gain, camera_model=frame.camera_model,
        compress=False,
    )
    info = dng_reader.parse(data)
    assert (info.width, info.height, info.bits_per_sample) == (WIDTH, HEIGHT, 12)
    assert info.cfa == (0, 1, 1, 2)  # RGGB
    assert info.black_levels == (8.0, 8.0, 8.0, 8.0)
    assert info.gains == pytest.approx((1.8, 1.6), abs=1e-3)
    np.testing.assert_array_equal(dng_reader.bayer(data, info), frame.raw_bayer.view("<u2"))
    tags = read_ifd0(data)
    assert tags[271] == "IDS"
    assert tags[272] == "U3-34LxXCP-C"


def test_capture_worker_runs_the_backend_into_the_sinks_slots(sdk):
    """The whole loop on the fake camera: the default program, exposure
    regulation, and frames written straight into the sink's memory."""
    import time

    from caelum.capture.worker import CaptureWorker
    from caelum.control.exposure import ExposureController
    from caelum.control.storage_policy import StoragePolicy
    from caelum.processing.jobs import FrameSlot

    from .test_capture_timing import _Config, _config, _RecordingSink, _Sky

    class _SlotSink(_RecordingSink):
        def __init__(self) -> None:
            super().__init__()
            self.submissions: list = []
            self.reserved = 0

        def reserve(self, rgb_shape, raw_shape):
            self.reserved += 1
            raw = np.zeros(raw_shape, dtype=np.uint8) if raw_shape is not None else None
            return FrameSlot(index=self.reserved, generation=0, rgb=np.zeros(rgb_shape, dtype=np.uint8), raw=raw)

        def submit(self, submission) -> bool:
            self.submissions.append(submission)
            return super().submit(submission)

    sink = _SlotSink()
    cfg = _config(0.1)
    cfg = cfg.model_copy(update={"camera": cfg.camera.model_copy(update={"backend": "ids_peak"})})
    worker = CaptureWorker(
        camera_factory=IdsPeakBackend,
        config_manager=_Config(cfg),
        skystate_calculator=_Sky(),
        exposure_controller=ExposureController(),
        storage_policy=StoragePolicy(),
        frame_sink=sink,
    )
    worker.start()
    try:
        deadline = time.monotonic() + 10.0
        while len(sink.times) < 3 and time.monotonic() < deadline:
            time.sleep(0.02)
    finally:
        worker.request_stop()
        worker.join(2)

    assert len(sink.submissions) >= 3
    for submission in sink.submissions[:3]:
        raw = submission.raw
        assert submission.slot is not None
        assert raw.image is submission.slot.rgb and raw.raw_bayer is submission.slot.raw
        assert raw.raw_stream_config["format"] == "SRGGB12"
        # What the frame says it was taken with is what the sensor ran with.
        assert (raw.exposure_us, raw.analogue_gain) in [(int(e), g) for e, g, *_ in sdk.camera.delivered]
        np.testing.assert_array_equal(
            raw.raw_bayer.view("<u2"), fake_ids_peak.mosaic(raw.exposure_us, raw.analogue_gain, 12)
        )
    assert sdk.camera.writes_while_acquiring == []
    assert not sdk.camera.acquiring and sdk.library_opens == 0  # closed with the worker
