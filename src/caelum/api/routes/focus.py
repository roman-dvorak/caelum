"""`/ws/focus` — the focus preview (see `caelum.focus.session`).

Admin only: it takes the camera away from normal captures while it runs.

Browser -> server, JSON text messages:

- `{"type": "settings", "exposure_us", "analogue_gain", "roi": [x, y, w, h],
  "max_size", "stretch", "metrics"}` — the first one starts the preview, later ones
  change it.
- `{"type": "ack", "seq"}` — the frame `seq` is on screen; only then is the
  next one sent. The server never queues frames for a slow link: it sends
  the newest one once the browser is ready, so latency stays one frame
  however low the frame rate falls.
- `{"type": "ping"}` — keeps the preview alive between frames (any message
  does). Without one for `LEASE_TIMEOUT_S` it ends and capture resumes.

Server -> browser: `{"type": "status", "state", "message"}`, and
`{"type": "frame", "seq", "age_ms", ...}` followed by the JPEG as a binary
message. `age_ms` is from the end of the exposure to the moment of sending.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, ValidationError, field_validator

from caelum.api.deps import get_capture_worker
from caelum.api.security import authorize_websocket
from caelum.cameras.base import FocusSettings
from caelum.focus.session import FocusLease, FocusRequest

logger = logging.getLogger(__name__)

router = APIRouter()

#: How often the sender wakes without news, to notice a lost lease.
_IDLE_WAKE_S = 1.0


class FocusSettingsMessage(BaseModel):
    exposure_us: int = Field(gt=0)
    analogue_gain: float = Field(default=1.0, gt=0)
    roi: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0)
    max_size: int = Field(default=1024, ge=128, le=2048)
    stretch: bool = True
    metrics: bool = True

    @field_validator("roi")
    @classmethod
    def _roi_inside(cls, roi: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
        x, y, w, h = roi
        if not (0.0 <= x < 1.0 and 0.0 <= y < 1.0 and 0.0 < w <= 1.0 and 0.0 < h <= 1.0):
            raise ValueError("roi must be fractions of the frame: 0 <= x, y < 1, 0 < w, h <= 1")
        return x, y, min(w, 1.0 - x), min(h, 1.0 - y)

    def to_request(self) -> FocusRequest:
        return FocusRequest(
            camera=FocusSettings(
                exposure_us=self.exposure_us, analogue_gain=self.analogue_gain, roi=self.roi, max_size=self.max_size
            ),
            stretch=self.stretch,
            metrics=self.metrics,
        )


def _age_ms(exposure_end_ns: int) -> float | None:
    age = (time.monotonic_ns() - exposure_end_ns) / 1e6
    return round(age, 1) if 0.0 <= age < 3_600_000 else None


@router.websocket("/ws/focus")
async def focus_ws(websocket: WebSocket) -> None:
    if await authorize_websocket(websocket, admin=True) is None:
        return
    await websocket.accept()
    controller = get_capture_worker(websocket).focus
    lease: FocusLease | None = None
    acked = 0
    sent = 0
    ack_event = asyncio.Event()

    async def receive() -> None:
        nonlocal lease, acked
        while True:
            message = json.loads(await websocket.receive_text())
            kind = message.get("type")
            if kind == "settings":
                try:
                    request = FocusSettingsMessage.model_validate(message).to_request()
                except ValidationError as exc:
                    await websocket.send_text(json.dumps({"type": "error", "message": str(exc)}))
                    continue
                if lease is None:
                    lease = controller.claim(request, asyncio.get_running_loop())
                    logger.info("Focus preview claimed by %s", websocket.client)
                else:
                    lease.update(request)
            elif lease is not None:
                lease.renew()
                if kind == "ack":
                    acked = max(acked, int(message.get("seq", 0)))
            ack_event.set()

    async def send() -> None:
        nonlocal sent
        last_status = None
        while lease is None:
            ack_event.clear()
            await ack_event.wait()
        while True:
            status = lease.status()
            if lease.ended is not None:
                await websocket.send_text(json.dumps({"type": "status", "state": "ended", "message": lease.ended}))
                return
            if status != last_status:
                last_status = status
                await websocket.send_text(
                    json.dumps({"type": "status", "state": status.state, "message": status.message, **status.extra})
                )
                if status.state == "ended":
                    return
            update = lease.latest()
            if update is not None and update.seq > sent and acked >= sent:
                meta = {"type": "frame", "seq": update.seq, "age_ms": _age_ms(update.exposure_end_monotonic_ns)}
                await websocket.send_text(json.dumps({**meta, **update.meta}))
                await websocket.send_bytes(update.jpeg)
                sent = update.seq
                continue
            # Wait for a new frame, a status change or the browser's ack.
            ack_event.clear()
            waiting = asyncio.ensure_future(lease.wait(_IDLE_WAKE_S))
            acking = asyncio.ensure_future(ack_event.wait())
            await asyncio.wait({waiting, acking}, return_when=asyncio.FIRST_COMPLETED)
            for task in (waiting, acking):
                task.cancel()

    receiver = asyncio.ensure_future(receive())
    sender = asyncio.ensure_future(send())
    try:
        done, _ = await asyncio.wait({receiver, sender}, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            exc = task.exception()
            if exc is not None and not isinstance(exc, WebSocketDisconnect | json.JSONDecodeError):
                logger.error("Error serving /ws/focus", exc_info=exc)
    finally:
        for task in (receiver, sender):
            task.cancel()
            with contextlib.suppress(BaseException):
                await task
        if lease is not None:
            lease.release("the browser closed the preview")
        with contextlib.suppress(Exception):
            await websocket.close()
