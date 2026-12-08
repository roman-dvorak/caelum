import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { MouseEvent as ReactMouseEvent } from 'react'
import {
  Button,
  Field,
  FocusIcon,
  LiveFrame,
  Message,
  PageHeader,
  Panel,
  PauseIcon,
  Readout,
  SegmentedControl,
  StatusBadge,
  inputClass,
} from '@caelum/ui'
import { connectFocus } from '@caelum/api-client'
import type { FocusFrameMeta, FocusSessionHandle, FocusSettings, FocusStatus } from '@caelum/api-client'

type Zoom = '1' | '2' | '4' | '8'

interface Saved {
  exposureMs: number
  gain: number
  zoom: Zoom
  center: [number, number]
  stretch: boolean
  /** Measure sharpness — off for focusing by eye, e.g. in daylight. */
  metrics: boolean
}

interface Sample {
  hfd: number | null
  sharpness: number
}

const STORAGE_KEY = 'caelum.focus'
const DEFAULTS: Saved = { exposureMs: 100, gain: 4, zoom: '4', center: [0.5, 0.5], stretch: true, metrics: true }
const HISTORY = 150
const MAX_SIZE = 1024
/** Settings typed in quick succession go out as one. */
const SEND_DELAY_MS = 150

const ZOOMS: readonly { value: Zoom; label: string }[] = [
  { value: '1', label: 'Full' },
  { value: '2', label: '2×' },
  { value: '4', label: '4×' },
  { value: '8', label: '8×' },
]

function load(): Saved {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY)
    if (raw) return { ...DEFAULTS, ...(JSON.parse(raw) as Partial<Saved>) }
  } catch {
    // no storage: defaults
  }
  return DEFAULTS
}

function save(value: Saved) {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(value))
  } catch {
    // not kept — fine
  }
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value))
}

function roiFor(zoom: Zoom, center: [number, number]): [number, number, number, number] {
  const size = 1 / Number(zoom)
  return [clamp(center[0] - size / 2, 0, 1 - size), clamp(center[1] - size / 2, 0, 1 - size), size, size]
}

function fmt(value: number | null | undefined, digits = 2): string {
  return value === null || value === undefined || !Number.isFinite(value) ? '–' : value.toFixed(digits)
}

/** The metric's recent history, newest on the right, with the best value
 * so far as a line — focus by turning until the curve passes its best,
 * then come back to it. */
function History({ samples, useHfd, best }: { samples: Sample[]; useHfd: boolean; best: number | null }) {
  const values = samples.map((s) => (useHfd ? s.hfd : s.sharpness)).filter((v): v is number => v !== null)
  if (values.length < 2) {
    return <div className="flex h-32 items-center justify-center text-sm text-ink-muted">Collecting samples…</div>
  }
  const lo = Math.min(...values, best ?? Infinity)
  const hi = Math.max(...values, best ?? -Infinity)
  const span = hi - lo || 1
  const y = (v: number) => 95 - ((v - lo) / span) * 90
  const step = 100 / (HISTORY - 1)
  const offset = (HISTORY - samples.length) * step
  const points = samples
    .map((s, i) => {
      const v = useHfd ? s.hfd : s.sharpness
      return v === null ? null : `${(offset + i * step).toFixed(2)},${y(v).toFixed(2)}`
    })
    .filter(Boolean)
    .join(' ')
  return (
    <svg viewBox="0 0 100 100" preserveAspectRatio="none" className="h-32 w-full">
      {best !== null ? (
        <line x1="0" x2="100" y1={y(best)} y2={y(best)} className="stroke-success" strokeWidth="0.6" strokeDasharray="2 1.5" vectorEffect="non-scaling-stroke" />
      ) : null}
      <polyline points={points} fill="none" className="stroke-sky" strokeWidth="1.5" vectorEffect="non-scaling-stroke" />
    </svg>
  )
}

