"""Pydantic models for the runtime AppConfig.

This is the single schema kept in sync between disk and Redis by
`config/manager.py`. `config/default.json` is a JSON dump of `AppConfig()`'s
defaults (see `scripts/dev_run.sh` / tests for how it's (re)generated).
"""

from __future__ import annotations

import json
import logging
import math
from datetime import tzinfo
from typing import Any, Literal
from zoneinfo import ZoneInfo

from packaging.version import InvalidVersion, Version
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from caelum import __version__

logger = logging.getLogger(__name__)

SkyPeriod = Literal[
    "day",
    "civil_twilight",
    "nautical_twilight",
    "astronomical_twilight",
    "night",
]

SKY_PERIODS: tuple[SkyPeriod, ...] = (
    "day",
    "civil_twilight",
    "nautical_twilight",
    "astronomical_twilight",
    "night",
)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LensConfig(StrictModel):
    """Fisheye lens calibration — lets a pixel position in a captured frame
    be converted to an alt/az sky position and back (see
    `caelum.derivatives.projection`), which is what the sky overlay, the
    compass and the click-to-sky readout are built on. Filled in by hand or
    by the calibration tool (`/api/camera/lens/*`, web UI "Lens")."""

    projection: Literal[
        "equidistant_fisheye", "equisolid_fisheye", "stereographic_fisheye", "orthographic_fisheye"
    ] = "equidistant_fisheye"
    #: Fractional (0..1) zenith pixel — where the optical axis (straight up)
    #: lands in the frame, as a fraction of the frame width / height.
    center_x: float = Field(default=0.5, ge=0.0, le=1.0)
    center_y: float = Field(default=0.5, ge=0.0, le=1.0)
    #: Radius of the image circle's edge, as a fraction of the frame's
    #: *shorter* side (so it means the same on any aspect ratio). For a
    #: 180 degree lens this is the horizon.
    radius: float = Field(default=0.48, ge=0.0, le=1.0)
    #: Field of view across the image circle. 180 means the circle's edge is
    #: the horizon; a 190 degree lens sees 5 degrees below it.
    fov_deg: float = Field(default=180.0, ge=90.0, le=360.0)
    #: Roll of the camera about its optical axis — against true north when it
    #: looks at the zenith.
    azimuth_offset_deg: float = 0.0
    #: How far the optical axis leans away from the zenith (0 = looking
    #: straight up), and towards which compass azimuth it leans.
    tilt_deg: float = Field(default=0.0, ge=0.0, le=60.0)
    tilt_azimuth_deg: float = 0.0
    #: Flip east/west — needed when the lens/mirror mirrors the sky.
    mirror: bool = False


class CameraIdentityConfig(StrictModel):
    """What this camera *is* — static catalog metadata, published in the
    camera's `manifest.json` / `cameras.json` entry and available to overlay
    text templates (`{camera_name}`, `{observatory_name}`, ...). Nothing here
    describes what the camera last did."""

    name: str = "Caelum Camera"
    #: Directory name of this camera on the upload target
    #: (`<remote_base_path>/<slug>/...`); changing it starts a new remote tree.
    slug: str = "cam0"
    observatory_name: str = ""
    camera_type: str = ""
    owner: str = ""
    #: Put the exact `location` (lat/lon) into the published manifest. Off by
    #: default: the sky overlay is rendered on the camera and needs no
    #: coordinates on the viewer's side.
    publish_location: bool = False


class CameraConfig(StrictModel):
    backend: Literal["mock", "picamera2", "opencv", "ids_peak"] = "mock"
    # For "opencv": doubles as the V4L2 device selector — a bare index like
    # "0" opens /dev/video0, anything else is an explicit device path.
    # For "ids_peak": the camera's serial number; "auto" (or the default)
    # takes the first IDS camera found.
    sensor_id: str = "cam0"
    identity: CameraIdentityConfig = Field(default_factory=CameraIdentityConfig)
    resolution: tuple[int, int] = (4056, 3040)
    lens: LensConfig = Field(default_factory=LensConfig)
    #: White balance — auto (camera-driven AWB) or fixed manual gains. Both
    #: real backends capture single frames, which AWB can't converge on, so
    #: they use the fixed gains either way.
    wb_auto: bool = True
    wb_red_gain: float = Field(default=1.0, ge=0.1, le=8.0)
    wb_blue_gain: float = Field(default=1.0, ge=0.1, le=8.0)


