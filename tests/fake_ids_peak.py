"""A stand-in for the IDS peak bindings (`ids_peak`, `ids_peak_ipl`,
`ids_peak_ipl_extension`) that behaves like the U3-34L0XCP-C was measured
to behave — as far as `IdsPeakBackend` can tell:

- two factory user sets with different exposure ranges and default pixel
  formats; loading one resets every setting;
- exposure and gain written while acquiring only show a frame later (the
  fake records what each delivered frame was really exposed with);
- the only trigger type is `ReadOutStart`;
- `Flush` on a started stream is refused, as are format changes while the
  transport-layer parameters are locked.

Nothing here sleeps: a triggered frame is "finished" at once.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

WIDTH, HEIGHT = 16, 12

NodeAccessStatus_NotAvailable = 0
NodeAccessStatus_NotImplemented = 1
NodeAccessStatus_ReadOnly = 2
NodeAccessStatus_WriteOnly = 3
NodeAccessStatus_ReadWrite = 4
DeviceAccessType_Control = 1
AcquisitionStopMode_Default = 0
DataStreamFlushMode_DiscardAll = 4


class TimeoutException(Exception):
    pass


class NotFoundException(Exception):
    pass


USER_SETS = {
    "Default": {"exposure": (55.0, 1_999_000.0), "pixel_format": "BayerRG10g40IDS", "exposure_default": 10_000.0},
    "LongExposure": {
        "exposure": (1_000_000.0, 120_030_000.0), "pixel_format": "BayerRG12g24IDS", "exposure_default": 1_000_000.0,
    },
}


def mosaic(exposure_us: float, gain: float, bits: int) -> np.ndarray:
    """What the fake sensor sees: red sites twice as bright as the rest,
    proportional to exposure x gain, clipped at the white level."""
    level = min(exposure_us / 1000.0 * gain, (1 << bits) - 1)
    data = np.full((HEIGHT, WIDTH), level / 2, dtype=np.uint16)
    data[0::2, 0::2] = level  # RGGB
    return data


@dataclass
class Camera:
    """The device's state, shared by its nodes and its data stream."""

    model: str = "U3-34LxXCP-C"
    serial: str = "4110124045"
    openable: bool = True
    user_sets: tuple[str, ...] = ("Default", "LongExposure")
    pixel_formats: tuple[str, ...] = ("BayerRG8", "BayerRG10g40IDS", "BayerRG12g24IDS")
    has_trigger: bool = True
    deliver: bool = True
    #: Frames to hand over as incomplete before a good one.
    incomplete: int = 0

    selected_set: str = "Default"
    loaded_set: str = "Default"
    pixel_format: str = "BayerRG10g40IDS"
    exposure: float = 10_000.0
    gain: float = 1.0
    gain_selector: str = "DigitalAll"
    trigger_mode: str = "Off"
    trigger_source: str = "Line0"
    locked: int = 0
    acquiring: bool = False
    #: What the sensor is really running with: latched at the start, a
    #: change while acquiring arrives one frame late.
    live: tuple[float, float] = (10_000.0, 1.0)
    frame_id: int = 0
    pending: list = field(default_factory=list)
    #: (exposure, gain, pixel format, user set) of every frame delivered.
    delivered: list = field(default_factory=list)
    loads: list = field(default_factory=list)
    triggers: int = 0
    writes_while_acquiring: list = field(default_factory=list)

    def load_user_set(self) -> None:
        assert not self.acquiring, "UserSetLoad while acquiring"
        spec = USER_SETS[self.selected_set]
        self.loaded_set = self.selected_set
        self.pixel_format = spec["pixel_format"]
        self.exposure = spec["exposure_default"]
        self.gain = 1.0
        self.gain_selector = "DigitalAll"
        self.trigger_mode = "Off"
        self.trigger_source = "Line0"
        self.loads.append(self.selected_set)

    def expose(self) -> None:
        """One read-out: a frame with the values the sensor is running
        with, after which the written ones take over."""
        if not self.deliver:
            return
        exposure, gain = self.live
        self.live = (self.exposure, self.gain)
        self.frame_id += 1
        bits = int("".join(c for c in self.pixel_format.split("g")[0] if c.isdigit()))
        incomplete = self.incomplete > 0
        if incomplete:
            self.incomplete -= 1
        else:
            self.delivered.append((exposure, gain, self.pixel_format, self.loaded_set))
        self.pending.append(Buffer(self, mosaic(exposure, gain, bits), self.pixel_format, self.frame_id, incomplete))


class _Entry:
    def __init__(self, name: str) -> None:
        self._name = name

    def SymbolicValue(self) -> str:
        return self._name

    def AccessStatus(self) -> int:
        return NodeAccessStatus_ReadWrite


