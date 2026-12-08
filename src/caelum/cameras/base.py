from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from types import MappingProxyType
from typing import Any

import numpy as np

from caelum.config.schema import CameraConfig

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CameraCapabilities:
    """What a camera can do — only as much as some backend really uses.

    Nothing is ever refused because of it: a request outside a range is
    clamped into it, an option the camera lacks is left out, and both are
    recorded with the frame (`RawFrame.capture_settings`). A range of None
    means unknown — the value is passed through as is."""

    max_resolution: tuple[int, int]
    supports_streaming: bool = False
    model: str = ""
    exposure_us: tuple[int, int] | None = None
    analogue_gain: tuple[float, float] | None = None
    #: Delivers the sensor's raw (Bayer) data — i.e. a DNG can be written.
    raw: bool = False
    #: Accepts per-capture colour gains.
    colour_gains: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "max_resolution": list(self.max_resolution),
            "exposure_us": list(self.exposure_us) if self.exposure_us else None,
            "analogue_gain": list(self.analogue_gain) if self.analogue_gain else None,
            "raw": self.raw,
            "colour_gains": self.colour_gains,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CameraCapabilities:
        def pair(value, cast):
            return (cast(value[0]), cast(value[1])) if value else None

        return cls(
            max_resolution=tuple(data.get("max_resolution") or (0, 0)),
            model=str(data.get("model") or ""),
            exposure_us=pair(data.get("exposure_us"), int),
            analogue_gain=pair(data.get("analogue_gain"), float),
            raw=bool(data.get("raw")),
            colour_gains=bool(data.get("colour_gains")),
        )


@dataclass(frozen=True)
class CaptureRequest:
    """What a capture program asks the camera for, for one frame.

    `extra` takes parameters no backend supports yet (ROI, binning, focus,
    filter, ...): they are ignored, and recorded as such, until one does."""

    exposure_us: int
    analogue_gain: float = 1.0
    #: (red, blue); None = the camera's configured white balance.
    colour_gains: tuple[float, float] | None = None
    raw: bool = True
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"exposure_us": int(self.exposure_us), "analogue_gain": float(self.analogue_gain)}
        if self.colour_gains is not None:
            out["colour_gains"] = [float(g) for g in self.colour_gains]
        out["raw"] = self.raw
        if self.extra:
            out["extra"] = dict(self.extra)
        return out


def _clamp(value, bounds):
    if bounds is None:
        return value, False
    low, high = bounds
    clamped = min(max(value, low), high)
    return clamped, clamped != value


@dataclass(frozen=True)
class RawFrame:
    """One capture as delivered by a backend. `image` is always ISP-debayered
    RGB (e.g. picamera2's "main" stream) — everything downstream (exposure
    measurement, thumbnails, derivatives) works on it.

    `raw_bayer` is the sensor's undebayered data from the same exposure, as
    the backend's raw buffer (for picamera2: uint8 rows x stride, possibly
    CSI-2 packed), with `raw_stream_config` describing its layout (`format`,
    `size`, `stride`). Only backends with a real raw stream fill it in —
    for the rest it stays None and no DNG gets written."""

    image: np.ndarray
    exposure_us: int
    analogue_gain: float
    sensor_timestamp_ns: int
    #: When the exposure started (wall clock, UTC), as the backend measured
    #: it. For a frame scheduled on the capture grid the worker then puts
    #: the slot itself here (files are named by it) and keeps the measured
    #: start in `capture_settings["timing"]` — see `worker.stamp_slot`.
    captured_at: datetime
    raw_bayer: np.ndarray | None = None
    raw_stream_config: dict[str, Any] | None = None
    #: The backend's full per-frame metadata (picamera2: ColourGains,
    #: ColourCorrectionMatrix, SensorBlackLevels, DigitalGain, ...), already
    #: reduced to plain JSON-able values.
    camera_metadata: dict[str, Any] = field(default_factory=dict)
    camera_model: str = ""
    #: When the exposure started, CLOCK_MONOTONIC — for backends that know
    #: it (picamera2); lets the capture loop measure its start latency.
    exposure_start_monotonic_ns: int | None = None
    #: For frames taken through a `CaptureRequest`: what was requested, what
    #: the camera really used, and what it clamped or ignored
    #: (`CameraBackend.capture`).
    capture_settings: dict[str, Any] | None = None