class LocationConfig(StrictModel):
    """Where the camera stands. Everything about the sky — sun and moon, the
    day/night periods, the observation day — is computed from it, so a value
    that cannot be a place on Earth is refused when it is entered. (One that
    an older release let into the stored config: see `load_stored`.)"""

    #: Degrees, north positive.
    lat: float = Field(default=50.0755, ge=-90.0, le=90.0, allow_inf_nan=False)
    #: Degrees, east positive; 0…360 is accepted as well as -180…180.
    lon: float = Field(default=14.4378, ge=-180.0, le=360.0, allow_inf_nan=False)
    elevation_m: float = Field(default=200.0, ge=-500.0, le=9000.0, allow_inf_nan=False)
    #: IANA name of the site's timezone. Nothing is stored in it — files and
    #: the API are UTC throughout — it is what "local time" means wherever a
    #: time is shown: the overlay's `captured_at_local`, the keogram's axis,
    #: the observation day, the web interface.
    timezone: str = "Europe/Prague"

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (KeyError, ValueError, OSError) as exc:
            raise ValueError(f"{value!r} is not a known IANA timezone (e.g. 'Europe/Prague')") from exc
        return value

    @property
    def tzinfo(self) -> tzinfo:
        return ZoneInfo(self.timezone)


#: `"sunrise"` or a local wall-clock time `"HH:MM"` — shared by every setting
#: that says when an observation day starts.
OBSERVATION_DAY_START_PATTERN = r"^(sunrise|([01]\d|2[0-3]):[0-5]\d)$"


class ObservationDayConfig(StrictModel):
    """When an *observation day* begins (see `control/observation_day.py`).

    It runs from one start to the next and is named after the local date it
    started on, so a night is never split: with a morning start, the night
    of 15/16 October belongs to observation day 2026-10-15. Recordings group
    by it, and the keogram makes one image per observation day.
    """

    #: `"sunrise"` (moves with the season), or a fixed local time `"HH:MM"`
    #: in `location.timezone`.
    start: str = Field(default="sunrise", pattern=OBSERVATION_DAY_START_PATTERN)


#: Image brightness in EV is relative to full scale: 0 EV = 255 ADU, -1 EV =
#: half of it, and so on (`log2(adu / 255)`).
FULL_SCALE_ADU = 255.0


def adu_to_ev(adu: float) -> float:
    return math.log2(max(adu, 0.5) / FULL_SCALE_ADU)


class ExposurePreset(StrictModel):
    """Bounds and tuning for one sky period. Everything the regulator
    compares is in EV — see `control/exposure.py`."""

    exposure_us_min: int = 100
    exposure_us_max: int = 10_000
    gain_min: float = 1.0
    gain_max: float = 4.0
    #: Setpoint: the median of the central brightness circle, in EV below
    #: full scale (0 EV = 255 ADU; -0.77 EV ≈ 150 ADU, -1 EV ≈ 128 ADU).
    target_ev: float = Field(default=-1.0, ge=-8.0, le=0.0)
    #: No correction while the remaining error is within this many EV.
    deadband_ev: float = Field(default=0.07, ge=0.0, le=2.0)
    #: Pixel level counted as saturated in the frame statistics
    #: (`saturated_fraction`), EV below full scale. Not used for regulation.
    saturation_ev: float = Field(default=-0.03, ge=-3.0, le=0.0)
    #: PID gains. P acts on changes of the EV the scene requires, I on the
    #: remaining distance to it; D (on the change of that change) is off by
    #: default — the loop runs as a PI controller.
    kp: float = Field(default=0.3, ge=0.0, le=2.0)
    ki: float = Field(default=0.5, ge=0.0, le=2.0)
    kd: float = Field(default=0.0, ge=0.0, le=2.0)

    @model_validator(mode="before")
    @classmethod
    def _migrate_legacy_units(cls, data: Any) -> Any:
        """Config files from before everything moved to EV: an ADU target
        and a percentage deadband are converted; the per-cycle step limit
        no longer exists. Where both an old and a new key are present (an
        old file patched through the API), the new one wins."""
        if not isinstance(data, dict):
            return data
        data = dict(data)
        adu = data.pop("target_mean_adu", None)
        if adu is not None and "target_ev" not in data:
            data["target_ev"] = round(adu_to_ev(float(adu)), 3)
        pct = data.pop("deadband_pct", None)
        if pct is not None and data.get("deadband_ev") is None:
            data["deadband_ev"] = round(math.log2(1.0 + float(pct)), 3)
        if data.get("deadband_ev") is None:
            data.pop("deadband_ev", None)
        saturation = data.pop("saturation_threshold", None)
        if saturation is not None and "saturation_ev" not in data:
            data["saturation_ev"] = round(adu_to_ev(float(saturation)), 3)
        data.pop("max_step_pct", None)
        data.pop("max_step_ev", None)
        return data


