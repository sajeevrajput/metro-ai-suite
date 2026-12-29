# Event Clipper

The Event Clipper is the gateway service that owns all integration with Stream Manager (ADR-029).

> **Status: phase P1.** It keeps Stream Manager's camera streams in line with the camera list and
> reports each camera's stream state. Recording clips for analytics events (P2), thumbnails,
> retention and metrics (P3) are not implemented yet.
> Design: [edge_lld.md](../../edge_lld.md) sections 3–5, 8.4, 8.5, 9, 12, 17.

## What it does

1. Reads the camera list `cameras.yaml` and checks it for changes every 5 seconds.
2. For every enabled camera, makes sure Stream Manager has exactly one stream:
   - registers missing streams;
   - replaces failed streams, with a growing delay (2 s up to 60 s);
   - replaces streams whose address, buffer length or credential changed;
   - deletes the streams of disabled or removed cameras.
3. Publishes each camera's stream state on MQTT (`streams/v1/{camera_id}/status`, retained).
4. Publishes its own health (`health/v1/event-clipper`, retained) and serves `/healthz` and
   `/readyz`.

Streams of other Stream Manager users (sensor IDs that are not in the camera list) are left alone.

## Run it

The service runs as part of the gateway stack. For the dev stack:

```bash
make env dev-secrets   # once
make dev-cameras       # installs config/cameras/cameras.dev.yaml as cameras.yaml
make dev-up            # builds and starts everything
make dev-logs
```

Only the image: `make build`. The image runs as UID 10001 with a read-only root filesystem.

## Camera list

