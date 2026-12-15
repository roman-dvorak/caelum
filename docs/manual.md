---
sidebar: false
description: 'caelum user manual: how the system works, what happens through the day and night, where the data goes, how to focus the lens, and how to operate and look after the camera.'
---

# User manual

This manual describes how a caelum camera works and how to look after it. It
assumes caelum is installed and running — if not, start with
[Getting started](/getting-started). For the exact behaviour of each part,
follow the links into the [documentation](/guide/).

## What caelum does

caelum is the software of an allsky camera. It runs on the camera's Raspberry
Pi, unattended, day and night:

- it **takes a picture of the whole sky** every 30–60 seconds,
- **sets the exposure itself** from where the sun and the moon actually are,
- **keeps the full raw data** of the dark hours and a preview of every frame,
- **builds a keogram** of each day and **looks for meteors**,
- **uploads** everything to a permanent archive, and
- lets you **watch and control** the camera from a browser.

## How the system fits together

<!--@include: ./_diagrams/system-overview.md-->

*The parts of a caelum installation and how data moves between them.*

**The camera** does all the work. Its *capture engine* takes the pictures and
processes them; its *web interface* is how you see and control it. Nothing
outside the camera is needed for it to run — it keeps capturing with no
network at all.

**The storage server** is optional but recommended. The camera uploads its
frames there, and the server keeps them permanently, while the camera's own
disk only holds the last few days. It can be an S3 bucket or an ordinary web
server.

**[Caelum Viewer](/viewer)** is the website for looking at the results: it
reads the storage server and shows any camera, any day, as a timeline, a
time-lapse and a gallery, with downloads of the raw files. On your local
network it can also read a camera directly.

## What happens to every frame

<!--@include: ./_diagrams/frame-pipeline.md-->

*What happens to every frame inside the camera.*

1. **Sky state.** From the camera's location and the clock, caelum computes
   where the sun and the moon are and which part of the day it is. This needs
   no internet connection.
2. **Exposure.** Every part of the day has its own allowed range of exposure
   time and gain. Within it, caelum steers towards the right brightness using
   what it measured in the previous frame. The camera's own automatic
   exposure is never used.
3. **Capture** on a fixed time grid, so frames from different nights and
   cameras line up.
4. **Processing.** A dark frame is subtracted when one is available,
   brightness and sharpness are measured, a preview (WebP) is made and the
   frame gets its metadata: time, exposure, gain, sun and moon positions and
   more.
5. **Everything else at once.** The frame is handed to storage, the plugins
   (keogram, meteor detection, overlay), the uploader and the live view, all
   in parallel. A slow disk or network never delays the next picture.

What the camera captures in each slot is decided by a
[capture program](/capture-programs) — the built-in one takes a single frame;
others can take several, for example for HDR.

## A day and a night

caelum divides the day into five **sky periods** by how far the sun is below
the horizon. Each has its own exposure limits, capture interval and storage
rule:

| | Day | Civil twilight | Nautical | Astronomical | Night |
|---|---|---|---|---|---|
| **Sun altitude** | above −0.8° | −0.8° to −6° | −6° to −12° | −12° to −18° | below −18° |
| **Exposure** | 0.1–10 ms | 0.2–100 ms | 1 ms–2 s | 10 ms–8 s | 0.1–15 s |
| **Gain** | 1–2× | 1–4× | 1–8× | 1–12× | 1–16× |
| **Frame every** | 60 s | 60 s | 60 s | 30 s | 30 s |
| **Raw DNG** | — | — | — | **saved** | **saved** |

*One evening, left to right; the morning runs the same way back. These are the
defaults — every value is a setting.*

- **Daytime** frames are short and frequent enough to follow clouds; only the
  preview is kept.
- **Through the twilights** the exposure grows step by step.
- **In astronomical twilight and at night** frames come every 30 seconds and
  the full raw data (DNG) is kept as well.

All limits can be changed under **Settings** — see
[Exposure control](/guide/exposure) and [Concepts](/guide/concepts).

**Observation day.** Images are grouped into observation days that start at
sunrise (configurable), so one night is never split at midnight. Each
observation day gets one **keogram**: a single picture made of one column from
every frame, which shows the whole night — clouds, aurora, dawn — at a glance.

**Overlay.** Every frame gets an overlay: time, exposure and gain, camera
name and logo by default. You edit it under **Overlay**; the camera draws it
once, and the live view and Recordings show exactly that, with a switch to
hide it.

## Where your data goes

<!--@include: ./_diagrams/data-lifecycle.md-->

*Where frames go, and when the camera forgets them. Intervals are the defaults; the age and space limits are settings.*

The camera's disk is a **rotating cache**, not an archive. With upload turned
on:

