"""The focus preview's session: between the browser (one websocket) and
the capture worker, which alone may drive the camera.

The API claims the preview (`FocusController.claim`) and keeps the lease
alive with every message from the browser; the worker sees
`FocusController.requested`, abandons whatever it was waiting for, and
streams preview frames until the lease ends — released, timed out (the
browser vanished) or past the hard time limit — then goes back to normal
captures.

Frames are kept in memory only, and only the newest: each one replaces
the last (`publish`), nothing is queued, nothing is written anywhere.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any

import cv2

from caelum.cameras.base import FocusFrame, FocusSettings

from .metrics import background_and_noise, display_stretch, measure

logger = logging.getLogger(__name__)

#: A lease not renewed for this long is over — the browser is gone.
LEASE_TIMEOUT_S = 10.0
#: However long the browser stays, capture resumes after this.
MAX_SESSION_S = 30 * 60.0
JPEG_QUALITY = 85


@dataclass(frozen=True)
class FocusRequest:
    camera: FocusSettings
    #: Stretch the picture for viewing (`metrics.display_stretch`).
    stretch: bool = True
    #: Measure sharpness (HFD, Laplacian). Off for e.g. daytime focusing by
    #: eye — the frame is then only encoded.
    metrics: bool = True


@dataclass(frozen=True)
class FocusUpdate:
    """The newest preview frame, ready to send."""

    seq: int
    jpeg: bytes
    meta: dict[str, Any]
    exposure_end_monotonic_ns: int


@dataclass
class _Lease:
    token: int
    loop: asyncio.AbstractEventLoop
    event: asyncio.Event
    request: FocusRequest
    started: float
    renewed: float
    ended: str | None = None
    changed: bool = True


@dataclass(frozen=True)
class FocusStatus:
    #: "waiting" (for the camera — a capture in progress), "running", or
    #: "ended".
    state: str
    message: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


class FocusLease:
    """The API side of one claim. Not thread-safe on its own — used from
    the event loop only."""

    def __init__(self, controller: FocusController, lease: _Lease) -> None:
        self._controller = controller
        self._lease = lease

    @property
    def token(self) -> int:
        return self._lease.token

    def renew(self) -> None:
        self._controller._renew(self._lease)

    def update(self, request: FocusRequest) -> None:
        self._controller._update(self._lease, request)

    def release(self, reason: str = "closed") -> None:
        self._controller._end(self._lease, reason)

    @property
    def ended(self) -> str | None:
        return self._lease.ended

    async def wait(self, timeout: float) -> None:
        """Until something changed (a frame, the state, the lease ended) or
        `timeout`."""
        try:
            await asyncio.wait_for(self._lease.event.wait(), timeout)
        except TimeoutError:
            pass
        self._lease.event.clear()

    def latest(self) -> FocusUpdate | None:
        return self._controller.latest

    def status(self) -> FocusStatus:
        return self._controller.status


class FocusController:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._lock = threading.Lock()
        self._clock = clock
        self._tokens = itertools.count(1)
        self._lease: _Lease | None = None
        self._latest: FocusUpdate | None = None
        self._seq = 0
        self._status = FocusStatus("ended", "not started")
        self._listeners: list[Callable[[], None]] = []

    # ---- API side -------------------------------------------------------------

    def add_listener(self, callback: Callable[[], None]) -> None:
        """Called (from any thread) when a preview is claimed — the worker
        uses it to cut a wait for the next capture short."""
        self._listeners.append(callback)

    def claim(self, request: FocusRequest, loop: asyncio.AbstractEventLoop) -> FocusLease:
        """Start the preview, taking it over from whoever had it: the newest
        browser wins (a reloaded page must not be locked out by its own
        stale socket)."""
        now = self._clock()
        with self._lock:
            previous = self._lease
            if previous is not None and previous.ended is None:
                previous.ended = "taken over by another session"
                self._notify(previous)
            lease = _Lease(
                token=next(self._tokens), loop=loop, event=asyncio.Event(), request=request,
                started=now, renewed=now,
            )
            self._lease = lease
            self._latest = None
            self._status = FocusStatus("waiting", "waiting for the camera")
        for callback in self._listeners:
            callback()
        return FocusLease(self, lease)

    def _renew(self, lease: _Lease) -> None:
        with self._lock:
            lease.renewed = self._clock()

    def _update(self, lease: _Lease, request: FocusRequest) -> None:
        with self._lock:
            if lease.ended is None:
                lease.request = request
                lease.changed = True
                lease.renewed = self._clock()

    def _end(self, lease: _Lease, reason: str) -> None:
        with self._lock:
            if lease.ended is None:
                lease.ended = reason
                self._notify(lease)

    @property
    def latest(self) -> FocusUpdate | None:
        with self._lock:
            return self._latest

    @property
    def status(self) -> FocusStatus:
        with self._lock:
            return self._status

    # ---- worker side ----------------------------------------------------------

    def _current(self) -> _Lease | None:
        """The live lease, ending it here if it ran out. Lock held."""
        lease = self._lease
        if lease is None or lease.ended is not None:
            return None
        now = self._clock()
        if now - lease.renewed > LEASE_TIMEOUT_S:
            lease.ended = "the browser stopped responding"
        elif now - lease.started > MAX_SESSION_S:
            lease.ended = f"time limit ({MAX_SESSION_S / 60:.0f} min) reached"
        if lease.ended is not None:
            logger.info("Focus preview ended: %s", lease.ended)
            self._notify(lease)
            return None
        return lease

    @property
    def requested(self) -> bool:
        with self._lock:
            return self._current() is not None

    def take_request(self) -> tuple[int, FocusRequest, bool] | None:
        """(lease token, settings, changed since last taken), or None once
        the preview should stop."""
        with self._lock:
            lease = self._current()
            if lease is None:
                return None
            changed, lease.changed = lease.changed, False
            return lease.token, lease.request, changed

    def set_status(self, state: str, message: str = "", **extra: Any) -> None:
        with self._lock:
            self._status = FocusStatus(state, message, extra)
            if self._lease is not None:
                self._notify(self._lease)

    def publish(self, token: int, update: FocusUpdate) -> None:
        with self._lock:
            lease = self._lease
            if lease is None or lease.token != token:
                return
            self._seq += 1
            self._latest = replace(update, seq=self._seq)
            self._notify(lease)

    def finished(self, reason: str | None = None) -> None:
        """The worker is done with the preview (camera back to normal)."""
        with self._lock:
            self._latest = None
            lease = self._lease
            if lease is not None and lease.ended is None and reason is not None:
                lease.ended = reason
            self._status = FocusStatus("ended", reason or (lease.ended if lease else "") or "")
            if lease is not None:
                self._notify(lease)

    @staticmethod
    def _notify(lease: _Lease) -> None:
        try:
            lease.loop.call_soon_threadsafe(lease.event.set)
        except RuntimeError:
            pass  # the loop is closed: nobody to tell


def render(frame: FocusFrame, request: FocusRequest) -> FocusUpdate:
    """Measure one preview frame and encode it for the browser — in memory."""
    t0 = time.perf_counter()
    metrics = measure(frame.luma) if request.metrics else None
    picture = frame.luma
    if request.stretch:
        background, noise = (
            (metrics.background, metrics.noise) if metrics is not None else background_and_noise(frame.luma)
        )
        picture = display_stretch(frame.luma, background, noise)
    ok, encoded = cv2.imencode(".jpg", picture, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
    if not ok:
        raise RuntimeError("JPEG encoding of a focus frame failed")
    height, width = frame.luma.shape[:2]
    return FocusUpdate(
        seq=0,
        jpeg=encoded.tobytes(),
        meta={
            "width": width,
            "height": height,
            "roi": list(frame.roi),
            "exposure_us": frame.exposure_us,
            "analogue_gain": round(frame.analogue_gain, 3),
            "metrics": metrics.to_dict() if metrics is not None else None,
            "process_ms": round((time.perf_counter() - t0) * 1e3, 1),
        },
        exposure_end_monotonic_ns=frame.exposure_end_monotonic_ns,
    )
