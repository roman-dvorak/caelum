"""IDS industrial cameras (uEye+ USB3 / GigE Vision) via IDS peak.

Written for and measured on the U3-34L0XCP-C (Sony IMX676, colour, rolling
shutter); other IDS peak cameras with a Bayer or mono raw format should
work, with whichever of the things below they have.

Needs two things that are not caelum dependencies:

- the `ids_peak` and `ids_peak_ipl` Python packages (PyPI: x86-64 and
  aarch64 wheels; `pip install caelum[ids]`) — imported lazily, see
  registry.py;
- the IDS peak SDK's GenTL producers (`*.cti`) for this machine's
  architecture, and its udev rule for USB access. Found through
  `GENICAM_GENTL64_PATH`, or else in the SDK's usual places
  (`_gentl_directories`).

How the camera behaves — all of it measured, little of it documented:

- **Two sensor modes with different exposure ranges.** The factory user set
  `Default` goes from 55 us to 2 s, `LongExposure` from 1 s to 120 s; a
  mode is entered by loading its user set (which resets every other
  setting). The backend offers the union and switches as the requested
  exposure needs, staying where it is in the overlap.
- **A change of exposure or gain while acquiring only shows a frame
  later.** The first frame after `AcquisitionStart` has the new values.
- **The software trigger does not start an exposure.** Its only type is
  `ReadOutStart`: the sensor exposes in a continuous cycle as long as the
  exposure, and the trigger releases the read-out of the next cycle to
  finish.

Hence captures on demand, like the picamera2 backend's: the camera is
stopped between captures, and `capture_frame()` starts the acquisition
(the sensor's cycle with it — so the exposure begins when it is asked for,
at the settings just written), triggers, takes that one frame and stops
again. That costs about a second per capture on top of the exposure.

The camera has no ISP and no auto-exposure, auto-gain or auto white
balance. Frames arrive as the raw Bayer mosaic, which is kept as it is for
the DNG (12 bits in 16, the layout of an unpacked picamera2 raw stream);
the RGB frame is developed from it here — see bayer.py.

Not exercised by the test suite against real hardware (the control flow
is, with a fake SDK): `python -m caelum.cameras.ids_peak_backend` prints
what the connected camera offers and takes a test frame.
"""

from __future__ import annotations

import glob
import logging
import os
import re
import sys
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np

from caelum.config.schema import CameraConfig

from .base import CameraBackend, CameraCapabilities, CameraStalled, RawFrame
from .bayer import develop_bayer, develop_mono

logger = logging.getLogger(__name__)

ids_peak: Any = None
ids_peak_ipl: Any = None
ids_peak_ipl_extension: Any = None
_import_error: Exception | None = None


def _load_bindings() -> bool:
    """Import the IDS peak bindings into this module, if they are there."""
    global ids_peak, ids_peak_ipl, ids_peak_ipl_extension, _import_error
    try:
        from ids_peak import ids_peak as peak
        from ids_peak import ids_peak_ipl_extension as extension
        from ids_peak_ipl import ids_peak_ipl as ipl
    except ImportError as exc:
        _import_error = exc
        return False
    ids_peak, ids_peak_ipl, ids_peak_ipl_extension, _import_error = peak, ipl, extension, None
    return True


_load_bindings()

# The bindings are an optional extra, so an installation made for another
# camera lacks them when this backend is selected in the web UI. A managed
# install then adds them to its own venv, the way a web update installs a
# release — tried again this long after a failure (no network, say).
_INSTALL_RETRY_S = 600.0
_last_install_attempt: float | None = None


def _ensure_bindings() -> None:
    global _last_install_attempt
    if ids_peak is not None:
        return
    from caelum.update import releases

    manual = (
        "install them into caelum's environment — "
        f"{sys.prefix}/bin/pip install ids_peak ids_peak_ipl — and restart the service"
    )
    if not os.environ.get(releases.RELEASES_DIR_ENV):
        raise RuntimeError(
            f"The IDS peak Python bindings are not installed: {manual} (in a checkout: uv sync --extra ids)"
        ) from _import_error
    now = time.monotonic()
    if _last_install_attempt is not None and now - _last_install_attempt < _INSTALL_RETRY_S:
        raise RuntimeError(
            f"The IDS peak Python bindings are not installed and installing them failed — {manual}"
        ) from _import_error
    _last_install_attempt = now
    logger.info("IDS camera selected but its Python bindings are missing — installing them")
    try:
        releases.install_extra("ids", logger.info)
    except Exception as exc:
        raise RuntimeError(f"Installing the IDS peak Python bindings failed ({exc}) — {manual}") from exc
    if not _load_bindings():
        raise RuntimeError(
            f"The IDS peak Python bindings were installed but don't import — {manual}"
        ) from _import_error
    logger.info("IDS peak Python bindings installed")

