---
description: 'caelum HTTP API for scripts and integrations: API keys, reading camera state, changing parameters, with curl examples.'
---

# HTTP API

Everything the web interface does goes through caelum's HTTP API under
`/api`, so scripts and other software can do the same: read the camera
state, fetch the latest frame, change the configuration or override the
exposure. The full list of endpoints, with request and response schemas, is
generated live by the camera at:

```
http://<camera>:8000/docs
```

## API keys

Scripts authenticate with an API key, sent as a Bearer token:

```bash
curl -H "Authorization: Bearer caelum_1a2b3c4d_…" http://allsky.local:8000/api/status
```

Create one in **Accounts → API keys** (admins only). The full key is shown
once, right after it is created — copy it then; caelum stores only a hash of
it.

A key acts as the account it belongs to, with that account's current role:

- give a key an **admin** account for scripts that change settings,
- give it a **viewer** account for anything that only reads — a wall display,
  a weather station, a monitoring check. Such a key can never change the
  camera, even if it leaks.

Keys do not expire. Changing the account's password does not revoke them
(it only signs out browser sessions); revoke a key in the same table when the
script that uses it is retired, or the moment you suspect it leaked. Deleting
an account revokes all of its keys.

Treat a key like a password: the camera speaks plain HTTP on the LAN, so
anyone who can see the traffic can see the key. Put caelum behind a TLS
reverse proxy (see [Access & security](./security)) before using keys over a
network you do not trust.

::: tip Without keys
`POST /api/auth/login` with `{"username": …, "password": …}` also works for
scripts; the response sets a session cookie valid for
`auth.session_ttl_hours`. A key is simpler and does not end up in your shell
history as a password.
:::

## Reading the camera state

| Endpoint | Access | What it returns |
| --- | --- | --- |
| `GET /api/status` | preview | Capture state: backend, current exposure and gain, last capture time and frame statistics, exposure diagnostics, active capture program |
| `GET /api/skystate` | preview | Sun and moon position, moon illumination, day/twilight/night period |
| `GET /api/frame/latest.jpg` | preview | The most recent frame as JPEG |
| `GET /api/frames?night=YYYY-MM-DD` | preview | Stored frames of one observation night (or `date=` for a UTC calendar day) |
| `GET /api/config` | admin | The complete runtime configuration |
| `GET /api/system/info` | admin | Host: caelum version, CPU, memory, disks, temperatures, network |

"preview" endpoints follow `auth.preview_access` — with `public` they need
no key at all.

```bash
KEY=caelum_1a2b3c4d_…
CAM=http://allsky.local:8000

curl -s -H "Authorization: Bearer $KEY" $CAM/api/status | jq '{exposure_us, analogue_gain, last_capture_at}'
curl -s -H "Authorization: Bearer $KEY" -o latest.jpg $CAM/api/frame/latest.jpg
```

## Changing parameters

All of these need an admin key.

**Configuration.** `PUT /api/config` takes a partial document under `patch`
and merges it into the running configuration — the same as editing it in
**Settings**. It is validated first; a bad value is rejected with `422` and
nothing changes. The change takes effect immediately and is persisted.

```bash
curl -s -X PUT -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"patch": {"storage_policy": {"night_capture_interval_s": 20}}}' \
  $CAM/api/config
```

The response is the full new configuration. `GET /api/config` shows every
key that can be patched; [Configuration files](./config-files) explains them.

**Exposure override.** Pins exposure and/or gain, bypassing the automatic
exposure controller until cleared. Not persisted — a restart returns to
automatic.

```bash
# fixed 10 s at gain 8
curl -s -X POST -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"exposure_us": 10000000, "analogue_gain": 8}' $CAM/api/camera/exposure-override

# back to automatic
curl -s -X POST -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"clear": true}' $CAM/api/camera/exposure-override
```

**Stream mode.** Switches between normal capture and the fast live-stream
mode:

```bash
curl -s -X POST -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"stream_mode": true}' $CAM/api/camera/mode
```

## Errors

| Status | Meaning |
| --- | --- |
| `401` | No key, or the key is unknown or revoked |
| `403` | The key's account is a viewer and the endpoint needs admin |
| `422` | The request was understood but rejected — the `detail` field says why |

## Stability

The endpoints are the ones the web interface itself uses, so they change
when it needs them to. Changes are listed in the release notes; check
`/docs` on the camera for the version you run.
