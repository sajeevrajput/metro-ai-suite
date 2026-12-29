# Dev Stack

The local Docker stack used for development, spikes and integration tests. It runs the broker,
Stream Manager, the Event Clipper and two simulated RTSP cameras. **Not for production.**

## Files

| File | Content |
|------|---------|
| `compose.yml` | Runtime services: `mqtt-broker`, `stream-manager`, `event-clipper` |
| `compose.dev.yml` | Overlay: `rtsp-sim`, `rtsp-feed-open`, `rtsp-feed-auth`, local ports |
| `.env` | Image pins (from `.env.example`) |
| `secrets/` | Created by `make dev-secrets` |
| `config/cameras/cameras.yaml` | Camera list read by the Event Clipper; `make dev-cameras` installs the simulated cameras |

## Start and stop

```bash
make env            # once; then set STREAM_MANAGER_IMAGE in .env to a pinned tag or digest
make dev-secrets    # once; safe to re-run, existing secrets are kept
make dev-cameras    # once; camera list with cam-open and cam-auth
make dev-up         # builds the Event Clipper image and starts everything
make dev-ps
make dev-logs
make test-integration
make dev-down       # keeps the volumes (broker persistence, recordings, Event Clipper state)
```

To also delete the volumes (all recordings in the dev Stream Manager are lost):
`docker compose --env-file .env -f compose.yml -f compose.dev.yml down -v`.

If only `intel/stream-manager:latest` exists locally, pin it by digest:

```bash
docker inspect intel/stream-manager:latest --format '{{index .RepoDigests 0}}'
```

## Services

| Service | Image (from `.env`) | Networks | Host port | Notes |
|---------|---------------------|----------|-----------|-------|
| `mqtt-broker` | `MOSQUITTO_IMAGE` | `edge-internal`, `dev-host` | `127.0.0.1:1883` | Runs as UID 1883; no anonymous access; ACL in `config/mosquitto/acl` |
| `stream-manager` | `STREAM_MANAGER_IMAGE` | `edge-internal`, `camera-net` | `127.0.0.1:8080` | API at `/v1`, OpenAPI at `/docs/v1/doc.json` (YAML) |
| `rtsp-sim` | `MEDIAMTX_IMAGE` | `camera-net` | none | RTSP server, config from `secrets/rtsp-sim/mediamtx.yml` |
| `rtsp-feed-open` / `rtsp-feed-auth` | `FFMPEG_IMAGE` | `camera-net` | none | Test pattern 1280x720, 25 fps, H.264, keyframe every second |
| `event-clipper` | built (`vsaas/event-clipper:${VSAAS_TAG}`) | `edge-internal` | none | Runs as UID 10001; health on 127.0.0.1:8081 inside the container; [README](../services/event_clipper/README.md) |

All services run read-only, without Linux capabilities, with `no-new-privileges` and as non-root.

Networks: `edge-internal` has no external access (`internal: true`); `camera-net` stands for the
camera VLAN; `dev-host` exists only so the broker port can be published in the dev stack.
Ports are bound to `127.0.0.1` only.

## Simulated cameras

| Camera | URI (from inside the stack) | Credentials |
|--------|-----------------------------|-------------|
| `cam-open` | `rtsp://rtsp-sim:8554/cam-open` | none |
| `cam-auth` | `rtsp://rtsp-sim:8554/cam-auth` | `secrets/cameras/cam-auth.json` |

Stream Manager RC-1-2026.03 cannot use `cam-auth`: it rejects URIs with credentials and has no
credential fields (edge LLD 2.1, open item O15). `cam-auth` stays in the stack to test the
credential design once an SM change or the relay exists. The Event Clipper reports it as
`failed` with reason `credentials_unsupported`, or `credentials_missing` when it cannot read
`secrets/cameras/` (the `vsaas-cred` group does not exist on the host).

Expected state after `make dev-up` (retained on `streams/v1/+/status`): `cam-open` is
`buffering` within a few seconds, `cam-auth` is `failed`.

Each camera has its own ffmpeg process: a stall in a shared process would make Stream Manager
reject the streams (it rejects timestamp jumps).

## Secrets

Created by `make dev-secrets` ([scripts/README.md](../scripts/README.md)). No value is ever printed.