_DEFAULT_SET = "Default"
_LONG_SET = "LongExposure"

# Waiting for a frame: its exposure plus this, for read-out and USB transfer.
_READOUT_MARGIN_S = 5.0
# Waited for in slices this long, in milliseconds.
_POLL_MS = 500
# A frame that lost data on the way is asked for again, this many times.
_MAX_INCOMPLETE_RETRIES = 2
# usbfs's default buffer memory (16 MB) does not hold even one 12 MP frame.
_USBFS_MEMORY_FILE = "/sys/module/usbcore/parameters/usbfs_memory_mb"

#: `sensor_id` values that mean "the first IDS camera found" rather than a
#: serial number ("cam0" being `CameraConfig`'s default).
_ANY_CAMERA = ("", "auto", "cam0")

_BAYER_PATTERNS = {"RG": "RGGB", "GR": "GRBG", "GB": "GBRG", "BG": "BGGR"}
_PIXEL_FORMAT_RE = re.compile(r"^(Bayer(RG|GR|GB|BG)|Mono)(\d+)(g24IDS|g40IDS|p)?$")


_GENTL_PATTERNS = (
    "/usr/lib/*/ids-peak/cti",
    "/usr/lib/ids/cti",
    "/opt/ids-peak*/lib/*/ids-peak/cti",
    "/opt/ids/peak*/lib/*/ids-peak/cti",
    "/usr/local/ids-peak*/lib/*/ids-peak/cti",
)


def _gentl_directories() -> list[str]:
    """Where an IDS peak install keeps its GenTL producers: the deb
    packages' multiarch directories, and an SDK archive unpacked under
    /opt or /usr/local."""
    found: list[str] = []
    for pattern in _GENTL_PATTERNS:
        for directory in sorted(glob.glob(pattern)):
            # Resolved: /opt/ids-peak is usually a link to the versioned
            # directory next to it, and a producer loaded twice shows every
            # camera twice.
            directory = os.path.realpath(directory)
            if glob.glob(os.path.join(directory, "*.cti")) and directory not in found:
                found.append(directory)
    return found


def _setup_gentl_path() -> None:
    """IDS peak looks for its transport layers in GENICAM_GENTL64_PATH (or
    ..32.. on a 32-bit system). A systemd service doesn't get the SDK's
    /etc/profile.d setting, so fill it in when nothing has set it."""
    variable = "GENICAM_GENTL64_PATH" if sys.maxsize > 2**32 else "GENICAM_GENTL32_PATH"
    if os.environ.get(variable):
        return
    found = _gentl_directories()
    if found:
        os.environ[variable] = os.pathsep.join(found)
        logger.info("%s not set — using %s", variable, os.environ[variable])


def parse_pixel_format(name: str) -> tuple[str, int, str | None] | None:
    """A raw pixel format's (unpacked name, bits, Bayer pattern or None for
    mono) — `BayerRG12g24IDS` -> (`BayerRG12`, 12, `RGGB`). None for
    anything that isn't the sensor's own data (RGB8, YUV, ...)."""
    match = _PIXEL_FORMAT_RE.match(name)
    if match is None:
        return None
    kind, order, bits, _packing = match.groups()
    return f"{kind}{bits}", int(bits), _BAYER_PATTERNS.get(order or "")


def choose_pixel_format(available: list[str]) -> str | None:
    """The raw format with the most bits; of several packings of it, the one
    the camera lists first (for IDS: its own `g24IDS`/`g40IDS`, the least
    data on the wire)."""
    best: tuple[int, str] | None = None
    for name in available:
        parsed = parse_pixel_format(name)
        if parsed is None or parsed[1] > 16:
            continue
        if best is None or parsed[1] > best[0]:
            best = (parsed[1], name)
    return best[1] if best else None


