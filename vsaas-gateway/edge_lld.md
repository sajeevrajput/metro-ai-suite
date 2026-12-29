# VSaaS Gateway – Edge Low-Level Design

| Field        | Value                                             |
|--------------|---------------------------------------------------|
| Status       | Draft v0.3                                        |
| Last updated | 2026-12-29                                        |
| Parent       | [vsaas_gateway.md](vsaas_gateway.md) (v0.19)      |
| Scope        | Event Clipper ↔ Stream Manager, camera provisioning and credentials (milestone M1) |

> Low-level design for the edge side of the VSaaS Gateway. The parent document holds the architecture and decisions; this document holds the details needed to write the code. Sections marked **[OPEN]** need decisions (section 14). Camera provisioning, credentials and the security checklist are in sections 16–18; the phased implementation plan is in section 20. The Uplink Agent LLD (M2) will be added here later.

## Table of Contents

- [1. Decisions this document implements](#1-decisions-this-document-implements)
- [2. Stream Manager API used](#2-stream-manager-api-used)
- [3. Event Clipper internals](#3-event-clipper-internals)
- [4. Configuration](#4-configuration)
- [5. Stream supervision](#5-stream-supervision)
- [6. Recording lifecycle per event](#6-recording-lifecycle-per-event)
- [7. Thumbnails](#7-thumbnails)
- [8. MQTT contracts](#8-mqtt-contracts)
- [9. Persistence (SQLite)](#9-persistence-sqlite)
- [10. Error handling](#10-error-handling)
- [11. Retention janitor](#11-retention-janitor)
- [12. Health, metrics and logs](#12-health-metrics-and-logs)
- [13. Deployment (Compose)](#13-deployment-compose)
- [14. Open items](#14-open-items)
- [15. Testing](#15-testing)
- [16. Camera provisioning](#16-camera-provisioning)
- [17. Camera credentials](#17-camera-credentials)
- [18. Security checklist (SDLE)](#18-security-checklist-sdle)
- [19. Session handover (working notes)](#19-session-handover-working-notes)
- [20. Implementation plan](#20-implementation-plan)

---

## 1. Decisions this document implements

| ID | Decision |
|----|----------|
| ADR-029 | The **Event Clipper owns all integration with Stream Manager (SM)**: it registers camera streams, watches them and re-registers failed ones, starts a recording at event `start` and stops it after the post-roll at event `end`. The Analytics App knows nothing about SM; it only publishes MQTT events (4.3 of the parent). |
| ADR-030 | ~~PoC: RTSP streams without credentials only.~~ **Superseded by ADR-031.** |
| ADR-031 | **Cameras with RTSP credentials are supported without a relay** (assumes SM accepts credentials, O9). Credentials are never in `cameras.yaml`, in the `source_uri`, in SQLite, in logs or in MQTT; they live in per-camera secret files (section 17). `source_uri` still must not contain user info. The RTSP relay stays an optional later change (O2). *Proposed, **blocked**: SM RC-1-2026.03 rejects credentials (spike S2, O9, O15)* |
| ADR-032 | **One provisioning component** is the only writer of `cameras.yaml` and the credential files. CLI first, Local Console later through the same core (section 16). Sensor Manager is used for camera discovery at provisioning time only, never in the runtime path. *Proposed* |
| ADR-033 | **Camera config reload by file watch**, not by signals: no Docker socket and no cross-container signalling (section 4.1). *Proposed* |
| – | One SM recording **per event** (overlapping events on one camera get separate recordings). Merging stays open (I14, O6). |
| – | `clip_id` = SM `recording_id`. |

Why the recording must start at `start` and not at `end`: SM keeps only a rolling buffer of each stream (5–300 s, default 30 s). A recording is started with a `start_ts` in the past plus a pre-roll, so its beginning must still be in the buffer. For an event longer than the buffer, the beginning is gone by the time `end` arrives.

Analogy: SM is a dashcam that only keeps the last 30 seconds. To keep a whole incident you must press "save" while it is happening, and press "stop" a little after it ends.

What the Event Clipper does **not** do: decode video, talk to the cloud, decide which clips get uploaded.

---

## 2. Stream Manager API used

Verified in the SM client code of the loitering-detection app and its documentation (2026-12-16/22), then against the OpenAPI document (`/docs/v1/doc.json`, version RC-1-2026.03) and a running instance (spikes S2 and S3, 2026-12-28).

Base URL: `http://stream-manager:8080/v1`. JSON bodies. No authentication and no TLS (KI-6), so it is reachable only on the internal container network.

Errors come back as `{"error_code": "...", "error_detail": "..."}` with an HTTP status.

### 2.1 Streams

| Call | Body / result | Notes |
|------|---------------|-------|
| `POST /streams` | `{sensor_id, source_uri, buffer_length}` → `201 {stream_id, state, sync_confidence, buffer, ...}` | `sensor_id` = our `camera_id`. `buffer_length` 5–300 s. `409 stream_exists` for the same URI and sensor; `415` not RTSP H.264/H.265; `429` no room for another stream |
| `GET /streams` | `{items: [...], next_cursor: null}` | Not paged yet. The listing has **no `source_uri`**, so the Event Clipper keeps the URI it registered |
| `GET /streams/{stream_id}` | one stream | `buffer.oldest_ts` / `newest_ts` show the history actually held |
| `DELETE /streams/{stream_id}` | – | Used for failed streams and removed cameras. `409` while a recording holds the buffer |

Stream states: `connecting`, `buffering` (ready to record), `reconnecting`, `failed`. In the spike a source that went away turned the stream `failed` at once and it stayed `failed` after the source came back, so KI-8 still holds; the supervisor never relies on `reconnecting`. `sync_confidence` is `ntp_synced`, `best_effort` or `unverified`; the simulator reaches `ntp_synced`.

Common `failed` causes (SM logs): RTSP source not up yet; no NTP/keyframe progress within 30 s; timestamp jump > 1 s.

Stream requirements: RTSP/RTSPS, one H.264 or H.265 video track, regular keyframes, NTP-based RTCP sender reports, clock aligned with the host.

Credentials: **SM RC-1-2026.03 does not accept them.** `source_uri` is documented as "no credentials", `POST /streams` has no credential fields, and a URI with user info returns `400 invalid_request` ("source_uri must not contain credentials"); the password did not appear in SM logs. A camera that needs authentication goes `failed` ("describe RTSP source"). ADR-031 therefore needs an SM change or the relay (O2, O15). The rest of this document keeps the credential design so it can be used by whichever option is chosen.

### 2.2 Recordings

| Call | Body / result | Notes |
|------|---------------|-------|
| `POST /records/start` | `{stream_id, start_ts, pre_event_duration?, duration?, metadata}` → `201 {recordings: [{recording_id, ...}]}` | Recording begins at `start_ts − pre_event_duration`, at the keyframe at or before it (up to ~1 s earlier). `start_ts` must not be in the future. Without `duration` the recording is open until stopped. `metadata` is free-form and returned in listings. `409 history_unavailable` when the window is not in the buffer (confirmed) |
| `POST /records/stop` | `{recording_id}` | Stops **now** (service time of the first stop); no end-time parameter. Post-roll = calling it later. `202` while finalizing (also for repeats), `200` once ready, `409 record_not_ready` for a recording that is not open |
| `GET /records` | `{items: [...], next_cursor}` | Filters (AND): `sensor_id`, `stream_id`, `state`, `start_ts`, `end_ts`, `expiry_ts`, `metadata[key]=value`; paging with `cursor` and `limit` (1–100, default 20). Crash recovery looks up `metadata[event_id]` directly (6.5) |
| `GET /records/{recording_id}` | single item | Confirmed; used for the finalize poll |
| `DELETE /records/{recording_id}` | – | SM never deletes recordings itself (KI-9). `409` while recording or finalizing; `503` retry later; repeat returns `404` |
| `GET /retrieve/{recording_id}/clip` | MP4 | Used by the Uplink Agent and Local Console |
| `GET /retrieve/{recording_id}/frame?timestamp=&format=jpeg&match=nearest` | JPEG with `Accept: image/jpeg`, headers `X-Frame-Timestamp`, `X-Exact-Match` | **Without the `Accept` header SM returns a JSON `MediaResult`**. Only when the recording is `ready` (`409` otherwise) |

Recording states: `recording` → `finalizing` → `ready`, or `failed` (`error_detail` set; also set on `ready` when the storage quota cut the recording short).

Timestamps: UTC, RFC 3339 ending in `Z`; SM returns up to 9 fractional digits (nanoseconds), so the SM client must parse them without assuming microseconds.

Error codes (OpenAPI): `invalid_request`, `invalid_selector`, `invalid_timestamp`, `stream_not_found`, `recording_not_found`, `frame_not_found`, `clip_not_found`, `not_acceptable`, `stream_exists`, `record_not_ready`, `history_unavailable`, `active_dependency`, `unsupported_media`, `not_ntp_synced`, `capacity_exhausted`, `internal_error`, `storage_full`, `storage_unavailable`. `error_detail` never contains paths, source addresses or credentials.

Limits: SM runs a limited number of recordings at once over all streams (default 15). Above it: `429 capacity_exhausted`. Storage quota (default 10 GiB): `507 storage_full`.

### 2.3 Metadata the Event Clipper puts on every recording

```json
{
  "source": "vsaas-event-clipper",
  "event_id": "01JFZ3K8Q2X5V7N9M4B6C8D0E2",
  "camera_id": "cam-lobby-01",
  "event_type": "person.zone_enter"
}
```

`source` marks recordings the Event Clipper owns (janitor, orphan clean-up). `event_id` lets it find a recording again after a crash (6.5).

---

## 3. Event Clipper internals

One Python 3.12 asyncio process, one SQLite file, no video.

```mermaid
flowchart LR
    subgraph EC["Event Clipper"]
        CONS["MQTT consumer<br/>validate, dedupe,<br/>persist, then ack"]
        DB[("SQLite<br/>streams, events,<br/>publish queue")]
        SUP["Stream supervisor"]
        REC["Reconciler<br/>event state machine"]
        THB["Thumbnailer"]
        PUB["Publisher<br/>drains publish queue"]
        JAN["Retention janitor"]
        HTTP["/healthz /readyz /metrics"]
    end
    BR{{"Local MQTT broker"}}
    SM["Stream Manager"]
    TH[("Thumbnails volume")]
    CFG["cameras.yaml<br/>+ credential files"]

    BR -- "analytics/v1/+/events" --> CONS
    CONS --> DB
    CFG --> SUP
    SUP <--> DB
    SUP -- "streams API" --> SM
    REC <--> DB
    REC -- "records start/stop, poll" --> SM
    REC --> THB
    THB -- "frame API" --> SM
    THB --> TH
    DB --> PUB
    PUB -- "clips, thumbnails, streams status" --> BR
    JAN -- "list / delete records" --> SM
    JAN --> TH
```

**Diagram summary**

| Module | Job |
|--------|-----|
| MQTT consumer | Receives Analytics events, validates them, writes them to SQLite, and only then acknowledges them |
| Stream supervisor | Makes SM's streams match `cameras.yaml` (section 5) |
| Reconciler | Moves every event through its states and calls SM (section 6) |
| Thumbnailer | Gets the mid-event frame from the saved recording and writes the JPEG (section 7) |
| Publisher | Sends queued MQTT messages; a status change and its message are committed together, so no message is lost on a crash |
| Retention janitor | Deletes old recordings and thumbnails (section 11) |
| HTTP | Health and metrics for Docker and the Device Agent |

Code layout (P1 modules exist; P2/P3 modules are marked):

```
services/event_clipper/src/event_clipper/
  main.py          # wiring, task supervision, SIGTERM/SIGINT stop, SIGHUP re-reads the camera list
  settings.py      # environment variables (4.2), validated
  cameras.py       # cameras.yaml load + hash watch, CIDR check, keeps the last valid list
  credentials.py   # credential file check, cred_version (section 17)
  sm_client.py     # httpx client, SMError(status, code, detail)
  reconcile.py     # stream rules of section 5 as pure functions
  supervisor.py    # reconcile loop: SM calls, state commits
  store.py         # SQLite access, schema migrations, outbox
  mqtt.py          # paho-mqtt in its own thread, bridged to asyncio
  publisher.py     # outbox publisher
  health.py        # /healthz, /readyz, health topic
  logs.py          # JSON logs
  mqtt_consumer.py # P2
  reconciler.py    # P2: event state machine
  thumbnailer.py   # P3
  janitor.py       # P3
```

Concurrency rules:

- One SQLite connection, WAL mode; all writes go through `store.py`.
- The reconciler takes due events (`next_action_at <= now`), max 50 per tick, tick 200 ms. At most `SM_MAX_INFLIGHT` (4) SM calls at once. One event is never handled by two tasks at once.
- Every loop catches and logs its own errors and keeps running.

---

## 4. Configuration

### 4.1 `cameras.yaml` (PoC; later rendered from the device twin)

Written **only by the provisioning component** (section 16). The Event Clipper and the Analytics App read it and never write it. It contains no secrets.

```yaml
schema_version: 1
cameras:
  - camera_id: cam-lobby-01
    source_uri: rtsp://10.20.0.21:554/stream1
    credential_ref: cam-lobby-01
    sensor_device_id: network-camera-10.20.0.21-80
    buffer_length_sec: 30
    enabled: true
  - camera_id: cam-door-02
    source_uri: rtsp://10.20.0.22:554/stream1
    credential_ref: cam-door-02
```

Validation at load (the process refuses to start on error):

| Field | Rule |
|-------|------|
| `camera_id` | `^[A-Za-z0-9_-]{1,64}$`, unique; must match the Analytics App camera IDs |
| `source_uri` | Scheme `rtsp` or `rtsps`; **no user info** (credentials go in the credential file, ADR-031); host inside `CAMERA_ALLOWED_CIDRS` if set (R3, mandatory in production). With an allowlist set, the host must be an IP literal: host names are rejected because they are not resolved (DNS would decide where the gateway connects) |
| `credential_ref` | Optional (cameras without authentication); `^[A-Za-z0-9_-]{1,64}$`; names the file `{CAMERA_CREDENTIALS_DIR}/{credential_ref}.json` (section 17) |
| `sensor_device_id` | Optional, informational: the Sensor Manager `device_id` the camera was provisioned from. Not used at runtime |
| `buffer_length_sec` | 5–300, default `SM_BUFFER_LENGTH_SEC` |
| `enabled` | Default `true`; `false` removes the stream from SM |

The file is read at startup and **watched**: every `CAMERAS_WATCH_SEC` the content hash of the file is compared, and a change triggers a reload (ADR-033). No signal and no Docker socket is needed. A reload that fails validation is rejected as a whole, the previous list stays active, and the error is logged and published in `health/v1/event-clipper`. `SIGHUP` remains as a manual trigger.

The `cameras` directory is mounted (not the single file), because the provisioning component replaces the file by rename; a single-file bind mount would keep showing the old file.

### 4.2 Environment variables

| Variable | Default | Meaning |
|----------|---------|---------|
| `MQTT_HOST` / `MQTT_PORT` | `mqtt-broker` / `1883` | Local broker (internal network only) |
| `MQTT_USERNAME` | `event-clipper` | Own credential (R4) |
| `MQTT_PASSWORD_FILE` | `/run/secrets/event_clipper_mqtt` | Docker secret, never an env value |
| `SM_URL` | `http://stream-manager:8080/v1` | Stream Manager; requests bypass any proxy |
| `CAMERAS_FILE` | `/etc/vsaas/cameras/cameras.yaml` | Camera list (directory mount, read-only) |
| `CAMERAS_WATCH_SEC` | `5` | Interval of the file-hash check |
| `CAMERA_CREDENTIALS_DIR` | `/run/camera-credentials` | Per-camera credential files (read-only, section 17) |
| `CAMERA_ALLOWED_CIDRS` | empty | Optional allowlist for camera hosts (R3) |
| `SM_BUFFER_LENGTH_SEC` | `30` | Default rolling buffer per stream |
| `PRE_ROLL_SEC` | `5` | Must be < buffer length − 2 s |
| `POST_ROLL_SEC` | `5` | Delay between `end_ts` and the stop call |
| `MAX_EVENT_DURATION_SEC` | `300` | Closes events that never get an `end` |
| `START_RETRY_SEC` | `2` | Retry interval while a recording cannot start |
| `FINALIZE_TIMEOUT_SEC` | `60` | Max wait for `ready` after stop |
| `STREAM_CHECK_OK_SEC` / `STREAM_CHECK_PENDING_SEC` | `10` / `2` | Supervisor intervals |
| `VAULT_RETENTION_DAYS` | `7` | Recording and thumbnail retention |
| `THUMB_DIR` | `/thumbs` | Thumbnails volume (read-write here only) |
| `THUMB_MAX_BYTES` | `1048576` | Rejects bigger frames |
| `STATE_DB` | `/var/lib/event-clipper/state.db` | SQLite file |
| `HEALTH_HOST` / `HEALTH_PORT` | `127.0.0.1` / `8081` | Health endpoints; localhost until the Device Agent needs them (P1 decision D6) |
| `LOG_LEVEL` | `INFO` | |

---

## 5. Stream supervision

Goal: every enabled camera has exactly one SM stream in state `buffering`.

```mermaid
sequenceDiagram
    autonumber
    participant SUP as Stream supervisor
    participant DB as SQLite (streams)
    participant SM as Stream Manager
    participant CAM as Camera (RTSP)
    participant BR as Local MQTT Broker

    SUP->>SUP: load and validate cameras.yaml (reload when its hash changes)
    loop every 10 s (2 s while any camera is not buffering)
        SUP->>SM: GET /v1/streams
        alt camera has no stream
            SUP->>SM: POST /v1/streams (sensor_id=camera_id, source_uri, buffer_length)
            SM->>CAM: open RTSP session
            SUP->>DB: stream_id, registered source_uri, state
        else stream failed
            SUP->>SM: DELETE /v1/streams/{stream_id}
            SUP->>SM: POST /v1/streams (after backoff 2 s → 60 s)
        else source_uri, buffer or credential version changed in config
            SUP->>SM: DELETE + POST (when no recording is open on it)
        else camera disabled or removed
            SUP->>SM: DELETE /v1/streams/{stream_id} (when no recording is open)
        end
        SUP->>BR: streams/v1/{camera_id}/status (retained, only on change)
    end
```

**Diagram summary**

- **1:** at startup the supervisor loads the camera list.
- **2–9, every cycle:** it compares SM's streams with the list and fixes differences: registers missing streams, replaces failed ones (with growing backoff), replaces streams whose settings or credentials changed and removes streams of disabled cameras. A stream with an open recording is not touched until the recording stops.
- **10:** it publishes each camera's stream state when it changes, for the Uplink Agent, Device Agent and Local Console.

Rules:

- **Ownership:** a stream belongs to the Event Clipper if its `sensor_id` is in `cameras.yaml` or in the `streams` table. Other streams are left alone (SM may be shared) and logged once.
- **Duplicates:** two streams with the same `sensor_id` → keep the `buffering` one, delete the other.
- **Pre-roll ready:** the supervisor stores `buffering_since`. Until `buffering_since + PRE_ROLL_SEC`, a start will likely get `history_unavailable` and fall back (6.3).
- **Stream lost during a recording:** the recording is lost (KI-8). The supervisor tells the reconciler, which marks affected events `failed` with reason `recording_lost` (6.4).
- **SM down:** calls fail with `unreachable`; the supervisor keeps retrying, `/readyz` turns red, events stay `pending`.
- **Credentials:** the supervisor reads the camera's credential file only for the `POST /streams` call and keeps no copy (section 17). A missing or unreadable file puts the stream in `failed` with reason `credentials_missing` and no registration is attempted. A changed `cred_version` re-registers the stream (when no recording is open on it), which is how a password rotation reaches SM.

---

## 6. Recording lifecycle per event

### 6.1 States

```mermaid
stateDiagram-v2
    [*] --> Pending: start or instant received
    Pending --> Pending: 429 / stream not ready / 5xx (retry)
    Pending --> Recording: records/start OK (fallback without pre-roll = partial)
    Pending --> Failed: window left the buffer and event already ended
    Recording --> Stopping: now ≥ stop_at (end + post-roll, or max duration)
    Recording --> Failed: recording lost (stream failed, SM restart)
    Stopping --> Finalizing: records/stop OK
    Stopping --> Failed: stop retries exhausted
    Finalizing --> Saved: recording ready
    Finalizing --> Failed: finalize timeout or recording lost
    Saved --> Done: thumbnail written or skipped
    Done --> [*]
    Failed --> [*]
```

**Diagram summary**

| State | Meaning | MQTT out on entry |
|-------|---------|-------------------|
| Pending | Event known, recording not started yet (stream not ready, SM busy, SM down) | – |
| Recording | SM is recording; `stop_at` set once `end` arrives | clip status `recording` |
| Stopping | `stop_at` reached; calling `records/stop` | – |
| Finalizing | Stopped; waiting for SM state `ready` | – |
| Saved | Recording ready; thumbnail pending | clip status `saved` |
| Done | Thumbnail written (or skipped) | `thumbnails/v1/{camera_id}` if written |
| Failed | Gave up; `fail_reason` set | clip status `failed` |

Done and Failed rows are deleted after 24 h (late duplicates are still caught in that time).

### 6.2 Happy path (duration event)

```mermaid
sequenceDiagram
    autonumber
    participant AA as Analytics App
    participant BR as Local MQTT Broker
    participant EC as Event Clipper
    participant DB as SQLite
    participant SM as Stream Manager
    participant TH as Thumbnails volume

    AA->>BR: event start (event_id, camera_id, start_ts)
    BR->>EC: event start
    EC->>DB: insert Pending (commit)
    EC-->>BR: PUBACK
    EC->>DB: start_inflight = 1
    EC->>SM: POST /v1/records/start (stream_id, start_ts, pre_event_duration, metadata)
    SM-->>EC: recording_id
    EC->>DB: Recording + recording_id + queued status "recording"
    EC->>BR: clips/v1/{camera_id}/status (recording)
    AA->>BR: event end (event_id, end_ts)
    BR->>EC: event end
    EC->>DB: stop_at = end_ts + post_roll (commit)
    EC-->>BR: PUBACK
    Note over EC: wait until stop_at
    EC->>SM: POST /v1/records/stop (recording_id)
    EC->>DB: Finalizing
    loop every 1 s until ready (max 60 s)
        EC->>SM: GET /v1/records/{recording_id}
    end
    EC->>DB: Saved + clip window + queued status "saved"
    EC->>BR: clips/v1/{camera_id}/status (saved, clip_id)
    loop until 200 (409 record_not_ready → retry)
        EC->>SM: GET /v1/retrieve/{recording_id}/frame?timestamp=mid_ts
    end
    EC->>TH: write {event_id}.jpg (temp file, then rename)
    EC->>DB: Done + queued thumbnail ready
    EC->>BR: thumbnails/v1/{camera_id}
```

**Diagram summary**

- **1–4:** the `start` event is stored before it is acknowledged, so a crash cannot lose it.
- **5–9:** the Event Clipper starts the SM recording from `start_ts − pre-roll` (from the buffer) and announces clip status `recording`.
- **10–13:** the `end` event only sets the stop time: `end_ts + POST_ROLL_SEC`.
- **14–17:** at that time it stops the recording and waits until SM has finalised it.
- **18–19:** clip status `saved` with `clip_id` = `recording_id`; the Uplink Agent can now fetch the clip.
- **20–23:** thumbnail from the middle of the event (section 7), then "thumbnail ready".

### 6.3 Rules per message

| Input | Current state | Action |
|-------|---------------|--------|
| `start` | none | Insert Pending; try `records/start(start_ts, PRE_ROLL_SEC)` at once |
| `start` | exists | Duplicate: ignore |
| `instant` (time `ts`) | none | Insert Pending with `start_ts = end_ts = ts`, `stop_at = ts + POST_ROLL_SEC`; start as above |
| `end` | Pending / Recording | Set `end_ts`, `closed_by = analytics`, `stop_at = end_ts + POST_ROLL_SEC` |
| `end` | Stopping or later | Duplicate or late: ignore |
| `end` | none (arrived before `start`) | Keep in `orphan_ends` for 60 s; apply if `start` arrives; else dead-letter |
| timer | Pending / Recording, no `end` by `start_ts + MAX_EVENT_DURATION_SEC` | `end_ts = start_ts + MAX_EVENT_DURATION_SEC`, `closed_by = timeout`, stop now |

Starting when the first attempt fails (Pending):

1. Retry every `START_RETRY_SEC` while `start_ts − PRE_ROLL_SEC` is still inside the buffer (`now − buffer_length + 2 s` margin).
2. `409 history_unavailable` → retry once with `pre_event_duration = 0` (from `start_ts`).
3. Still unavailable, or the window has left the buffer while the event is **still open** → start at `now` with no pre-roll; the clip is marked `partial = true` (beginning missing).
4. Window has left the buffer and the event has **already ended** → Failed (`history_unavailable`).
5. Event ended while Pending but the window is still in the buffer → start with the past `start_ts`, then stop at once (the whole clip comes from the buffer).

### 6.4 Lost recordings

A recording can disappear when its stream fails or SM restarts (KI-8). The reconciler checks every Recording / Stopping / Finalizing event:

- on a supervisor signal (stream failed) for that camera;
- every 30 s for all open recordings (`GET /v1/records`);
- once at startup.

If the recording is missing or SM reports it failed → Failed (`recording_lost`). There is no continuation recording in the PoC (O5).

### 6.5 Crash safety around `records/start`

`records/start` is not idempotent: calling it twice makes two recordings.

1. Before the call, commit `start_inflight = 1`.
2. After a successful call, commit `recording_id` and `start_inflight = 0`.
3. At startup, for every row with `start_inflight = 1`: list recordings and look for `metadata.event_id`. Found → adopt it. Not found → start again.
4. Any recording with `metadata.source = vsaas-event-clipper` and no matching row is an **orphan**: stop it if still recording, leave it for the janitor.

`records/stop` is safe to repeat: `record_not_ready` or a recording already `finalizing` / `ready` counts as stopped.

### 6.6 Clip window and partial clips

- Clip start = `start_ts − PRE_ROLL_SEC`, moved back to the previous keyframe (up to ~1 s).
- Clip end = time of the stop call (≈ `end_ts + POST_ROLL_SEC`, within one reconciler tick).
- The real window (`start_ts` / `end_ts` of the SM recording) is copied into clip status as `clip_start_ts` / `clip_end_ts`.
- `partial = true` when the pre-roll or the event start is missing (6.3 step 3).

---

## 7. Thumbnails

Done in state Saved (D1 of the parent, 4.3.1).

1. `mid_ts = start_ts + (end_ts − start_ts) / 2`. Instant events: `ts`. If the clip is partial and `mid_ts` is before `clip_start_ts`, use `clip_start_ts`.
2. `GET /v1/retrieve/{recording_id}/frame?timestamp={mid_ts}&format=jpeg&match=nearest`.
   - `409 record_not_ready` → retry every 1 s, max 30 s.
   - `404` / `400` → Done without thumbnail; log (KI-3).
3. Check: body starts with the JPEG marker `FF D8 FF` and is ≤ `THUMB_MAX_BYTES`.
4. Filename `{event_id}.jpg`. `event_id` was validated on input (ULID or UUID, 8.1), so it cannot hold `/` or `..` (R1).
5. Write `{THUMB_DIR}/.tmp-{event_id}`, `fsync`, rename to `{THUMB_DIR}/{event_id}.jpg` (readers never see half a file).
6. Commit Done and queue `thumbnails/v1/{camera_id}` in one transaction.

The full-size frame is kept; scaling down for the cloud is the Uplink Agent's job (ADR-027, open).

---

## 8. MQTT contracts

### 8.1 Input: Analytics events

Topic `analytics/v1/{camera_id}/events`, QoS 1, payload as in 4.3 of the parent. `instant` events carry their time in `ts` (the parent leaves the field name open). The JSON Schema is `libs/vsaas_contracts/schemas/analytics-event.schema.json`. Extra checks in the Event Clipper:

| Check | On failure |
|-------|------------|
| JSON ≤ 16 KB, valid schema, `schema_version == 1` | Dead-letter |
| `event_id` matches ULID `^[0-9A-HJKMNP-TV-Z]{26}$` or UUID | Dead-letter |
| `camera_id` in payload equals the topic segment | Dead-letter |
| `camera_id` in `cameras.yaml` and enabled | Dead-letter, metric `events_unknown_camera` |
| Timestamps parse as UTC; `start_ts` not more than 10 s in the future | Dead-letter |

Dead-letter rows keep topic, reason and the first 4 KB of the payload; the table is capped at 10,000 rows (R9).

Session: client ID `event-clipper`, MQTT 5, `clean_start = false`, session expiry 7 days, **manual acknowledgement** (ack only after the SQLite commit). Spike S1 (2026-12-28): paho-mqtt 2.2 with `manual_ack=True` and `client.ack(mid, qos)` works against the dev broker (an unacknowledged message is redelivered with `dup` after reconnect, an acknowledged one is not); aiomqtt 2.5 has no manual acknowledgement. **Use paho-mqtt with a thread-to-asyncio bridge.**

### 8.2 Output: clip status

Topic `clips/v1/{camera_id}/status`, QoS 1, not retained.

```json
{
  "schema_version": 1,
  "event_id": "01JFZ3K8Q2X5V7N9M4B6C8D0E2",
  "camera_id": "cam-lobby-01",
  "clip_id": "rec-7f3a...",
  "status": "saved",
  "start_ts": "2026-12-05T10:15:32.120Z",
  "end_ts": "2026-12-05T10:15:41.800Z",
  "clip_start_ts": "2026-12-05T10:15:26.950Z",
  "clip_end_ts": "2026-12-05T10:15:46.900Z",
  "closed_by": "analytics",
  "partial": false,
  "reason": null
}
```

| Field | Notes |
|-------|-------|
| `status` | `recording` / `saved` / `failed` (replaces `requested` in the parent v0.18) |
| `clip_id` | SM `recording_id`; absent when failed before a recording existed |
| `end_ts` | Absent while `recording` and the event is open |
| `clip_start_ts` / `clip_end_ts` | Only with `saved` |
| `closed_by` | `analytics` or `timeout` |
| `reason` | With `failed`: `history_unavailable`, `capacity_exhausted`, `storage_full`, `stream_not_ready`, `recording_lost`, `finalize_timeout`, `sm_unreachable`, `retries_exhausted` |

### 8.3 Output: thumbnail ready

Topic `thumbnails/v1/{camera_id}`, QoS 1: `{ "schema_version": 1, "event_id": "...", "camera_id": "...", "thumbnail_file": "{event_id}.jpg", "frame_ts": "..." }`. `frame_ts` from SM's `X-Frame-Timestamp`.

### 8.4 Output: stream status (new)

Topic `streams/v1/{camera_id}/status`, QoS 1, **retained**: `{ "schema_version": 1, "camera_id": "...", "state": "buffering", "since": "...", "reason": null }`. States: `registering`, `buffering`, `failed`, `disabled`. `reason` with `failed`: `credentials_missing`, `credentials_unsupported` (the camera has a credential but SM accepts none, O15), `registration_failed`, `unreachable`. The provisioning component reads this topic to verify a new camera (16.6). For a removed camera the Event Clipper publishes `disabled` and then clears the retained message.

### 8.5 Output: health

Topic `health/v1/event-clipper`, retained, with Last Will `{"status": "offline"}`.

### 8.6 Broker ACL (Mosquitto)

```
user analytics-app
topic write analytics/v1/+/events

user event-clipper
topic read  analytics/v1/+/events
topic write clips/v1/+/status
topic write thumbnails/v1/+
topic write streams/v1/+/status
topic write health/v1/event-clipper

user provisioner
topic read  streams/v1/+/status

user uplink-agent
topic read  analytics/v1/+/events
topic read  clips/v1/+/status
topic read  thumbnails/v1/+
topic read  streams/v1/+/status
topic read  health/v1/#
```

Only the Event Clipper may publish thumbnails and clip status (R1, R4). Anonymous access is off.

---

## 9. Persistence (SQLite)

All times are UTC epoch milliseconds (`INTEGER`). WAL mode, `synchronous=NORMAL`, schema version in `PRAGMA user_version`.

```sql
CREATE TABLE streams (
  camera_id        TEXT PRIMARY KEY,
  stream_id        TEXT,
  source_uri       TEXT NOT NULL,      -- the URI we registered, never with credentials (SM does not return it)
  cred_version     TEXT,               -- short hash of the credential file; a change triggers re-registration
  buffer_length    INTEGER NOT NULL,
  state            TEXT NOT NULL,      -- registering | buffering | failed | disabled (last published)
  reason           TEXT,               -- with failed (8.4)
  since            INTEGER NOT NULL,   -- when state / reason last changed
  buffering_since  INTEGER,
  last_error       TEXT,               -- SM error code only, never SM free text
  backoff_ms       INTEGER NOT NULL,   -- 2 s doubling to 60 s
  next_attempt_at  INTEGER NOT NULL    -- earliest next registration
);

CREATE TABLE events (
  event_id         TEXT PRIMARY KEY,
  camera_id        TEXT NOT NULL,
  event_type       TEXT NOT NULL,
  kind             TEXT NOT NULL,      -- duration | instant
  start_ts         INTEGER NOT NULL,
  end_ts           INTEGER,
  closed_by        TEXT,               -- analytics | timeout
  state            TEXT NOT NULL,      -- pending | recording | stopping | finalizing | saved | done | failed
  recording_id     TEXT,
  start_inflight   INTEGER NOT NULL DEFAULT 0,
  partial          INTEGER NOT NULL DEFAULT 0,
  stop_at          INTEGER,
  next_action_at   INTEGER NOT NULL,
  attempts         INTEGER NOT NULL DEFAULT 0,
  fail_reason      TEXT,
  clip_start_ts    INTEGER,
  clip_end_ts      INTEGER,
  thumbnail_file   TEXT,
  created_at       INTEGER NOT NULL,
  updated_at       INTEGER NOT NULL
);
CREATE INDEX events_due ON events(next_action_at) WHERE state NOT IN ('done', 'failed');
CREATE INDEX events_camera_open ON events(camera_id) WHERE state IN ('recording', 'stopping', 'finalizing');

CREATE TABLE seen_messages (            -- dedupe on (event_id, phase)
  event_id    TEXT NOT NULL,
  phase       TEXT NOT NULL,
  received_at INTEGER NOT NULL,
  PRIMARY KEY (event_id, phase)
);

CREATE TABLE orphan_ends (
  event_id    TEXT PRIMARY KEY,
  camera_id   TEXT NOT NULL,
  end_ts      INTEGER NOT NULL,
  expires_at  INTEGER NOT NULL
);

CREATE TABLE publish_queue (            -- local transactional outbox
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  topic       TEXT NOT NULL,
  payload     TEXT NOT NULL,
  retain      INTEGER NOT NULL DEFAULT 0,
  created_at  INTEGER NOT NULL
);

CREATE TABLE dead_letter (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  topic       TEXT NOT NULL,
  reason      TEXT NOT NULL,
  payload     BLOB,                     -- first 4 KB only
  received_at INTEGER NOT NULL
);
```

Rules:

- A state change and its MQTT message are written in **one transaction**; the publisher deletes a queue row after PUBACK. Consumers de-duplicate, so a resend after a crash is harmless.
- Housekeeping every hour: delete `done` / `failed` events and `seen_messages` older than 24 h, expired `orphan_ends`, dead-letter rows over the cap.

---

## 10. Error handling

| Call | Error | Action |
|------|-------|--------|
| `records/start` | `404 stream_not_found` | Supervisor re-checks the stream now; event stays Pending |
| | `409 history_unavailable` | Fallback steps in 6.3 |
| | `429 capacity_exhausted` | Stay Pending, retry every `START_RETRY_SEC`; metric + warning |
| | `507 storage_full` | Run the janitor now; stay Pending; alert |
| | `unreachable` / `5xx` / timeout | Stay Pending, retry with backoff (max 10 s) |
| `records/stop` | `recording_not_found` | Look the recording up; missing → Failed `recording_lost` |
| | `record_not_ready` | Already stopping → Finalizing |
| | `unreachable` / `5xx` | Retry with backoff; after 10 attempts → Failed `retries_exhausted` |
| `GET records` (poll) | recording missing | Failed `recording_lost` |
| | not `ready` after `FINALIZE_TIMEOUT_SEC` | Failed `finalize_timeout` |
| `retrieve/.../frame` | `409 record_not_ready` | Retry (section 7) |
| | `404` / `400` | Done without thumbnail |
| MQTT publish | broker down | Messages wait in `publish_queue` |

HTTP client: `httpx.AsyncClient`, timeouts connect 2 s / read 15 s, `trust_env=False` (never use a proxy for SM), no redirects.

Logs never contain full camera URIs (only host and path) or payloads larger than 512 bytes. Camera usernames and passwords are never logged, published on MQTT, stored in SQLite, exported as metrics or returned by an HTTP endpoint, including in error messages.

---

## 11. Retention janitor

SM never deletes recordings (KI-9), so the Event Clipper does it for the recordings it owns.

- Every 10 min: `GET /v1/records`; for items with `metadata.source = vsaas-event-clipper`, state `ready`, and `end_ts` older than `VAULT_RETENTION_DAYS` → `DELETE /v1/records/{id}`.
- Never delete a recording of an event that is not Done / Failed, or one that is pinned. Pinning is a future API (`pins` table, parent 6.5); nothing is pinned in the PoC.
- On `507 storage_full`: run at once; if nothing is old enough, raise a `vault_full` alert. No emergency deletion of evidence in the PoC **[OPEN]**.
- Thumbnails: delete `{event_id}.jpg` files older than `VAULT_RETENTION_DAYS` + 1 day, and stray `.tmp-*` files older than 1 h.
- Orphan recordings (6.5) older than retention are deleted like any other.

The Uplink Agent may still ask for a deleted clip; it gets `404` and reports `unavailable` (parent 6.2).

---

## 12. Health, metrics and logs

| Endpoint | Meaning |
|----------|---------|
| `/healthz` | Process and loops alive (each loop beat within 60 s) |
| `/readyz` | MQTT connected, SQLite writable, SM reachable in the last 30 s, loops alive |
| `/metrics` | Prometheus text (OpenTelemetry later, parent section 11). P3 |

Health topic problem codes (P1): `cameras_file_missing`, `cameras_reload_failed`, `sm_unreachable` (only after the first SM call), `database_error`, `loop_stalled`. Status `online` without problems, `degraded` with problems, `offline` as Last Will and on shutdown.

Metrics:

| Metric | Type |
|--------|------|
| `ec_events_received_total{phase}` | counter |
| `ec_events_dead_lettered_total{reason}` | counter |
| `ec_events_by_state{state}` | gauge |
| `ec_clips_saved_total`, `ec_clips_failed_total{reason}`, `ec_clips_partial_total` | counter |
| `ec_event_end_to_saved_seconds` | histogram |
| `ec_sm_requests_total{call,code}`, `ec_sm_request_seconds{call}` | counter, histogram |
| `ec_streams_by_state{state}` | gauge |
| `ec_stream_reregistrations_total{camera_id}` | counter |
| `ec_publish_queue_depth` | gauge |
| `ec_janitor_deleted_total` | counter |

Logs: JSON lines to stdout with `event_id`, `camera_id`, `recording_id` fields for tracing.

---

## 13. Deployment (Compose)

Core services for M1 (the Uplink Agent is added in M2):

```yaml
name: vsaas-gateway

x-hardening: &hardening
  read_only: true
  cap_drop: [ALL]
  security_opt: ["no-new-privileges:true"]
  restart: unless-stopped

services:
  mqtt-broker:
    image: eclipse-mosquitto:${MOSQUITTO_TAG:?pin a version}
    <<: *hardening
    volumes:
      - ./config/mosquitto:/mosquitto/config:ro
      - broker-data:/mosquitto/data
    networks: [edge-internal]

  stream-manager:
    image: intel/stream-manager:${STREAM_MANAGER_TAG:?pin a version}
    shm_size: ${STREAM_MANAGER_SHM_SIZE:-1g}
    volumes: [sm-data:/data]
    networks: [edge-internal, camera-net]      # no published port (KI-6)
    restart: unless-stopped

  event-clipper:
    build: ./services/event_clipper
    image: vsaas/event-clipper:${VSAAS_TAG:?pin a version}
    <<: *hardening
    user: "10001:10001"
    group_add: ["${VSAAS_CRED_GID:?gid of the vsaas-cred group}"]
    environment:
      MQTT_HOST: mqtt-broker
      SM_URL: http://stream-manager:8080/v1
      CAMERA_CREDENTIALS_DIR: /run/camera-credentials
      PRE_ROLL_SEC: ${PRE_ROLL_SEC:-5}
      POST_ROLL_SEC: ${POST_ROLL_SEC:-5}
      MAX_EVENT_DURATION_SEC: ${MAX_EVENT_DURATION_SEC:-300}
      VAULT_RETENTION_DAYS: ${VAULT_RETENTION_DAYS:-7}
    volumes:
      - clipper-state:/var/lib/event-clipper
      - thumbs:/thumbs
      - ./config/cameras:/etc/vsaas/cameras:ro            # directory, so atomic renames are seen
      - ./secrets/cameras:/run/camera-credentials:ro
    tmpfs: [/tmp]
    secrets: [event_clipper_mqtt]
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8081/healthz')"]
      interval: 15s
    networks: [edge-internal]

  provisioning:                  # one-shot: docker compose --profile provision run --rm provisioning <command>
    build: ./services/provisioning
    image: vsaas/provisioning:${VSAAS_TAG:?pin a version}
    profiles: [provision]
    read_only: true
    cap_drop: [ALL]
    security_opt: ["no-new-privileges:true"]
    user: "10002:10002"
    group_add: ["${VSAAS_CRED_GID:?gid of the vsaas-cred group}"]
    environment:
      SENSOR_MANAGER_URL: http://host.docker.internal:8090/api/v1
      MQTT_HOST: mqtt-broker
      MQTT_USERNAME: provisioner
      MQTT_PASSWORD_FILE: /run/secrets/provisioner_mqtt
    extra_hosts: ["host.docker.internal:host-gateway"]
    volumes:
      - ./config/cameras:/etc/vsaas/cameras                # the only read-write mounts of the camera list
      - ./secrets/cameras:/run/camera-credentials          # and of the credential files
    tmpfs: [/tmp]
    secrets: [provisioner_mqtt]
    networks: [edge-internal, host-access]

networks:
  edge-internal: { internal: true }   # no internet
  camera-net: {}                       # cameras
  host-access: {}                      # reaches Sensor Manager on the host; Sensor Manager binds to the bridge gateway address only (O13)

volumes: { broker-data: {}, sm-data: {}, clipper-state: {}, thumbs: {} }

secrets:
  event_clipper_mqtt: { file: ./secrets/mqtt/event-clipper }
  provisioner_mqtt: { file: ./secrets/mqtt/provisioner }
```

Notes:

- No startup order is required: the Event Clipper retries SM and the broker. A useful order is broker → SM → Event Clipper → Analytics App.
- The `thumbs` volume must be writable by UID 10001; the Uplink Agent and Local Console mount it `:ro` (R1).
- Only the `provisioning` container mounts `config/cameras` and `secrets/cameras` read-write. The Event Clipper (and the Analytics App or its launcher, O10) mount them `:ro`. No service mounts the Docker socket.
- `secrets/` is in `.gitignore`, is excluded from backups and support bundles, and is covered by the Gitleaks CI scan.
- `make secrets` (`scripts/setup-secrets.sh`) creates the broker password per component in `secrets/mqtt/<user>` and the hashed `secrets/mosquitto/passwd`. Compose file secrets keep the host file owner and mode, so each password file is owned by its service UID (10001, 10002) with mode 0400; the script does this in a throwaway root container without network and never prints a value.
- `compose.dev.yml` (profile `dev`) adds `rtsp-sim` (MediaMTX + ffmpeg loop with a keyframe every 30 frames, one container per camera) and `analytics-sim` (publishes `start` / `end` / `instant` per contract).
- The Dockerfile uses a pinned Python 3.12 slim base, installs with `uv` from a lock file, and ends with `USER 10001` before `CMD`.

---

## 14. Open items

| ID | Item | Notes |
|----|------|-------|
| O1 | **Analytics adapter** for the loitering-detection app **[OPEN]** | Small service: subscribes to `object_tracking/<N>/loiterstatus` (1 row/s, no event IDs), runs the loitering app with `SM_URL` empty, emits `start` / `end` with a ULID `event_id` after a grace period. Parent I21 |
| O2 | **RTSP relay** (e.g. MediaMTX) in front of the cameras (optional now) | Would log in to each camera once and re-serve credential-free streams; one camera session for SM and Analytics; credentials held by one component only. ADR-031 removes the need for the PoC, but it still reduces credential exposure and camera sessions. Open: does the relay keep the camera's NTP/RTCP timestamps (SM needs them)? Parent I22 |
| O3 | ~~Credential-based RTSP~~ | Replaced by ADR-031 (section 17); depends on O9 |
| O4 | ~~SM API gaps~~ | Answered by S3 (section 2): `GET /records/{id}` exists, `GET /records` has filters (including `metadata[key]`) and cursor paging, full state lists known. Open: storage quota usage is not exposed |
| O5 | Continuation after stream loss | Start a new recording on the same event when the stream comes back (multi-segment clips) |
| O6 | Overlapping events (I14) | Per-event recordings use one SM slot each (default 15 for all cameras); merge per camera if `capacity_exhausted` shows up in tests |
| O7 | Emergency clean-up on `storage_full` | Delete oldest unpinned clips below retention, or only alert |
| O8 | Stop precision | Confirm the clip ends at the keyframe after the stop call, not before |
| O9 | ~~SM credential API~~ | Answered by S2: SM RC-1-2026.03 accepts no credentials (`400` for user info, no fields). See O15 |
| O10 | **Analytics App consumption of the camera list** **[OPEN]** | The Analytics App (black box) must use the same `cameras.yaml` and credential files. Does it accept a pipeline or URI list, and can it reload? Otherwise a small launcher renders its configuration and restarts it on change |
| O11 | Main stream vs sub-stream | Analytics may want a low-resolution sub-stream while clips want the main stream. If so, the camera entry gets `analytics_uri` and `source_uri` (record). One `camera_id`, two URIs. Timestamps of both must line up (camera NTP) |
| O12 | Provisioning component home | Own service `services/provisioning/` (assumed here) or inside the Device Agent |
| O13 | Sensor Manager deployment | It uses host networking and has no authentication. Run it only while provisioning, bind it to the bridge gateway address (`SENSOR_MANAGER_HOST`), firewall the port. Confirm it can be started on demand |
| O14 | Camera credential entry from the cloud | Default: entered locally only (CLI or Local Console). Cloud-driven entry needs encryption to a gateway key the cloud cannot read (parent R8) |
| O15 | **Credentialed cameras: SM change or relay** **[OPEN]** | Needed before P4/P5 can use real cameras. (a) Ask the SM team for credential support (separate fields, never logged or persisted, distinct authentication failure); the credential files and `cred_version` design (section 17) stay as is. (b) Add the relay (O2): the relay reads the credential files, SM and the Analytics App get credential-free relay URLs; verify NTP/RTCP timestamps through the relay. P1–P3 are not blocked: they run on credential-free cameras |

---

## 15. Testing

| Level | What | How |
|-------|------|-----|
| Unit | State machine transitions (6.1, 6.3), fallback rules, timeout closing, dedupe, orphan ends, `mid_ts`, filename validation | pytest + fake SM client + in-memory SQLite + fake clock |
| Contract | MQTT payloads against JSON Schema; SM client against recorded SM responses | `vsaas_contracts` schemas; stored fixtures |
| Integration | Real SM image + `rtsp-sim` + `analytics-sim` + broker | `make test-integration` in Compose |
| Fault injection | Kill the Event Clipper between `records/start` and commit; restart SM during a recording; stop an RTSP feeder; fill SM storage; 20 concurrent events (> 15 slots); broker down while saving | Scripted scenarios, check final states and SM recordings |
| Security | Camera URI with credentials rejected; `event_id` with `../` dead-lettered; thumbnails volume read-only for readers; no published SM port | pytest + compose inspection |
| Provisioning | Add, update-credentials, disable, remove; rollback when verification fails; concurrent CLI calls serialised by the lock; idempotent repeats; profile without H.264/H.265 rejected | pytest + fake Sensor Manager + temp directories + fake MQTT |
| Security (credentials) | Canary password never in logs, MQTT payloads, `/metrics`, SQLite, error responses or YAML; `credential_ref` of `../x`, absolute path or symlink rejected; credential directory read-only for every service except `provisioning`; file modes 0640 / group `vsaas-cred`; no Docker socket mounted; Sensor Manager and SM not reachable from outside the gateway | pytest + compose inspection + log grep |

Done criteria for M1: every simulated event ends in Done or Failed with a reason, no orphan recordings remain, and a restart at any step loses no event.

---

## 16. Camera provisioning

Provisioning decides which cameras the gateway uses and keeps the Event Clipper and the Analytics App on the same list. Without it there would be two independently maintained camera lists that drift apart.

### 16.1 Decisions

| Topic | Decision |
|-------|----------|
| Single source of truth | `cameras.yaml` plus the credential files (section 17), written only by the provisioning component (ADR-032) |
| Consumers | Event Clipper (registers streams in SM) and the Analytics App (reads the camera directly). Both read the same files read-only |
| Discovery | Sensor Manager, used only while provisioning. Results are suggestions; every camera needs explicit operator approval, nothing is auto-registered |
| Who starts it | The operator, from the CLI on the gateway host (PoC); later from the Local Console. Cloud-driven provisioning goes through the Device Agent to the same core (O14) |
| Reload | File watch in the consumers (ADR-033) |

### 16.2 Components

```mermaid
flowchart LR
    OP1["Operator (shell)"] --> CLI["vsaas-provision CLI<br/>(thin client)"]
    OP2["Operator (browser)"] --> LC["Local Console<br/>(admin role, audited)"]
    CLI --> PS["Provisioning core<br/>(single writer)"]
    LC -. "internal API (later)" .-> PS
    PS -- "GET /sensors, POST /profiles" --> SEN["Sensor Manager<br/>(discovery only)"]
    SEN --> CAM["ONVIF cameras"]
    PS --> CF["cameras.yaml"]
    PS --> SEC[("credential files")]
    PS -- "read streams/v1/+/status" --> BR{{"MQTT broker"}}
    CF -. "file watch" .-> EC["Event Clipper"]
    CF -. "file watch" .-> AA["Analytics App<br/>(or launcher, O10)"]
    SEC -.-> EC
    SEC -.-> AA
    EC -- "POST /streams" --> SM["Stream Manager"]
    SM -- "RTSP" --> CAM
    AA -- "RTSP" --> CAM
    EC -- "streams/v1/{camera_id}/status" --> BR
```

**Diagram summary**

- Solid arrows are actions; dotted arrows are read-only access or reloads.
- Only the provisioning core writes the two shared artefacts. The CLI and (later) the Local Console are front ends of the same core; the Console never mounts the credential directory or talks to Sensor Manager itself.
- MQTT has one job here: the Event Clipper already publishes each camera's stream state on `streams/v1/{camera_id}/status` (retained). The core reads it to learn whether a newly added camera reached `buffering`. Writing the camera list does not use MQTT.

### 16.3 Sensor Manager API used

Verified in the Sensor Manager code and documentation (2026-12-23). Base URL `http://<host>:8090/api/v1`.

| Call | Result | Notes |
|------|--------|-------|
| `GET /sensors` | List of USB, `NETWORK` (ONVIF) and GIGE cameras | ONVIF cameras come from the latest WS-Discovery sweep (every 20 s). Provisioning keeps `NETWORK` only: USB and GigE are not RTSP and cannot be registered in SM |
| `GET /sensors/{sensor_id}` | One camera | |
| `POST /sensors/{sensor_id}/profiles` | `{username, password}` → profiles with `rtsp_url`, `encoding`, `resolution`, `framerate`, `bitrate`, and `best_profile` | `401` wrong credentials, `404` unreachable. The returned `rtsp_url` has no credentials |

Facts that shape the design:

- `device_id` is IP-based (`network-camera-192.168.1.100-80`). It contains dots (invalid as `camera_id`) and changes if the camera's IP changes. The operator therefore chooses a stable `camera_id` alias; the `device_id` is kept as the informational `sensor_device_id` (4.1). Use static IPs or DHCP reservations.
- The API has no authentication and the service needs host networking (UDP multicast). It is reached only from the provisioning container and is not a runtime dependency (O13).
- WS-Discovery is unauthenticated multicast: a rogue device on the camera VLAN can appear as a camera. That is why discovery is only a suggestion list.
- A camera missing from one sweep does not mean it was removed. Discovery never removes or disables cameras.

### 16.4 Operations

| Operation | What it does |
|-----------|--------------|
| `list` | `GET /sensors`, keep `NETWORK`, mark cameras that are already provisioned |
| `add` | Read profiles, validate, store credentials, write the entry, verify (16.6) |
| `update-credentials` | Rewrite the credential file only; the new `cred_version` makes the Event Clipper re-register the stream |
| `enable` / `disable` | Flip `enabled` |
| `remove` | `enabled: false`, wait until the stream status is `disabled`, then delete the entry and the credential file |
| `status` | Read `streams/v1/+/status` and report |

All operations are idempotent. Every change takes an exclusive file lock (`cameras/.lock`), so CLI calls and, later, Console requests never interleave.

### 16.5 Validation (in the core, not in the front ends)

| Input | Rule |
|-------|------|
| `camera_id`, `credential_ref` | `^[A-Za-z0-9_-]{1,64}$`; `camera_id` unique |
| `sensor_device_id` | Matches the Sensor Manager id pattern `^[A-Za-z0-9._:\-]{1,256}$` |
| Profile | `encoding` H264 or H265. Default is `best_profile`; the operator may choose another |
| `source_uri` (from the profile) | Scheme `rtsp` / `rtsps`; no user info (reject, do not strip); host inside `CAMERA_ALLOWED_CIDRS` |
| Credentials | Username and password up to 256 characters each; never accepted as command-line arguments |

### 16.6 Add-camera flow

```mermaid
sequenceDiagram
    autonumber
    actor OP as Operator
    participant PV as Provisioning core
    participant SEN as Sensor Manager
    participant CAM as ONVIF camera
    participant FS as cameras.yaml + credential file
    participant EC as Event Clipper
    participant SM as Stream Manager
    participant BR as MQTT broker

    OP->>PV: list
    PV->>SEN: GET /sensors
    SEN-->>PV: cameras (NETWORK kept)
    PV-->>OP: candidates
    OP->>PV: add (sensor id, camera_id, credentials from prompt)
    PV->>SEN: POST /sensors/{id}/profiles
    SEN->>CAM: ONVIF GetProfiles
    SEN-->>PV: profiles + best_profile
    PV->>PV: validate (16.5), choose profile
    PV->>FS: lock, write credential file, write cameras.yaml (temp + rename)
    EC->>FS: file watch sees the change, reloads
    EC->>SM: POST /v1/streams (credentials only in this call)
    SM-->>EC: stream state
    EC->>BR: streams/v1/{camera_id}/status
    PV->>BR: subscribe streams/v1/{camera_id}/status
    BR-->>PV: buffering (or failed + reason)
    PV-->>OP: result
```

**Diagram summary**

- **1–4:** discovery gives suggestions only.
- **5–9:** the operator picks a camera, gives the alias and credentials (hidden prompt); Sensor Manager reads the profiles and the core validates them.
- **10:** both files are written under the lock; the cameras directory is replaced by rename.
- **11–14:** the Event Clipper (and the Analytics App launcher) notices the change; the Event Clipper registers the stream and publishes the state.
- **15–17:** the core waits up to `PROVISION_VERIFY_SEC` (60 s) for `buffering` and reports. On `failed` or timeout it **rolls back**: it restores the previous `cameras.yaml` and removes (or restores) the credential file, then the consumers reload again and the stream is deleted. The operator sees the `reason` (`credentials_missing`, `registration_failed`, `unreachable`).
- A retained status from an earlier registration of the same `camera_id` could satisfy the check at once. So the core accepts only a status whose `since` is later than the time it wrote the files, and the Event Clipper clears the retained status (empty retained payload) after it has published `disabled` for a removed camera.

### 16.7 CLI

```
vsaas-provision list
vsaas-provision add --sensor-id network-camera-192.168.1.100-80 --camera-id cam-lobby-01
vsaas-provision update-credentials cam-lobby-01
vsaas-provision enable|disable|remove cam-lobby-01
vsaas-provision status [cam-lobby-01]
```

- No `--password` option. Credentials come from a hidden prompt, or from stdin with `--credentials-stdin` for scripts. They are never read from the environment or arguments.
- Run as a one-shot container behind the Compose profile `provision` (section 13). It is not a permanent service in the CLI-only phase.
- Authority: shell access to the gateway host with permission to run Docker. This is a deployment-time responsibility and must be documented for installers.

Provisioning environment variables:

| Variable | Default | Meaning |
|----------|---------|---------|
| `SENSOR_MANAGER_URL` | `http://host.docker.internal:8090/api/v1` | Sensor Manager (O13) |
| `CAMERAS_DIR` | `/etc/vsaas/cameras` | Directory holding `cameras.yaml` and `.lock` (read-write here only) |
| `CAMERA_CREDENTIALS_DIR` | `/run/camera-credentials` | Credential files (read-write here only) |
| `CAMERA_ALLOWED_CIDRS` | empty | Same allowlist as the Event Clipper (R3) |
| `MQTT_HOST` / `MQTT_PORT` | `mqtt-broker` / `1883` | Broker for status verification |
| `MQTT_USERNAME` / `MQTT_PASSWORD_FILE` | `provisioner` / `/run/secrets/provisioner_mqtt` | Read-only user (8.6) |
| `PROVISION_VERIFY_SEC` | `60` | Max wait for `buffering` before rollback |

### 16.8 Local Console phase

- The core then runs as a long-lived container on the internal network only (never on the site LAN or the camera VLAN) and exposes a small internal API with its own credential. The Local Console backend and the CLI are its only clients.
- Authorisation follows parent R14: admin role only; OIDC online, signed offline tokens or break-glass admin offline; lockout and rate limiting; CSRF protection; TLS.
- **Audit** every action: who, what, `camera_id`, time, result. Never log the password or username.
- The password passes through the Console backend in memory only: not stored, not logged, not echoed back, the form field is cleared after submit. This transit is a residual exposure that goes into the threat model.
- Add the Console → provisioning API as a new trust boundary in the threat model **before** the Console part is implemented.

### 16.9 Analytics App consistency

The Analytics App reads the same `cameras.yaml` and credential files, so a camera exists for both consumers or for neither. The Event Clipper dead-letters events for unknown cameras (8.1), which exposes any remaining drift. If the Analytics App cannot read these files itself, a small launcher renders its pipeline configuration from them and restarts it on change (O10).

### 16.10 Package layout

```
services/provisioning/src/vsaas_provisioning/
  core.py             # operations, validation, rollback, lock
  sensor_client.py    # Sensor Manager HTTP client (no proxy, no redirects)
  store.py            # cameras.yaml and credential file writer (atomic, modes)
  verify.py           # reads streams/v1/+/status
  cli.py              # thin front end
  api.py              # internal API, added with the Local Console
```

---

## 17. Camera credentials

Camera passwords are needed by SM (through the Event Clipper) and by the Analytics App. They must stay out of `cameras.yaml`, the URI, SQLite, logs and MQTT (ADR-031).

### 17.1 Layout

```
secrets/cameras/                 # host directory, mode 0750, group vsaas-cred
  cam-lobby-01.json              # mode 0640, name = credential_ref
  cam-door-02.json
```

```json
{
  "schema_version": 1,
  "username": "vsaas-viewer",
  "password": "<camera password>"
}
```

One file per camera in a directory (not Compose `secrets:` entries, which are static and would need the Compose file edited and containers recreated for every new camera). The directory is mounted read-only into the Event Clipper (and the Analytics App or its launcher); only the `provisioning` container mounts it read-write. The two services run as different UIDs, so access goes through the shared group `vsaas-cred`.

### 17.2 Rules for the writer (provisioning)

- `umask 077`, then mode 0640 with group `vsaas-cred`. Write `.tmp-{ref}`, `fsync`, rename.
- Resolve `{dir}/{ref}.json` and refuse paths outside the directory or through symlinks.
- Passwords are `SecretStr` end to end. Never in arguments, environment, logs, errors or output.
- Use a **viewer-only** account on the camera (one per camera), not the admin account.

### 17.3 Rules for the readers

- The Event Clipper reads a file when it registers a stream and on a reload. It keeps no long-lived copy and uses `SecretStr`.
- It stores `cred_version` (first 12 hex characters of the SHA-256 of the file) in the `streams` table. A different hash triggers re-registration.
- Credentials are put only into the `POST /streams` call (form per O9). They never reach logs, MQTT, metrics, SQLite, health endpoints or error messages.
- Missing or unreadable file: stream `failed` with reason `credentials_missing`.

### 17.4 Rotation

1. Change the password on the camera.
2. `vsaas-provision update-credentials {camera_id}` rewrites the file.
3. The Event Clipper sees the changed `cred_version` and re-registers the stream; a stream that failed on the old password heals through the normal `failed` handling. The Analytics App launcher reloads the same way.

### 17.5 Residual risks

- A compromised container that mounts the directory can read the passwords: limit the mounts, use viewer-only accounts.
- The files are plain text on the host disk: host disk encryption or a TPM-backed store is the target (parent R8).
- The Event Clipper sends the credential to SM over unauthenticated, unencrypted HTTP on `edge-internal` (KI-6). Acceptable only on the internal network; record it as an accepted risk until SM offers authentication or TLS.

---

## 18. Security checklist (SDLE)

To be applied during development. Classification: **Fix** = fix in the artifact; **Deploy** = deployment-time responsibility.

| # | Requirement | Class | Where |
|---|-------------|-------|-------|
| 1 | Single writer of the camera list and credentials; read-only mounts for everyone else | Fix | 13, 16.1 |
| 2 | No Docker socket, no `privileged`, no host networking for gateway containers (Sensor Manager's host networking is a documented exception, O13) | Fix | 13 |
| 3 | Validate every input in the core: `camera_id`, `credential_ref`, `sensor_device_id`, URI scheme, no user info, CIDR allowlist, size limits | Fix | 16.5 |
| 4 | `credential_ref` is a file name: no traversal, no symlinks | Fix | 17.2 |
| 5 | No credentials in arguments, environment, logs, MQTT, metrics, SQLite, errors | Fix | 10, 17 |
| 6 | Passwords from a hidden prompt or stdin; `SecretStr`; atomic write; modes 0640 | Fix | 16.7, 17.2 |
| 7 | Discovery is a suggestion; explicit operator approval for every camera | Fix | 16.1 |
| 8 | `CAMERA_ALLOWED_CIDRS` mandatory in production (SSRF toward internal hosts) | Fix + Deploy | 4.1 |
| 9 | Sensor Manager and SM not published; Sensor Manager bound to the bridge gateway address and firewalled; started only for provisioning | Fix + Deploy | 13, O13 |
| 10 | Viewer-only camera accounts; camera VLAN isolation; RTSPS or digest authentication where supported (never basic over plain RTSP) | Deploy | 17.2 |
| 11 | Disk encryption or TPM-backed storage for credentials; backups exclude `secrets/` | Deploy | 17.5 |
| 12 | Local Console: admin role, authentication, lockout, CSRF, TLS, audit; new trust boundary added to the threat model before implementation | Fix | 16.8 |
| 13 | Rollback on failed verification; lock against concurrent changes | Fix | 16.4, 16.6 |
| 14 | Pinned image versions and Python lock file; Trivy, Bandit, Gitleaks, ShellCheck in CI; `secrets/` in `.gitignore` | Fix | 13 |
| 15 | Hardened containers (read-only root, dropped capabilities, `no-new-privileges`, non-root user) for the provisioning service too | Fix | 13 |
| 16 | Record the SM plain-HTTP credential hop (KI-6) and the credential transit through the Console backend as accepted risks until mitigated | Fix (documentation) | 17.5 |

Tests for these items are in section 15 (Security and Provisioning rows). Open questions that affect them: O9 (how SM stores and logs credentials), O10 (Analytics App access), O13 (Sensor Manager deployment).

---

## 19. Session handover (working notes)

Working notes so the design discussion that produced v0.2 (2026-12-23 and 2026-12-24) can be resumed on another machine without the chat history. This section is not part of the design; remove it when the content has moved into the parent document and the Jira tasks.

### 19.1 How to resume

Open the workspace `metro-ai-suite`, read this file (sections 1, 4.1, 13, 14, 16–18 carry the changes), and start the new chat with something like:

> Continue the VSaaS Gateway edge LLD (`vsaas-gateway/edge_lld.md`, v0.2). Read section 19 first. Next: <one of 19.7>.

If the assistant should also look at the sources, point it at the paths in 19.2.

### 19.2 Where things are

| What | Path |
|------|------|
| This LLD | `/home/intel/tasks/metro-ai-suite/vsaas-gateway/edge_lld.md` |
| Parent architecture (v0.19) | `/home/intel/tasks/metro-ai-suite/vsaas-gateway/vsaas_gateway.md` (also `README.md`, `jira_tasks.md`, `diagrams/` in the same folder) |
| Sensor Manager (discovery microservice) | `/home/intel/tasks/edge-ai-libraries/microservices/sensor-manager` (`README.md`, `docs/user-guide/api-reference.md`, `src/core/onvif.py`, `src/core/camera_manager.py`, `src/api/schemas.py`) |
| Loitering-detection app (the Analytics App candidate, has an SM client) | `/home/intel/tasks/metro-ai-suite/metro-vision-ai-app-recipe/loitering-detection` |
| Repository rules for generated code | `/home/intel/tasks/metro-ai-suite/.github/copilot-instructions.md`, `.github/skills/security-review/SKILL.md` |
| Copy of the notes | `~/tasks/notes/` (made with `cp *.md ~/tasks/notes/` on 2026-12-24, **before** this section was added; copy again) |

Check `git status` in `vsaas-gateway/`; nothing from this session has been committed by the assistant. Work happens on branch `vsaas/edge` (git root `/home/intel/tasks/metro-ai-suite`).

Tooling on the original machine: `uv` is not installed system-wide; it lives in a private venv at `~/.local/share/vsaas-tools/bin/uv` (`python3 -m venv ~/.local/share/vsaas-tools && ~/.local/share/vsaas-tools/bin/pip install uv`). Put it on `PATH` or call `make UV=~/.local/share/vsaas-tools/bin/uv ...`. On a new machine: `make env` (then pin `STREAM_MANAGER_IMAGE` in `.env`), `make dev-secrets`, `make sync`, `make lint test`, `make dev-up`. Use `curl --noproxy '*'` for `127.0.0.1` (a proxy is configured on the original host).

Do not confuse **Sensor Manager** (edge-ai-libraries; discovers cameras, ONVIF/USB/GigE, port 8090) with **Stream Manager** (SM; rolling buffer and recordings, port 8080).

### 19.3 How the design got here

| Step | Question | Outcome |
|------|----------|---------|
| 1 | How can Sensor Manager be the camera input to the gateway edge flow? | Fits as a discovery and onboarding source only. Eight fit issues found (credentials vs ADR-030, IP-based `device_id` with dots, USB/GigE not RTSP, discovery gaps are not removals, host networking and no authentication, `best_profile` not checked for codec) |
| 2 | How does the Analytics App get its RTSP info, and who provides it? Cameras must be consistent between Analytics and Stream Manager | One record per camera with one owner. Options compared (19.4). **Chosen: shared `cameras.yaml`** written by a provisioning component |
| 3 | What does provisioning look like, who triggers it? | Operator runs a CLI on the gateway; Local Console later through the same core |
| 4 | Relay or not? | Relay needs discussion. **Assumed for now: Stream Manager supports credentialed RTSP, no relay** (O9 to confirm) |
| 5 | What does the credential secret look like? | One JSON file per camera in a read-only mounted directory, shared group, `cred_version` hash |
| 6 | Security flags (SDLE) | 17 findings, condensed into section 18; security is a design input from the start |
| 7 | Start from CLI and from the Local Console | Provisioning core + thin front ends; file-watch reload instead of `SIGHUP`; MQTT used only to read stream status for verification |
| 8 | Update the document | This file, v0.2 |

### 19.4 Alternatives considered

| Topic | Chosen | Rejected or deferred, and why |
|-------|--------|-------------------------------|
| Camera list ownership | Shared `cameras.yaml`, single writer | **MQTT camera registry** (retained `cameras/v1/{camera_id}/config`): strongest consistency and change notification, deferred as the likely long-term form (twin → registry). Event Clipper owning the list: mixes evidence and discovery. Analytics App owning it: inverts ADR-029 |
| Credentials in RTSP | Credentials in per-camera secret files, passed to SM only in `POST /streams` | **RTSP relay** (MediaMTX): one component holds credentials and one camera session, but adds a component and may rewrite the RTCP/NTP timestamps SM needs (O2). Kept as optional later |
| Secret storage | Directory of per-camera files, bind-mounted | Single JSON file for all cameras (all-or-nothing updates); Compose `secrets:` (static, needs recreate per camera) |
| Config reload | File watch by content hash | `SIGHUP` from provisioning (needs the Docker socket or shared PID namespace; forbidden by security-review) |
| Provisioning front ends | One core, CLI and Console are thin clients | Console writing the files itself (LAN-facing component would hold credentials); two implementations |
| Verification of a new camera | Read retained `streams/v1/{camera_id}/status` from MQTT | Event Clipper HTTP status endpoint (viable alternative, no broker dependency); polling Stream Manager directly (bigger trust surface, duplicates the supervisor) |
| Discovery behaviour | Suggestions only; explicit approval; never auto-register or auto-remove | Auto-sync with Sensor Manager (WS-Discovery is unauthenticated, camera IDs are IP-based) |

### 19.5 Assumptions not yet verified

- Stream Manager accepts credentials and does not log or persist them in plain text (O9). This is the main dependency of ADR-031.
- The Analytics App can read `cameras.yaml` and the credential files, or a launcher can render its configuration (O10).
- Sensor Manager can be started on demand, bound to the bridge gateway address, and reached from the provisioning container through `host.docker.internal` (O13). The `host-access` network in section 13 has not been tested.
- ONVIF profiles from Sensor Manager give an H.264/H.265 RTSP URL usable by Stream Manager without changes.
- The Sensor Manager facts in 16.3 come from reading its code and docs, not from running it.
- The Mermaid diagrams added in 16.2 and 16.6 and the Compose snippet were not rendered or validated.

### 19.6 Status

Done: LLD sections 1, 2.1, 3, 4, 5, 8.4, 8.6, 9, 10, 13, 14, 15 updated; sections 16–18 added; open items O9–O14 added. 2026-12-28: P0 implemented (20.3 status), spikes S1–S3 done, sections 2, 8.1, 13, 14 updated with the results. 2026-12-29: P1 implemented (20.4 status); sections 3, 4.2, 8.4, 9, 12 updated; Event Clipper README in `services/event_clipper/`.

Not done: the parent `vsaas_gateway.md` is **not** updated (it still has ADR-030, KI-7 "no credentials in RTSP URLs", I22 relay and R8 in their old form, and the invalid example ULID `01JEXAMPLEULID000000000000`; the ADR numbers 031–033 are local to this file); Event Clipper P2/P3 and provisioning not implemented yet; no CI workflow; `jira_tasks.md` has no tasks for provisioning, credentials or the security tests; no threat-model entry for the Console → provisioning boundary. **Decision needed: O15** (SM credential support or relay).

### 19.7 Suggested next steps

Implementation follows the phases in section 20; P0 and P1 are done, P2 is next (P4 can start in parallel). The items below are the non-code follow-ups.

1. Ask the Stream Manager team the O9 questions (credential form, logging and persistence, RTSPS, distinct authentication failure).
2. Decide O10: can the Analytics App follow the shared files, or is a launcher needed?
3. Mirror the decisions into `vsaas_gateway.md` (ADR-031 to 033, KI-7, I8, I22, R8, T8, 4.x camera list ownership) and add the tasks to `jira_tasks.md`.
4. Define the JSON Schema for `cameras.yaml` and the credential file, and the `vsaas_contracts` stream status messages.
5. Prototype the provisioning core against the real Sensor Manager with one ONVIF camera; check the `host-access` networking and `best_profile` codec handling.
6. Test whether SM works with credentialed RTSP and measure camera session limits (Stream Manager plus Analytics App).
7. Add the provisioning threat model (new boundary for the Console API) before any Console work.
8. Revisit the MQTT registry option (19.4) when the device twin takes over camera configuration.

### 19.8 Known gaps and inconsistencies in this document

- Section 13 shows no Analytics App service; its mounts are only described in the notes. Stream Manager has no hardening block in the Compose example (existing, unchanged).
- `/readyz` (section 12) does not yet report credential or camera list errors; the reload error is published in `health/v1/event-clipper` only.
- 16.6 verification depends on the `since` field and on clearing retained status after removal; neither is in the stream status contract tests yet.
- `analytics_uri` / `source_uri` split for sub-streams (O11) is not in the 4.1 schema.
- `sensor_device_id` is validated with the Sensor Manager id pattern, but the real set of characters for IPv6 hosts has not been checked.
- Timestamps between Analytics events and the Stream Manager buffer rely on camera NTP; no check is designed (also an issue for O2 and O11).

### 19.9 Preferences and conventions to keep

- Answers short and impersonal; brainstorm and decide with the user first, edit documents only when asked.
- Security is a design input ("SDLE"): classify findings as fix in the artifact or deployment-time, use severity and confidence levels, state assumptions.
- CLI first, Local Console when available, cloud-driven provisioning later.
- When code is written: SPDX header (`# SPDX-FileCopyrightText: (C) <year> Intel Corporation` and `# SPDX-License-Identifier: Apache-2.0`), Python 3.12, Pydantic validation at trust boundaries, ruff, pytest, `set -euo pipefail` in Bash, pinned image tags (no `:latest`), non-root `USER`, no secrets in `.env` or images.

---

## 20. Implementation plan

Scope: edge M1, meaning the Event Clipper, the provisioning CLI and the Analytics App integration. The Uplink Agent (M2) and the Local Console come later. Every phase ends with something that runs and is tested; a phase is done when its exit criteria are met and its security items (section 18) are checked.

### 20.1 Repository layout

```
vsaas-gateway/
  Makefile                  # help, lint, test, build, dev-up, dev-down, test-integration
  compose.yml               # runtime stack (section 13)
  compose.dev.yml           # rtsp-sim, analytics-sim, dev overrides
  .gitignore                # secrets/, *.db, .env
  .pre-commit-config.yaml   # ruff, mypy, shellcheck, gitleaks, check-yaml
  config/
    mosquitto/              # mosquitto.conf, acl (8.6); password file generated into secrets/
    cameras/cameras.example.yaml
    rtsp-sim/               # MediaMTX config template; feeders are services in compose.dev.yml
  libs/vsaas_contracts/     # Pydantic models + exported JSON Schemas
  services/event_clipper/   # section 3 layout, Dockerfile, pyproject.toml, tests/ (P1)
  services/provisioning/    # section 16.10 layout, same structure (P4)
  tools/analytics-sim/      # publishes start / end / instant per contract (P2)
  scripts/setup-secrets.sh  # secrets/ directories and modes, broker passwords, vsaas-cred group
  docs/adr/                 # ADR-031 to ADR-033 as files (parent practice)
```

### 20.2 Phase overview

| Phase | Goal | Depends on | Blocked by |
|-------|------|-----------|------------|
| P0 | Foundations: layout, tooling, contracts, dev stack, spikes | – | – |
| P1 | Event Clipper: configuration, credentials, stream supervision, outbox, health | P0 | – (credential-free cameras until O15) |
| P2 | Event Clipper: event intake and recording lifecycle | P1 | Spike S1 |
| P3 | Event Clipper: thumbnails, janitor, metrics, hardened image | P2 | O4 (partly) |
| P4 | Provisioning CLI | P1 (stream status topic) | O13, O15 for credentialed cameras |
| P5 | Analytics App integration, end-to-end with a real camera | P3, P4 | O1, O10, O15 |
| P6 | Local Console provisioning API (after M1) | P4, Local Console | Threat model, O14 |

```mermaid
flowchart LR
    P0["P0 Foundations"] --> P1["P1 Supervision"]
    P1 --> P2["P2 Recording"]
    P2 --> P3["P3 Thumbnails, janitor, image"]
    P1 --> P4["P4 Provisioning CLI"]
    P3 --> P5["P5 Analytics + E2E"]
    P4 --> P5
    P4 --> P6["P6 Console API (after M1)"]
```

**Diagram summary:** P4 can run in parallel with P2 and P3 once P1 publishes stream status. P5 joins both lines and is the M1 acceptance.

### 20.3 P0 – Foundations

Deliverables:

- Layout from 20.1; `make help`, `make lint`, `make test`; one `pyproject.toml` per package with `uv` and a lock file; ruff, mypy, pytest with `asyncio_mode = "auto"`; pre-commit; `.gitignore`.
- `vsaas_contracts`: models and JSON Schemas for the analytics event (8.1), clip status (8.2), thumbnail ready (8.3), stream status with `since` (8.4), health (8.5), `cameras.yaml` (4.1) and the credential file (17.1). Shared validators: `camera_id` / `credential_ref`, ULID or UUID, URI scheme without user info, CIDR allowlist. Passwords are `SecretStr`.
- `compose.dev.yml`: Mosquitto with the ACL and per-user passwords, SM (pinned tag), `rtsp-sim` with two cameras, one of them requiring RTSP credentials (for S2).
- `scripts/setup-secrets.sh`: creates `secrets/` with the modes of 17.1, generates broker passwords, prints only file paths.
- CI: ruff, mypy, pytest, Bandit, Gitleaks, ShellCheck, Trivy filesystem scan, following the repository's workflow conventions (pinned action SHAs).

Spikes (time-boxed, results go into section 14):

| ID | Question | Result decides |
|----|----------|----------------|
| S1 | aiomqtt vs paho-mqtt 2.x for manual acknowledgement (8.1) | MQTT client library for P1/P2 |
| S2 | Does SM accept credentials (user info or fields)? Do they appear in SM logs or `sm-data`? (O9) | Credential path in P1, ADR-031 status |
| S3 | `GET /records/{id}`, list filters and pagination, full state lists (O4) | `sm_client.py` shape |

Exit: `make lint test` green; contract tests for every payload; `make dev-up` starts broker, SM and `rtsp-sim`, and a manual `POST /streams` reaches `buffering`; spike results recorded.

Security items: 5 (models), 14, 15 (base images and compose defaults).

**Status (2026-12-28): done, except CI.**

| Item | Result |
|------|--------|
| Layout and tooling | uv workspace (root `pyproject.toml`, `uv.lock`), ruff, mypy strict with the pydantic plugin, pytest, Bandit, pre-commit config (ruff, ShellCheck, Gitleaks), `Makefile` (`make help`), `.gitignore`, `REUSE.toml` for the generated schemas |
| `vsaas_contracts` | Models and helpers for every payload in 8.1–8.5, `cameras.yaml` and the credential file; `parse_*` helpers enforce size limits and raise `ContractError` without input values; credential reads refuse symlinks, non-files and oversized files; topic builders reject wildcards. 134 tests. JSON Schemas in `libs/vsaas_contracts/schemas/` (`make schemas`, checked by a test) |
| Dev stack | `compose.yml` (broker, SM, hardened: read-only root, no capabilities, non-root) + `compose.dev.yml` (MediaMTX simulator with `cam-open` and credentialed `cam-auth`, one ffmpeg feeder per camera, broker and SM on `127.0.0.1` only). SM runs with a read-only root filesystem |
| Secrets | `scripts/setup-secrets.sh` (`make secrets`, `make dev-secrets`); ShellCheck clean |
| S1 | paho-mqtt with manual ack; broker ACL denies `analytics-app` publishing clip status; wrong password refused (8.1) |
| S2 | SM rejects credentials (section 2.1, O15) |
| S3 | SM API confirmed and extended (section 2) |
| Not done | CI workflow (repository `.github/workflows/`, pinned action SHAs): separate change; the `vsaas-cred` group needs `sudo groupadd --system vsaas-cred` on the host |

Contract decisions made in P0: `instant` events use `ts`; a camera's `credential_ref` is unique; with `CAMERA_ALLOWED_CIDRS` set, camera hosts must be IP literals; message timestamps are serialised with millisecond precision and `Z`; at most 256 cameras.

### 20.4 P1 – Event Clipper: configuration and stream supervision

Modules: `config.py`, `credentials.py`, `store.py` (tables `streams`, `publish_queue`, migrations), `sm_client.py` (streams API), `supervisor.py`, `publisher.py`, `health.py` (`/healthz`, `/readyz`), `main.py`.

Behaviour: sections 4, 5, 8.4, 8.5, 9 (those tables), 17.3. If S2 shows SM cannot take credentials, the credential path stays behind the `sm_client` interface, P1 runs with credential-free cameras and O9 stays open.

Tests:

- Unit: `cameras.yaml` validation; a bad reload is rejected as a whole; `cred_version`; supervisor decisions (missing, failed, changed, disabled, duplicate, foreign stream) with a fake SM and fake clock; backoff; outbox commit with the state change.
- Integration: edit `cameras.yaml` → stream `buffering` and status published; stop an `rtsp-sim` feed → `failed` → re-registered; remove a camera → stream deleted, `disabled` published, retained message cleared.
- Security: canary password absent from logs, SQLite, MQTT, health output; `credential_ref` traversal and symlink rejected; URI with user info rejected; CIDR allowlist enforced.

Exit: supervision runs 24 h on the dev stack with stable memory and correct status messages.

Security items: 3 (Event Clipper side), 4, 5, 8.

**Status (2026-12-29): implemented; the 24 h soak run is still open.**

Decisions taken for P1:

| # | Decision |
|---|----------|
| D1 | Health HTTP server: Starlette + uvicorn (uvicorn's signal capture disabled; the service handles signals) |
| D2 | Settings: plain Pydantic model filled from the environment; no pydantic-settings |
| D3 | Camera with a credential while SM accepts none: no registration, state `failed` with the new reason `credentials_unsupported` (contract change in `vsaas_contracts`) |
| D4 | Missing `cameras.yaml` at start: run without cameras, problem `cameras_file_missing`. Invalid file at start: exit code 2 |
| D5 | Dockerfile in P1 (`services/event_clipper/Dockerfile`, UID 10001, base image pinned by digest, uv from a pinned image); Trivy and the rest of the hardening review stay in P3 |
| D6 | Health endpoints bound to 127.0.0.1 |
| D7 | A camera outside `CAMERA_ALLOWED_CIDRS` rejects the whole reload |
| D8 | Dev camera list `config/cameras/cameras.dev.yaml`, installed by `make dev-cameras` |

As built:

- State mapping: SM `connecting` / `reconnecting` → `registering`; `buffering` → `buffering`; `failed` → stream deleted, state `failed` / `unreachable`, re-registered after the backoff. A POST refused by SM (4xx except `409 stream_exists`) → `failed` / `registration_failed`. SM unreachable or 5xx → published state unchanged, retry with backoff, health `sm_unreachable`.
- While a camera is `failed`, retries do not flip it back to `registering`, so the status does not flap.
- A stream for a camera with no stored row (state lost) is replaced, because its address is unknown.
- Removed camera: streams deleted, `disabled` published, then the retained message cleared and the row dropped (next cycle).
- The camera list is checked every `CAMERAS_WATCH_SEC` in its own loop; a change wakes the supervisor at once.
- Credentials are read only to compute `cred_version`; with `credentials_unsupported` the password is never sent anywhere.
- Tests: 67 unit tests (reconcile rules table-driven, SM client against `httpx.MockTransport`, store atomicity, outbox order, health, canary password absent from logs, SQLite and MQTT payloads) and 5 integration tests against the dev stack (`make test-integration`: states, disable / enable, removal clears the retained status, feeder outage recovers, invalid list rejected). Also checked by hand: a clipper restart does not re-register streams; with the broker stopped a camera change is queued and published after the reconnect.
- Known limits: after a broker restart paho reconnects with a delay of up to 30 s; status messages wait in the outbox meanwhile. `409 stream_exists` after a lost POST response leads to one delete and re-register.

### 20.5 P2 – Event Clipper: recording lifecycle

Modules: `mqtt_consumer.py`, `reconciler.py`, `sm_client.py` (records API), `store.py` (tables `events`, `seen_messages`, `orphan_ends`, `dead_letter`), `tools/analytics-sim`.

Behaviour: sections 6, 8.1, 8.2, 10.

Tests:

- Unit: table-driven state machine (6.1, 6.3) with a fake clock; start fallbacks; timeout closing; dedupe; orphan ends; `429` / `507` / `5xx` handling; lost recordings (6.4).
- Fault injection: kill the Event Clipper between `records/start` and the commit (6.5); restart SM during a recording; broker down while saving.
- Integration: `analytics-sim` scenario with overlapping events on two cameras.

Exit: every simulated event ends in Saved (thumbnails come in P3) or Failed with a reason; no orphan recordings; a restart at any step loses no event.

Security items: 3 (event validation), dead-letter cap (R9).

### 20.6 P3 – Event Clipper: thumbnails, janitor, image

Modules: `thumbnailer.py`, `janitor.py`, `/metrics`, JSON logging; Dockerfile (pinned Python 3.12 slim, `uv` from the lock file, `USER 10001`); `compose.yml` as in section 13.

Tests: JPEG marker, size limit and atomic rename; retention and orphan clean-up; the full fault-injection list of section 15; compose inspection (read-only mounts, no published SM port, no Docker socket, hardening on every service); Trivy image scan.

Exit: the M1 done criteria of section 15 for the Event Clipper.

Security items: 1, 2, 9 (SM side), 14, 15.

### 20.7 P4 – Provisioning CLI

Modules: section 16.10 without `api.py`.

Behaviour: sections 16.3–16.7, 17.1, 17.2, 17.4.

Prerequisites: O13 settled (Sensor Manager started on demand, bound to the bridge gateway address, `host-access` network tested). For ONVIF discovery a real ONVIF camera or an ONVIF device simulator is needed; `rtsp-sim` does not speak ONVIF.

Tests:

- Unit with a fake Sensor Manager and temp directories: add, update-credentials, enable, disable, remove; idempotent repeats; codec check; lock under concurrent calls; rollback on `failed` and on timeout; stale retained status ignored (`since` check).
- Security: no `--password` option exists; stdin path works; file modes and group; traversal and symlinks rejected; canary password absent from output and logs.
- Integration: `vsaas-provision add` against the dev stack → `buffering`; wrong password → rollback with reason.

Exit: an operator can add, rotate and remove a camera from the CLI with verified result.

Security items: 1, 3, 4, 6, 7, 9 (Sensor Manager side), 13.

### 20.8 P5 – Analytics App integration and end-to-end

Deliverables: O10 decided (the Analytics App reads the files directly, or a launcher renders its configuration); the launcher if needed; the O1 adapter for the loitering-detection app; an Analytics App entry in `compose.yml` with read-only mounts; installer notes for the deployment-time items.

Tests (real ONVIF camera with credentials):

- Provision with the CLI → the Analytics App and SM both use the camera → an event produces a saved clip and a thumbnail.
- Remove the camera → both stop using it; no events dead-lettered as unknown camera.
- Measure camera RTSP session limits (SM + Analytics App).
- Check that event `start_ts` falls inside the clip window (camera NTP alignment).

Exit: M1 edge acceptance.

Security items: 10, 11 (installer documentation), 16.

### 20.9 P6 – Local Console provisioning API (after M1)

Threat model for the Console → provisioning boundary first, then `api.py`, authentication and authorisation per 16.8, and audit. Not planned in detail here.

### 20.10 Rules for every phase

- Small PRs, each with tests; ruff, mypy, Bandit and Gitleaks clean; SPDX headers on every new source file; no secrets in code, `.env` or images.
- Run the security review (`.github/skills/security-review/SKILL.md`) on every PR that touches credentials, input parsing, Dockerfiles, Compose or CI.
- When the code has to differ from this document, update the document in the same PR; record spike results and closed open items in section 14.