def _default_exposure_policy() -> dict[SkyPeriod, ExposurePreset]:
    return {
        "day": ExposurePreset(
            exposure_us_min=100,
            exposure_us_max=10_000,
            gain_min=1.0,
            gain_max=2.0,
            target_ev=-1.0,
        ),
        "civil_twilight": ExposurePreset(
            exposure_us_min=200,
            exposure_us_max=100_000,
            gain_min=1.0,
            gain_max=4.0,
            target_ev=-1.09,
        ),
        "nautical_twilight": ExposurePreset(
            exposure_us_min=1_000,
            exposure_us_max=2_000_000,
            gain_min=1.0,
            gain_max=8.0,
            target_ev=-1.21,
        ),
        "astronomical_twilight": ExposurePreset(
            exposure_us_min=10_000,
            exposure_us_max=8_000_000,
            gain_min=1.0,
            gain_max=12.0,
            target_ev=-1.35,
        ),
        "night": ExposurePreset(
            exposure_us_min=100_000,
            exposure_us_max=15_000_000,
            gain_min=1.0,
            gain_max=16.0,
            target_ev=-1.35,
        ),
    }


class ExposurePolicyConfig(StrictModel):
    presets: dict[SkyPeriod, ExposurePreset] = Field(default_factory=_default_exposure_policy)
    #: Brightness is measured as the median of a circle centred on the
    #: frame, this fraction of the frame's shorter side across — keeps dead
    #: corners and the horizon ring out of the exposure loop.
    brightness_roi_diameter_frac: float = Field(default=0.8, gt=0.0, le=1.0)
    #: How many EV the image median moves per EV of exposure*gain — below 1
    #: because of the ISP's tone curve (~0.45 in the midtones, closer to 1
    #: in the toe). Turns a measured brightness error into the exposure
    #: change that fixes it. 0.7 is the robust middle: simulated against
    #: true responses of 0.4–1.0 and 0–4 frames of control lag it settles in
    #: at most ~20 frames, without oscillating.
    response_gamma: float = Field(default=0.7, gt=0.05, le=1.5)
    #: With the median itself saturated the real error is unknown — correct
    #: by at least this many EV down instead.
    saturated_step_ev: float = Field(default=2.0, gt=0.0, le=8.0)
    #: Cap on a single frame's estimated correction, either way.
    max_correction_ev: float = Field(default=6.0, gt=0.0, le=16.0)

    def preset_for(self, period: SkyPeriod) -> ExposurePreset:
        return self.presets[period]