class IdsPeakBackend(CameraBackend):
    """See the module docstring for why captures are on demand."""

    def __init__(self, cfg: CameraConfig) -> None:
        _ensure_bindings()
        self.capabilities = CameraCapabilities(max_resolution=cfg.resolution)
        self._sensor_id = cfg.sensor_id
        self._wb_red_gain = cfg.wb_red_gain
        self._wb_blue_gain = cfg.wb_blue_gain
        self._request_gains: tuple[float, float] | None = None

        self._library_open = False
        self._device: Any = None
        self._nodes: Any = None
        self._stream: Any = None
        self._acquiring = False
        self._model = ""
        self._serial = ""

        #: User set -> its exposure range, in microseconds. One entry, under
        #: whatever is loaded, for a camera without the two factory sets.
        self._modes: dict[str, tuple[int, int]] = {}
        self._mode = ""
        self._triggered = False
        self._pixel_format = ""
        self._unpacked_format = ""
        self._bits = 8
        self._pattern: str | None = None
        self._size: tuple[int, int] = (0, 0)
        self._black_level = 0.0

        self._exposure_us = 0
        self._gain = 1.0

    # ---- GenICam nodes -------------------------------------------------------

    def _node(self, name: str) -> Any:
        return self._nodes.FindNode(name)

    def _has(self, name: str) -> bool:
        try:
            status = self._node(name).AccessStatus()
        except Exception:  # noqa: BLE001 - a node this camera doesn't have
            return False
        return status not in (ids_peak.NodeAccessStatus_NotAvailable, ids_peak.NodeAccessStatus_NotImplemented)

    def _writable(self, name: str) -> bool:
        try:
            status = self._node(name).AccessStatus()
        except Exception:  # noqa: BLE001
            return False
        return status in (ids_peak.NodeAccessStatus_ReadWrite, ids_peak.NodeAccessStatus_WriteOnly)

    def _entries(self, name: str) -> list[str]:
        if not self._has(name):
            return []
        unavailable = (ids_peak.NodeAccessStatus_NotAvailable, ids_peak.NodeAccessStatus_NotImplemented)
        return [e.SymbolicValue() for e in self._node(name).Entries() if e.AccessStatus() not in unavailable]

    def _enum(self, name: str) -> str | None:
        return self._node(name).CurrentEntry().SymbolicValue() if self._has(name) else None

    def _set_enum(self, name: str, value: str) -> bool:
        """False, with nothing changed, where the camera has no such node,
        no such entry, or won't take it right now."""
        if value not in self._entries(name) or not self._writable(name):
            return False
        if self._enum(name) != value:
            self._node(name).SetCurrentEntry(value)
        return True

    def _execute(self, name: str) -> None:
        node = self._node(name)
        node.Execute()
        node.WaitUntilDone()

    def _value(self, name: str, default: float | None = None) -> float | None:
        if not self._has(name):
            return default
        try:
            return float(self._node(name).Value())
        except Exception:  # noqa: BLE001 - e.g. a temperature the device can't read right now
            return default

    # ---- open / close --------------------------------------------------------

    def open(self) -> None:
        _setup_gentl_path()
        ids_peak.Library.Initialize()
        self._library_open = True
        try:
            self._open_device()
            self._probe_modes()
            self._read_capabilities()
        except Exception:
            self.close()
            raise
        self._warn_about_usb_memory()
        logger.info(
            "IDS camera %s #%s: %dx%d %s, exposure %s, gain %s",
            self._model, self._serial, *self._size, self._pixel_format,
            ", ".join(f"{name or 'current'} {lo / 1e6:.6g}-{hi / 1e6:.6g} s" for name, (lo, hi) in self._modes.items()),
            self.capabilities.analogue_gain,
        )

    def _open_device(self) -> None:
        variable = "GENICAM_GENTL64_PATH" if sys.maxsize > 2**32 else "GENICAM_GENTL32_PATH"
        if not os.environ.get(variable):
            raise RuntimeError(
                "The IDS peak SDK is not installed where caelum looks for it: no GenTL producer "
                f"(ids_u3vgentl.cti) in {', '.join(_GENTL_PATTERNS)}. Install the IDS peak SDK for this "
                f"architecture (see docs/cameras/ids.md), or set {variable} in caelum.env to the "
                "directory that holds its *.cti files"
            )
        manager = ids_peak.DeviceManager.Instance()
        manager.Update()
        devices = list(manager.Devices())
        if not devices:
            raise RuntimeError(
                f"No IDS camera found ({variable}={os.environ.get(variable)!r}) — is it plugged in, "
                "and are the IDS peak SDK's GenTL producers installed?"
            )
        wanted = None if self._sensor_id.strip().lower() in _ANY_CAMERA else self._sensor_id.strip()
        chosen = None
        for descriptor in devices:
            if wanted is not None and descriptor.SerialNumber() != wanted:
                continue
            chosen = descriptor
            if descriptor.IsOpenable():
                break
        if chosen is None:
            serials = ", ".join(f"{d.ModelName()} #{d.SerialNumber()}" for d in devices)
            raise RuntimeError(f"No IDS camera with serial number {wanted!r} (found: {serials})")
        if not chosen.IsOpenable():
            raise RuntimeError(
                f"IDS camera {chosen.ModelName()!r} can't be opened: either another program has it "
                "(IDS peak Cockpit, a second caelum), or the IDS udev rule for USB access is missing "
                "(ids_install_udev_rule.sh from the SDK, then replug the camera)"
            )
        self._device = chosen.OpenDevice(ids_peak.DeviceAccessType_Control)
        self._nodes = self._device.RemoteDevice().NodeMaps()[0]
        self._model = str(chosen.ModelName())
        self._serial = str(chosen.SerialNumber())
        # A process that died mid-capture leaves the camera acquiring, with
        # its parameters locked — and a user set can't be loaded like that.
        for step in (
            lambda: self._node("AcquisitionStop").Execute(),
            lambda: self._node("TLParamsLocked").SetValue(0),
        ):
            try:
                step()
            except Exception:  # noqa: BLE001 - normally there is nothing to stop
                logger.debug("IDS camera: resetting the acquisition state raised", exc_info=True)

    def _probe_modes(self) -> None:
        """Each sensor mode's exposure range, ending up in `Default` with the
        camera set up for it."""
        user_sets = self._entries("UserSetSelector")
        self._modes = {}
        if _DEFAULT_SET in user_sets:
            if _LONG_SET in user_sets:
                self._load_user_set(_LONG_SET)
                self._modes[_LONG_SET] = self._exposure_range()
            self._load_user_set(_DEFAULT_SET)
            self._modes[_DEFAULT_SET] = self._exposure_range()
            self._mode = _DEFAULT_SET
        else:
            self._mode = ""
        self._setup_mode()
        if not self._modes:
            self._modes[""] = self._exposure_range()

    def _load_user_set(self, name: str) -> None:
        self._node("UserSetSelector").SetCurrentEntry(name)
        self._execute("UserSetLoad")

    def _exposure_range(self) -> tuple[int, int]:
        node = self._node("ExposureTime")
        # Inwards, so a value at either end is never a fraction outside.
        return int(np.ceil(node.Minimum())), int(np.floor(node.Maximum()))

    def _setup_mode(self) -> None:
        """Everything a freshly loaded user set has put back to its factory
        value. Only with the acquisition stopped."""
        for auto in ("ExposureAuto", "GainAuto", "BalanceWhiteAuto"):
            self._set_enum(auto, "Off")

        pixel_format = choose_pixel_format(self._entries("PixelFormat"))
        if pixel_format is None:
            raise RuntimeError(
                f"IDS camera {self._model!r} offers no raw (Bayer or mono) pixel format: "
                f"{self._entries('PixelFormat')}"
            )
        self._set_enum("PixelFormat", pixel_format)
        # Read back: what the camera is really set to is what gets unpacked.
        self._pixel_format = self._enum("PixelFormat") or pixel_format
        parsed = parse_pixel_format(self._pixel_format)
        if parsed is None:
            raise RuntimeError(f"IDS camera {self._model!r} stays on the pixel format {self._pixel_format!r}")
        self._unpacked_format, self._bits, self._pattern = parsed
        self._size = (int(self._node("Width").Value()), int(self._node("Height").Value()))
        self._black_level = self._value("BlackLevel", 0.0) or 0.0

        for selector in ("AnalogAll", "All"):
            if self._set_enum("GainSelector", selector):
                break
        self._triggered = self._setup_trigger()
        # Until `set_controls()` says otherwise, a capture has what the user
        # set left.
        self._exposure_us = int(round(self._node("ExposureTime").Value()))
        self._gain = self._value("Gain", 1.0) or 1.0

    def _setup_trigger(self) -> bool:
        """Software trigger, so the camera sends only the frames asked for.
        False if it has none: the camera then runs free and the first whole
        frame after the start is taken."""
        if not self._has("TriggerMode"):
            return False
        try:
            # Of the trigger types, one that starts an exposure if there is
            # one; the U3-34L0XCP only has ReadOutStart.
            for selector in ("ExposureStart", "FrameStart"):
                if self._set_enum("TriggerSelector", selector):
                    break
            if not self._set_enum("TriggerMode", "On"):
                return False
            if not self._set_enum("TriggerSource", "Software"):
                raise RuntimeError("TriggerSource has no Software entry")
            return True
        except Exception:  # noqa: BLE001
            logger.warning("IDS camera: no software trigger — running free", exc_info=True)
            self._set_enum("TriggerMode", "Off")
            return False

    def _read_capabilities(self) -> None:
        gain = self._node("Gain") if self._has("Gain") else None
        gain_range = (float(gain.Minimum()), float(gain.Maximum())) if gain is not None else None
        self.capabilities = CameraCapabilities(
            max_resolution=self._size,
            supports_streaming=False,
            model=self._model,
            exposure_us=(min(lo for lo, _ in self._modes.values()), max(hi for _, hi in self._modes.values())),
            analogue_gain=gain_range if gain_range and gain_range[1] > gain_range[0] else None,
            raw=self._pattern is not None,
            colour_gains=self._pattern is not None,
        )

    def _warn_about_usb_memory(self) -> None:
        try:
            if not str(self._device.TLType()).upper().startswith("U3V"):
                return
            with open(_USBFS_MEMORY_FILE) as handle:
                limit_mb = int(handle.read().strip())
            needed_mb = 2 * int(self._node("PayloadSize").Value()) // 2**20 + 1
        except Exception:  # noqa: BLE001 - not Linux, or no such node
            return
        if 0 < limit_mb < needed_mb:
            logger.warning(
                "usbfs_memory_mb is %d MB but this camera's frames need about %d MB of USB buffers — "
                "expect incomplete frames; raise it with the SDK's ids_set_usb_mem_size.sh",
                limit_mb, needed_mb,
            )

    def close(self) -> None:
        try:
            self._stop()
        finally:
            self._stream = None
            self._nodes = None
            self._device = None
            if self._library_open:
                self._library_open = False
                ids_peak.Library.Close()

    def configure(self, cfg: CameraConfig) -> None:
        self._sensor_id = cfg.sensor_id
        self._wb_red_gain = cfg.wb_red_gain
        self._wb_blue_gain = cfg.wb_blue_gain
        if self._device is not None:
            self.close()
            self.open()

    # ---- controls ------------------------------------------------------------

    def _mode_for(self, exposure_us: int) -> str:
        """The sensor mode for an exposure. Where both have it (1-2 s), the
        one already loaded — an exposure hovering there doesn't reload a
        user set every frame."""
        if _LONG_SET not in self._modes:
            return self._mode
        if exposure_us > self._modes[_DEFAULT_SET][1]:
            return _LONG_SET
        if exposure_us < self._modes[_LONG_SET][0]:
            return _DEFAULT_SET
        return self._mode

    def set_controls(self, exposure_us: int, analogue_gain: float) -> None:
        """Takes effect at the next `capture_frame()` (the camera is stopped
        in between — written while acquiring, the next frame would still
        have the old values)."""
        assert self._nodes is not None, "set_controls() called before open()"
        self._stop()
        mode = self._mode_for(int(exposure_us))
        if mode != self._mode:
            logger.info(
                "IDS camera: sensor mode %s -> %s for a %.6g s exposure", self._mode, mode, exposure_us / 1e6
            )
            self._load_user_set(mode)
            self._mode = mode
            self._setup_mode()
        self._write_gain(float(analogue_gain))
        self._write_exposure(int(exposure_us))

    def _write_gain(self, gain: float) -> None:
        if not self._has("Gain"):
            self._gain = 1.0
            return
        node = self._node("Gain")
        node.SetValue(min(max(float(gain), node.Minimum()), node.Maximum()))
        self._gain = float(node.Value())

    def _write_exposure(self, exposure_us: int) -> None:
        node = self._node("ExposureTime")
        if exposure_us > node.Maximum() and self._writable("AcquisitionFrameRate"):
            # Running free, the frame rate caps the exposure.
            rate = self._node("AcquisitionFrameRate")
            rate.SetValue(max(rate.Minimum(), min(rate.Maximum(), 1.0 / (exposure_us / 1e6 * 1.02 + 0.05))))
        node.SetValue(min(max(float(exposure_us), node.Minimum()), node.Maximum()))
        self._exposure_us = int(round(node.Value()))
        if not self._triggered and self._writable("AcquisitionFrameRate"):
            rate = self._node("AcquisitionFrameRate")
            rate.SetValue(rate.Maximum())  # no idling between frames

    def set_white_balance(self, red_gain: float, blue_gain: float, auto: bool = False) -> None:
        if auto:
            logger.warning(
                "The IDS camera has no auto white balance — using the fixed gains (%.2f, %.2f); "
                "set them in the camera settings",
                red_gain, blue_gain,
            )
        self._wb_red_gain = red_gain
        self._wb_blue_gain = blue_gain

    def set_request_colour_gains(self, gains: tuple[float, float] | None) -> None:
        self._request_gains = (float(gains[0]), float(gains[1])) if gains is not None else None

    # ---- acquisition ---------------------------------------------------------

    def _start(self) -> None:
        if self._acquiring:
            return
        if self._stream is None:
            self._stream = self._device.DataStreams()[0].OpenDataStream()
        payload = int(self._node("PayloadSize").Value())
        for buffer in self._stream.AnnouncedBuffers():
            self._stream.RevokeBuffer(buffer)
        for _ in range(max(int(self._stream.NumBuffersAnnouncedMinRequired()), 2)):
            self._stream.QueueBuffer(self._stream.AllocAndAnnounceBuffer(payload))
        self._node("TLParamsLocked").SetValue(1)
        self._stream.StartAcquisition()
        self._acquiring = True
        self._execute("AcquisitionStart")

    def _stop(self) -> None:
        """Every step on its own: a camera that was unplugged fails each of
        them, and the rest must still be tried."""
        if self._nodes is None:
            return
        if self._acquiring:
            self._acquiring = False
            for step in (
                lambda: self._node("AcquisitionStop").Execute(),
                lambda: self._stream.StopAcquisition(ids_peak.AcquisitionStopMode_Default),
            ):
                try:
                    step()
                except Exception:  # noqa: BLE001
                    logger.debug("IDS camera: stopping the acquisition raised", exc_info=True)
        if self._stream is not None:
            try:
                self._stream.Flush(ids_peak.DataStreamFlushMode_DiscardAll)
                for buffer in self._stream.AnnouncedBuffers():
                    self._stream.RevokeBuffer(buffer)
            except Exception:  # noqa: BLE001
                logger.debug("IDS camera: releasing the buffers raised", exc_info=True)
        try:
            self._node("TLParamsLocked").SetValue(0)
        except Exception:  # noqa: BLE001
            logger.debug("IDS camera: unlocking the parameters raised", exc_info=True)

    def _drain(self) -> None:
        """Drop frames already waiting in the output queue (`Flush` is
        refused on a started stream)."""
        while True:
            try:
                buffer = self._stream.WaitForFinishedBuffer(0)
            except ids_peak.TimeoutException:
                return
            self._stream.QueueBuffer(buffer)

    def _next_buffer(self, wait_s: float) -> Any:
        """The frame of this capture: triggered, waited for, and asked for
        again if it lost data on the way."""
        if self._triggered:
            self._execute("TriggerSoftware")
        deadline = time.monotonic() + wait_s
        incomplete = 0
        while True:
            try:
                buffer = self._stream.WaitForFinishedBuffer(_POLL_MS)
            except ids_peak.TimeoutException:
                if time.monotonic() > deadline:
                    raise CameraStalled(
                        f"No frame from the IDS camera within {wait_s:.1f}s (exposure {self._exposure_us / 1e6:.6g} s)"
                    ) from None
                continue
            if not buffer.IsIncomplete():
                return buffer
            self._stream.QueueBuffer(buffer)
            incomplete += 1
            if incomplete > _MAX_INCOMPLETE_RETRIES:
                raise CameraStalled(
                    f"{incomplete} incomplete frames in a row from the IDS camera — data is being lost on "
                    "the way (USB cable or port, or usbfs_memory_mb too small)"
                )
            logger.warning("IDS camera: incomplete frame (data lost in transfer) — taking another")
            if self._triggered:
                self._execute("TriggerSoftware")
            deadline = time.monotonic() + wait_s

    def frame_layout(self) -> tuple[tuple[int, ...], tuple[int, ...] | None] | None:
        width, height = self._size
        if not width or not height:
            return None
        return (height, width, 3), ((height, width * 2) if self._pattern is not None else None)

    def capture_frame(self) -> RawFrame:
        return self._capture(None, None)

    def capture_frame_into(self, rgb: np.ndarray, raw: np.ndarray | None) -> RawFrame:
        return self._capture(rgb, raw)

    def _capture(self, rgb_out: np.ndarray | None, raw_out: np.ndarray | None) -> RawFrame:
        assert self._nodes is not None, "capture_frame() called before open()"
        exposure_us = self._exposure_us
        # Running free, the frame under way at the start is not ours.
        wait_s = exposure_us / 1e6 * (1 if self._triggered else 2) + _READOUT_MARGIN_S
        t_start = time.perf_counter()
        try:
            self._start()
            t_started = time.perf_counter()
            self._drain()
            buffer = self._next_buffer(wait_s)
            arrived_ns = time.monotonic_ns()
            arrived_at = datetime.now(UTC)
            t_frame = time.perf_counter()
            try:
                sensor, raw_bytes = self._copy_out(buffer, raw_out)
                frame_id = int(buffer.FrameID())
            finally:
                self._stream.QueueBuffer(buffer)
            t_copied = time.perf_counter()
        finally:
            self._stop()
        t_stopped = time.perf_counter()

        gains = self._request_gains or (self._wb_red_gain, self._wb_blue_gain)
        if self._pattern is not None:
            image = develop_bayer(
                sensor, self._pattern, self._bits, black_level=self._black_level, colour_gains=gains, out=rgb_out
            )
        else:
            image = develop_mono(sensor, self._bits, black_level=self._black_level, out=rgb_out)
        t_developed = time.perf_counter()
        self.last_timings_ms = {
            "start": (t_started - t_start) * 1e3,
            # The exposure, the read-out and the transfer.
            "frame": (t_frame - t_started) * 1e3,
            # Unpacking the sensor data out of the camera's buffer.
            "copy": (t_copied - t_frame) * 1e3,
            "stop": (t_stopped - t_copied) * 1e3,
            # Raw -> the RGB frame.
            "develop": (t_developed - t_stopped) * 1e3,
        }

        height, width = sensor.shape
        metadata: dict[str, Any] = {
            "Make": "IDS",
            "ExposureTime": exposure_us,
            "AnalogueGain": self._gain,
            "DigitalGain": 1.0,
            # PiDNG's convention: black levels as if the data were 16 bits.
            "SensorBlackLevels": [int(round(self._black_level * (1 << (16 - self._bits))))] * 4,
            "PixelFormat": self._pixel_format,
            "SensorMode": self._mode or None,
            "DeviceSerialNumber": self._serial,
            "FrameId": frame_id,
            "FrameWaitSeconds": round(t_frame - t_started, 4),
        }
        raw_bayer = None
        raw_config = None
        if self._pattern is not None:
            metadata["ColourGains"] = [float(gains[0]), float(gains[1])]
            # 16-bit little-endian samples seen as bytes: an unpacked
            # picamera2 raw stream, which is what the DNG writer reads.
            raw_bayer = raw_bytes
            raw_config = {"format": f"S{self._pattern}{self._bits}", "size": [width, height], "stride": width * 2}
        temperature = self._value("DeviceTemperature")
        if temperature is not None:
            metadata["SensorTemperature"] = temperature

        # The camera reports no host-clock time for the exposure: the frame
        # arrived when the cycle it was exposed in had ended and been read
        # out, so its exposure started that long before.
        return RawFrame(
            image=image,
            exposure_us=exposure_us,
            analogue_gain=self._gain,
            sensor_timestamp_ns=arrived_ns,
            captured_at=arrived_at - timedelta(microseconds=exposure_us),
            raw_bayer=raw_bayer,
            raw_stream_config=raw_config,
            camera_metadata=metadata,
            camera_model=self._model,
            exposure_start_monotonic_ns=arrived_ns - exposure_us * 1000,
        )

    def _copy_out(self, buffer: Any, raw_out: np.ndarray | None) -> tuple[np.ndarray, np.ndarray]:
        """The sensor data of `buffer`, copied out before the buffer goes
        back to the camera: as H x W uint16 (values right-aligned in
        `self._bits` bits), and the same memory as rows of bytes — `raw_out`
        itself when the data fits it."""
        image = ids_peak_ipl_extension.BufferToImage(buffer)
        if self._unpacked_format != self._pixel_format:
            image = image.ConvertTo(getattr(ids_peak_ipl, f"PixelFormatName_{self._unpacked_format}"))
        data = image.get_numpy_2D_16() if self._bits > 8 else image.get_numpy_2D()
        height, width = data.shape
        if self._size != (width, height):
            self._size = (width, height)
        target = None
        if raw_out is not None and raw_out.shape == (height, width * 2) and raw_out.dtype == np.uint8:
            try:
                target = raw_out.view("<u2")
            except ValueError:  # not contiguous
                target = None
        if target is None:
            target = np.empty((height, width), dtype="<u2")
            raw_out = target.view(np.uint8)
        np.copyto(target, data)
        return target, raw_out


