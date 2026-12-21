---
title: Web interface
description: 'The caelum web interface page by page: dashboard, live stream, recordings, settings, capture programs, plugins, overlay, focus, lens, white balance, terminal, logs, system and accounts.'
---

# The web interface

The camera is operated from a browser. Open its address — `https://<camera>/`
after the default installation — and log in. This page goes through the
interface page by page; each section links to the guide that covers the
subject in depth.

## Finding your way

The sidebar on the left has two groups:

- **Observe** — what the camera sees. Open to every account.
- **Manage** — how the camera is set up. Administrators only.

| I want to… | Page |
|---|---|
| see that the camera is working | [Dashboard](#dashboard) |
| watch frames as they come, or try an exposure | [Live stream](#live-stream) |
| look through earlier nights, download a raw file | [Recordings](#recordings) |
| download any file from the camera | [Files](#files) |
| set the location, exposure limits, storage or upload | [Settings](#settings) |
| change what is captured in each slot | [Capture programs](#capture-programs) |
| turn the keogram, meteor detection or other plugins on and off | [Plugins](#plugins) |
| change the text and logo drawn into the picture | [Overlay](#overlay) |
| focus the lens | [Focus](#focus) |
| draw stars and constellations over the picture | [Lens](#lens) |
| fix the colours | [White balance](#white-balance) |
| find out why something fails | [Logs](#logs) |
| check disk, temperature and network, or update caelum | [System](#system) |
| add a user, change a password, create an API key | [Accounts](#accounts) |

The **Time** switch in the sidebar chooses how times are shown: in the
camera's own local time (`location.timezone` in Settings) or in UTC. Every
time on screen says which zone it is in, and hovering over it shows the
other one. See [Time and timezones](/guide/concepts#time-and-timezones).

Both that switch and the light/dark one are kept in your browser; they are
not camera settings. The camera's name is shown under the caelum wordmark and in
the browser tab, which helps when several cameras are open at once.

## Observe

### Dashboard

The first place to look. It shows the newest frame with its overlay and,
above it, whether the camera is capturing, the current
[sky period](/guide/concepts#the-five-sky-periods), the sun's altitude and
the moon's illumination.

Below the picture are the numbers behind it: the camera backend, the current
exposure and gain, the time of the last capture, the **focus score** of the
newest frame and what the [exposure controller](/guide/exposure) is doing.

Once the [lens is calibrated](/guide/lens-calibration), the **Sky** menu in
the header draws stars, constellations, planets, the compass and altitude
rings over the picture — live, in the browser. Hover over the picture for the
name and position of whatever is under the pointer.

When a newer caelum release is out, administrators see a notice here with a
link to **System**.

![Dashboard](/images/screenshots/dashboard-sky.webp)

If no frame has been captured yet the page says *Waiting for first frame…* —
at night the first exposure can take a while.

### Live stream

The newest frame at full size, replaced as soon as the next one is captured.
Two controls for testing live here:

- **Stream mode** captures faster while you watch. It can only speed capture
  up compared to the regular interval, never slow it down.
- **Manual exposure override** fixes the exposure time and gain until you
  clear it, taking the automatic control out of the loop. See
  [Exposure control](/guide/exposure).

Both last only until caelum restarts; neither is a setting.

![Live stream](/images/screenshots/live.webp)

### Recordings

Captured frames by observation day. Each frame has its preview, its raw file
(when one was kept) and its metadata to download, and each day shows its
derivatives, such as the keogram. Administrators can also delete frames here.

::: warning
Deleting here is immediate and local. Frames that were already uploaded stay
in the archive; frames that were not are gone for good.
:::

What is kept, and for how long: [Storage & retention](/guide/storage).

### Files

Everything on the camera's disk as plain directories — `raw/`, `thumbnails/`,
`derivatives/`, `darks/` — to preview and download. The page for checking
that a file was really written, or for pulling a single file off the camera.

## Manage

### Settings

The whole configuration as an editable tree: location, exposure limits,
storage, upload, access rules. **Changes save as you make them**; a value the
camera does not accept is put back and the reason shown. Greyed-out sections
(`config_version`, `redis`) are read-only. The camera itself is chosen with
the picker above the tree.

![Settings](/images/screenshots/settings.webp)

What each setting means:
[Configuration files](/guide/config-files#what-the-settings-mean).

#### Export and import

**Export** downloads the configuration as a JSON file
(`GET /api/config/export`), without `config_version` and `redis`, which
always stay with the camera they belong to.

**Import…** takes such a file — or any part of one. Only the values in the
file are set, everything else stays as it is; a list (e.g.
`storage_policy.raw_periods`) is replaced whole. So a file like

```json
{ "location": { "lat": 49.1951, "lon": 16.6068 },
  "exposure_policy": { "presets": { "night": { "target_ev": -1.6 } } } }
```

changes just those three values — the
[Configuration files](/guide/config-files) page covers partial files in
detail, with examples. Before anything is applied the page lists
every value the file would change, with its current and new value; nothing
changes until **Apply**. A file with an unknown key or an invalid value is
refused as a whole, naming the offending key. The same is available as
`POST /api/config/import` (`{"config": {...}, "dry_run": true}` only reports
the changes).

### Capture programs

What the camera captures in each slot: a single frame by default, or a set of
frames, for example for HDR. Save a program, **check** it, **test** it once
outside production, and only then **activate** it — regular capture changes
only on activation. See [Capture programs](/capture-programs).

### Plugins

Every plugin — keogram, meteor detection, timelapse, overlay, telescope
position, thermal status and your own — in the order they run on each frame,
with a switch and its settings. See [Plugins](/guide/plugins).

### Overlay

The editor for what is drawn into every frame's overlay: text labels with
placeholders (time, exposure, temperatures…), masks and images such as a
logo. The preview is the real rendering; changes take effect once saved. See
[Overlays](/guide/storage#overlays).

### Focus

A live, zoomed view of part of the sensor with a sharpness measure — edge
sharpness by day, star size (HFD) at night — for focusing the lens. Start by
day and finish on the stars. Regular
capture pauses while the preview runs, and nothing is stored. How to focus:
[Focusing the lens](/manual#focusing-the-lens); what the values mean:
[The Focus page](/guide/focusing).

### Lens

Calibrates the fisheye lens: the image circle, north, the field of view and
the projection, fitted automatically from the stars or from stars you mark by
hand. Everything that places the sky on the picture — the Sky menu, the
keogram's meridian, the telescope crosshair — depends on it. See
[Lens & sky overlay](/guide/lens-calibration).

### White balance

Loads the newest frame's raw data and previews red and blue gains on it
instantly. Mark a region that should be neutral grey to see how far off it
is. Nothing changes until you save to the configuration.

### Terminal

A shell on the camera, in the browser, running as the user caelum runs as. It
can be removed with `auth.terminal_enabled: false` — read
[Access & security](/guide/security) before leaving it on for a camera that
is reachable from a network you do not control.

### Logs

Everything caelum has logged since it started, live, with a level filter and
a search box. The first place to look when capture, upload or an update
fails.

### System

The machine caelum runs on: version, uptime, CPU and memory, temperatures,
free disk space and network interfaces — and **Software update**, which
checks for a new release, installs it and returns to the previous one if the
new one does not start. See [Updates](/guide/updates).

![System](/images/screenshots/system.webp)

### Accounts

Viewers see the pictures; administrators can change everything. Add and
remove accounts, change your password, and create **API keys** for scripts.
See [Access & security](/guide/security) and [HTTP API](/guide/api).

## Viewing the archive

The pages above belong to one camera. For looking at uploaded data — any
camera, any night, as a timeline and a time-lapse — use
[Caelum Viewer](/viewer), a separate static website that reads the archive
and needs no login to the camera.

## For developers

caelum ships two frontends, built from one pnpm workspace (`web/`) and
sharing one component library and one typed API client.

- **`local-web`** is the interface described on this page. It talks to the
  backend on the same device over the REST API and WebSockets, and FastAPI
  serves its built `dist/` directly at `/`, so a Raspberry Pi runs one
  service and no nginx.
- **`remote-web`** is a minimal read-only, multi-camera gallery over the
  static files of the archive: it reads `cameras.json`, each camera's
  `manifest.json` and each date's `index.json`. No backend, no API, no
  credentials. `VITE_REMOTE_BASE_URL` defaults to `/`, which fits a build
  dropped at the document root next to the uploaded data. See
  [Deployment](/guide/deployment).

Notes on how the local interface works:

- It uses a hash router (`/#/live`, `/#/settings`), because the backend
  mounts the build as plain static files with no rewrite of unknown paths to
  `index.html`.
- The dashboard and the live stream subscribe to `/ws/stream`, which sends
  each frame's metadata as JSON and then the thumbnail as binary. A frame
  arrives twice: as soon as it is captured, and again once the plugins have
  added their overlay elements and the overlay is rendered
  (`/api/frame/overlay.png`). The newest frame is sent on connect, so a fresh
  page is never blank.
- Neither frontend draws the overlay itself; both stack the image the camera
  rendered over the frame, so the live view and the archive show the same
  thing.
- Stream mode is `POST /api/camera/mode`; it takes
  `min(storage_policy_interval, 1 / realtime_stream_fps)`. The manual
  override is `POST /api/camera/exposure-override`.
- Settings are `GET`/`PUT /api/config`. Nodes can be added and removed only
  in `storage_policy.raw_periods`; everywhere else the schema is fixed.
  `config_version` is managed by the server and `redis` is a connection
  setting, which is why both are locked.
- Plugins are written back with `PUT /api/plugins/{id}`.
- The [focus preview](/guide/focusing) runs over the `/ws/focus` WebSocket
  (administrators only). The browser sends `settings` messages with
  `exposure_us`, `analogue_gain`, `roi` (fractions of the frame), `max_size`,
  `stretch` and `metrics`; the camera answers with a JSON `frame` message
  carrying the measurements, followed by the JPEG, and waits for an `ack`
  before it sends the next one.