- **today's** new files go to the storage server about once a minute,
- **everything** is compared and completed every 30 minutes, so files missed
  during a network outage are sent once it is back.

**Retention** keeps the disk from filling up, and adapts to the space there
is. Two settings under **Settings → retention** drive it:

- **maximum age** (2 days by default) — older files are deleted, but only
  once the server is confirmed to have them;
- **minimum free space** (1 GB by default) — when free space drops below it,
  the oldest files are deleted sooner, uploaded ones first. Only if that is
  not enough do files the server does not have yet go too, so the camera
  never stops capturing because of a full disk.

A larger card or SSD simply holds more, and a long network outage eats into
the free space before anything unarchived is lost. Without upload, the same
two limits apply to all files.

Details: [Upload & archive](/guide/upload), [Storage & retention](/guide/storage).

## The web interface

Open the camera's address in a browser and log in. There are two kinds of
account: **viewers** see the pictures, **administrators** can also change
everything. Pages under *Observe* are for everyone, pages under *Manage* for
administrators only.

| Page | What it is for |
|---|---|
| **Dashboard** | The newest frame, the sky period, exposure, gain, focus score and the exposure controller's numbers. The first place to look. |
| **Live stream** | Frames as they arrive. *Stream mode* captures faster while you watch; *manual exposure* fixes exposure and gain for testing. |
| **Recordings** | Captured frames by day, with their raw files, metadata and derivatives such as the keogram. |
| **Files** | Everything on the camera's disk, to preview and download. |
| **Settings** | The whole configuration: location, exposure limits, storage, upload, access rules. Changes apply as you make them. |
| **Capture programs** | Choose, check and test what the camera captures in each slot. |
| **Plugins** | Turn plugins on and off and set their options. |
| **Overlay** | Edit the overlay: text, masks, images. |
| **Focus** | A live, zoomed view of the sensor with a sharpness measure, for focusing the lens. |
| **Lens** | Calibrate the fisheye lens on the stars, so caelum can draw the sky over the picture. |
| **White balance** | Set colour balance on the newest frame's raw data, previewed live. |
| **Terminal** | A shell on the camera, in the browser. |
| **Logs** | Everything caelum has logged since it started, live. |
| **System** | Temperatures, disk, network — and **Software update**. |
| **Accounts** | Add viewers and administrators, change passwords. |

A walk through every page: [Web interface](/guide/web-ui).

## Focusing the lens

The lens is focused by hand, once, when the camera is installed — and again
only if the pictures stop being sharp. The **Focus** page helps: it shows a
live, zoomed view of a small part of the sensor, several frames a second,
with a number that says how sharp the picture is.

**Start by day.** In daylight a short exposure is enough — a few
milliseconds to a few tens of milliseconds — so the picture follows the lens
without delay, and there is always something to focus on. Finish on the
stars on the first clear night, when a small correction is usually all that
is left.

::: warning Capture pauses while you focus
The Focus page takes the camera over: no regular frames are captured while
the preview runs, and the preview itself is not stored anywhere. Capture
resumes as soon as you press **Stop** or leave the page.
:::

### Past the best, and back