@dataclass(frozen=True)
class FocusSettings:
    """What the focus preview runs with (`CameraBackend.start_focus`).

    `roi` is the part of the sensor to show, as fractions (x, y, w, h) of
    the full field; `max_size` bounds the delivered frame's longer side —
    a ROI smaller than that is delivered 1:1, never upscaled."""

    exposure_us: int
    analogue_gain: float = 1.0
    roi: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0)
    max_size: int = 1024


@dataclass(frozen=True)
class FocusFrame:
    """One focus-preview frame: 8-bit luminance of the ROI only. Lives in
    memory just long enough to be measured and encoded."""

    luma: np.ndarray
    exposure_us: int
    analogue_gain: float
    #: CLOCK_MONOTONIC at the end of the exposure.
    exposure_end_monotonic_ns: int
    roi: tuple[float, float, float, float]


def roi_pixels(roi: tuple[float, float, float, float], width: int, height: int) -> tuple[int, int, int, int]:
    """`roi` (fractions) as whole pixels (x, y, w, h) inside width x height."""
    x, y, w, h = roi
    x0 = min(max(int(round(x * width)), 0), width - 1)
    y0 = min(max(int(round(y * height)), 0), height - 1)
    w_px = min(max(int(round(w * width)), 1), width - x0)
    h_px = min(max(int(round(h * height)), 1), height - y0)
    return x0, y0, w_px, h_px


class CameraStalled(RuntimeError):
    """The camera stopped delivering frames. Raised by backends that can
    tell, so the capture loop can escalate when reopening doesn't help."""