# ---- python -m caelum.cameras.ids_peak_backend --------------------------------


def _main(argv: list[str] | None = None) -> int:
    """What the connected camera offers, and one test frame — for checking
    an installation (SDK, udev rule, USB memory) without the whole service,
    which must not be running: the camera opens for one program only."""
    import argparse

    parser = argparse.ArgumentParser(description="Probe an IDS camera through caelum's IDS peak backend")
    parser.add_argument("-e", "--exposure", type=float, default=1.0, help="test exposure in seconds (default 1)")
    parser.add_argument("-g", "--gain", type=float, default=1.0, help="analogue gain (default 1)")
    parser.add_argument("-n", "--count", type=int, default=1, help="frames to take (default 1)")
    parser.add_argument("--serial", default="auto", help="serial number, if there are several cameras")
    parser.add_argument("--save", metavar="FILE", help="save the last RGB frame (.jpg/.png)")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    camera = IdsPeakBackend(CameraConfig(backend="ids_peak", sensor_id=args.serial))
    camera.open()
    try:
        print(f"capabilities: {camera.capabilities.to_dict()}")
        frame = None
        for index in range(args.count):
            camera.set_controls(int(args.exposure * 1e6), args.gain)
            frame = camera.capture_frame()
            sensor = frame.raw_bayer.view("<u2") if frame.raw_bayer is not None else frame.image
            timings = ", ".join(f"{name} {ms:.0f} ms" for name, ms in camera.last_timings_ms.items())
            print(
                f"[{index + 1}/{args.count}] {frame.image.shape[1]}x{frame.image.shape[0]} "
                f"exposure {frame.exposure_us / 1e6:.6g} s gain {frame.analogue_gain:.2f} "
                f"mode {frame.camera_metadata.get('SensorMode')} "
                f"min/median/max {int(sensor.min())}/{int(np.median(sensor))}/{int(sensor.max())} | {timings}"
            )
        if args.save and frame is not None:
            import cv2

            cv2.imwrite(args.save, cv2.cvtColor(frame.image, cv2.COLOR_RGB2BGR))
            print(f"saved {args.save}")
    finally:
        camera.close()
    return 0


if __name__ == "__main__":
    sys.exit(_main())
