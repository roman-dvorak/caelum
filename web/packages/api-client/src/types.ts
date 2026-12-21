/**
 * Shared TypeScript types for the caelum backend contract.
 *
 * These mirror the Pydantic models in `caelum/src/caelum/api/schemas.py`,
 * `caelum/src/caelum/config/schema.py` and `caelum/src/caelum/capture/metadata.py`
 * field-for-field. Keep this file in sync if the backend contract changes.
 */

export type SkyPeriod =
  | 'day'
  | 'civil_twilight'
  | 'nautical_twilight'
  | 'astronomical_twilight'
  | 'night'

export const SKY_PERIODS: readonly SkyPeriod[] = [
  'day',
  'civil_twilight',
  'nautical_twilight',
  'astronomical_twilight',
  'night',
]

/** `GET /api/skystate` response, and the `sky_state` field of FrameMetadata. */
export interface SkyState {
  sun_altitude_deg: number
  sun_azimuth_deg: number
  moon_altitude_deg: number
  moon_azimuth_deg: number
  moon_illumination: number
  period: SkyPeriod
}

export type SkyStateResponse = SkyState

export interface FrameStats {
  mean: number
  p95: number
  p99: number
  saturated_fraction: number
  focus_score: number
  /** Median of the regulator's central brightness circle — what it regulates on. */
  median?: number
}

/** `GET /api/status` response. */
/** The exposure regulator's last cycle — mirrors `ExposureDiagnosticsResponse`
 * in `caelum/src/caelum/api/schemas.py`. Everything is in EV: image
 * brightness relative to full scale (0 EV = 255 ADU), exposure*gain as
 * log2(seconds) + log2(gain). Measurements are null before the first frame. */
export interface ExposureDiagnostics {
  sky_period: string
  target_ev: number
  deadband_ev: number
  ev_min: number
  ev_max: number
  kp: number
  ki: number
  kd: number
  measured_ev?: number | null
  p99_ev?: number | null
  error_ev?: number | null
  correction_ev?: number | null
  applied_ev?: number | null
  required_ev?: number | null
  remaining_ev?: number | null
  p_term_ev?: number | null
  i_term_ev?: number | null
  d_term_ev?: number | null
  output_ev?: number | null
  change_ev?: number | null
  ev_exposure?: number | null
  ev_gain?: number | null
  limited: 'none' | 'upper' | 'lower'
  integrating: boolean
  within_deadband: boolean
  saturated: boolean
  manual: boolean
}

export interface StatusResponse {
  camera_backend: string
  capturing: boolean
  exposure_us: number
  analogue_gain: number
  stream_mode: boolean
  manual_exposure_override: boolean
  last_capture_at: string | null
  last_stats: FrameStats | null
  last_save_raw: boolean | null
  exposure_diagnostics: ExposureDiagnostics | null
  /** Frame-processing worker counters (pid, in-flight/dropped/failed frames, latency). */
  processing?: Record<string, unknown> | null
  /** Where the capture thread's last cycle spent its time, ms (wait_slot,
   * camera, camera_*, brightness, program_other, submit, captures). */
  capture_timings_ms?: Record<string, number> | null
  /** Current spacing between captures, seconds. */
  frame_period_s?: number | null
  /** The running capture program (name, sha256, origin, failures…). */
  capture_program?: Record<string, unknown> | null
  /** IANA name from `location.timezone` (e.g. "Europe/Prague"). Every
   * timestamp elsewhere in the API is UTC; this is what to convert to and
   * label when showing a time to a human — see `useTime` in @caelum/ui. */
  timezone: string
}

/**
 * One entry in `FrameMetadata.overlay_elements`. `type` is intentionally an
 * open string (not a union) so plugin-contributed overlay kinds don't
 * require a contract change here. The UI never draws these — the camera
 * renders them into an overlay image (see `FrameMetadata.overlay`).
 */