| Path | Owner | Mode | Used by |
|------|-------|------|---------|
| `secrets/mqtt/analytics-app` | current user | 0400 | Analytics App (later); dev tests |
| `secrets/mqtt/event-clipper` | 10001 | 0400 | Event Clipper |
| `secrets/mqtt/provisioner` | 10002 | 0400 | Provisioning CLI |
| `secrets/mqtt/uplink-agent` | current user | 0400 | Uplink Agent (later); dev tests |
| `secrets/mosquitto/passwd` | 1883 | 0400 | Broker (hashed) |
| `secrets/cameras/cam-auth.json` | current user, group `vsaas-cred` | 0640 | Simulated camera credential |
| `secrets/rtsp-sim/mediamtx.yml` | current user | 0644 | Simulator config (password hash only) |

Files owned by service UIDs cannot be read by your user; that is intended.

## Manual checks

The host may have a proxy configured; always bypass it for `127.0.0.1`.

The Event Clipper owns the streams of the cameras in `cameras.yaml`: change the camera list
instead of calling Stream Manager for those cameras, or the clipper will undo the change.
List what Stream Manager holds:

```bash
curl --noproxy '*' -s http://127.0.0.1:8080/v1/streams
```

For manual Stream Manager experiments use a sensor ID that is not in the camera list (for
example `manual-test`); the clipper leaves such streams alone. Clean up afterwards (`409` while a
recording is open):

```bash
curl --noproxy '*' -s -X POST http://127.0.0.1:8080/v1/streams \
  -H 'Content-Type: application/json' \
  -d '{"sensor_id":"manual-test","source_uri":"rtsp://rtsp-sim:8554/cam-open","buffer_length":30}'
curl --noproxy '*' -s -X DELETE http://127.0.0.1:8080/v1/streams/<stream_id>
```

Event Clipper health from inside its container:

```bash
docker compose --env-file .env -f compose.yml -f compose.dev.yml exec event-clipper \
  python -c "import urllib.request as u; print(u.urlopen('http://127.0.0.1:8081/readyz').read())"
```

MQTT check with the `uplink-agent` user. The password is read from the file in the process, so it
does not appear on a command line:

```bash
uv run --no-project --with 'paho-mqtt>=2.1,<3' python - <<'PY'
import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion

client = mqtt.Client(CallbackAPIVersion.VERSION2, client_id="dev-check", protocol=mqtt.MQTTv5)
client.username_pw_set("uplink-agent", open("secrets/mqtt/uplink-agent").read())
client.on_message = lambda c, u, m: print(m.topic, m.payload[:200])
client.connect("127.0.0.1", 1883)
client.subscribe([("streams/v1/+/status", 1), ("health/v1/#", 1)])
client.loop_forever()
PY
```

## Troubleshooting

| Symptom | Cause and fix |
|---------|---------------|
| `set STREAM_MANAGER_IMAGE in .env` | `.env` missing or the image not pinned; see above |
| `curl` returns HTML or times out on `127.0.0.1` | Proxy in the environment; add `--noproxy '*'` |
| Broker exits at start | `secrets/mosquitto/passwd` missing or not owned by UID 1883; run `make dev-secrets` |
| Stream `failed` right after registration | Feeder not running yet, or the camera needs credentials (`cam-auth`). The Event Clipper replaces failed streams with a growing delay (2 s up to 60 s); Stream Manager itself does not reconnect them (KI-8) |
| `event-clipper` exits with code 2 | Invalid environment variable or invalid `cameras.yaml`; the log line names the problem |
| `cam-auth` reports `credentials_missing` | The clipper cannot read `secrets/cameras/` because the `vsaas-cred` group is missing; see the last row |
| Status messages arrive late after a broker restart | The MQTT client reconnects with a growing delay (up to 30 s); queued messages are sent after the reconnect |
| `409 history_unavailable` on `records/start` | The requested start minus pre-roll is not in the buffer yet or any more |
| Frame endpoint returns JSON | Send `Accept: image/jpeg` to get image bytes |
| Warning about group `vsaas-cred` | Create it once: `sudo groupadd --system vsaas-cred`, add your user, set `VSAAS_CRED_GID` in `.env`, re-run `make dev-secrets` |
