---
title: Focusing an allsky camera
description: 'How to focus an allsky camera with caelum: the Focus page shows a live, zoomed window of the sensor and measures star size (HFD) and sharpness, at night on the stars or by day on the horizon.'
---

# Focusing the camera

An allsky lens is focused by hand, once, and then stays where it is for
months. **Manage → Focus** in the web interface is the tool for that moment:
a live, zoomed view of a small part of the sensor, several frames a second,
with a number that tells you how sharp the picture is. You need an
administrator account.

::: warning Capture pauses while you focus
The Focus page takes the camera over. Regular frames are not captured while
the preview runs, so the recordings and the keogram have a gap for those
minutes. Preview frames are held in memory only — nothing is stored or
uploaded. Capture resumes as soon as you press **Stop** or leave the page.
:::

## In short

1. Open **Manage → Focus** and press **Start**.
2. Click a star (at night) or a distant, detailed object (by day) to centre
   the view on it.
3. Turn the lens slowly and watch the big number under **Measure**:
   - **HFD** in pixels, at night — **smaller is sharper**,
   - **Sharpness**, when no stars are found — **larger is sharper**.
4. Go past the best value, come back to it, lock the lens.
5. Press **Stop**. Capture carries on by itself.

## At night, on the stars

A clear night is the best time to focus: a star is a point, so every bit of
blur shows, and HFD measures it directly.

1. Press **Start** with the zoom at **Full** and find a part of the sky with a
   few bright stars — near the middle of the picture rather than at the
   horizon.
2. **Click one of the stars.** The view centres on it and zooms to **4×**.
3. Set the **exposure** so that the star is clearly visible but not
   saturated: start at 100 ms with gain 4 and go up to about 250 ms if the
   stars are faint. Watch **Peak** — it should stay below 255. If the page
   warns about saturated pixels, shorten the exposure or lower the gain.
4. **Turn the lens a little and wait a second** for the number to settle.
   The graph under the picture shows the last readings, with the best value
   so far as a dashed line.
5. Keep turning in the same direction until the HFD starts to grow again, then
   come back until the curve touches the dashed line.
6. Lock the lens (lock ring or screw) and check that the number did not move
   while you did.
7. Switch to **Full** and look at stars closer to the edge. On a fisheye lens
   the edge is never as sharp as the centre; if it is clearly worse on one
   side only, the lens or the sensor is tilted.

::: tip
Changing the zoom, the centre, the exposure or the gain clears the graph,
because readings taken with different settings cannot be compared. Set these
first, then turn the lens.
:::

## By day

Without stars the page falls back to **Sharpness**, which works on anything
with fine detail.

1. Point the view at something distant and detailed — a mast, treetops or
   roofs on the horizon. For a fisheye lens anything further than a few
   metres is at infinity.
2. Use a short exposure (around 1 ms or less in daylight) and gain 1, so that
   nothing is burnt out.
3. Turn the lens until **Sharpness** is at its highest, the same way as
   above: past the peak and back.

Sharpness depends on the light as well as on the focus, so a cloud passing
over the sun moves the number too. Compare readings a few seconds apart, not
across minutes. If you prefer to judge by eye, untick **Measure sharpness**
and just watch the picture at 4× or 8×.

A daytime focus is a good start. Check it on the stars on the first clear
night — it usually takes one small correction.

## What the page shows

### Measure

| Value | Meaning |
|---|---|
| **HFD** (px) | Half-flux diameter: the diameter of the circle that holds half of a star's light, as the median over the brightest stars in view. Smaller is sharper. It does not depend on how bright the star is and keeps working when the star is far out of focus. |
| **Sharpness** | Variance of the Laplacian over the view. Larger is sharper. Works on any detail, but changes with brightness and noise — compare it only within one setting. |
| **Stars** | How many stars went into the HFD (at most 25; saturated ones are left out). With none, the big number switches to Sharpness. |
| **Peak** | The brightest pixel, out of 255. At 255 the star is saturated and its size cannot be measured. |
| **Background** | The level of the sky between the stars. |