export function Focus() {
  const [saved, setSaved] = useState<Saved>(load)
  const [active, setActive] = useState(false)
  const [status, setStatus] = useState<FocusStatus | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [meta, setMeta] = useState<FocusFrameMeta | null>(null)
  const [samples, setSamples] = useState<Sample[]>([])
  const [fps, setFps] = useState<number | null>(null)
  const [drawMs, setDrawMs] = useState<number | null>(null)
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const handleRef = useRef<FocusSessionHandle | null>(null)
  const lastFrameAt = useRef<number | null>(null)

  const roi = useMemo(() => roiFor(saved.zoom, saved.center), [saved.zoom, saved.center])
  const settings = useMemo<FocusSettings>(
    () => ({
      exposure_us: Math.round(clamp(saved.exposureMs, 0.1, 5000) * 1000),
      analogue_gain: clamp(saved.gain, 1, 64),
      roi,
      max_size: MAX_SIZE,
      stretch: saved.stretch,
      metrics: saved.metrics,
    }),
    [saved.exposureMs, saved.gain, saved.stretch, saved.metrics, roi],
  )
  const settingsRef = useRef(settings)
  useEffect(() => {
    settingsRef.current = settings
  }, [settings])

  const update = useCallback((patch: Partial<Saved>) => {
    // A changed view makes earlier values incomparable.
    if (patch.zoom !== undefined || patch.center || patch.exposureMs !== undefined || patch.gain !== undefined) {
      setSamples([])
    }
    setSaved((current) => {
      const next = { ...current, ...patch }
      save(next)
      return next
    })
  }, [])

  // The session: open while `active`.
  useEffect(() => {
    if (!active) return
    const handle = connectFocus({
      onFrame: (frameMeta, jpeg) => {
        const started = performance.now()
        void createImageBitmap(jpeg).then((bitmap) => {
          const canvas = canvasRef.current
          if (canvas) {
            if (canvas.width !== bitmap.width || canvas.height !== bitmap.height) {
              canvas.width = bitmap.width
              canvas.height = bitmap.height
            }
            canvas.getContext('2d')?.drawImage(bitmap, 0, 0)
          }
          bitmap.close()
          // On screen: ready for the next one.
          handle.ack(frameMeta.seq)
          const now = performance.now()
          setDrawMs(now - started)
          if (lastFrameAt.current !== null) {
            const instant = 1000 / (now - lastFrameAt.current)
            setFps((previous) => (previous === null ? instant : previous * 0.7 + instant * 0.3))
          }
          lastFrameAt.current = now
          setMeta(frameMeta)
          const measured = frameMeta.metrics
          if (measured) {
            setSamples((previous) => [...previous, { hfd: measured.hfd_px, sharpness: measured.sharpness }].slice(-HISTORY))
          }
        })
      },
      onStatus: (next) => {
        setStatus(next)
        if (next.state === 'ended') setActive(false)
      },
      onRejected: (message) => setError(message),
      onClose: (event) => {
        if (event.code === 1008) setError('Only an administrator can use the focus preview.')
        setActive(false)
      },
    })
    handle.settings(settingsRef.current)
    handleRef.current = handle
    return () => {
      handle.close()
      handleRef.current = null
    }
  }, [active])

  // Changed settings, while running.
  useEffect(() => {
    const handle = handleRef.current
    if (!handle) return
    const timer = window.setTimeout(() => handle.settings(settings), SEND_DELAY_MS)
    return () => window.clearTimeout(timer)
  }, [settings])

  const start = () => {
    setError(null)
    setStatus(null)
    setSamples([])
    setFps(null)
    lastFrameAt.current = null
    setActive(true)
  }

  const onImageClick = (event: ReactMouseEvent<HTMLCanvasElement>) => {
    const shown = meta?.roi ?? roi
    const box = event.currentTarget.getBoundingClientRect()
    const fx = (event.clientX - box.left) / box.width
    const fy = (event.clientY - box.top) / box.height
    const center: [number, number] = [shown[0] + fx * shown[2], shown[1] + fy * shown[3]]
    update({ center, zoom: saved.zoom === '1' ? '4' : saved.zoom })
  }

  const useHfd = samples.some((s) => s.hfd !== null)
  const best = useMemo(() => {
    const values = samples.map((s) => (useHfd ? s.hfd : s.sharpness)).filter((v): v is number => v !== null)
    if (!values.length) return null
    return useHfd ? Math.min(...values) : Math.max(...values)
  }, [samples, useHfd])

  const metrics = saved.metrics ? meta?.metrics : null
  const running = active && status?.state === 'running'
  const badge = !active ? (
    <StatusBadge>Stopped</StatusBadge>
  ) : running ? (
    <StatusBadge tone="live">Live</StatusBadge>
  ) : (
    <StatusBadge tone="info">Waiting for the camera…</StatusBadge>
  )

  return (
    <div>
      <PageHeader
        title="Focus"
        description="Live view of part of the sensor with a sharpness measure. Normal capture pauses while it runs; frames are only held in memory, never stored."
        actions={
          <div className="flex items-center gap-3">
            {badge}
            {active ? (
              <Button icon={<PauseIcon size={16} />} onClick={() => setActive(false)}>
                Stop
              </Button>
            ) : (
              <Button variant="primary" icon={<FocusIcon size={16} />} onClick={start}>
                Start
              </Button>
            )}
          </div>
        }
      />

      {error ? (
        <div className="mb-4">
          <Message kind="error">{error}</Message>
        </div>
      ) : null}
      {!active && status?.state === 'ended' && status.message ? (
        <div className="mb-4">
          <Message kind="info">Preview ended: {status.message}. Capture has resumed.</Message>
        </div>
      ) : null}

      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_20rem]">
        <div className="flex flex-col gap-4">
          <LiveFrame live={running}>
            <canvas
              ref={canvasRef}
              onClick={onImageClick}
              title="Click to centre the view there"
              className="block w-full cursor-crosshair"
              style={{ imageRendering: Number(saved.zoom) >= 4 ? 'pixelated' : 'auto', aspectRatio: meta ? `${meta.width} / ${meta.height}` : '4 / 3' }}
            />
          </LiveFrame>
          {saved.metrics ? (
          <Panel title={useHfd ? 'HFD (smaller is sharper)' : 'Sharpness (larger is sharper)'}>
            <History samples={samples} useHfd={useHfd} best={best} />
            <div className="mt-2 text-xs text-ink-muted">
              Best so far: {fmt(best, useHfd ? 2 : 1)}
              {useHfd ? ' px' : ''} — dashed line
            </div>
          </Panel>
          ) : null}
        </div>

        <div className="flex flex-col gap-4">
          {saved.metrics ? (
          <Panel title="Measure">
            <div className="mb-3 font-display text-4xl tabular-nums text-ink">
              {useHfd ? `${fmt(metrics?.hfd_px)} px` : fmt(metrics?.sharpness, 1)}
            </div>
            <div className="grid grid-cols-2 gap-3">
              <Readout label="Stars" value={metrics?.stars ?? '–'} />
              <Readout label="Sharpness" value={fmt(metrics?.sharpness, 1)} />
              <Readout label="Peak" value={metrics ? `${metrics.peak} / 255` : '–'} />
              <Readout label="Background" value={fmt(metrics?.background, 1)} />
            </div>
            {metrics && metrics.saturated > 0 ? (
              <div className="mt-3">
                <Message kind="warning">
                  {metrics.saturated} saturated px — saturated stars are left out of the HFD. Shorten the exposure or lower the gain.
                </Message>
              </div>
            ) : null}
          </Panel>
          ) : null}

          <Panel title="View">
            <div className="flex flex-col gap-3">
              <Field label="Zoom" hint="Click the image to centre the view on a star.">
                <SegmentedControl options={ZOOMS} value={saved.zoom} onChange={(zoom) => update({ zoom })} />
              </Field>
              <Field label="Exposure (ms)" hint="Short enough to keep 4 fps; ≤ 250 ms.">
                <input
                  type="number"
                  min={0.1}
                  max={5000}
                  step={10}
                  className={inputClass}
                  value={saved.exposureMs}
                  onChange={(event) => update({ exposureMs: Number(event.target.value) || DEFAULTS.exposureMs })}
                />
              </Field>
              <Field label="Analogue gain">
                <input
                  type="number"
                  min={1}
                  max={64}
                  step={0.5}
                  className={inputClass}
                  value={saved.gain}
                  onChange={(event) => update({ gain: Number(event.target.value) || DEFAULTS.gain })}
                />
              </Field>
              <label className="flex items-center gap-2 text-sm text-ink">
                <input type="checkbox" checked={saved.stretch} onChange={(event) => update({ stretch: event.target.checked })} />
                Stretch for viewing
              </label>
              <label className="flex items-center gap-2 text-sm text-ink">
                <input
                  type="checkbox"
                  checked={saved.metrics}
                  onChange={(event) => {
                    setSamples([])
                    update({ metrics: event.target.checked })
                  }}
                />
                Measure sharpness (HFD, stars)
              </label>
            </div>
          </Panel>

          <Panel title="Timing">
            <div className="grid grid-cols-2 gap-3">
              <Readout label="Frame rate" value={fps === null ? '–' : `${fps.toFixed(1)} fps`} />
              <Readout label="On camera" value={meta?.age_ms == null ? '–' : `${meta.age_ms.toFixed(0)} ms`} />
              <Readout label="Decode + draw" value={drawMs === null ? '–' : `${drawMs.toFixed(0)} ms`} />
              <Readout label="Frame" value={meta ? `${meta.width}×${meta.height}` : '–'} />
            </div>
            <div className="mt-2 text-xs text-ink-muted">
              “On camera” runs from the end of the exposure to sending; the network adds to it.
            </div>
          </Panel>
        </div>
      </div>
    </div>
  )
}