<figure class="diagram">
<svg viewBox="0 0 680 310" role="img" aria-labelledby="focus-curve-title focus-curve-desc" xmlns="http://www.w3.org/2000/svg">
  <title id="focus-curve-title">Turning the lens through focus</title>
  <desc id="focus-curve-desc">Sharpness rises as the lens is turned towards focus, peaks, and falls again. Turn past the peak until the number clearly drops, then turn back to the peak.</desc>
  <defs>
    <marker id="focus-arrow-out" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="var(--vp-c-brand-1)"/></marker>
    <marker id="focus-arrow-back" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="var(--vp-button-brand-bg)"/></marker>
  </defs>
  <g fill="none" stroke="var(--vp-c-divider)" stroke-width="1.5">
    <path d="M60,20 V260 H650"/>
  </g>
  <line x1="60" x2="650" y1="70" y2="70" stroke="var(--vp-c-green-1)" stroke-width="1.5" stroke-dasharray="6 5"/>
  <path d="M70,232.1 L80,231.1 L90,229.8 L100,228.2 L110,226.2 L120,223.7 L130,220.7 L140,217.0 L150,212.7 L160,207.6 L170,201.7 L180,195.0 L190,187.6 L200,179.3 L210,170.3 L220,160.7 L230,150.6 L240,140.2 L250,129.7 L260,119.3 L270,109.2 L280,99.8 L290,91.3 L300,84.0 L310,78.0 L320,73.6 L330,70.9 L340,70.0 L350,70.9 L360,73.6 L370,78.0 L380,84.0 L390,91.3 L400,99.8 L410,109.2 L420,119.3 L430,129.7 L440,140.2 L450,150.6 L460,160.7 L470,170.3 L480,179.3 L490,187.6 L500,195.0 L510,201.7 L520,207.6 L530,212.7 L540,217.0 L550,220.7 L560,223.7 L570,226.2 L580,228.2 L590,229.8 L600,231.1 L610,232.1 L620,232.9 L630,233.4 L640,233.9" fill="none" stroke="var(--vp-c-text-3)" stroke-width="2"/>
  <path d="M176,213.8 L186,206.5 L196,198.4 L206,189.6 L217,180.0 L227,169.9 L237,159.4 L247,148.7 L257,138.1 L267,127.8 L278,118.1 L288,109.2 L298,101.5 L308,95.1 L318,90.3 L328,87.2 L338,86.0 L349,86.7 L359,89.2 L369,93.5 L379,99.4 L389,106.7 L399,115.3 L410,124.8 L420,134.9 L430,145.5 L440,156.2" fill="none" stroke="var(--vp-c-brand-1)" stroke-width="3" stroke-linecap="round" marker-end="url(#focus-arrow-out)"/>
  <path d="M466,154.5 L456,144.2 L445,133.4 L434,122.4 L424,111.4 L414,100.7 L403,90.6 L392,81.4 L382,73.4" fill="none" stroke="var(--vp-button-brand-bg)" stroke-width="3" stroke-linecap="round" marker-end="url(#focus-arrow-back)"/>
  <circle cx="170" cy="201.7" r="6" fill="var(--vp-c-brand-1)"/>
  <circle cx="462" cy="162.7" r="6" fill="var(--vp-button-brand-bg)"/>
  <circle cx="340" cy="70" r="7" fill="var(--vp-c-green-1)"/>
  <g fill="currentColor" font-size="14" font-family="inherit">
    <text x="158" y="192" text-anchor="end">start: blurred</text>
    <text x="340" y="34" text-anchor="middle" font-weight="600">3 · stop here and lock</text>
    <text x="232" y="112" text-anchor="end" fill="var(--vp-c-brand-1)" font-weight="600">1 · turn, the number rises</text>
    <text x="478" y="168" fill="var(--vp-button-brand-bg)" font-weight="600">2 · it falls: turn back</text>
    <text x="646" y="62" text-anchor="end" fill="var(--vp-c-green-1)">best so far</text>
    <text x="355" y="290" text-anchor="middle" fill="var(--vp-c-text-2)">turning the lens →</text>
    <text transform="translate(38,150) rotate(-90)" text-anchor="middle" fill="var(--vp-c-text-2)">sharpness →</text>
  </g>
</svg>
<figcaption>You cannot tell that you are at the best focus until you have gone past it. Turn through the peak until the number clearly gets worse, then come back to the dashed line. At night the number is the HFD, where smaller is better, so the curve is a valley instead of a hill; the method is the same.</figcaption>
</figure>

The number says how sharp the picture is now, not which way to turn. So:

1. Turn the lens slowly in one direction while the number improves.
2. **Keep going past the best value**, until it clearly gets worse — only then
   do you know where the best was. The dashed line in the graph on the page
   remembers it.
3. Turn back, slowly, until the number is at the dashed line again. Lock the
   lens there.

If the number gets worse from the very first turn, you started in the wrong
direction: turn the other way.

### First, by day

Daylight is the best time to begin, mainly because **short exposures are
enough**: a few milliseconds to a few tens of milliseconds. The preview then
runs at its full frame rate and the number answers every touch of the lens at
once, while at night each frame takes a tenth of a second or more. You can
also see the lens you are turning, and you do not depend on a clear night. A
lens that is far out of focus shows no stars at all at night, so there would
be nothing to measure — by day there is always a horizon.

Without stars the page measures **Sharpness**, which works on anything with
fine detail.

1. Press **Start** and click a **distant object with fine detail: poles,
   buildings, trees — 100 m away or more.** The view centres on it and zooms
   to **4×**. Something close to the camera (a railing, a nearby roof) is not
   a substitute: the lens would end up focused short of the sky.
2. Set a short exposure — a few milliseconds, up to a few tens when it is
   overcast or getting dark — and gain 1, so that nothing is burnt out. Watch
   **Peak**: it should stay below 255.
3. **Turn the lens a little and wait a second** for the number to settle.
   The graph under the picture shows the last readings, with the best value
   so far as a dashed line.
4. Keep turning in the same direction until **Sharpness** starts to fall
   again, then come back until the curve touches the dashed line.
5. Lock the lens (lock ring or screw) and check that the number did not move
   while you did.