class _Node:
    def __init__(self, camera: Camera, name: str) -> None:
        self._camera = camera
        self._name = name

    # -- enumerations ----------------------------------------------------------

    def _enum_entries(self) -> list[str]:
        camera = self._camera
        return {
            "UserSetSelector": list(camera.user_sets),
            "PixelFormat": list(camera.pixel_formats),
            "GainSelector": ["AnalogAll", "DigitalAll"],
            "TriggerSelector": ["ReadOutStart"],
            "TriggerMode": ["Off", "On"],
            "TriggerSource": ["Software", "Line0"],
        }[self._name]

    _ENUM_FIELDS = {
        "UserSetSelector": "selected_set",
        "PixelFormat": "pixel_format",
        "GainSelector": "gain_selector",
        "TriggerMode": "trigger_mode",
        "TriggerSource": "trigger_source",
    }

    def Entries(self) -> list[_Entry]:
        return [_Entry(name) for name in self._enum_entries()]

    def CurrentEntry(self) -> _Entry:
        if self._name == "TriggerSelector":
            return _Entry("ReadOutStart")
        return _Entry(getattr(self._camera, self._ENUM_FIELDS[self._name]))

    def SetCurrentEntry(self, value: str) -> None:
        assert value in self._enum_entries(), f"{self._name} has no entry {value}"
        if self._name == "PixelFormat":
            assert not self._camera.locked, "PixelFormat written with TLParamsLocked"
        setattr(self._camera, self._ENUM_FIELDS[self._name], value)

    # -- everything else -------------------------------------------------------

    def AccessStatus(self) -> int:
        if self._name in ("Width", "Height", "PayloadSize", "DeviceTemperature", "TriggerSelector"):
            return NodeAccessStatus_ReadOnly
        return NodeAccessStatus_ReadWrite

    def Minimum(self) -> float:
        if self._name == "ExposureTime":
            return USER_SETS[self._camera.loaded_set]["exposure"][0]
        return {"Gain": 1.0, "AcquisitionFrameRate": 0.5}[self._name]

    def Maximum(self) -> float:
        if self._name == "ExposureTime":
            return USER_SETS[self._camera.loaded_set]["exposure"][1]
        return {"Gain": 31.6, "AcquisitionFrameRate": 10.0}[self._name]

    def Value(self):
        camera = self._camera
        if self._name == "PayloadSize":
            return WIDTH * HEIGHT * 2
        return {
            "ExposureTime": camera.exposure,
            "Gain": camera.gain,
            "Width": WIDTH,
            "Height": HEIGHT,
            "BlackLevel": 8.0,
            "DeviceTemperature": 41.5,
            "TLParamsLocked": camera.locked,
            "AcquisitionFrameRate": 1.0,
        }[self._name]

    def SetValue(self, value) -> None:
        camera = self._camera
        if self._name == "TLParamsLocked":
            camera.locked = int(value)
            return
        assert self.Minimum() <= value <= self.Maximum(), f"{self._name}={value} out of range"
        if camera.acquiring:
            camera.writes_while_acquiring.append(self._name)
        if self._name == "ExposureTime":
            camera.exposure = float(value)
        elif self._name == "Gain":
            assert camera.gain_selector == "AnalogAll", "Gain written with the wrong GainSelector"
            camera.gain = float(value)

    def Execute(self) -> None:
        camera = self._camera
        if self._name == "UserSetLoad":
            camera.load_user_set()
        elif self._name == "AcquisitionStart":
            camera.acquiring = True
            camera.live = (camera.exposure, camera.gain)
        elif self._name == "AcquisitionStop":
            camera.acquiring = False
        elif self._name == "TriggerSoftware":
            assert camera.acquiring and camera.trigger_mode == "On" and camera.trigger_source == "Software"
            camera.triggers += 1
            camera.expose()

    def WaitUntilDone(self) -> None:
        pass


_NODES = {
    "UserSetSelector", "UserSetLoad", "PixelFormat", "GainSelector", "Gain", "ExposureTime", "Width", "Height",
    "PayloadSize", "BlackLevel", "DeviceTemperature", "TLParamsLocked", "AcquisitionStart", "AcquisitionStop",
    "AcquisitionFrameRate",
}
_TRIGGER_NODES = {"TriggerSelector", "TriggerMode", "TriggerSource", "TriggerSoftware"}


class _NodeMap:
    def __init__(self, camera: Camera) -> None:
        self._camera = camera

    def FindNode(self, name: str) -> _Node:
        known = _NODES | (_TRIGGER_NODES if self._camera.has_trigger else set())
        if name == "UserSetSelector" and not self._camera.user_sets:
            raise NotFoundException(name)
        if name not in known:
            raise NotFoundException(name)
        return _Node(self._camera, name)


class Buffer:
    def __init__(self, camera: Camera, data: np.ndarray, pixel_format: str, frame_id: int, incomplete: bool) -> None:
        self.camera = camera
        self.data = data
        self.pixel_format = pixel_format
        self._frame_id = frame_id
        self._incomplete = incomplete

    def IsIncomplete(self) -> bool:
        return self._incomplete

    def FrameID(self) -> int:
        return self._frame_id


