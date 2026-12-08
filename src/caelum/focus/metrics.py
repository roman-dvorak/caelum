"""How sharp a focus-preview frame is.

Two numbers, because neither works everywhere:

- **HFD** (half-flux diameter, px) of the stars in the frame — the median
  over the brightest unsaturated ones. Smaller is sharper; it keeps
  working when a star is so defocused it is a donut, and it doesn't care
  how bright the star is. Needs stars.
- **Sharpness**: variance of the Laplacian over the frame. Larger is
  sharper; works on anything with edges (daytime, the horizon), but scales
  with brightness and noise, so it is only comparable within one setting.

Measured on the 8-bit luminance the preview delivers, before any display
stretch.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

#: Detection threshold above the background, in noise sigmas.
_THRESHOLD_SIGMA = 6.0
#: Stars measured at most (the brightest unsaturated).
_MAX_STARS = 25
#: Aperture radius the flux is collected in, px; the local background
#: comes from the ring between it and `_WINDOW_R`.
_APERTURE_R = 10
_WINDOW_R = 13
#: Peaks at or above this are saturated: their profile is clipped.
_SATURATED = 250
#: Background statistics from every n-th pixel each way — plenty, and
#: an order of magnitude cheaper on a megapixel frame.
_SAMPLE_STEP = 4


@dataclass(frozen=True)
class FocusMetrics:
    hfd_px: float | None
    stars: int
    sharpness: float
    background: float
    noise: float
    peak: int
    #: Pixels at 255 — the exposure is too long for focusing on those.
    saturated: int

    def to_dict(self) -> dict:
        return {
            "hfd_px": None if self.hfd_px is None else round(self.hfd_px, 3),
            "stars": self.stars,
            "sharpness": round(self.sharpness, 3),
            "background": round(self.background, 2),
            "noise": round(self.noise, 3),
            "peak": self.peak,
            "saturated": self.saturated,
        }


def background_and_noise(luma: np.ndarray) -> tuple[float, float]:
    sample = luma[::_SAMPLE_STEP, ::_SAMPLE_STEP].astype(np.float32)
    median = float(np.median(sample))
    mad = float(np.median(np.abs(sample - median)))
    # An 8-bit dark frame can have a MAD of 0: never call that noiseless.
    return median, max(1.4826 * mad, 0.5)


_YY, _XX = np.mgrid[-_WINDOW_R : _WINDOW_R + 1, -_WINDOW_R : _WINDOW_R + 1].astype(np.float32)
_RADIUS = np.hypot(_YY, _XX)
_APERTURE = _RADIUS <= _APERTURE_R
_ANNULUS = (_RADIUS > _APERTURE_R + 1) & (_RADIUS <= _WINDOW_R)


def star_hfd(luma: np.ndarray, background: float, noise: float) -> tuple[float | None, int]:
    """Median HFD of the brightest unsaturated stars, and how many were
    measured."""
    height, width = luma.shape
    r = _WINDOW_R
    if height <= 2 * r or width <= 2 * r:
        return None, 0
    threshold = background + _THRESHOLD_SIGMA * noise
    # Local maxima above the threshold, away from the edges.
    smooth = cv2.GaussianBlur(luma, (3, 3), 0)
    size = 2 * _APERTURE_R + 1
    peaks = (smooth == cv2.dilate(smooth, np.ones((size, size), np.uint8))) & (smooth > threshold)
    peaks[:r, :] = peaks[-r:, :] = False
    peaks[:, :r] = peaks[:, -r:] = False
    ys, xs = np.nonzero(peaks)
    if len(ys) == 0:
        return None, 0
    values = smooth[ys, xs]
    order = np.argsort(values)[::-1]
    hfds: list[float] = []
    for i in order:
        if len(hfds) >= _MAX_STARS:
            break
        y, x = int(ys[i]), int(xs[i])
        window = luma[y - r : y + r + 1, x - r : x + r + 1].astype(np.float32)
        if window.max() >= _SATURATED:
            continue
        # Local background, and the noise left unclipped: clipping it at
        # zero would add flux far from the centre and inflate the HFD.
        flux = (window - float(np.median(window[_ANNULUS]))) * _APERTURE
        total = float(flux.sum())
        if total <= 5.0 * noise * np.sqrt(_APERTURE.sum()):
            continue
        # About the flux centroid rather than the peak pixel.
        cy = float((flux * _YY).sum()) / total
        cx = float((flux * _XX).sum()) / total
        hfd = 2.0 * float((flux * np.hypot(_YY - cy, _XX - cx)).sum()) / total
        if hfd > 0.0:
            hfds.append(hfd)
    if not hfds:
        return None, 0
    return float(np.median(hfds)), len(hfds)


def measure(luma: np.ndarray) -> FocusMetrics:
    background, noise = background_and_noise(luma)
    hfd, stars = star_hfd(luma, background, noise)
    sharpness = float(cv2.Laplacian(luma, cv2.CV_32F).var())
    return FocusMetrics(
        hfd_px=hfd,
        stars=stars,
        sharpness=sharpness,
        background=background,
        noise=noise,
        peak=int(luma.max()),
        saturated=int(np.count_nonzero(luma == 255)),
    )


def display_stretch(luma: np.ndarray, background: float, noise: float) -> np.ndarray:
    """Linear stretch for viewing: black a little under the background,
    white at the brightest pixels (a star's core) — night frames sit in the
    bottom few levels and would show black. Only for the picture; the
    metrics are measured before it."""
    black = max(0.0, background - 3.0 * noise)
    white = max(float(np.percentile(luma[::_SAMPLE_STEP, ::_SAMPLE_STEP], 99.9)), float(luma.max()) * 0.6)
    white = max(white, black + 8.0 * noise, black + 4.0)
    if black <= 0.0 and white >= 254.0:
        return luma
    lut = np.clip((np.arange(256, dtype=np.float32) - black) * (255.0 / (white - black)), 0, 255).astype(np.uint8)
    return cv2.LUT(luma, lut)