class StoragePolicyConfig(StrictModel):
    """Per-frame decision: keep a full raw frame, or a thumbnail only."""

    raw_periods: tuple[SkyPeriod, ...] = ("astronomical_twilight", "night")
    thumbnail_max_dim: int = 1024
    #: How the frame is shrunk to `thumbnail_max_dim`: "area" averages, "peak"
    #: also keeps each block's brightest pixel in play so stars are not
    #: averaged away. Applies to the stored thumbnail and the live stream.
    thumbnail_downscale: Literal["area", "peak"] = "peak"
    #: Gaussian sigma, in source pixels, of a blur applied to the full-size
    #: frame before it is shrunk; 0 = off. Stops single noisy pixels from
    #: being lifted as "peaks" — about 0.8 halves the noise of a night frame
    #: and nearly halves the WebP, a star's 2 px profile survives. Applies to
    #: the stored thumbnail and the live stream.
    thumbnail_prefilter_sigma: float = Field(default=0.8, ge=0.0, le=4.0)
    #: Gaussian sigma, in thumbnail pixels, of a blur of the colour channels
    #: only; 0 = off. Removes coloured speckle without softening stars.
    #: Stored WebP only.
    thumbnail_chroma_blur: float = Field(default=0.0, ge=0.0, le=8.0)
    #: Tone curve of the stored WebP only (`out = in ** (1 / gamma)`): above
    #: 1 lifts faint stars, 1 is off. The live stream is not touched.
    thumbnail_gamma: float = Field(default=1.0, ge=0.2, le=5.0)
    #: Live stream (`/api/frame/latest.jpg`, `/ws/stream`) only — the stored
    #: thumbnail is WebP, see `webp_quality`.
    jpeg_quality: int = 85
    webp_quality: int = Field(default=90, ge=1, le=100)
    #: The rendered overlay of each stored thumbnail: "file" — a transparent
    #: PNG in `overlays/` stacked over the clean WebP by the viewers;
    #: "burn" — drawn into the WebP itself; "off" — not rendered at all.
    overlay_mode: Literal["file", "burn", "off"] = "file"
    #: Store raw DNGs with lossless JPEG compression (bit-identical data,
    #: ~30 % smaller). Off = uncompressed, slightly less CPU.
    dng_compress: bool = True
    night_capture_interval_s: float = 30.0
    day_capture_interval_s: float = 60.0
    realtime_stream_fps: float = 2.0


class ProcessingConfig(StrictModel):
    """Where per-frame processing (calibration, stats, thumbnail encoding,
    DNG/WebP writing) runs. "process" is a separate OS process fed through
    shared memory, so it runs in parallel with capture; "inline" runs it on
    the capture thread (tests, debugging). Read at startup only."""

    mode: Literal["process", "inline"] = "process"
    #: Shared-memory frame slots — how many captures may be waiting for or
    #: in processing at once before new ones are dropped (never blocked).
    #: One more slot is allocated for the latest frame.
    slots: int = Field(default=3, ge=1, le=8)
    #: A frame still unfinished after this long counts as a hung worker,
    #: which is then killed and restarted.
    job_timeout_s: float = Field(default=120.0, gt=0.0)


class CaptureProgramConfig(StrictModel):
    """Which capture program runs (see caelum.capture_runtime).

    A user program runs from its archived version `active_sha256` — editing
    the file changes nothing until it is activated again."""

    active_program: str = "default.py"
    #: The archived version of a user program; None for a built-in.
    active_sha256: str | None = None
    #: Lets admins create, edit, test and activate programs through the API.
    #: Programs are arbitrary Python running with the service's rights.
    editing_enabled: bool = True

    #: Parameters per program, by name without `.py` — `ctx.params`.
    params: dict[str, dict] = Field(default_factory=dict)
    #: After this many failed runs in a row a user program is replaced by the
    #: built-in default until it is activated again.
    max_consecutive_failures: int = Field(default=3, ge=1)


class RetentionConfig(StrictModel):
    """Local-disk rotation only — the remote upload target is never rotated."""

    max_age_days: int = 2
    min_free_space_mb: int = 1024
    sweep_interval_s: float = 3600.0


class UploadConfig(StrictModel):
    enabled: bool = False
    #: "rsync" pushes over SSH (or to a local path) with delta transfer;
    #: "scp" pushes over SSH where only scp/sftp is available (whole files,
    #: changed ones found from a remote listing); "s3" pushes to an
    #: S3-compatible object store — see upload/transport_*.py.
    transport: Literal["rsync", "scp", "s3"] = "rsync"
    remote_host: str = ""
    remote_user: str = ""
    remote_base_path: str = "/var/www/allsky-data"
    ssh_key_path: str = "/etc/caelum/upload_key"
    #: SSH port for the rsync and scp transports.
    ssh_port: int = Field(default=22, ge=1, le=65535)
    #: Upload bandwidth cap in KiB/s for rsync and scp; 0 = unlimited.
    bandwidth_limit_kbps: int = Field(default=0, ge=0)
    # S3 transport. Like AuthConfig, this deliberately holds no secrets —
    # it's exposed through /api/config. Keys come from the standard AWS
    # credential chain instead: `s3_profile` names a profile in
    # ~/.aws/credentials, or leave it empty and set AWS_ACCESS_KEY_ID /
    # AWS_SECRET_ACCESS_KEY in .env.
    s3_endpoint_url: str = ""
    s3_bucket: str = ""
    #: Key prefix inside the bucket — S3's counterpart of `remote_base_path`.
    s3_prefix: str = ""
    s3_profile: str = ""
    #: Canned ACL for every uploaded object, e.g. "public-read" when the
    #: remote-web app reads straight from the bucket. Empty: bucket default.
    s3_acl: str = ""
    thumbnail_interval_s: float = 60.0
    reconcile_interval_s: float = 1800.0


