"""Raspberry Pi camera backend via picamera2/libcamera.

Only importable where `picamera2` is installed (the `picamera2` extra,
ARM-only) — see registry.py for the lazy import that keeps this module out
of the way on dev machines. Not exercised by the test suite against real
hardware (the leak-cleanup path is, with a fake `Picamera2`); validate on
real hardware per the project plan's verification checklist.

Each capture delivers both the ISP-processed "main" RGB stream and the
sensor's full-resolution raw Bayer stream of the same exposure — the raw
buffer is copied out (so the request can be released straight away) and
later written as DNG by the processing worker.

Captures are on demand — see `Picamera2Backend`.
"""

from __future__ import annotations

import atexit
import logging
import os
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np

from caelum.config.schema import CameraConfig

from .base import CameraBackend, CameraCapabilities, CameraStalled, FocusFrame, FocusSettings, RawFrame, roi_pixels

try:
    from picamera2 import MappedArray, Picamera2
except ImportError as exc:  # pragma: no cover - exercised only on real hardware
    Picamera2 = None  # type: ignore[assignment,misc]
    MappedArray = None  # type: ignore[assignment,misc]
    _import_error: Exception | None = exc
else:
    _import_error = None

logger = logging.getLogger(__name__)

# Frame length beyond the exposure itself, per capture.
_FRAME_MARGIN_US = 100_000
# A frame whose exposure/gain is further than this from the request isn't
# the one asked for; at most `_MAX_EXTRA_FRAMES` more are taken.
_MATCH_TOLERANCE = 0.05
_MAX_EXTRA_FRAMES = 2
# A frame not delivered within its exposure plus this is never coming.
_FRAME_GRACE_S = 3.0

_BAYER_ORDERS = ("RGGB", "BGGR", "GRBG", "GBRG")

# Focus preview: never faster than this (the full-resolution sensor mode
# of an IMX477 tops out around 10 fps anyway), and a few buffers only —
# every frame that waits in a queue is latency.
_FOCUS_MIN_FRAME_US = 100_000
_FOCUS_BUFFERS = 3

# Set when an open or a capture failed in a way that can leave libcamera's
# process-wide camera manager with a stale view of the sensor — see
# `_reset_camera_manager`.
_manager_suspect = False


def _reset_camera_manager() -> None:
    """Drop picamera2's process-wide libcamera CameraManager so the next
    camera open enumerates the sensor afresh.

    If the manager is first created while another process holds the camera
    (it happens right after boot), libcamera can't set the sensor's controls
    while enumerating ("Unable to set controls: Device or resource busy") and
    keeps the sensor's unflipped formats; every later open in this process
    then configures a raw stream (SRGGB) that doesn't match what the rotated
    sensor delivers (SBGGR), and capture hangs. Only safe with no camera
    open — called from `open()`, after the previous one was closed."""
    manager = getattr(Picamera2, "_cm", None)
    if manager is None or getattr(manager, "cameras", None):
        return
    try:
        manager.reset()
        logger.info("Reset the libcamera camera manager")
    except Exception:  # noqa: BLE001
        logger.warning("Resetting the libcamera camera manager failed", exc_info=True)


def _cleanup_failed_init(cam: Any) -> None:
    """Undo what a `Picamera2()` constructor that raised had already set up.

    `Picamera2.__init__` opens a notification pipe and registers itself with
    the process-wide camera manager *before* acquiring the camera. When the
    acquire fails (e.g. "Device or resource busy" because another process
    owns the camera) it raises, the half-built object is unreachable, and
    its `close()` returns early because `is_open` is still False — so the
    two pipe fds and the manager entry leak. Retried once a second, that
    exhausts the process's fd limit in under 20 minutes and takes the HTTP
    server down with it."""
    camera = getattr(cam, "camera", None)
    if camera is not None and getattr(cam, "is_open", False):
        try:
            camera.release()
        except Exception:  # noqa: BLE001 - best effort, the camera may never have been acquired
            pass
    idx = getattr(cam, "camera_idx", None)
    manager = getattr(type(cam), "_cm", None)
    if idx is not None and manager is not None and idx in getattr(manager, "cameras", {}):
        try:
            manager.cleanup(idx)
        except Exception:  # noqa: BLE001
            logger.debug("Camera manager cleanup after failed open raised", exc_info=True)
    reader = getattr(cam, "notifymeread", None)
    if reader is not None:
        try:
            reader.close()
        except OSError:
            pass
    elif getattr(cam, "notifyme_r", None) is not None:
        try:
            os.close(cam.notifyme_r)
        except OSError:
            pass
    if getattr(cam, "notifyme_w", None) is not None:
        try:
            os.close(cam.notifyme_w)
        except OSError:
            pass
    close = getattr(cam, "close", None)
    if close is not None:
        atexit.unregister(close)