HFD is measured in the pixels of the preview. At **4×** and **8×** on a
12-megapixel sensor those are real sensor pixels; at **Full** and **2×** the
picture is scaled down and the numbers are smaller, so stay at one zoom while
you compare.

### View

| Control | What it does |
|---|---|
| **Zoom** | Full frame, or a 2×, 4× or 8× window of the sensor. Click the picture to centre the window there. |
| **Exposure (ms)** | The preview's own exposure, 0.1 ms to 5 s. Up to about 250 ms keeps the picture at 4 frames a second; longer exposures mean a slower picture. |
| **Analogue gain** | The preview's own gain. |
| **Stretch for viewing** | Brightens the picture so faint stars are visible. It only changes what you see; the measurements are made before it. |
| **Measure sharpness** | Turns HFD and Sharpness off, for focusing by eye. |

These settings belong to the preview only and are remembered in your browser.
They do not change the configuration, and the regular exposure control takes
over again when the preview ends.

### Timing

**Frame rate** and the delay between the end of an exposure and the frame
leaving the camera (**On camera**). Each frame is sent only when the previous
one is on your screen, so the picture is always the newest one — on a slow
connection the frame rate drops, but what you see never lags behind the lens.

## When the preview ends

- you press **Stop** or leave the page,
- the browser stops responding for 10 seconds (closed laptop, lost Wi-Fi),
- after 30 minutes, whatever happens — press **Start** again if you need
  longer,
- somebody else opens the Focus page: the newest session takes over.

In every case the camera returns to regular capture by itself.

## Which cameras

| Backend | Preview |
|---|---|
| [`picamera2`](/guide/cameras#picamera2) (Raspberry Pi camera modules, AMASC01) | A window of the sensor read at full resolution, up to 10 frames a second, with the camera's sharpening switched off. |
| [`ids_peak`](/guide/cameras#ids-peak), [`opencv`](/guide/cameras#opencv), `mock` | Works, but every preview frame is a full capture cut down to the window, so the picture is slower. |

On an [AMASC01](/cameras/amasc01) the focusing mechanism is reachable without
taking the camera apart; where it is and how to lock it is in the
[AMASC01 installation guide](https://astrometers.eu/docs/AMASC01/installation/).

## Keeping an eye on focus afterwards

Every regular frame carries a **focus score** — the same Laplacian measure,
shown on the **Dashboard** and stored in the frame's metadata (see
[Concepts](/guide/concepts#frame-metadata)). It updates once per frame, far
too slowly for turning a lens, but it is the number to watch over weeks:

- a score that falls on clear nights means dew or frost on the dome, or a
  lens that has moved;
- overcast and foggy frames score low whatever the focus, so compare clear
  nights with clear nights.

## Troubleshooting

| What you see | What to do |
|---|---|
| *Waiting for the camera…* for a while | A long night exposure is finishing; the preview starts right after it. |
| The picture is black | Raise the exposure or the gain, and tick **Stretch for viewing**. |
| **Stars: 0** on a clear night | The stars are too faint or far out of focus: raise the exposure, turn the lens until points appear, or click directly on a bright star. |
| A warning about saturated pixels | Shorten the exposure or lower the gain; pick a fainter star. |
| The number jumps around | Thin cloud, or you are touching the camera. Let go and wait a second between turns. |
| *Preview ended: taken over by another session* | The Focus page was opened in another tab or by another administrator. |

## For scripts

The page talks to the camera over the `/ws/focus` WebSocket (administrators
only): the browser sends `settings` messages with `exposure_us`,
`analogue_gain`, `roi` (fractions of the frame), `max_size`, `stretch` and
`metrics`; the camera answers with a JSON `frame` message carrying the
measurements, followed by the JPEG, and expects an `ack` before it sends the
next one. See [HTTP API](/guide/api) for authentication.