class RedisConfig(StrictModel):
    host: str = "127.0.0.1"
    port: int = 6379
    db: int = 0
    key_prefix: str = "caelum"


class AuthConfig(StrictModel):
    """Access-control *policy* only.

    Deliberately holds no secrets: accounts, password hashes and the session
    signing key live in `<config_dir>/auth.json` (see `auth/store.py`), which
    is never exposed through `/api/config`. That endpoint is rendered as an
    editable JSON tree in the web UI, so anything placed here is effectively
    public to every admin — policy flags are fine, credentials are not.
    """

    enabled: bool = True
    # Who may see the live preview (status, sky state, latest frame,
    # /ws/stream) — as opposed to the control surfaces, which are always
    # admin-only. "public" leaves the preview open to anyone who can reach
    # the port; "viewer" puts it behind any account; "admin" hides it from
    # viewer accounts entirely.
    preview_access: Literal["public", "viewer", "admin"] = "viewer"
    session_ttl_hours: int = 720
    # The web terminal is a real shell running as the caelum process user.
    # Left on for the usual single-operator LAN deployment, but this is the
    # one switch to flip on anything reachable from an untrusted network.
    terminal_enabled: bool = True


class UpdateConfig(StrictModel):
    """Where the web UI looks for new caelum releases (see caelum/update/).

    `channel` is the one the camera follows: "stable" (tagged releases) or
    "nightly" (development builds of master, see scripts/build-release.sh).
    Each channel is a static JSON manifest listing releases, with wheel paths
    relative to the manifest itself — so any web server can host a channel by
    copying the files a release build produces. Consulted when an admin
    presses "check" in the UI and, in a managed install, in the background
    every `check_interval_h` hours.
    """

    channel: Literal["stable", "nightly"] = "stable"
    #: The stable channel's manifest.
    manifest_url: str = "https://github.com/roman-dvorak/caelum/releases/latest/download/manifest.json"
    nightly_manifest_url: str = "https://github.com/roman-dvorak/caelum/releases/download/nightly/manifest.json"

    @property
    def active_manifest_url(self) -> str:
        """The manifest of the channel this camera follows."""
        return self.nightly_manifest_url if self.channel == "nightly" else self.manifest_url
    #: Hours between background checks; 0 turns them off. A found release
    #: only raises a notice on the dashboard — nothing is installed.
    check_interval_h: float = Field(default=24.0, ge=0.0, le=720.0)


class PluginConfig(StrictModel):
    """One entry per plugin id under AppConfig.plugins.

    `settings` is intentionally an open dict — each plugin validates its own
    shape against the `config_schema` it declares (see plugins/base.py);
    the app-level config store treats it as an opaque blob.
    """

    enabled: bool = True
    order: int = 100
    settings: dict = Field(default_factory=dict)