class _DataStream:
    def __init__(self, camera: Camera) -> None:
        self._camera = camera
        self.announced: list[object] = []
        self.queued: list[object] = []
        self.started = False

    def AnnouncedBuffers(self) -> list[object]:
        return list(self.announced)

    def RevokeBuffer(self, buffer: object) -> None:
        self.announced.remove(buffer)

    def NumBuffersAnnouncedMinRequired(self) -> int:
        return 1

    def AllocAndAnnounceBuffer(self, size: int) -> object:
        buffer = object()
        self.announced.append(buffer)
        return buffer

    def QueueBuffer(self, buffer: object) -> None:
        self.queued.append(buffer)

    def StartAcquisition(self) -> None:
        assert self._camera.locked == 1, "StartAcquisition without TLParamsLocked"
        assert len(self.announced) >= 2
        self.started = True

    def StopAcquisition(self, mode: int) -> None:
        self.started = False

    def Flush(self, mode: int) -> None:
        if self.started:
            raise RuntimeError("Stream is started")
        self._camera.pending.clear()
        self.queued.clear()

    def WaitForFinishedBuffer(self, timeout_ms: int) -> Buffer:
        assert self.started, "WaitForFinishedBuffer on a stopped stream"
        camera = self._camera
        if not camera.pending and timeout_ms > 0 and camera.acquiring and camera.trigger_mode == "Off":
            camera.expose()  # running free: the next frame simply comes
        if not self._camera.pending:
            raise TimeoutException("timeout")
        return self._camera.pending.pop(0)


class _Device:
    def __init__(self, camera: Camera) -> None:
        self._camera = camera
        self.stream = _DataStream(camera)

    def RemoteDevice(self):
        return self

    def NodeMaps(self) -> list[_NodeMap]:
        return [_NodeMap(self._camera)]

    def DataStreams(self):
        return [self]

    def OpenDataStream(self) -> _DataStream:
        return self.stream

    def TLType(self) -> str:
        return "U3V"


class _Descriptor:
    def __init__(self, camera: Camera) -> None:
        self.camera = camera
        self.device: _Device | None = None

    def ModelName(self) -> str:
        return self.camera.model

    def SerialNumber(self) -> str:
        return self.camera.serial

    def IsOpenable(self) -> bool:
        return self.camera.openable

    def OpenDevice(self, access: int) -> _Device:
        assert self.camera.openable
        self.device = _Device(self.camera)
        return self.device


class FakeSdk:
    """Plays `ids_peak`, `ids_peak_ipl` and `ids_peak_ipl_extension` at
    once: `IdsPeakBackend` only ever looks attributes up on them."""

    NodeAccessStatus_NotAvailable = NodeAccessStatus_NotAvailable
    NodeAccessStatus_NotImplemented = NodeAccessStatus_NotImplemented
    NodeAccessStatus_ReadWrite = NodeAccessStatus_ReadWrite
    NodeAccessStatus_WriteOnly = NodeAccessStatus_WriteOnly
    DeviceAccessType_Control = DeviceAccessType_Control
    AcquisitionStopMode_Default = AcquisitionStopMode_Default
    DataStreamFlushMode_DiscardAll = DataStreamFlushMode_DiscardAll
    TimeoutException = TimeoutException

    def __init__(self, *cameras: Camera) -> None:
        self.cameras = list(cameras) or [Camera()]
        self.descriptors = [_Descriptor(camera) for camera in self.cameras]
        self.library_opens = 0
        self.Library = self
        self.DeviceManager = self

    @property
    def camera(self) -> Camera:
        return self.cameras[0]

    @property
    def stream(self) -> _DataStream:
        device = self.descriptors[0].device
        assert device is not None
        return device.stream

    # ids_peak.Library
    def Initialize(self) -> None:
        self.library_opens += 1

    def Close(self) -> None:
        self.library_opens -= 1

    # ids_peak.DeviceManager
    def Instance(self):
        return self

    def Update(self) -> None:
        pass

    def Devices(self) -> list[_Descriptor]:
        return self.descriptors

    # ids_peak_ipl_extension
    def BufferToImage(self, buffer: Buffer) -> _Image:
        return _Image(buffer.data, buffer.pixel_format)

    # ids_peak_ipl: PixelFormatName_<name> constants
    def __getattr__(self, name: str):
        if name.startswith("PixelFormatName_"):
            return name.removeprefix("PixelFormatName_")
        raise AttributeError(name)


class _Image:
    def __init__(self, data: np.ndarray, pixel_format: str) -> None:
        self._data = data
        self.pixel_format = pixel_format

    def ConvertTo(self, pixel_format: str) -> _Image:
        assert self.pixel_format.startswith(pixel_format), f"{self.pixel_format} -> {pixel_format}"
        return _Image(self._data, pixel_format)

    def _unpacked(self) -> None:
        assert "IDS" not in self.pixel_format and not self.pixel_format.endswith("p"), "packed data read as numpy"

    def get_numpy_2D_16(self) -> np.ndarray:
        self._unpacked()
        return self._data

    def get_numpy_2D(self) -> np.ndarray:
        self._unpacked()
        return self._data.astype(np.uint8)