export interface OverlayElement {
  type: string
  source: string
  payload: Record<string, unknown>
}

/** The `<HHMMSS>.json` sidecar shape, and the WS text-frame payload. */
export interface FrameMetadata {
  captured_at: string
  exposure_us: number
  analogue_gain: number
  sky_state: SkyState
  focus_score: number
  overlay_elements: OverlayElement[]
  /** Where the camera put this frame's rendered overlay: "file" — a
   * transparent PNG in `overlays/` (live: `/api/frame/overlay.png`);
   * "burned" — inside the stored thumbnail. Absent/null until rendered. */
  overlay?: OverlayLocation | null
}

export type OverlayLocation = 'file' | 'burned'

/** `storage_policy.overlay_mode` — see the storage guide's "Overlays". */
export type OverlayMode = 'file' | 'burn' | 'off'


// ---- AppConfig ------------------------------------------------------------

export type { LensConfig, LensProjection } from '@roman-dvorak/caelum-sky'
import type { LensConfig, LensProjection } from '@roman-dvorak/caelum-sky'

/** One star/planet/Sun/Moon over the camera, projected with the configured lens. */
export interface SkyObject {
  kind: 'star' | 'sun' | 'moon' | 'planet'
  name: string
  mag: number
  alt_deg: number
  az_deg: number
  /** Fractions of the frame width / height. */
  x: number
  y: number
}

export interface SkyObjectsResponse {
  time: string
  /** Frame width / height. */
  aspect: number
  lens: LensConfig
  objects: SkyObject[]
}

/** What the browser needs to draw the sky over the live view itself. */
export interface SkySetup {
  lens: LensConfig
  lat: number
  lon: number
  elevation_m: number
}

/** The telescope's latest state (`GET /api/mount/state`). Nothing is drawn unless `enabled`. */
export interface MountState {
  enabled: boolean
  label: string
  status: 'tracking' | 'slewing' | 'idle' | 'parked' | 'disconnected' | 'error' | 'offline' | null
  ra_deg: number | null
  dec_deg: number | null
  epoch: 'jnow' | 'j2000'
  alt_deg: number | null
  az_deg: number | null
  pier_side: string | null
  error: string | null
  /** Seconds since the mount last reported. */
  age_s: number | null
}

export interface SkyObjectsRequest {
  lens: LensConfig
  max_mag?: number
  bodies?: boolean
  at?: string
}

export interface LensCircleDetection {
  center_x: number
  center_y: number
  radius: number
  radius_px: number
  /** 0..1; below ~0.8 the disc is not clean. */
  confidence: number
  cropped: boolean
  image_width: number
  image_height: number
}

export interface LensStarFit {
  lens: LensConfig
  rms_px: number
  matched: number
  candidates: number
  detected: number
  confidence: number
  matches: { name: string; x: number; y: number; error_px: number }[]
  /** RMS (px) of every projection that was tried. */
  by_projection: Record<string, number>
  frame_time: string
  image_width: number
  image_height: number
}

/** What `fit-pairs` may solve for: roll about the axis, tilt of the axis, optical centre, field of view, circle radius. */
export type LensUnknown = 'roll' | 'tilt' | 'center' | 'fov' | 'radius'

/** A catalog star's sky position and where it really is in the frame (fractions of the width / height). */
export interface LensStarPair {
  alt_deg: number
  az_deg: number
  x: number
  y: number
}

export interface LensPairsRequest {
  lens: LensConfig
  pairs: LensStarPair[]
  free?: LensUnknown[]
  try_mirror?: boolean
  /** Projections to try, the best one wins; omit to keep the lens' own. */
  projections?: LensProjection[]
  image_width: number
  image_height: number
}

export interface LensPairsFit {
  lens: LensConfig
  rms_px: number
  /** Per pair, in the order sent: how far the fitted lens puts the star from where it was marked. */
  errors_px: number[]
  /** How many numbers were solved for. */
  parameters: number
  /** RMS (px) of every projection that was tried; empty when only one was. */
  by_projection: Record<string, number>
}