def _default_plugins() -> dict[str, PluginConfig]:
    """The built-in derivative workers, seeded so they show up on the
    Plugins page of a fresh install rather than appearing only once someone
    knows to type their ids in by hand. They are loaded through the same
    `PluginLoader` path as third-party plugins, so turning one off or
    reordering it here genuinely takes effect.

    `settings: {}` means "use the plugin's own declared defaults" — see each
    worker's `config_schema`.
    """
    return {
        # Keogram first: it only reads frames, so it cannot be affected by
        # anything a later plugin does.
        "keogram": PluginConfig(enabled=True, order=10),
        "meteor_detection": PluginConfig(enabled=True, order=20),
        # On by default with its built-in default template (time, exposure,
        # camera name, logo, software, camera model — see
        # `derivatives.overlay.default_template`); empty settings mean "the
        # plugin's own defaults".
        "overlay": PluginConfig(enabled=True, order=30),
        # Disabled by default: needs a calibrated projection first, and a
        # fake telescope marker appearing unasked would be a bad default.
        "telescope_position": PluginConfig(enabled=False, order=40),
        # Disabled by default for the same reason: the stars it draws are
        # only in the right place once `camera.lens` has been calibrated.
        "sky_overlay": PluginConfig(enabled=False, order=35),
        "timelapse": PluginConfig(enabled=False, order=50),
        # Disabled by default: needs the AMRPI4HAT01 board and its status file.
        "thermal_status": PluginConfig(enabled=False, order=45),
    }


class AppConfig(StrictModel):
    config_version: int = 1
    camera: CameraConfig = Field(default_factory=CameraConfig)
    location: LocationConfig = Field(default_factory=LocationConfig)
    observation_day: ObservationDayConfig = Field(default_factory=ObservationDayConfig)
    exposure_policy: ExposurePolicyConfig = Field(default_factory=ExposurePolicyConfig)
    storage_policy: StoragePolicyConfig = Field(default_factory=StoragePolicyConfig)
    processing: ProcessingConfig = Field(default_factory=ProcessingConfig)
    capture: CaptureProgramConfig = Field(default_factory=CaptureProgramConfig)
    retention: RetentionConfig = Field(default_factory=RetentionConfig)
    upload: UploadConfig = Field(default_factory=UploadConfig)
    redis: RedisConfig = Field(default_factory=RedisConfig)
    auth: AuthConfig = Field(default_factory=AuthConfig)
    update: UpdateConfig = Field(default_factory=UpdateConfig)
    plugins: dict[str, PluginConfig] = Field(default_factory=_default_plugins)

    @model_validator(mode="before")
    @classmethod
    def _drop_retired_sections(cls, data: Any) -> Any:
        """`docs.base_url` used to be configurable; the documentation URL is
        now fixed in the UI. Drop it from older config files (and Redis)
        instead of rejecting the whole document."""
        if isinstance(data, dict) and "docs" in data:
            data = {k: v for k, v in data.items() if k != "docs"}
        return _move_identity_out_of_upload(data)


_LEGACY_IDENTITY_KEYS = {
    "camera_name": "name",
    "camera_slug": "slug",
    "observatory_name": "observatory_name",
    "camera_type": "camera_type",
    "owner": "owner",
}


def _move_identity_out_of_upload(data: Any) -> Any:
    """The camera's name, slug, observatory, type and owner used to live in
    `upload`; they are `camera.identity` now. Move them from older config
    files (and Redis) so those still load — unless the new block already has
    the value."""
    if not isinstance(data, dict) or not isinstance(data.get("upload"), dict):
        return data
    upload = dict(data["upload"])
    legacy = {new: upload.pop(old) for old, new in _LEGACY_IDENTITY_KEYS.items() if old in upload}
    if not legacy:
        return data
    camera = dict(data.get("camera") or {})
    identity = {**legacy, **(camera.get("identity") or {})}
    return {**data, "upload": upload, "camera": {**camera, "identity": identity}}


def _add_new_builtin_plugins(data: Any) -> Any:
    """A config stored by an older release has no entry for a built-in
    plugin added since; without one it would never show up on the Plugins
    page. Add the missing ones (as shipped: mostly disabled)."""
    if isinstance(data, dict) and isinstance(data.get("plugins"), dict):
        missing = {
            plugin_id: cfg.model_dump()
            for plugin_id, cfg in _default_plugins().items()
            if plugin_id not in data["plugins"]
        }
        if missing:
            data = {**data, "plugins": {**data["plugins"], **missing}}
    return data


#: Beside the settings, a stored document names the caelum version that wrote
#: it. Not a setting (it never reaches AppConfig, the API or an export): it is
#: how `load_stored` recognises a downgrade.
_WRITTEN_BY = "caelum_version"