class CameraBackend(ABC):
    """One instance is owned by exactly one `CaptureWorker` for the whole
    process lifetime — see events.py / the project plan for why."""

    capabilities: CameraCapabilities
    #: Where the last capture spent its time, in ms, for backends that
    #: measure it (start, frame, copy, stop) — replaced on every capture,
    #: never mutated.
    last_timings_ms: Mapping[str, float] = MappingProxyType({})

    @abstractmethod
    def open(self) -> None: ...

    @abstractmethod
    def close(self) -> None: ...

    @abstractmethod
    def configure(self, cfg: CameraConfig) -> None: ...

    @abstractmethod
    def set_controls(self, exposure_us: int, analogue_gain: float) -> None:
        """Exposure and gain for the next `capture_frame()`."""

    def set_white_balance(self, red_gain: float, blue_gain: float, auto: bool = False) -> None:  # noqa: B027
        """Default no-op for backends without white-balance control (mock,
        opencv/V4L2). Deliberately not `@abstractmethod` and kept separate
        from `set_controls()` — that method is on the per-cycle exposure
        control path, and this must never be called from there."""

    @abstractmethod
    def capture_frame(self) -> RawFrame:
        """Blocking. Called only from the owning CaptureWorker's thread."""
        ...

    def frame_layout(self) -> tuple[tuple[int, ...], tuple[int, ...] | None] | None:
        """uint8 shapes of the next frame's `image` and `raw_bayer`, for
        backends worth handing buffers to (`capture_frame_into`); None if
        unknown or not worth it."""
        return None

    def capture_frame_into(self, rgb: np.ndarray, raw: np.ndarray | None) -> RawFrame:
        """`capture_frame()` with its pixels in `rgb` and `raw` (buffers
        shaped as `frame_layout()` said). This default copies them there; a
        backend may write straight from its own buffers. A frame that
        doesn't fit them comes back as `capture_frame()` gave it."""
        frame = self.capture_frame()
        if frame.image.shape != rgb.shape:
            return frame
        if frame.raw_bayer is not None and (raw is None or frame.raw_bayer.shape != raw.shape):
            return frame
        np.copyto(rgb, frame.image)
        if frame.raw_bayer is not None:
            np.copyto(raw, frame.raw_bayer)
        return replace(frame, image=rgb, raw_bayer=raw if frame.raw_bayer is not None else None)

    def set_request_colour_gains(self, gains: tuple[float, float] | None) -> None:  # noqa: B027
        """Colour gains for the next capture only; None goes back to the
        configured white balance. Backends with `capabilities.colour_gains`
        implement it."""

    # ---- best-effort requests ---------------------------------------------

    def apply_request(self, req: CaptureRequest) -> dict[str, Any]:
        """Set the camera up for `req` as far as it can go: values outside
        the camera's ranges are clamped, options it lacks are ignored.
        Returns the record of that for `finish_request()`."""
        caps = self.capabilities
        clamped: list[str] = []
        ignored: list[str] = []
        exposure_us, was = _clamp(int(req.exposure_us), caps.exposure_us)
        if was:
            clamped.append("exposure_us")
        gain, was = _clamp(float(req.analogue_gain), caps.analogue_gain)
        if was:
            clamped.append("analogue_gain")
        if caps.colour_gains:
            self.set_request_colour_gains(req.colour_gains)
        elif req.colour_gains is not None:
            ignored.append("colour_gains")
        if req.raw and not caps.raw:
            ignored.append("raw")
        ignored.extend(f"extra.{key}" for key in req.extra)
        self.set_controls(exposure_us, gain)
        if clamped or ignored:
            logger.info(
                "Capture request adjusted to the camera: clamped %s, ignored %s (exposure %d us, gain %.2f)",
                clamped or "-", ignored or "-", exposure_us, gain,
            )
        return {
            "requested": req.to_dict(),
            "commanded": {"exposure_us": exposure_us, "analogue_gain": gain},
            "clamped": clamped,
            "ignored": ignored,
        }

    @staticmethod
    def finish_request(frame: RawFrame, record: dict[str, Any]) -> RawFrame:
        """`frame` with its `capture_settings`: the record from
        `apply_request()` plus what the camera reports it actually used."""
        applied: dict[str, Any] = {"exposure_us": frame.exposure_us, "analogue_gain": frame.analogue_gain}
        gains = frame.camera_metadata.get("ColourGains")
        if gains:
            applied["colour_gains"] = [float(g) for g in gains]
        applied["raw"] = frame.raw_bayer is not None
        return replace(frame, capture_settings={**record, "applied": applied})

    def capture(self, req: CaptureRequest) -> RawFrame:
        """One frame for `req`, best effort (see `apply_request`)."""
        record = self.apply_request(req)
        return self.finish_request(self.capture_frame(), record)

    # ---- focus preview --------------------------------------------------------
    #
    # A continuous, low-latency preview of part of the sensor, run by the
    # capture worker while nothing else is captured. Frames never leave
    # memory. This default takes ordinary captures and crops them, which is
    # all a mock or webcam needs; a backend that can stream from a sensor
    # window (picamera2) overrides all four methods.

    _focus: FocusSettings | None = None
    #: The camera itself takes as long as the exposure (False: a simulated
    #: one, which the default `focus_frame` slows down).
    focus_paced: bool = True

    def start_focus(self, settings: FocusSettings) -> None:
        self._focus = settings
        self.set_controls(settings.exposure_us, settings.analogue_gain)

    def update_focus(self, settings: FocusSettings) -> None:
        """New settings while the preview runs; they apply within a frame or
        a few."""
        self.start_focus(settings)

    def focus_frame(self) -> FocusFrame:
        """Blocking: the next preview frame — a fresh one, never one queued
        from before the call."""
        settings = self._focus
        assert settings is not None, "focus_frame() called before start_focus()"
        frame = self.capture_frame()
        image = frame.image
        height, width = image.shape[:2]
        x, y, w, h = roi_pixels(settings.roi, width, height)
        crop = image[y : y + h, x : x + w]
        luma = crop if crop.ndim == 2 else _rgb_to_luma(crop)
        scale = settings.max_size / max(w, h)
        if scale < 1.0:
            import cv2

            luma = cv2.resize(luma, (max(1, round(w * scale)), max(1, round(h * scale))), interpolation=cv2.INTER_AREA)
        if not self.focus_paced:
            # Frames that cost nothing would spin the loop: hold each one
            # for its exposure, as a real camera does.
            time.sleep(min(max(frame.exposure_us / 1e6, 0.05), 2.0))
        end_ns = time.monotonic_ns()
        return FocusFrame(
            luma=np.ascontiguousarray(luma),
            exposure_us=frame.exposure_us,
            analogue_gain=frame.analogue_gain,
            exposure_end_monotonic_ns=end_ns,
            roi=settings.roi,
        )

    def stop_focus(self) -> None:
        """Back to on-demand captures; the next `capture_frame()` works as
        before the preview."""
        self._focus = None


def _rgb_to_luma(rgb: np.ndarray) -> np.ndarray:
    r, g, b = (rgb[..., i].astype(np.float32) for i in range(3))
    return np.clip(0.299 * r + 0.587 * g + 0.114 * b + 0.5, 0, 255).astype(np.uint8)