/** A stored DNG frame the lens can be calibrated on, with when and where it was taken. */
export interface StoredFrameInfo {
  path: string
  captured_at: string
  lat: number
  lon: number
  elevation_m: number
  width: number
  height: number
}

/** What the camera is — catalog metadata, published in its manifest. */
export interface CameraIdentityConfig {
  name: string
  /** Directory name on the upload target. */
  slug: string
  observatory_name: string
  camera_type: string
  owner: string
  /** Put the exact location into the published manifest. */
  publish_location: boolean
}

export interface CameraConfig {
  backend: 'mock' | 'picamera2' | 'opencv' | 'ids_peak' | string
  sensor_id: string
  identity: CameraIdentityConfig
  resolution: [number, number]
  lens: LensConfig
}

export interface LocationConfig {
  lat: number
  lon: number
  elevation_m: number
  timezone: string
}

export interface ExposurePreset {
  exposure_us_min: number
  exposure_us_max: number
  gain_min: number
  gain_max: number
  /** Brightness setpoint, EV below full scale. */
  target_ev: number
  deadband_ev: number
  saturation_ev: number
  kp: number
  ki: number
  kd: number
}

export type ExposurePolicyPresets = Record<SkyPeriod, ExposurePreset>

export interface ExposurePolicyConfig {
  presets: ExposurePolicyPresets
}

export interface StoragePolicyConfig {
  raw_periods: SkyPeriod[]
  thumbnail_max_dim: number
  thumbnail_downscale?: 'area' | 'peak'
  thumbnail_prefilter_sigma?: number
  thumbnail_chroma_blur?: number
  thumbnail_gamma?: number
  jpeg_quality: number
  webp_quality?: number
  overlay_mode?: OverlayMode
  night_capture_interval_s: number
  day_capture_interval_s: number
  realtime_stream_fps: number
}

export interface RetentionConfig {
  max_age_days: number
  min_free_space_mb: number
  sweep_interval_s: number
}

export interface UploadConfig {
  enabled: boolean
  remote_host: string
  remote_user: string
  remote_base_path: string
  ssh_key_path: string
  thumbnail_interval_s: number
  reconcile_interval_s: number
}

export interface RedisConfig {
  host: string
  port: number
  db: number
  key_prefix: string
}

export interface PluginConfig {
  enabled: boolean
  order: number
  settings: Record<string, unknown>
}

export type PluginsResponse = Record<string, PluginConfig>

/** Who may reach the read-only preview surface. Control endpoints are
 * always admin-only regardless of this. */
export type PreviewAccess = 'public' | 'viewer' | 'admin'

export interface AuthConfig {
  enabled: boolean
  preview_access: PreviewAccess
  session_ttl_hours: number
  terminal_enabled: boolean
}

/** Where the web UI looks for new releases — see `caelum/update/manifest.py`. */
export type UpdateChannel = 'stable' | 'nightly'

export interface UpdateConfig {
  /** The channel the camera follows: tagged releases, or development builds of master. */
  channel: UpdateChannel
  /** The stable channel's manifest. */
  manifest_url: string
  nightly_manifest_url: string
  check_interval_h?: number
}

export interface AppConfig {
  config_version: number
  camera: CameraConfig
  location: LocationConfig
  exposure_policy: ExposurePolicyConfig
  storage_policy: StoragePolicyConfig
  retention: RetentionConfig
  upload: UploadConfig
  redis: RedisConfig
  auth: AuthConfig
  update: UpdateConfig
  capture: CaptureConfig
  plugins: Record<string, PluginConfig>
}

/** Which capture program runs; see `/api/capture-programs`. */
export interface CaptureConfig {
  active_program: string
  /** The archived version of a user program; null for a built-in. */
  active_sha256: string | null
  editing_enabled: boolean
  /** Parameters per program, by name without `.py` — the program's `ctx.params`. */
  params: Record<string, Record<string, unknown>>
  max_consecutive_failures: number
}

