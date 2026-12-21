---
description: 'Extending caelum with plugins and derivative workers: hooks, configuration, keograms, meteor detection and overlay elements.'
---

# Plugins and derivative workers

caelum's extension point is one small class with four optional hooks. The
built-in derivative workers — the keogram builder and the meteor detector —
implement exactly the same interface and are dispatched by exactly the same
code, which is what keeps the extension point honest: it is not a speculative
API, it is the API the shipped features are written against.

## The worker interface

```python
class DerivativeWorker:
    id: str

    def on_frame(self, frame: ProcessedFrame) -> None: ...
    def provide_overlay_elements(self, frame: ProcessedFrame) -> list[OverlayElement]: ...
    def modify_image(self, image: np.ndarray, frame: ProcessedFrame) -> np.ndarray: ...
    def create_derivative(self, context: dict[str, Any]) -> Derivative | None: ...
```

It is deliberately **not** an ABC. Every hook has a working no-op default, so
there is nothing a subclass is required to implement — override only what you
actually need.

- **`on_frame(frame)`** — called for every captured frame, off the capture
  thread. This is where you accumulate state: append a keogram column, stash
  the previous frame for differencing, update a running histogram.
- **`provide_overlay_elements(frame)`** — return a list of `OverlayElement` to
  attach to the frame's metadata. Once every worker is done with the frame,
  all elements are rendered into one overlay image (see
  [Overlays](/guide/storage#overlays)), stored next to the thumbnail or
  burned into it, and pushed to live WebSocket viewers. Unknown `type`s are
  drawn as a labelled box if the payload has `x`/`y`/`w`/`h` fractions,
  otherwise skipped — add a renderer to `overlay_render.py` for anything else. Set
  `source` to your plugin id so the renderer and the reader can tell where an
  element came from.
- **`modify_image(image, frame)`** — return a transformed image. Declared on
  the interface and intended to chain in `order` sequence.
- **`create_derivative(context)`** — called every frame, right after
  `on_frame`. Return `None` on most calls; return a `Derivative` only when your
  own internal state says it is genuinely time to produce one — a finished
  keogram at day rollover, a detection that just fired.
  `context["frame"]` is always the frame that was just processed.

`modify_image` is chained across every enabled worker in ascending `order`
before `on_frame`/`provide_overlay_elements`/`create_derivative` run — see
`DerivativePool._run_modify_chain`. Only `ProcessedFrame.image` passes through
the chain; the thumbnail WebP and any raw DNG write are already fixed by the
time it runs, so a `modify_image` change is visible to derivative workers
(keograms, meteor detection) but never to the stored thumbnail/raw file or the
live view — an overlay element (see `provide_overlay_elements` above) is the
right tool for anything that should show up on the Dashboard or remote-web.

A `Derivative` is:

```python
@dataclass(frozen=True)
class Derivative:
    kind: str
    created_at: datetime
    image: np.ndarray | None = None
    path: Path | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
```

Return one with an `image` and the pool writes it to
`<data_dir>/derivatives/<YYYY>/<MM>/<DD>/<YYYYMMDD-HHMMSS>_<worker_id>_<kind>.<ext>`, PNG for
kinds starting with `keogram` and JPEG otherwise, and logs the path.

## `Plugin`

A `Plugin` is a `DerivativeWorker` with two additions:

```python
class Plugin(DerivativeWorker):
    id: ClassVar[str]
    config_schema: ClassVar[type[BaseModel] | None] = None

    def __init__(self, settings: dict[str, Any]) -> None:
        self.settings = settings
```

`id` is the key the config store namespaces this plugin's settings under.
`config_schema`, if set, is a Pydantic model the loader validates the settings
dict against *before* constructing the plugin — a plugin with invalid config is
logged with a traceback and skipped, not constructed with garbage.

```python
from pydantic import BaseModel
from caelum.plugins.base import Plugin
from caelum.capture.metadata import OverlayElement


class CloudCoverSettings(BaseModel):
    threshold: float = 0.35
    label: str = "cloudy"


class CloudCoverPlugin(Plugin):
    id = "cloud_cover"
    config_schema = CloudCoverSettings

    def on_frame(self, frame):
        # frame.stats is already computed; focus_score drops on overcast skies
        self._cloudy = frame.stats.focus_score < self.settings["threshold"] * 100

    def provide_overlay_elements(self, frame):
        if not self._cloudy:
            return []
        return [OverlayElement(type="badge", source=self.id,
                               payload={"text": self.settings["label"]})]
```

## The config block

Every plugin id gets one entry under `plugins`:

```json
{
  "plugins": {
    "cloud_cover": {
      "enabled": true,
      "order": 50,
      "settings": { "threshold": 0.4, "label": "overcast" }
    },
    "star_count": {
      "enabled": false,
      "order": 100,
      "settings": {}
    }
  }
}
```

- **`enabled`** (default `true`) — a disabled plugin is skipped entirely at load
  time; it is never constructed.
- **`order`** (default `100`) — sort key, ascending, lower runs first.
- **`settings`** (default `{}`) — an intentionally open dict. The app-level
  config store treats it as an opaque blob and validates nothing; each plugin
  validates its own shape against its declared `config_schema`. That is why
  adding a plugin never requires a change to `config/schema.py`.

Read and write them through the API:

```bash
curl -s localhost:8000/api/plugins                 # sorted by order, ascending
curl -X PUT localhost:8000/api/plugins/cloud_cover \
     -H 'content-type: application/json' \
     -d '{"enabled": true, "order": 20, "settings": {"threshold": 0.5}}'
```

`PUT /api/plugins/{id}` only sends the fields you provide, and the config
manager deep-merges the patch, so you can flip `enabled` without restating
`settings`.

## What `order` governs

`PluginLoader.load()` builds the loaded-plugin list from `config.plugins` and
sorts it by `order` ascending. That single ordering is what governs:

- the sequence in which `modify_image` would chain, each worker receiving the
  previous worker's output;
- the order overlay elements are appended in, and therefore the order the
  renderer draws them — a lower `order` draws first, so a higher `order` draws
  on top;
- the order `on_frame` and `create_derivative` are dispatched in.

Pick numbers with gaps (10, 20, 30) so you can slot something in later without
renumbering. Anything that must draw underneath other annotations gets a low
number; a watermark or a frame border that should sit over everything gets a
high one.

::: warning
Workers are dispatched to a thread pool, one submission per worker per frame,
so `order` fixes dispatch order but does not serialise execution. Do not build
a plugin that depends on another plugin having *finished* first.
:::

## Loading

For now, "discovery" means matching `AppConfig.plugins` keys against a list of
`Plugin` classes the caller has already registered — either passed to
`PluginLoader(available_classes=...)` or added later with
`register_class()`. There is no directory scan and no entry-point scan, because
there are no third-party plugins yet to discover and that machinery would be
speculative. A `plugins/installed/` scan is a natural extension of
`register_class` once a real plugin exists.

An id in the config with no registered class is skipped with a warning:

```
No plugin class registered for id 'cloud_cover' — skipping
```

::: warning
`main.py` currently constructs `PluginLoader()` with no available classes, so
in the shipped binary every configured plugin id produces that warning. To run
your own plugin today you need to register its class in `main.py` before
`plugin_loader.load()` is called.
:::

## Worked example: the keogram worker

A keogram is a single image of a whole night: take one line of the sky from
every frame and lay them side by side, and you get time on the x-axis and
position along that line on the y-axis.

`KeogramWorker` (id `keogram`) takes the **north-south meridian** — the line
through the zenith, north on top, south at the bottom — at the sensor's full
resolution (one sample per pixel along the image circle's diameter). The line
comes from the lens calibration (`camera.lens`: centre, radius,
`azimuth_offset_deg`, `mirror`), so it runs north-south however the camera is
turned; calibrate the lens first, see
[Lens calibration](/guide/lens-calibration).

The image is as wide as the *whole observation day* divided by
`seconds_per_pixel` (default 30 s: 2880 px for 24 h), allocated up front.
Each frame paints the columns of its own moment, so the night fills in from
left to right; where the camera was not capturing the image stays black. A
band under the image carries the time axis, with hour ticks and clock labels
in the site's local time (or UTC, with `axis_time`), and the name of the zone.

- **`on_frame`** works out which *observation day* the frame belongs to —
  from one `observation_day.start` (sunrise, or a fixed local time) to the
  next, named after the local date it started on — samples the meridian and
  paints it at the frame's time. A column is repeated over the gap since the
  previous frame, up to `max_fill_s`, so a 60 s cadence at 30 s per pixel has
  no stripes. When a frame belongs to a new day, the old day's image is the
  finished keogram.
- **`create_derivative`** returns the finished keogram of a day that just
  ended, if there is one; otherwise, once `live_flush_interval_s` (15
  minutes by default) has passed, the current day's keogram so far. Both are
  kind `keogram`, stamped with the day's *start*, so they are the same file:
  `derivatives/YYYY/MM/DD/keogram/<day-start>_keogram_keogram.png`, rewritten
  in place (atomically) each time.

One file per night that fills in as the night goes on is what makes the
keogram useful *during* the night, and that file is also the worker's memory:
after a restart, a web update or a settings change, the first frame of the day
loads it back and keeps painting. The columns painted since the file was last
written are in memory only and are lost with it — a restart or a settings
change leaves a black gap of up to `live_flush_interval_s`. A file with
another layout (a different `seconds_per_pixel`, a recalibrated lens, a
keogram from before 0.5.14) is not carried over — that day starts again.

Settings: `seconds_per_pixel`, `max_fill_s`, `max_height` (cap the resolution;
unset is full), `live_flush_interval_s`, and `day_start` — `"sunrise"` or
`"HH:MM"` to give the keogram its own day boundary; unset, it follows the
global `observation_day.start` that Recordings are grouped by too.
`axis_time` is `"site"` (default: clock labels in `location.timezone`) or
`"utc"`; it changes the labels only, not where the day starts and ends.

::: tip Size
A full-resolution day is large — 3000 px high and 2880 wide is a PNG of tens
of MB, and it is rewritten (and uploaded) every `live_flush_interval_s`. On a
slow uplink raise the interval or set `max_height`.
:::

## Worked example: the meteor detector

`MeteorDetectionWorker` (id `meteor_detection`) is a frame-difference streak
detector. It is intentionally simple for this generation of the stack — a real
detection pipeline, but not an astrometric one.

- **`on_frame`** converts the frame to grayscale and downscales it so the
  longest side is at most 480 px, then, if a previous frame of matching shape
  exists, submits the actual detection to the shared `ProcessPoolExecutor` and
  waits for the result. The bounding box that comes back is normalised to
  fractions of the frame's width and height and stashed.
- **`provide_overlay_elements`** turns a stashed detection into a
  `detection_box` overlay element with `source: "meteor_detection"` and a
  payload of `{x, y, w, h, label: "possible meteor"}` in normalised
  coordinates.
- **`create_derivative`** returns a `meteor_crop` derivative carrying the
  full-resolution frame and the bounding box in its metadata, then clears the
  stash so a single detection is emitted exactly once.

The detection itself is a module-level function:

```python
def detect_streak(prev_gray, curr_gray, threshold, min_elongation, min_area,
                  min_length, noise_sigmas, max_changed_fraction) -> BoundingBox | None:
```

It looks for something that *appeared* between two frames and is long and
thin:

- the difference is signed (`curr - prev`, positive only), so a trail that was
  in the previous frame and is gone now is not reported a second time;
- `prev` is shifted to `curr`'s median brightness and both frames are lightly
  blurred, so an auto-exposure step, a faint glow or a hot pixel does not
  count;
- the threshold is at least `diff_threshold` *and* `noise_sigmas` times the
  noise of the difference itself, so a noisy sensor raises its own bar;
- if more than `max_changed_fraction` of the frame brightened (measured after
  eroding, so a thin trail does not count) it is a cloud or a light switched
  on and nothing is reported;
- elongation is measured on the rotated minimum-area rectangle, so a diagonal
  streak is found as readily as a horizontal one, and a streak must be at
  least `min_length` long.

Detections are kept per frame (`captured_at`), because frames are dispatched on
a thread pool and a neighbouring frame must not overwrite a detection before
its overlay and derivative have read it. Being module-level and taking only
numpy arrays and numbers makes `detect_streak` picklable, which is what lets
it run on a second core.

That split is the pattern to copy: **stateful accumulation stays in the worker
on a thread; a heavy stateless computation goes to the process pool.**
`DerivativePool` hands every worker a reference to the same process pool for
exactly this purpose.

## Timelapse videos

The `timelapse` plugin (disabled by default) makes a video of every day and
of every night. When the sky leaves the *day* or the *night* period, it reads
that period's frames back from disk — nothing is buffered in memory while the
period runs — and encodes them with `ffmpeg` to H.264:

```text
timelapses/<date>/<start>_day_clean.mp4
timelapses/<date>/<start>_night_clean.mp4
```

```json
{
  "timelapse": {
    "enabled": true,
    "settings": {
      "fps": 24,
      "generate_clean": true,
      "generate_with_overlay": false,
      "retention_days": 30,
      "min_frames": 10
    }
  }
}
```

- `generate_clean` / `generate_with_overlay` — the plain video, and a second
  one (`…_overlay.mp4`) with the overlay as it is configured when the video is
  made. The second one needs the overlay plugin enabled.
- `fps` — frames per second of the video, 1 to 60.
- `retention_days` — how long the videos stay on the camera; `0` keeps them
  for good. This is separate from the retention of frames.
- `min_frames` — a period with fewer frames (a restart, a short test) makes no
  video.

`ffmpeg` must be installed on the camera; without it the plugin logs a
warning and makes nothing. The videos are in the `timelapses/` directory,
under **Files** in the web interface.

## Worked example: the overlay plugin

`OverlayWorker` (id `overlay`) is what backs the web UI's visual overlay
editor — masks, text labels and inserted images an admin configures by
dragging boxes over the live preview rather than writing Python. Its whole
job is `provide_overlay_elements`: it turns each `OverlayElementDef` in
`settings.elements` into a `mask`, `custom_label` or `custom_image` overlay
element. Label `template` strings are resolved with plain `str.format()`
against the frame's metadata (`{exposure_us}`, `{sky_state.period}`, etc.) —
an unknown placeholder falls back to showing the raw template rather than
dropping the element or crashing the pipeline. The capture time comes in two
clocks: `{captured_at}` is UTC and `{captured_at_local}` the site's local
time (`location.timezone`); both take a strftime format, and in the local one
`%Z` is the zone's abbreviation. A label can show both —
`{captured_at:%H:%M:%S} UTC · {captured_at_local:%H:%M:%S %Z}` draws
`21:05:09 UTC · 23:05:09 CEST`. `{exposure}` is the exposure
formatted for people ("15.00s"), and `{software}`, `{camera_model}` and
the camera identity — `{camera_name}`, `{observatory_name}`, `{camera_type}`,
`{owner}` (`camera.identity`) — come from the frame's provenance.
Labels anchor by any edge (`align` left/center/right, `valign`
top/middle/bottom), so they can sit in a corner however many lines they
have, and can have a `background` box to stay legible on a bright sky.

It is enabled out of the box with a default template:

| Corner | Shows |
|---|---|
| top left | capture time (UTC), exposure and gain |
| top right | camera / observatory name (`camera.identity.name`) |
| bottom left | AstroMeters logo and the capture software |
| bottom right | camera model |

It is an ordinary template — edit it, replace it, or add a fresh copy with
**From default** in the editor. The logo is a built-in asset
(`astrometers-logo.png`); uploading an asset of the same name replaces it.
A config that still holds what older releases shipped — one empty
"Default" template — gets the default template automatically.

Masking here means an opaque box in the rendered overlay — it is
`provide_overlay_elements`, not `modify_image`, precisely because (per the
note above) only an overlay element reaches the live view, the Dashboard and
remote-web. It redacts the stored thumbnail only with
`storage_policy.overlay_mode = "burn"`, and never the raw file.

## Worked example: the sky overlay

`SkyOverlayWorker` (id `sky_overlay`) draws the stars, planets, Sun, Moon, a
compass and altitude rings for the moment of each frame through `camera.lens`,
as `sky_map`, `sky_lines` (constellation figures) and `sky_grid` overlay
elements. (The Dashboard draws the same sky itself in the browser and does not
need this plugin; it is for stored pictures.) It needs a calibrated lens and
ships disabled — see [Lens calibration and the sky overlay](/guide/lens-calibration).

## Worked example: the telescope-position widget

`TelescopePositionWorker` (id `telescope_position`) draws a **crosshair** on
the frame where a telescope is pointed (a point, not a field of view). The
position is read from an **INDI** or **ASCOM Alpaca** server — normally on
another computer on the network — by a background thread (`caelum.mount`), so
a slow or unreachable server never delays a frame; every frame just takes the
latest stored state. RA/Dec (JNow or J2000) becomes alt/az for the camera's
site and then a pixel through the calibrated lens (`camera.lens`), so the
cross sits on the same stars as the sky overlay.

| Setting | Meaning |
| --- | --- |
| `source` | `simulated`, `indi` or `alpaca` |
| `host`, `port` | the server (`port: 0` = default: INDI 7624, Alpaca 11111) |
| `device` | INDI device name (empty = first telescope on the server) |
| `device_number` | Alpaca device number |
| `poll_interval_s`, `stale_after_s` | polling period; a report older than this counts as offline |
| `show_stale` | keep drawing the last known pointing, greyed out, while offline |

The cross is coloured by the mount's status: `tracking` (green), `slewing`
(amber), `idle`, `parked`, `disconnected` (driver not connected to the mount),
`error`, `offline` (server unreachable or report stale; grey). The stored
`telescope_marker` element carries `ra_deg`, `dec_deg`, `epoch`, `alt_deg`,
`az_deg`, `status` and, when the lens sees that direction, `x`/`y` — below the
horizon the element has no `x`/`y`. The plugin ships disabled — enable it from
the Overlay editor page or `PUT /api/plugins/{id}`.

The local web UI's live view also draws the crosshair itself (layer **Telescope** in the sky menu), from `GET /api/mount/state` polled every 1.5 s, so it follows a slew between frames; when the stored overlay already shows the marker, the live copy is skipped so it is not doubled.

::: warning
`overlay`'s `custom_image` elements reference an asset by filename in
`data_dir/overlay_assets/` (`GET /api/overlay/assets/{name}`, admin-only to
upload/delete). The camera renders the asset into the overlay image, so the
remote archive needs no copy of it.
:::

## Worked example: thermal status of the AMRPI4HAT01 board

The camera management board AMRPI4HAT01 runs its own control software, which
writes its state (temperatures, humidity, pressure, dew points, heater and
fan PWM, flags) to `/var/run/thermal-control-status.json`. The
`thermal_status` plugin (disabled by default) puts selected values into the
metadata of every frame. It draws nothing itself: the values reach the
overlay only through the overlay editor's templates.

```text
 status file --(poller thread, every poll_interval_s)--> last reading in memory
                                                              |
 capture thread: snapshot() -> annotations["thermal"] --------+
                                      |
              frame submission --> sidecar JSON + DNG XMP (caelum:thermal_*)
                                      |
              overlay editor label template: {dome_temp:.1f}
```

The file is read on its own thread, so capture never waits for it. The
capture thread only takes a snapshot from memory when a frame is submitted;
a missing or corrupt file keeps the last reading, and a file not updated for
`max_age_s` (the control software stopped) attaches nothing.

```json
{
  "thermal_status": {
    "enabled": true,
    "order": 45,
    "settings": {
      "path": "/var/run/thermal-control-status.json",
      "poll_interval_s": 5,
      "max_age_s": 60,
      "metadata_fields": ["dome_temp", "body_temp", "envi_temp", "dome_humidity", "heater_pwm"]
    }
  }
}
```

- `metadata_fields` — which keys of the status file are stored with the frame:
  in the sidecar JSON as `annotations.thermal` and in the DNG XMP as
  `caelum:thermal_<key>`, plus `age_s`, the age of the reading.
- Overlay — every key of the status file is a placeholder in the overlay
  editor's labels, for example `Dome {dome_temp:.1f} C, RH {dome_humidity:.0f} %`.
  The values come from the frame's own metadata, so they work while the plugin
  is enabled; a value the frame has no reading for is shown as an en dash.
