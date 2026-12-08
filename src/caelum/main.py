"""Headless entrypoint: wires config, camera, capture loop, the frame
processing worker, derivatives, storage, and the FastAPI app together, then
serves until interrupted.
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import threading
from datetime import UTC, datetime

import uvicorn

from caelum import __version__
from caelum.api.app import create_app
from caelum.auth import UserStore
from caelum.cameras.base import CameraBackend
from caelum.cameras.registry import create_camera_backend
from caelum.capture.calibration import DarkLibrary
from caelum.capture.frame_store import FrameStore
from caelum.capture.worker import CaptureWorker
from caelum.capture_runtime.store import ProgramStore
from caelum.config.manager import ConfigManager
from caelum.config.schema import AppConfig, CameraConfig
from caelum.control.exposure import ExposureController
from caelum.control.skystate import SkyStateCalculator
from caelum.control.storage_policy import StoragePolicy
from caelum.derivatives.keogram import KeogramWorker
from caelum.derivatives.meteor_detection import MeteorDetectionWorker
from caelum.derivatives.overlay import OverlayWorker
from caelum.derivatives.pool import DerivativePool
from caelum.derivatives.sky_overlay import SkyOverlayWorker
from caelum.derivatives.telescope_position import TelescopePositionWorker
from caelum.derivatives.thermal_status import ThermalStatusWorker
from caelum.derivatives.timelapse import TimelapseWorker
from caelum.events import EventBus
from caelum.logging_conf import configure_logging
from caelum.plugins.loader import PluginLoader
from caelum.processing.client import ProcessingClient
from caelum.processing.inline import InlineFrameSink
from caelum.processing.jobs import FrameSink
from caelum.scheduling.interval_scheduler import IntervalScheduler
from caelum.settings import Settings, load_settings
from caelum.storage.retention import RetentionSweeper
from caelum.telemetry.thermal import ANNOTATION_KEY, ThermalStatusPoller
from caelum.update import releases as update_releases
from caelum.update.job import Updater
from caelum.upload.uploader import UploadWorker

logger = logging.getLogger(__name__)

# How long a freshly updated release has to stay up before the boot guard
# (scripts/caelum-launch) stops counting its starts towards a rollback.
_UPDATE_HEALTHY_AFTER_S = 60
_SHUTDOWN_GRACE_S = 5
_RESTART_DEADLINE_S = 60
# First background update check this long after start, so a boot with the
# network still coming up does not record a spurious failure.
_UPDATE_FIRST_CHECK_S = 120
# Re-read the interval this often, so a changed setting applies without a restart.
_UPDATE_POLL_S = 600


def _exit_stuck_restart() -> None:
    logger.critical("Restart after update did not finish within %ds — exiting hard", _RESTART_DEADLINE_S)
    os._exit(1)

async def _async_main(settings: Settings) -> None:
    log_buffer = configure_logging(settings.log_level)

    config_manager = ConfigManager(
        disk_path=settings.config_file,
        default_path=settings.default_config_file,
        redis_url=settings.redis_url,
        key_prefix="caelum",
    )
    await config_manager.start()
    cfg = config_manager.current

    # Accounts live beside config.json but never inside it — see auth/store.py.
    user_store = UserStore(settings.config_dir / "auth.json")
    user_store.load()

    location = cfg.location
    skystate_calculator = SkyStateCalculator(lat=location.lat, lon=location.lon, elevation_m=location.elevation_m)

    loop = asyncio.get_running_loop()
    event_bus = EventBus()
    frame_store = FrameStore(loop=loop, event_bus=event_bus)

    def resolve_camera_config(camera_cfg: CameraConfig) -> CameraConfig:
        """The env override still wins when it is set — it exists precisely
        to pin a dev/CI machine to the mock backend regardless of config.
        Shared by `camera_factory` (what actually gets built) and
        `CaptureWorker` (what it records as genuinely open), so the two can
        never disagree about which backend is really running."""
        if settings.camera_backend_override:
            return camera_cfg.model_copy(update={"backend": settings.camera_backend_override})
        return camera_cfg

    def camera_factory(camera_cfg: CameraConfig) -> CameraBackend:
        """Built fresh each time the camera config changes, so switching
        backend or device from the web UI takes effect without a restart."""
        return create_camera_backend(resolve_camera_config(camera_cfg))

    darks_dir = settings.data_dir / "darks"
    frame_sink: FrameSink
    if cfg.processing.mode == "inline":
        frame_sink = InlineFrameSink(
            frame_store, event_bus, settings.data_dir, DarkLibrary(darks_dir=darks_dir)
        )
    else:
        # Calibration, encoding and all disk writes for captured frames run
        # in this separate process — see caelum.processing.
        frame_sink = ProcessingClient(
            frame_store,
            event_bus,
            settings.data_dir,
            darks_dir=darks_dir,
            slots=cfg.processing.slots,
            job_timeout_s=cfg.processing.job_timeout_s,
        )

    program_store = ProgramStore(settings.capture_programs_dir)
    capture_worker = CaptureWorker(
        camera_factory=camera_factory,
        config_manager=config_manager,
        resolve_camera_config=resolve_camera_config,
        skystate_calculator=skystate_calculator,
        exposure_controller=ExposureController(),
        storage_policy=StoragePolicy(),
        frame_sink=frame_sink,
        program_store=program_store,
        annotation_provider=lambda: {ANNOTATION_KEY: s} if (s := thermal_poller.snapshot()) else {},
    )

    upload_worker = UploadWorker(config_manager, event_bus, settings.data_dir)
    retention_sweeper = RetentionSweeper(
        config_manager, settings.data_dir, get_uploaded_before=upload_worker.uploaded_before
    )
    interval_scheduler = IntervalScheduler()
    thermal_poller = ThermalStatusPoller()
    interval_scheduler.register(retention_sweeper)

    derivative_pool = DerivativePool(event_bus, frame_store, settings.data_dir, config_manager=config_manager)

    # The two built-in workers go through the loader like anything else, so
    # `enabled`, `order` and `settings` in AppConfig.plugins govern them —
    # they are the proof that the extension point works, not exceptions to it.
    plugin_loader = PluginLoader(
        [
            KeogramWorker,
            MeteorDetectionWorker,
            OverlayWorker,
            SkyOverlayWorker,
            TelescopePositionWorker,
            ThermalStatusWorker,
            TimelapseWorker,
        ]
    )

    def reload_plugins(new_config: AppConfig) -> None:
        loaded = plugin_loader.load(new_config)
        thermal = next((lp.plugin for lp in loaded if lp.id == ThermalStatusWorker.id), None)
        thermal_poller.configure(thermal.thermal_settings if thermal is not None else None)
        derivative_pool.replace_all(lp.plugin for lp in loaded)
        logger.info("Plugins loaded: %s", ", ".join(lp.id for lp in loaded) or "none")

    reload_plugins(cfg)
    config_manager.on_change(reload_plugins)

    web_dir = settings.web_dir if settings.web_dir and settings.web_dir.is_dir() else None
    app = create_app(static_dir=web_dir, cors_origins=settings.cors_origins)
    app.state.settings = settings
    app.state.config_manager = config_manager
    app.state.user_store = user_store
    app.state.log_buffer = log_buffer
    app.state.frame_store = frame_store
    app.state.capture_worker = capture_worker
    app.state.skystate_calculator = skystate_calculator
    app.state.plugin_loader = plugin_loader
    app.state.frame_sink = frame_sink
    app.state.program_store = program_store
    app.state.upload_worker = upload_worker

    frame_sink.start()
    capture_worker.start()
    interval_scheduler.start()
    thermal_poller.start()
    upload_worker.start()
    logger.info(
        "caelum %s starting: camera=%s processing=%s http=%s:%d local-web=%s auth=%s",
        __version__,
        settings.camera_backend_override or cfg.camera.backend,
        cfg.processing.mode,
        settings.http_host,
        settings.http_port,
        web_dir or "not built",
        "on" if cfg.auth.enabled else "OFF",
    )

    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host=settings.http_host,
            port=settings.http_port,
            log_level=settings.log_level.lower(),
            # Without a limit a graceful shutdown waits for every open
            # connection to end — and an open browser tab holds WebSockets
            # (/ws/stream, /ws/logs, /ws/update) that never do, so the
            # restart after a web update hung with the HTTP side already
            # down. Close them after a few seconds instead.
            timeout_graceful_shutdown=_SHUTDOWN_GRACE_S,
        )
    )

    # Self-update only exists in a managed install; the restart after an
    # update is a plain clean exit that systemd (Restart=always) turns into
    # a start of the newly linked release.
    layout = update_releases.managed_layout()
    if layout is not None:

        def request_restart() -> None:
            server.should_exit = True
            # Last resort if the clean shutdown still doesn't finish (a
            # worker that won't join, ...): the new release is already
            # linked, so a hard exit just gets systemd to start it.
            watchdog = threading.Timer(_RESTART_DEADLINE_S, _exit_stuck_restart)
            watchdog.daemon = True
            watchdog.start()

        app.state.updater = Updater(layout, request_restart, make_room=retention_sweeper.make_room)

        async def confirm_update_when_healthy() -> None:
            await asyncio.sleep(_UPDATE_HEALTHY_AFTER_S)
            if capture_worker.is_alive() and update_releases.confirm_healthy(layout):
                logger.info("Update to %s confirmed healthy", __version__)

        health_task = asyncio.create_task(confirm_update_when_healthy(), name="update-health")

        async def check_updates_periodically() -> None:
            updater: Updater = app.state.updater
            await asyncio.sleep(_UPDATE_FIRST_CHECK_S)
            while True:
                cfg = config_manager.current.update
                # Switched channel: what was found on the old one doesn't
                # count, and the new one is due for a check straight away.
                updater.forget_check_of_other(cfg.active_manifest_url)
                if cfg.check_interval_h > 0 and not updater.busy and _check_due(updater, cfg.check_interval_h):
                    try:
                        await asyncio.to_thread(updater.check, cfg.active_manifest_url)
                    except Exception:
                        logger.exception("Background update check failed")
                    else:
                        if updater.available is not None:
                            logger.info("Update %s is available", updater.available.version)
                await asyncio.sleep(_UPDATE_POLL_S)

        check_task = asyncio.create_task(check_updates_periodically(), name="update-check")
    try:
        await server.serve()
    finally:
        logger.info("caelum shutting down")
        if layout is not None:
            health_task.cancel()
            check_task.cancel()
        capture_worker.request_stop()
        interval_scheduler.request_stop()
        thermal_poller.request_stop()
        upload_worker.request_stop()
        capture_worker.join(timeout=5)
        interval_scheduler.join(timeout=5)
        upload_worker.join(timeout=5)
        # After capture (nothing new arrives) and before derivatives (the
        # last frames it publishes still get handed to them).
        frame_sink.stop()
        derivative_pool.shutdown()
        await config_manager.stop()


def _check_due(updater: Updater, interval_h: float) -> bool:
    if updater.checked_at is None:
        return True
    elapsed = datetime.now(UTC) - datetime.fromisoformat(updater.checked_at)
    return elapsed.total_seconds() >= interval_h * 3600


def _exit_on_sigterm(_signum: int, _frame: object) -> None:
    raise SystemExit(0)


def run() -> None:
    # uvicorn handles SIGTERM itself, shuts the server down gracefully, then
    # restores the previous handler and re-raises the signal. With the
    # default handler that kills the process on the spot — before the
    # `finally` in `_async_main` can stop capture, the processing worker and
    # the rest. Turning SIGTERM into SystemExit lets that cleanup run.
    signal.signal(signal.SIGTERM, _exit_on_sigterm)
    asyncio.run(_async_main(load_settings()))


if __name__ == "__main__":
    run()