/** One value a config import changes (`POST /api/config/import`). */
export interface ConfigChange {
  /** Dotted path, e.g. "exposure_policy.presets.night.target_ev". */
  path: string
  old: unknown
  new: unknown
}

export interface ConfigImportResponse {
  changes: ConfigChange[]
  /** Top-level sections in the file that are never imported (config_version, redis). */
  ignored: string[]
  applied: boolean
  /** The config after the import (unchanged for a dry run). */
  config: AppConfig
}

/** Recursive partial, used for `PUT /api/config` patch bodies. */
export type DeepPartial<T> = T extends (infer U)[]
  ? DeepPartial<U>[]
  : T extends object
    ? { [K in keyof T]?: DeepPartial<T[K]> }
    : T

// ---- /api/camera/* ----------------------------------------------------

export interface CameraModeRequest {
  stream_mode: boolean
}

export interface CameraModeResponse {
  stream_mode: boolean
}

/** `GET /api/camera/options` — what this host can be pointed at. */
export interface CameraOptions {
  backends: string[]
  /** Device nodes present on the host, for the opencv backend's sensor_id. */
  v4l2_devices: string[]
  configured: CameraConfig
  /** What the capture thread currently has open. Null before the first
   * successful open; differs from `configured` while a change is pending or
   * if the new camera cannot be opened. */
  active: CameraConfig | null
  active_backend_class: string
  applied: boolean
  /** Set when `CAELUM_CAMERA_BACKEND` is pinning the backend regardless of
   * `configured`/`active` — the UI should explain this rather than leave a
   * selection that never "applies" looking broken. */
  backend_override: string | null
}

export interface ExposureOverrideRequest {
  exposure_us?: number
  analogue_gain?: number
  clear?: boolean
}

export interface ExposureOverrideValue {
  exposure_us: number
  analogue_gain: number
}

export interface ExposureOverrideResponse {
  override: ExposureOverrideValue | null
}

export interface WhiteBalanceRequest {
  red_gain: number
  blue_gain: number
}

export interface WhiteBalanceResponse {
  red_gain: number
  blue_gain: number
  auto: boolean
}

/** `X-Info` of `GET /api/raw/white-balance/live`. */
export interface LiveWhiteBalanceInfo {
  captured_at: string
  exposure_us: number
  analogue_gain: number
  sensor_width: number
  sensor_height: number
  width: number
  height: number
  /** The gains the frame was taken with. */
  red_gain: number
  blue_gain: number
  /** White-balanced camera RGB -> linear sRGB, 3x3 row-major. */
  render_matrix: number[][]
  camera_wb_auto: boolean
  camera_red_gain: number
  camera_blue_gain: number
}

export interface LiveWhiteBalanceFrame {
  info: LiveWhiteBalanceInfo
  /** Interleaved RGB, `width` x `height`, linear camera space, 0..65535 = black..white level. */
  pixels: Uint16Array
}

// ---- /api/capture-programs/* --------------------------------------------

export interface CaptureProgramInfo {
  name: string
  origin: 'builtin' | 'user'
  sha256: string
  size: number
  modified: number | null
  description: string | null
  kind: string | null
}

export interface CaptureProgramStatus {
  name: string | null
  sha256: string | null
  origin: string | null
  runs: number
  consecutive_failures: number
  last_error: string | null
  fallback_active: boolean
  fallback_for: string[] | null
  pending_test: string | null
  running_test: string | null
}

export interface CaptureProgramsResponse {
  programs: CaptureProgramInfo[]
  active: { name: string; sha256: string | null }
  status: CaptureProgramStatus
  editing_enabled: boolean
  directory: string
}

export interface CaptureProgramSource {
  name: string
  origin: 'builtin' | 'user'
  source: string
  sha256: string
  meta: Record<string, unknown>
}

