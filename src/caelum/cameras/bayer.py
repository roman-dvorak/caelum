"""Raw sensor data -> the 8-bit RGB frame, on the host.

For cameras that hand over nothing but the sensor's own data (industrial
cameras — see `ids_peak_backend.py`); a Raspberry Pi camera's ISP does this
in hardware. Deliberately cheap, since it runs on the capture thread of a
Raspberry Pi for every frame: one table lookup per pixel (black level,
white balance and the sRGB curve in one go), then OpenCV's bilinear
demosaic of the 8-bit mosaic — a few tenths of a second for 12 MP.

The raw data itself is not touched: what goes into a DNG is what the
sensor delivered.
"""

from __future__ import annotations

from functools import lru_cache

import cv2
import numpy as np

#: CFA pattern (the top-left 2x2 cell, row by row) -> OpenCV's demosaic code.
_DEMOSAIC = {
    "RGGB": cv2.COLOR_BayerRGGB2RGB,
    "BGGR": cv2.COLOR_BayerBGGR2RGB,
    "GRBG": cv2.COLOR_BayerGRBG2RGB,
    "GBRG": cv2.COLOR_BayerGBRG2RGB,
}

BAYER_PATTERNS = tuple(_DEMOSAIC)


@lru_cache(maxsize=16)
def _tone_lut(bits: int, black_level: float, gain: float) -> np.ndarray:
    """Sensor value -> 8-bit sRGB, for one colour channel: black level off,
    times `gain`, clipped at the white level, through the sRGB curve."""
    white = float((1 << bits) - 1)
    span = max(white - black_level, 1.0)
    linear = np.clip((np.arange(1 << bits, dtype=np.float64) - black_level) * gain / span, 0.0, 1.0)
    srgb = np.where(linear <= 0.0031308, 12.92 * linear, 1.055 * np.power(linear, 1 / 2.4) - 0.055)
    return np.round(srgb * 255.0).astype(np.uint8)


def _lut(bits: int, black_level: float, gain: float) -> np.ndarray:
    # Rounded, so a white balance being dragged doesn't fill the cache with
    # tables that differ in the sixth decimal.
    return _tone_lut(int(bits), round(float(black_level), 2), round(float(gain), 4))


def develop_bayer(
    mosaic: np.ndarray,
    pattern: str,
    bits: int,
    *,
    black_level: float = 0.0,
    colour_gains: tuple[float, float] = (1.0, 1.0),
    out: np.ndarray | None = None,
) -> np.ndarray:
    """The RGB frame (H x W x 3, uint8) of a Bayer `mosaic` (H x W, values
    right-aligned in `bits` bits). `colour_gains` are (red, blue), green is
    1. Written into `out` when it has the right shape."""
    if pattern not in _DEMOSAIC:
        raise ValueError(f"Unknown Bayer pattern {pattern!r}")
    red, blue = colour_gains
    luts = {"R": _lut(bits, black_level, red), "G": _lut(bits, black_level, 1.0), "B": _lut(bits, black_level, blue)}
    toned = np.empty(mosaic.shape, dtype=np.uint8)
    for index, colour in enumerate(pattern):
        row, column = divmod(index, 2)
        toned[row::2, column::2] = np.take(luts[colour], mosaic[row::2, column::2], mode="clip")
    height, width = mosaic.shape
    if out is not None and out.shape == (height, width, 3) and out.dtype == np.uint8:
        cv2.cvtColor(toned, _DEMOSAIC[pattern], dst=out)
        return out
    return cv2.cvtColor(toned, _DEMOSAIC[pattern])


def develop_mono(
    image: np.ndarray, bits: int, *, black_level: float = 0.0, out: np.ndarray | None = None
) -> np.ndarray:
    """The same for a monochrome sensor: grey in all three channels."""
    toned = np.take(_lut(bits, black_level, 1.0), image, mode="clip")
    height, width = image.shape
    if out is not None and out.shape == (height, width, 3) and out.dtype == np.uint8:
        cv2.cvtColor(toned, cv2.COLOR_GRAY2RGB, dst=out)
        return out
    return cv2.cvtColor(toned, cv2.COLOR_GRAY2RGB)