Sharpness depends on the light as well as on the focus, so a cloud passing
over the sun moves the number too. Compare readings a few seconds apart, not
across minutes. If you prefer to judge by eye, untick **Measure sharpness**
and just watch the picture at 4× or 8×.

::: tip
Changing the zoom, the centre, the exposure or the gain clears the graph,
because readings taken with different settings cannot be compared. Set these
first, then turn the lens.
:::

### Then, at night on the stars

A star is a point, so every bit of blur shows, and HFD measures it directly.
After a daytime focus the stars are already small and the page finds them at
once; what is left is a fine correction.

1. Press **Start** with the zoom at **Full** and find a part of the sky with a
   few bright stars — near the middle of the picture rather than at the
   horizon.
2. **Click one of the stars.** The view centres on it and zooms to **4×**.
3. Set the **exposure** so that the star is clearly visible but not
   saturated: start at 100 ms with gain 4 and go up to about 250 ms if the
   stars are faint. If the page warns about saturated pixels, shorten the
   exposure or lower the gain.
4. Turn the lens in small steps, as by day, until the **HFD** is as small as
   it gets: past the best value and back to the dashed line.
5. Lock the lens and check that the number did not move.
6. Switch to **Full** and look at stars closer to the edge. On a fisheye lens
   the edge is never as sharp as the centre; if it is clearly worse on one
   side only, the lens or the sensor is tilted.

What every value and control on the page means, when the preview ends by
itself and what to do when it does not work:
[The Focus page](/guide/focusing).

## Everyday tasks

**Check the camera is fine.** On the **Dashboard**, the last capture time
should be at most a minute or two old, and the sky period should match the
sky outside. **System** shows the free disk space and the temperatures.

**Download raw data.** In **Recordings**, open a day and a frame and download
its DNG — or browse the archive in [Caelum Viewer](/viewer).

**Give someone access.** Under **Accounts**, add a *viewer* account: they see
the pictures but can change nothing. To let anyone see the preview without an
account, see [Access & security](/guide/security#preview-access).

**Change the overlay.** **Overlay** shows the real rendering while you edit;
changes apply once saved.

**Change several settings at once.** Write the values you want into a small
JSON file — only those, nothing else — and load it with **Settings →
Import…**. caelum lists every value the file would change, and applies them
only when you press **Apply**. The same file works on any number of cameras;
**Settings → Export** saves the whole configuration as a backup. See
[Configuration files](/guide/config-files).

```json
{ "location": { "lat": 49.1951, "lon": 16.6068 },
  "retention": { "max_age_days": 7 } }
```

**Update the software.** First **Settings → Export** to keep a copy of the
configuration. Then **System → Software update → Check for updates** shows
the new release and what changed; **Update to …** installs it. Capturing
pauses for a few seconds; your settings and data stay. If the new release
does not start properly, the camera returns to the previous one by itself.
Step by step, with every message explained: [Updates](/guide/updates).

## Looking after the camera

- **Keep the dome clean.** Dust, pollen, bird droppings and water spots show
  up in every frame. For AMASC01, follow the cleaning instructions in its
  [maintenance guide](https://astrometers.eu/docs/AMASC01/).
- **Watch for dew and frost.** A heated dome (as on AMASC01) keeps it clear;
  fogged frames on clear nights mean the heating is not keeping up.
- **Check the disk now and then** under **System**, especially if upload is
  off or the network is unreliable.
- **Keep the clock right.** The exposure follows the sun, so the time must be
  correct. With a network the Pi sets its clock itself; offline, it needs a
  real-time clock (AMASC01 has one).
- **Update** when a new release is out — **System → Software update**.

## When something is wrong

| What you see | What to check |
|---|---|
| The Dashboard says *Waiting for first frame* | At night the first exposure can take up to 15 s — wait a minute. If it stays, look at **Logs** for camera errors. |
| Frames are black by day or white at night | **Location** and **time zone** in Settings, and the camera clock — the sky period on the Dashboard must match the real sky. |
| Frames are blurred | Dew on the dome, or the focus: compare the **focus score** on the Dashboard with earlier clear nights and refocus — see [Focusing the lens](#focusing-the-lens). |
| Nothing new in Caelum Viewer | Upload settings, and **Logs**: every upload pass is logged, failures with the reason. |
| The disk is filling up | Upload is failing, so files wait for the server and are only removed at the free-space limit. Fix upload, or adjust the retention settings. |
| An update failed | Nothing to do: the camera keeps, or goes back to, the release that worked. The reason is in **System → Software update** and in **Logs**. |
| Forgotten admin password | [Resetting a forgotten admin password](/guide/security#resetting-a-forgotten-admin-password). |