export interface CaptureProgramIssue {
  level: 'error' | 'warning' | 'info'
  line: number | null
  message: string
}

export interface CaptureProgramError {
  message: string
  type: string
  line: number | null
  traceback: string
}

export interface CaptureProgramFrameSummary {
  index: number
  requested: Record<string, unknown> | null
  applied: Record<string, unknown> | null
  clamped: string[]
  ignored: string[]
  brightness_median: number
  annotations: Record<string, unknown>
}

export interface CaptureProgramSimulatedRun {
  slot: number
  captures?: number
  duration_s?: number
  error?: CaptureProgramError
  returned?: {
    kind: string
    count: number
    representative: number
    annotations: Record<string, unknown>
    frames: CaptureProgramFrameSummary[]
  } | null
  next_commanded?: { exposure_us: number; analogue_gain: number }
}

export interface CaptureProgramCheckReport {
  ok: boolean
  issues: CaptureProgramIssue[]
  simulation: { ok: boolean; period: string; runs: CaptureProgramSimulatedRun[]; log: string[] } | null
  meta?: Record<string, unknown> | null
}

export interface CaptureProgramTestFrame {
  /** Relative to the run — fetch with `captureProgramTestFileUrl`. */
  file: string
  index: number
  captured_at: string
  exposure_us: number
  analogue_gain: number
  brightness_median: number
  capture_settings: { requested?: Record<string, unknown>; applied?: Record<string, unknown>; clamped?: string[]; ignored?: string[] } | null
  annotations: Record<string, unknown>
  representative: boolean
}

/** A test run's report.json — grows as the run goes queued → running → done. */
export interface CaptureProgramTestRun {
  run_id: string
  status: 'queued' | 'running' | 'done' | 'error' | 'stopped'
  program: { name: string; sha256: string; origin: string }
  requested_by: string
  queued_at: string
  started_at?: string
  finished_at?: string
  duration_s?: number
  captures?: number
  log?: string[]
  error?: CaptureProgramError
  camera_error?: boolean
  store_error?: string
  returned?: { kind: string; count: number; representative: number; annotations: Record<string, unknown> }
  frames?: CaptureProgramTestFrame[]
  dng?: string | null
  files?: string[]
}

// ---- /api/plugins/* -----------------------------------------------------

export interface PluginUpdateRequest {
  enabled?: boolean
  order?: number
  settings?: Record<string, unknown>
}

// ---- Remote static file shapes (served from the Apache upload target) ---

export interface CameraSummary {
  slug: string
  name: string
  /** Path relative to the data root, e.g. "<slug>/manifest.json". */
  manifest: string
  /** Static catalog metadata — empty strings when the operator left them blank. */
  observatory_name?: string
  camera_type?: string
  owner?: string
  location?: { lat: number; lon: number }
}

/** `<baseUrl>/cameras.json` */
export interface CamerasIndex {
  version: number
  updated_at: string
  cameras: CameraSummary[]
}

export interface CameraManifestDateEntry {
  date: string
  thumbnail_count: number
  has_raw: boolean
  raw_count: number
  /** Path relative to the camera's own `<slug>/` prefix. */
  latest_thumbnail: string
}

/** `<baseUrl>/<slug>/manifest.json` */
export interface CameraManifest {
  version: number
  slug: string
  name: string
  observatory_name?: string
  camera_type?: string
  owner?: string
  /** Only present when the operator chose to publish the location. */
  location?: {
    lat: number
    lon: number
  }
  /** IANA name of the site's timezone, published together with `location`;
   * without it a viewer can only show UTC. */
  timezone?: string
  /** The lens calibration, published together with `location` so a viewer
   * can draw the sky over the frames itself. */
  sky?: {
    lens: LensConfig
  }
  dates: CameraManifestDateEntry[]
}