`config/cameras/cameras.yaml` (mounted read-only at `/etc/vsaas/cameras/`). Format and rules:
[edge_lld.md 4.1](../../edge_lld.md#41-camerasyaml-poc-later-rendered-from-the-device-twin).

```yaml
schema_version: 1
cameras:
  - camera_id: cam-lobby-01
    source_uri: rtsp://10.20.0.21:554/stream1
    buffer_length_sec: 30      # optional, default SM_BUFFER_LENGTH_SEC
    enabled: true              # optional
```

- **Change cameras:** edit a copy and replace the file in one step (`mv`); the service picks it up
  within 5 seconds. Send `SIGHUP` (`docker compose kill -s HUP event-clipper`) to check at once.
  From phase P4 the provisioning CLI writes this file.
- **Invalid file:** at start the service refuses to run (exit code 2). Later, an invalid file is
  ignored, the previous list stays active and health reports `cameras_reload_failed`.
- **Missing file:** the service starts without cameras and reports `cameras_file_missing`.
- **Never put credentials in a URI**; a `source_uri` with user info is rejected.

## Stream states

Published on `streams/v1/{camera_id}/status` (retained, QoS 1):

```json
{"schema_version": 1, "camera_id": "cam-open", "state": "buffering",
 "since": "2026-12-29T15:03:28.765Z", "reason": null}
```

| State | Meaning |
|-------|---------|
| `registering` | Stream registered, Stream Manager is connecting to the camera |
| `buffering` | Stream Manager holds a rolling buffer; recording is possible |
| `failed` | See `reason` below; the service keeps retrying where it makes sense |
| `disabled` | `enabled: false`; no stream in Stream Manager |

When a camera is removed from the list, the service publishes `disabled` and then clears the
retained message (empty payload).

| Reason (with `failed`) | Meaning | What to do |
|------------------------|---------|------------|
| `unreachable` | Stream Manager could not read the camera | Check the camera and network; the service retries automatically |
| `registration_failed` | Stream Manager refused the stream (for example not H.264/H.265, no capacity) | Check the camera's codec and Stream Manager capacity; retried with backoff |
| `credentials_missing` | The camera has a `credential_ref` but the file is missing or unreadable | Check `secrets/cameras/` and the `vsaas-cred` group |
| `credentials_unsupported` | The camera needs credentials, but Stream Manager accepts none (open item O15) | Use a camera without authentication until an SM change or the RTSP relay is available |

While Stream Manager itself is down, the last published states stay as they are and health
reports `sm_unreachable`.

## Health

| Interface | Content |
|-----------|---------|
| `GET /healthz` (127.0.0.1:8081 inside the container) | `200` when all internal loops run; used by the Docker health check |
| `GET /readyz` | `200` when the broker is connected, the database is writable, Stream Manager answered in the last 30 s and all loops run |
| `health/v1/event-clipper` (retained) | `online` or `degraded` with problem codes; `offline` (Last Will) when the service stops or dies |

Problem codes: `cameras_file_missing`, `cameras_reload_failed`, `sm_unreachable`,
`database_error`, `loop_stalled`.

## Configuration

Environment variables (all optional; defaults fit the Compose stack):

| Variable | Default | Meaning |
|----------|---------|---------|
| `MQTT_HOST` / `MQTT_PORT` | `mqtt-broker` / `1883` | Local broker |
| `MQTT_USERNAME` | `event-clipper` | Broker user |
| `MQTT_PASSWORD_FILE` | `/run/secrets/event_clipper_mqtt` | Broker password file (a Compose secret, never an environment value) |
| `SM_URL` | `http://stream-manager:8080/v1` | Stream Manager API; never used through a proxy |
| `CAMERAS_FILE` | `/etc/vsaas/cameras/cameras.yaml` | Camera list |
| `CAMERAS_WATCH_SEC` | `5` | Interval of the camera list check |
| `CAMERA_CREDENTIALS_DIR` | `/run/camera-credentials` | Camera credential files |
| `CAMERA_ALLOWED_CIDRS` | empty | Allowed camera networks, e.g. `10.20.0.0/24`; when set, camera hosts must be IP addresses. Set it in production |
| `SM_BUFFER_LENGTH_SEC` | `30` | Default rolling buffer per stream (5–300) |
| `STREAM_CHECK_OK_SEC` / `STREAM_CHECK_PENDING_SEC` | `10` / `2` | Check interval when all cameras are buffering / otherwise |
| `STATE_DB` | `/var/lib/event-clipper/state.db` | SQLite state (volume `clipper-state`) |
| `HEALTH_HOST` / `HEALTH_PORT` | `127.0.0.1` / `8081` | Health endpoints |
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` |

An invalid value stops the service at start with exit code 2 and names the variable.

## State and logs

- **State:** SQLite in the `clipper-state` volume: the stream registered per camera (Stream
  Manager does not report a stream's address), retry delays, and the outbox of MQTT messages.
  A status change and its message are saved together; messages wait there while the broker is
  down. Deleting the volume is safe: streams are registered again from the camera list.
- **Logs:** one JSON object per line on stdout, with `camera_id`, `stream_id`, `state`,
  `reason` fields. Camera URIs are logged as scheme, host, port and path only.

## Security

- Runs as UID 10001, read-only root filesystem, no Linux capabilities, `no-new-privileges`,
  internal network only, no published ports.
- Reads the camera list and credential files read-only; never writes them.
- Camera passwords are never stored, logged or published; only a 12-character hash of the
  credential file is kept to notice a password change.
- Stream Manager IDs are validated before they are used in URLs; SM error texts are truncated.

## Development

```bash
make lint test scan        # unit tests: no network, fake Stream Manager and broker
make test-integration      # against the running dev stack (make dev-cameras dev-up first)
```

| Module | Role |
|--------|------|
| `main.py` | Wiring, signals (SIGTERM / SIGINT stop, SIGHUP re-reads the camera list) |
| `settings.py` | Environment variables |
| `cameras.py` | Camera list loading and watching |
| `credentials.py` | Credential file checks (`cred_version`) |
| `sm_client.py` | Stream Manager streams API |
| `reconcile.py` | Reconcile rules as pure functions |
| `supervisor.py` | Reconcile loop: SM calls, state commits |
| `store.py` | SQLite: streams table and outbox |
| `mqtt.py` | paho-mqtt client in its own thread, bridged to asyncio |
| `publisher.py` | Outbox publisher (QoS 1, delete after PUBACK) |
| `health.py` | Health state, HTTP endpoints, health topic |
| `logs.py` | JSON logging |
