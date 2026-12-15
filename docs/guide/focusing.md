---
title: The Focus page
description: 'Reference for the caelum Focus page: what HFD, sharpness, peak and the other values mean, the view controls, when the live preview ends, which camera backends support it, and troubleshooting.'
---

# The Focus page

**Manage → Focus** is a live, zoomed view of part of the sensor with a
sharpness measure, used for focusing the lens. You need an administrator
account.

**How to focus — by day first, then on the stars, turning past the best
value and back — is in the user manual:
[Focusing the lens](/manual#focusing-the-lens).** This page is the reference
for what the Focus page shows and how it behaves.

::: warning Capture pauses while the preview runs
The Focus page takes the camera over. Regular frames are not captured while
the preview runs, so the recordings and the keogram have a gap for those
minutes. Preview frames are held in memory only — nothing is stored or
uploaded. Capture resumes as soon as you press **Stop** or leave the page.
:::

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
| **Stars: 0** on a clear night | The stars are too faint or far out of focus: raise the exposure, turn the lens until points appear, or click directly on a bright star. Far out of focus, it is easier to start by day. |
| A warning about saturated pixels | Shorten the exposure or lower the gain; pick a fainter star. |
| The number jumps around | Thin cloud, or you are touching the camera. Let go and wait a second between turns. |
| *Preview ended: taken over by another session* | The Focus page was opened in another tab or by another administrator. |

## Over SSH with X forwarding

::: info TODO
Focusing over an SSH session with X forwarding (`ssh -X`), without the web
interface. This section is not written yet.
:::