export interface DateIndexImageEntry {
  time: string
  /** Path relative to the camera's own `<slug>/` prefix. */
  thumbnail: string
  /** Path relative to the camera's own `<slug>/` prefix. */
  metadata: string
  /** The rendered overlay PNG to stack over `thumbnail` (relative to the
   * camera's prefix) — absent when it is burned in or switched off. */
  overlay?: string
}

/** `<baseUrl>/<slug>/thumbnails/<date>/index.json` */
export interface DateIndex {
  date: string
  images: DateIndexImageEntry[]
}

// ---- /api/auth/* ---------------------------------------------------------

export type Role = 'admin' | 'viewer'

/** `GET /api/auth/context` — the SPA's unauthenticated bootstrap. */
export interface AuthContext {
  auth_enabled: boolean
  preview_access: PreviewAccess
  terminal_enabled: boolean
  camera_name: string
  authenticated: boolean
  username: string | null
  role: string | null
}

/** An account as the API reports it — never includes credential material. */
export interface UserSummary {
  username: string
  role: Role
  created_at: string
  last_login_at: string | null
}

/** An API key as listed — the secret itself is never returned again. */
export interface ApiKeySummary {
  id: string
  name: string
  /** The account the key acts as. */
  username: string
  created_at: string
  last_used_at: string | null
}

/** What creating a key returns: the only time `key` is available. */
export interface CreatedApiKey extends ApiKeySummary {
  key: string
}

// ---- /api/files/* --------------------------------------------------------

export type MediaKind = 'image' | 'fits' | 'json' | 'text' | 'other'

export interface FileEntry {
  name: string
  /** Path relative to the data directory — what every /api/files call takes. */
  path: string
  kind: 'dir' | 'file'
  size: number
  modified_at: string
  media: MediaKind
}

export interface DirectoryListing {
  path: string
  parent: string | null
  entries: FileEntry[]
  total_bytes: number
}

export interface UsageResponse {
  by_subdir: Record<string, number>
  total_bytes: number
  disk_free_bytes: number
  disk_total_bytes: number
}

// ---- /api/frames/* -------------------------------------------------------
//
// Two ways to group frames into a "day" — see the backend's
// api/routes/frames.py module docstring for the full rationale:
//
// - date  (GET /api/frames/dates, ?date=)  — UTC calendar date, matches the
//   on-disk layout, but a session crossing UTC midnight splits across two.
// - night (GET /api/frames/nights, ?night=) — sunrise-to-sunrise, labelled
//   by the local date the preceding sunrise fell on. Stays one entry
//   regardless of UTC midnight. This is the one worth defaulting the UI to.
//
// Both take/return "YYYY-MM-DD" strings; every timestamp remains UTC.

export interface FrameDateSummary {
  date: string
  thumbnails: number
  raws: number
  derivatives: number
  total_bytes: number
}

/** Same shape, `date` means "the local date the night started on" instead
 * of a UTC calendar date. */
export type ObservationNightSummary = FrameDateSummary

/** One capture, with its up-to-three files resolved back into a single row. */
export interface FrameEntry {
  /** Full `YYYYMMDD-HHMMSS` (UTC) stem shared by all of this capture's
   * files — self-sufficient: it is what `DeleteFramesRequest.times` takes
   * back, and it is enough on its own to know which UTC date directory the
   * files live in (see `formatCaptureTime` for pulling out just the time). */
  time: string
  captured_at: string
  thumbnail: string | null
  raw: string | null
  metadata: string | null
  /** Rendered overlay PNG (data-dir-relative) to stack over `thumbnail`. */
  overlay?: string | null
  total_bytes: number
}

export interface FrameListResponse {
  /** Echoes whichever of `date`/`night` the request used. */
  date: string
  frames: FrameEntry[]
  /** Total frames in this date/night before `limit`/`offset` were applied. */
  total_frames: number
  limit: number
  offset: number
  /** Every UTC date this response draws from — one in date mode, up to two
   * in night mode. Lets a "delete this whole period" action bulk-delete
   * correctly without needing every page of results loaded first. */
  utc_dates: string[]
}