def _construct_picamera2(factory: Any) -> Any:
    """`factory()`, but cleaning up after it if it raises — see
    `_cleanup_failed_init`."""
    cam = factory.__new__(factory)
    try:
        cam.__init__()
    except Exception:
        _cleanup_failed_init(cam)
        raise
    return cam


def _plain(value: Any) -> Any:
    """libcamera metadata -> JSON-able Python values (tuples become lists,
    numpy scalars become Python scalars), so it can cross a process
    boundary and land in a sidecar unchanged."""
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, (bool, int, float, str)) or value is None:
        return value
    return str(value)


class Picamera2Backend(CameraBackend):
    """Captures on demand: the camera stays stopped between captures, and
    each `capture_frame()` starts it with the controls set beforehand, takes
    the first frame and stops it again.

    libcamera writes the start controls to the sensor before the first frame,
    so that frame already has exactly the requested exposure and gain — no
    pipeline latency. (A continuously running camera applies a change only
    6–7 frames later: with long frames, minutes.) The cost is ~0.2 s of
    start/readout overhead per capture on top of the exposure itself."""

    def __init__(self, cfg: CameraConfig) -> None:
        if Picamera2 is None:
            raise RuntimeError(
                "picamera2 is not installed — install the 'picamera2' extra on a Raspberry Pi"
            ) from _import_error
        self.capabilities = CameraCapabilities(max_resolution=cfg.resolution, supports_streaming=True)
        self._resolution = cfg.resolution
        self._wb_auto = cfg.wb_auto
        self._wb_red_gain = cfg.wb_red_gain
        self._wb_blue_gain = cfg.wb_blue_gain
        self._picam2: Picamera2 | None = None
        self._raw_config: dict[str, Any] | None = None
        self._main_config: dict[str, Any] | None = None
        #: Copying straight from the camera buffers into the caller's (see
        #: `_copy_out`): None until checked on the first frame.
        self._direct_copy: bool | None = None
        self._model = ""
        self._requested: tuple[int, float] | None = None
        self._request_gains = False
        #: The focus preview's settings while it runs (the camera is then
        #: started and streaming, in a video configuration).
        self._focus_settings: FocusSettings | None = None
        self._focus_size: tuple[int, int] | None = None

    def open(self) -> None:
        global _manager_suspect
        if _manager_suspect:
            _reset_camera_manager()
            _manager_suspect = False
        try:
            picam2 = _construct_picamera2(Picamera2)
        except Exception:
            _manager_suspect = True  # e.g. busy: the manager may now hold stale sensor state
            raise
        self._picam2 = picam2
        try:
            # The raw stream's Bayer order has to match what the sensor
            # really delivers. With a sensor mounted rotated (IMX477 here
            # reports Rotation 180, compensated by flipping it both ways)
            # picamera2 gets it wrong: it takes the order from sensor modes
            # read at start-up, in whatever flip state the sensor was left —
            # SRGGB after a fresh boot, while libcamera then selects SBGGR. A
            # mismatch makes Unicam reject every buffer ("Failed to queue
            # buffer ... Invalid argument") and capture hangs inside
            # libcamera. libcamera's own validated configuration has the
            # right order, so configure, read it back, and if picamera2's
            # request differs, configure again with exactly that.
            self._configure(None)
        except Exception:
            self._picam2 = None
            try:
                if picam2.started:
                    picam2.stop()
                picam2.close()
            except Exception:  # noqa: BLE001
                logger.debug("picamera2 close after failed open raised", exc_info=True)
            raise
        self._model = str(picam2.camera_properties.get("Model", "") or "")
        self.capabilities = self._read_capabilities(picam2)
        logger.info("picamera2 raw stream: %s", self._raw_config)
        self.set_white_balance(self._wb_red_gain, self._wb_blue_gain, auto=self._wb_auto)

    def _read_capabilities(self, picam2: Any) -> CameraCapabilities:
        controls = getattr(picam2, "camera_controls", None) or {}

        def bounds(name: str, cast):
            entry = controls.get(name)
            try:
                low, high = cast(entry[0]), cast(entry[1])
            except (TypeError, IndexError, ValueError):
                return None
            return (low, high) if high > low else None

        return CameraCapabilities(
            max_resolution=self._resolution,
            supports_streaming=True,
            model=self._model,
            exposure_us=bounds("ExposureTime", int),
            analogue_gain=bounds("AnalogueGain", float),
            raw=self._raw_config is not None,
            colour_gains=True,
        )

    def _configure(self, raw_format: str | None) -> None:
        assert self._picam2 is not None
        raw = {} if raw_format is None else {"format": raw_format}
        self._picam2.configure(self._picam2.create_still_configuration(main={"size": self._resolution}, raw=raw))
        requested = str((self._picam2.camera_configuration().get("raw") or {}).get("format", ""))
        actual = self._libcamera_raw_format()
        if actual and requested and actual != requested:
            if raw_format is not None:
                raise RuntimeError(f"libcamera keeps adjusting the raw format ({requested} -> {actual})")
            logger.info("Raw format %s adjusted by libcamera to %s — reconfiguring with it", requested, actual)
            self._configure(actual)
            return
        main_cfg = self._picam2.camera_configuration().get("main") or {}
        self._main_config = {
            "format": str(main_cfg.get("format", "")),
            "size": tuple(int(v) for v in main_cfg.get("size", (0, 0))),
            "stride": int(main_cfg.get("stride", 0)),
        } if main_cfg.get("stride") else None
        raw_cfg = self._picam2.camera_configuration().get("raw") or {}
        self._raw_config = {
            "format": str(raw_cfg.get("format", "")),
            "size": list(raw_cfg.get("size", (0, 0))),
            "stride": int(raw_cfg.get("stride", 0)),
        } if raw_cfg else None

    def _libcamera_raw_format(self) -> str | None:
        """The raw stream's pixel format as libcamera validated it."""
        assert self._picam2 is not None
        config = getattr(self._picam2, "libcamera_config", None)
        if config is None:
            return None
        for i in range(config.size):
            fmt = str(config.at(i).pixel_format)
            if any(order in fmt for order in _BAYER_ORDERS):
                return fmt
        return None

    def close(self) -> None:
        if self._picam2 is not None:
            try:
                if self._picam2.started:
                    self._picam2.stop()
            finally:
                self._picam2.close()
                self._picam2 = None

    def configure(self, cfg: CameraConfig) -> None:
        self._resolution = cfg.resolution
        self._wb_auto = cfg.wb_auto
        self._wb_red_gain = cfg.wb_red_gain
        self._wb_blue_gain = cfg.wb_blue_gain
        if self._picam2 is not None:
            self.close()
            self.open()

    def set_controls(self, exposure_us: int, analogue_gain: float) -> None:
        """Takes effect at the next `capture_frame()` (the camera is stopped
        in between)."""
        assert self._picam2 is not None, "set_controls() called before open()"
        # The frame just long enough for the exposure, so the one frame
        # taken per start isn't stretched by a default frame rate.
        frame_us = int(exposure_us) + _FRAME_MARGIN_US
        self._picam2.set_controls(
            {
                "AeEnable": False,  # the app owns exposure, never the camera's built-in AE
                "ExposureTime": int(exposure_us),
                "AnalogueGain": float(analogue_gain),
                "FrameDurationLimits": (frame_us, frame_us),
            }
        )
        self._requested = (int(exposure_us), float(analogue_gain))

    def set_white_balance(self, red_gain: float, blue_gain: float, auto: bool = False) -> None:
        assert self._picam2 is not None, "set_white_balance() called before open()"
        self._wb_auto = auto
        self._wb_red_gain = red_gain
        self._wb_blue_gain = blue_gain
        if auto:
            # Never enable libcamera's AWB here. It needs a run of frames to
            # converge, which one-frame captures never give it — and worse,
            # with AwbEnable on, the first frame after start() never arrives
            # at all (IMX477 on a Pi 4: every capture stalls). Fixed gains
            # it is, whatever the config says.
            logger.warning(
                "Auto white balance is not possible with on-demand captures — using the fixed gains "
                "(%.2f, %.2f); set them in the camera settings",
                red_gain,
                blue_gain,
            )
        self._picam2.set_controls({"AwbEnable": False, "ColourGains": (red_gain, blue_gain)})

    def set_request_colour_gains(self, gains: tuple[float, float] | None) -> None:
        assert self._picam2 is not None, "set_request_colour_gains() called before open()"
        if gains is not None:
            self._picam2.set_controls({"AwbEnable": False, "ColourGains": (float(gains[0]), float(gains[1]))})
            self._request_gains = True
        elif self._request_gains:
            # Back to the configured white balance (without touching it).
            self._request_gains = False
            self._picam2.set_controls({"AwbEnable": False, "ColourGains": (self._wb_red_gain, self._wb_blue_gain)})

    def _matches_request(self, meta: dict[str, Any]) -> bool:
        if self._requested is None:
            return True
        exposure_us, gain = self._requested
        return (
            abs(float(meta.get("ExposureTime", 0)) - exposure_us) <= _MATCH_TOLERANCE * exposure_us
            and abs(float(meta.get("AnalogueGain", 0.0)) - gain) <= _MATCH_TOLERANCE * gain
        )

    def _next_request(self, wait_s: float) -> Any:
        assert self._picam2 is not None
        try:
            return self._picam2.capture_request(wait=wait_s)
        except TimeoutError as exc:
            global _manager_suspect
            _manager_suspect = True
            # The timed-out capture job stays first in picamera2's job list,
            # and stop() queues behind it — waiting for a frame that never
            # comes. Drop it so the camera can be stopped and closed.
            self._picam2.cancel_all_and_flush()
            raise CameraStalled(f"No frame from the camera within {wait_s:.1f}s") from exc

    def frame_layout(self) -> tuple[tuple[int, ...], tuple[int, ...] | None] | None:
        if self._main_config is None or self._direct_copy is False:
            return None
        width, height = self._main_config["size"]
        raw_shape = None
        if self._raw_config is not None:
            raw_shape = (int(self._raw_config["size"][1]), int(self._raw_config["stride"]))
        return (height, width, 3), raw_shape

    def capture_frame(self) -> RawFrame:
        return self._capture(None)

    def capture_frame_into(self, rgb: np.ndarray, raw: np.ndarray | None) -> RawFrame:
        return self._capture((rgb, raw))

    def _capture(self, into: tuple[np.ndarray, np.ndarray | None] | None) -> RawFrame:
        assert self._picam2 is not None, "capture_frame() called before open()"
        picam2 = self._picam2
        wait_s = (self._requested[0] / 1e6 if self._requested else 0.0) + _FRAME_GRACE_S
        t_start = time.perf_counter()
        picam2.start()
        try:
            t_started = time.perf_counter()
            request = self._next_request(wait_s)
            # The first frame normally carries the start controls already; if
            # the sensor ever disagrees, give it a frame or two more.
            for _ in range(_MAX_EXTRA_FRAMES):
                if self._matches_request(request.get_metadata()):
                    break
                logger.warning("First frame after start not at the requested exposure/gain — taking another")
                request.release()
                request = self._next_request(wait_s)
            t_frame = time.perf_counter()
            try:
                image, raw = self._copy_out(request, into)
                meta = request.get_metadata()
            finally:
                request.release()
            t_copied = time.perf_counter()
        finally:
            picam2.stop()
        t_stopped = time.perf_counter()
        self.last_timings_ms = {
            "start": (t_started - t_start) * 1e3,
            # Exposure and readout, plus any extra frames taken.
            "frame": (t_frame - t_started) * 1e3,
            # Out of the camera's buffers, and the release.
            "copy": (t_copied - t_frame) * 1e3,
            "stop": (t_stopped - t_copied) * 1e3,
        }

        exposure_us = int(meta.get("ExposureTime", 0))
        # SensorTimestamp is CLOCK_MONOTONIC at the end of the exposure.
        # captured_at is the *start* of the exposure, in wall-clock time —
        # what the capture grid schedules and what the frame is named after.
        sensor_ts = int(meta.get("SensorTimestamp", 0))
        captured_at = datetime.now(UTC)
        exposure_start_ns = None
        if sensor_ts:
            lag_ns = time.monotonic_ns() - sensor_ts
            if 0 <= lag_ns < 3_600_000_000_000:
                captured_at -= timedelta(microseconds=lag_ns // 1000 + exposure_us)
            exposure_start_ns = sensor_ts - exposure_us * 1000

        return RawFrame(
            image=image,
            exposure_us=exposure_us,
            analogue_gain=float(meta.get("AnalogueGain", 0.0)),
            sensor_timestamp_ns=sensor_ts,
            captured_at=captured_at,
            raw_bayer=raw,
            raw_stream_config=dict(self._raw_config) if self._raw_config is not None else None,
            camera_metadata=_plain(meta),
            camera_model=self._model,
            exposure_start_monotonic_ns=exposure_start_ns,
        )

    # ---- focus preview -----------------------------------------------------------

    def start_focus(self, settings: FocusSettings) -> None:
        """Stream from the full-resolution sensor mode, the ISP cropping the
        ROI (`ScalerCrop`) and scaling it to at most `max_size` — so a small
        ROI arrives 1:1 and nothing but its pixels is ever copied out. The
        YUV420 main stream's Y plane is the luminance the preview needs."""
        assert self._picam2 is not None, "start_focus() called before open()"
        picam2 = self._picam2
        if picam2.started:
            picam2.stop()
        crop = self._scaler_crop(settings.roi)
        out_w, out_h = self._focus_output_size(crop[2], crop[3], settings.max_size)
        sensor_size = tuple(picam2.sensor_resolution)
        config = picam2.create_video_configuration(
            main={"size": (out_w, out_h), "format": "YUV420"},
            raw={"size": sensor_size},
            buffer_count=_FOCUS_BUFFERS,
            queue=False,
        )
        picam2.align_configuration(config)
        picam2.configure(config)
        main_cfg = picam2.camera_configuration().get("main") or {}
        self._focus_size = tuple(int(v) for v in main_cfg.get("size", (out_w, out_h)))
        self._focus_settings = settings
        picam2.set_controls(self._focus_controls(settings, crop))
        picam2.start()
        logger.info(
            "Focus preview started: crop %s of the sensor -> %dx%d, exposure %d us, gain %.2f",
            crop, *self._focus_size, settings.exposure_us, settings.analogue_gain,
        )

    def update_focus(self, settings: FocusSettings) -> None:
        current = self._focus_settings
        if current is None or self._picam2 is None or not self._picam2.started:
            self.start_focus(settings)
            return
        crop = self._scaler_crop(settings.roi)
        same_shape = (current.max_size == settings.max_size and self._focus_size is not None
                      and self._focus_size == self._focus_output_size(crop[2], crop[3], settings.max_size))
        if not same_shape:
            # A different output size needs a new configuration.
            self.start_focus(settings)
            return
        self._picam2.set_controls(self._focus_controls(settings, crop))
        self._focus_settings = settings

    def focus_frame(self) -> FocusFrame:
        settings = self._focus_settings
        assert self._picam2 is not None and settings is not None, "focus_frame() called before start_focus()"
        wait_s = max(settings.exposure_us, _FOCUS_MIN_FRAME_US) / 1e6 + _FRAME_GRACE_S
        request = self._next_request(wait_s)
        try:
            width, height = self._focus_size or (0, 0)
            # YUV420 comes as one (h * 3/2, stride) array: the first h rows
            # are Y. One copy of just the visible part.
            yuv = request.make_array("main")
            luma = np.ascontiguousarray(yuv[:height, :width])
            meta = request.get_metadata()
        finally:
            request.release()
        exposure_us = int(meta.get("ExposureTime", 0))
        return FocusFrame(
            luma=luma,
            exposure_us=exposure_us,
            analogue_gain=float(meta.get("AnalogueGain", 0.0)),
            exposure_end_monotonic_ns=int(meta.get("SensorTimestamp", 0)) or time.monotonic_ns(),
            roi=settings.roi,
        )

    def stop_focus(self) -> None:
        """Back to the still configuration on-demand captures use."""
        self._focus_settings = None
        self._focus_size = None
        if self._picam2 is None:
            return
        if self._picam2.started:
            self._picam2.stop()
        self._configure(None)
        self._requested = None
        self.set_white_balance(self._wb_red_gain, self._wb_blue_gain, auto=self._wb_auto)

    def _scaler_crop(self, roi: tuple[float, float, float, float]) -> tuple[int, int, int, int]:
        """`roi` in the sensor coordinates `ScalerCrop` takes, inside the
        largest crop the pipeline allows."""
        assert self._picam2 is not None
        props = self._picam2.camera_properties
        maximum = props.get("ScalerCropMaximum") or (0, 0, *props.get("PixelArraySize", self._resolution))
        x0, y0, width, height = (int(v) for v in maximum)
        x, y, w, h = roi_pixels(roi, width, height)
        # Even values: the crop starts on a whole Bayer quad.
        return x0 + (x & ~1), y0 + (y & ~1), max(2, w & ~1), max(2, h & ~1)

    @staticmethod
    def _focus_output_size(width: int, height: int, max_size: int) -> tuple[int, int]:
        scale = min(1.0, max_size / max(width, height))
        # The ISP wants even sizes (and picamera2 aligns the width further).
        return max(64, int(width * scale) & ~1), max(64, int(height * scale) & ~1)

    def _focus_controls(self, settings: FocusSettings, crop: tuple[int, int, int, int]) -> dict[str, Any]:
        frame_us = max(int(settings.exposure_us), _FOCUS_MIN_FRAME_US)
        controls: dict[str, Any] = {
            "AeEnable": False,
            "AwbEnable": False,
            "ExposureTime": int(settings.exposure_us),
            "AnalogueGain": float(settings.analogue_gain),
            "FrameDurationLimits": (frame_us, frame_us),
            "ScalerCrop": crop,
        }
        available = getattr(self._picam2, "camera_controls", None) or {}
        if "Sharpness" in available:
            # The ISP's sharpening would sharpen the very blur being judged.
            controls["Sharpness"] = 0.0
        return controls

    # ---- getting the pixels out of the request -------------------------------

    def _copy_out(
        self, request: Any, into: tuple[np.ndarray, np.ndarray | None] | None
    ) -> tuple[np.ndarray, np.ndarray | None]:
        """The frame's image and raw buffer, copied out before the request
        is released: into `into` straight from the mapped buffers when given
        (one copy), else with picamera2's `make_array`. The first direct
        copy is checked against `make_array`; any mismatch or error and
        direct copies are off for this camera."""
        if into is None or self._direct_copy is False:
            return self._make_arrays(request)
        try:
            image, raw = self._copy_direct(request, *into)
        except Exception:  # noqa: BLE001 - never lose a frame to this; fall back for good
            logger.exception("Copying straight out of the camera buffers failed — using picamera2's copies")
            self._direct_copy = False
            return self._make_arrays(request)
        if self._direct_copy is None:
            expected = self._make_arrays(request)
            same_raw = (raw is None and expected[1] is None) or (
                raw is not None and expected[1] is not None and np.array_equal(raw, expected[1])
            )
            if not (np.array_equal(image, expected[0]) and same_raw):
                logger.error(
                    "Direct copy out of the camera buffers differs from picamera2's (main %s, raw %s) — "
                    "using picamera2's copies", self._main_config, self._raw_config,
                )
                self._direct_copy = False
                return expected
            self._direct_copy = True
            logger.info("Frames are copied straight from the camera buffers into shared memory")
        return image, raw

    def _make_arrays(self, request: Any) -> tuple[np.ndarray, np.ndarray | None]:
        # make_array copies out of the mapped buffer (make_buffer is an
        # np.array() of it), so both survive the release.
        image = request.make_array("main")
        raw = request.make_array("raw") if self._raw_config is not None else None
        # picamera2's "main" stream for a still configuration is ISP-processed
        # (already debayered); drop an alpha channel if the platform's default
        # format includes one, keeping RGB order.
        if image.ndim == 3 and image.shape[2] == 4:
            image = image[:, :, :3]
        return np.ascontiguousarray(image), raw

    def _copy_direct(
        self, request: Any, rgb: np.ndarray, raw: np.ndarray | None
    ) -> tuple[np.ndarray, np.ndarray | None]:
        assert self._main_config is not None
        height, width = rgb.shape[:2]
        stride = self._main_config["stride"]
        bpp = 4 if self._main_config["format"] in ("XBGR8888", "XRGB8888") else 3
        with MappedArray(request, "main", reshape=False, write=False) as mapped:
            rows = mapped.array[: height * stride].reshape(height, stride)
            # Rows padded to the stride, pixels maybe with an alpha byte:
            # one strided copy of just the RGB.
            np.copyto(rgb, rows[:, : width * bpp].reshape(height, width, bpp)[:, :, :3])
        if self._raw_config is None or raw is None:
            return rgb, None
        with MappedArray(request, "raw", reshape=False, write=False) as mapped:
            np.copyto(raw, mapped.array[: raw.size].reshape(raw.shape))
        return rgb, raw