def dump_stored(config: AppConfig, indent: int | None = None) -> str:
    """`config` as this install stores it (disk, Redis) — see `load_stored`."""
    document = {_WRITTEN_BY: __version__, **config.model_dump(mode="json")}
    return json.dumps(document, indent=indent, ensure_ascii=False)


def _written_by_newer_release(written_by: Any) -> bool:
    try:
        return Version(written_by) > Version(__version__)
    except (InvalidVersion, TypeError):
        return False


def _stored_entry(data: dict, loc: tuple) -> tuple[dict, str, str] | None:
    """The innermost entry of the stored document a validation error at
    `loc` is about, as (the dict holding it, its key, its dotted path).

    Elements of `loc` that name no entry are passed over: a required key
    that is missing (the entry is then the object lacking it) and the labels
    pydantic adds for the branches of a union. An error inside a list item
    that cannot be narrowed to one of the item's keys is about the list."""
    entry = None
    node: Any = data
    path: list[str] = []
    for key in loc:
        if isinstance(node, dict) and key in node:
            path.append(str(key))
            entry = (node, key, ".".join(path))
            node = node[key]
        elif isinstance(node, list) and isinstance(key, int) and 0 <= key < len(node):
            path.append(str(key))
            node = node[key]
    return entry


#: Settings older releases stored without checking the value (up to 0.6.9 any
#: number was a latitude, any string a timezone) — see `load_stored`.
_CHECKED_SINCE = frozenset({"location.lat", "location.lon", "location.elevation_m", "location.timezone"})
#: A value of the right type that is merely not acceptable; a wrong type is
#: a broken file and still refused.
_OUT_OF_RANGE = frozenset({"greater_than_equal", "less_than_equal", "finite_number", "value_error"})


def load_stored(raw: str) -> AppConfig:
    """Load a config this install stored itself (disk, Redis) — leniently.

    A newer release writes every setting it knows into config.json on its
    first start. After a rollback (automatic or by hand) the older release
    would refuse those settings as unknown keys and not start at all; here
    they are dropped with a warning instead.

    A setting both releases know can still hold a value only the newer one
    accepts (a new choice, a wider range). When the document says a newer
    release wrote it, such a setting goes back to its default, alone:
    everything this release does accept is kept as it was.

    Anything invalid in a document of this release's own (or an older one's)
    still raises — that is a broken file or a release that cannot read its
    predecessor's config, and starting on guessed values would hide either.
    The exception is `_CHECKED_SINCE`: settings whose values older releases
    stored unchecked. One of those out of range goes back to its default
    with an error in the log, because a camera that does not start cannot
    be put right from its web interface.
    API writes and imports stay strict."""
    data = json.loads(raw)
    written_by = data.pop(_WRITTEN_BY, None) if isinstance(data, dict) else None
    downgrade = _written_by_newer_release(written_by)
    data = _add_new_builtin_plugins(data)
    unknown: list[str] = []
    reset: list[str] = []
    while True:
        try:
            config = AppConfig.model_validate(data)
            break
        except ValidationError as exc:
            # One error at a time: removing an entry can settle (or move)
            # the ones reported after it.
            error = exc.errors()[0]
            is_unknown = error["type"] == "extra_forbidden"
            entry = _stored_entry(data, error["loc"]) if isinstance(data, dict) else None
            unchecked = entry is not None and entry[2] in _CHECKED_SINCE and error["type"] in _OUT_OF_RANGE
            if entry is None or not (is_unknown or downgrade or unchecked):
                raise
            parent, key, path = entry
            if unchecked and not downgrade:
                logger.error(
                    "Config: %s = %r is not valid (%s). Using the default until it is corrected "
                    "in Settings or with `caelum config set %s=…`.",
                    path, parent[key], error["msg"], path,
                )
                del parent[key]
                continue
            del parent[key]
            (unknown if is_unknown else reset).append(path)
    if unknown:
        logger.warning("Ignoring config settings this release does not know: %s", ", ".join(unknown))
    if reset:
        logger.warning(
            "The config was written by caelum %s, newer than this %s. Settings whose values this release "
            "does not accept are back at their defaults: %s",
            written_by,
            __version__,
            ", ".join(reset),
        )
    return config