export interface ListFramesParams {
  /** Pass exactly one of `date` or `night`. */
  date?: string
  night?: string
  limit?: number
  offset?: number
}

export interface DeleteFramesRequest {
  /** Required when `times` is empty (the whole-date bulk-delete case);
   * ignored otherwise — each stem in `times` carries its own date. */
  date?: string
  times?: string[]
  kinds?: ('raw' | 'thumbnails' | 'derivatives')[]
}

// ---- /api/frames/derivative-kinds, /api/frames/derivatives ----------------
//
// Derivatives (keograms, meteor crops, ...) live one subdirectory per kind
// under `derivatives/<date>/`, each with a backend-generated thumbnail
// alongside the full-resolution file — paginated separately from captures
// since a busy night's meteor detections alone can number in the hundreds.

export interface DerivativeKindSummary {
  kind: string
  count: number
}

export interface DerivativeEntry {
  /** The derivative file's own stem — a unique id for this one derivative. */
  stem: string
  captured_at: string
  /** Small backend-generated JPEG for the gallery grid. */
  thumbnail: string | null
  /** Path to the full-resolution file, relative to the data directory. */
  full: string
  size: number
}

export interface DerivativeListResponse {
  kind: string
  entries: DerivativeEntry[]
  total: number
  limit: number
  offset: number
}

export interface ListDerivativesParams {
  /** Pass exactly one of `date` or `night`. */
  date?: string
  night?: string
  kind: string
  limit?: number
  offset?: number
}

// ---- /api/logs, /ws/logs -------------------------------------------------

export interface LogEntry {
  timestamp: string
  level: string
  logger: string
  message: string
}

// ---- /api/system/* --------------------------------------------------------

export interface DiskUsageInfo {
  path: string
  total_bytes: number
  used_bytes: number
  free_bytes: number
  percent: number
}

export interface NetworkInterfaceInfo {
  name: string
  is_up: boolean
  /** Null when the driver doesn't report a link speed (loopback, virtual
   * interfaces, or a link that's currently down). */
  speed_mbps: number | null
  addresses: string[]
}

export interface SystemInfoResponse {
  /** Running caelum version — changes when a web update lands. */
  version: string
  hostname: string
  uptime_s: number
  cpu_percent: number
  cpu_count: number
  /** 1/5/15-minute load average. Null on platforms without one (Windows). */
  load_avg: [number, number, number] | null
  mem_total_bytes: number
  mem_used_bytes: number
  mem_percent: number
  disks: DiskUsageInfo[]
  /** Sensor label -> degrees Celsius. Empty where the platform exposes none. */
  temperatures_c: Record<string, number>
  network: NetworkInterfaceInfo[]
}

export interface SystemActionResponse {
  ok: boolean
  message: string
}

// ---- /api/update/* --------------------------------------------------------

export type UpdateJobState = 'idle' | 'downloading' | 'installing' | 'restarting' | 'failed'

export interface UpdateResult {
  state: 'pending' | 'success' | 'rolled_back'
  /** On `rolled_back`: the version restored. Otherwise the version updated from. */
  from: string
  /** On `rolled_back`: the version that failed to start. */
  to: string
  at: string
}

export interface UpdateStatusResponse {
  current_version: string
  /** False outside a managed install (dev checkout, plain pip) — no update controls then. */
  managed: boolean
  /** The update channel the camera follows (`update.channel`) and its manifest. */
  channel: UpdateChannel
  manifest_url: string
  available: { version: string; notes: string } | null
  checked_at: string | null
  check_error: string | null
  job_state: UpdateJobState
  job_target: string | null
  job_error: string | null
  last_result: UpdateResult | null
}

// ---- /api/overlay/assets ---------------------------------------------------

export interface OverlayAssetInfo {
  name: string
  size: number
  /** Shipped with caelum (the AstroMeters logo); an upload of the same name overrides it. */
  builtin?: boolean
}

// ---- `overlay` / `telescope_position` plugin settings shapes ---------------
//
// Mirror `OverlaySettings`/`TelescopePositionSettings` in
// `caelum/src/caelum/derivatives/overlay.py` and `telescope_position.py`.
// `PluginConfig.settings` is `Record<string, unknown>` at the API-contract
// level (the app-level config store treats it as opaque) — these are for the
// overlay editor's own use when reading/writing those two plugins' settings.

export type OverlayElementKind = 'mask' | 'label' | 'image'

export type OverlayLabelAlign = 'left' | 'center' | 'right'
export type OverlayLabelVAlign = 'top' | 'middle' | 'bottom'

export interface OverlayElementDef {
  id: string
  kind: OverlayElementKind
  /** Fractional (0..1) top-left anchor. */
  x: number
  y: number
  /** mask/image only. */
  w?: number | null
  h?: number | null
  /** mask fill / label text color. */
  color: string
  /** mask fill opacity. */
  opacity: number
  /** label only — a placeholder template, e.g. "Exp: {exposure_us}us". */
  template?: string | null
  /** label only — at a 1024 px wide image, scaled with the actual frame. */
  font_size_px?: number | null
  /** label only — which edge of the (multi-line) text sits on `x`. */
  align?: OverlayLabelAlign
  /** label only — which edge of the text block sits on `y`. */
  valign?: OverlayLabelVAlign
  /** label only — a box behind the text, e.g. "#000000"; null for none. */
  background?: string | null
  background_opacity?: number
  /** image only — a filename under `data_dir/overlay_assets/`. */
  asset?: string | null
}

export interface OverlayTemplate {
  name: string
  elements: OverlayElementDef[]
}

export interface OverlaySettings {
  templates: OverlayTemplate[]
  active_template: string | null
}

export interface TelescopePositionSettings {
  source: 'simulated' | 'indi' | 'alpaca'
  /** INDI / ASCOM Alpaca server on another computer. */
  host: string
  /** 0 = protocol default (INDI 7624, Alpaca 11111). */
  port: number
  /** INDI device name; empty = first telescope on the server. */
  device: string
  /** Alpaca device number. */
  device_number: number
  poll_interval_s: number
  /** A report older than this counts as offline. */
  stale_after_s: number
  /** Keep drawing the last known pointing, greyed out, while offline. */
  show_stale: boolean
  label: string
}

// ---- /ws/focus -------------------------------------------------------------

/** Settings of the focus preview, sent to `/ws/focus`. */
export interface FocusSettings {
  exposure_us: number
  analogue_gain: number
  /** Part of the sensor shown, as fractions [x, y, w, h] of the full field. */
  roi: [number, number, number, number]
  /** Longer side of the delivered frame, px; a smaller ROI comes 1:1. */
  max_size: number
  /** Stretch the picture for viewing (the metrics are measured before it). */
  stretch: boolean
  /** Measure sharpness; off for focusing by eye (e.g. in daylight). */
  metrics: boolean
}

export interface FocusMetrics {
  /** Median half-flux diameter of the stars, px — smaller is sharper. */
  hfd_px: number | null
  stars: number
  /** Laplacian variance — larger is sharper; only comparable at one setting. */
  sharpness: number
  background: number
  noise: number
  peak: number
  saturated: number
}

export interface FocusFrameMeta {
  type: 'frame'
  seq: number
  /** From the end of the exposure to the server sending it, ms. */
  age_ms: number | null
  width: number
  height: number
  roi: [number, number, number, number]
  exposure_us: number
  analogue_gain: number
  /** null when metrics are off. */
  metrics: FocusMetrics | null
  process_ms: number
}

export interface FocusStatus {
  type: 'status'
  /** `waiting`: for the camera (a capture still running); `ended`: capture resumed. */
  state: 'waiting' | 'running' | 'ended'
  message: string
  camera?: string
}
