# Dev Stack

The local Docker stack used for development, spikes and integration tests. It runs the broker,
Stream Manager and two simulated RTSP cameras. **Not for production.**

## Files

| File | Content |
|------|---------|
| `compose.yml` | Runtime services: `mqtt-broker`, `stream-manager` (later also the Event Clipper) |
| `compose.dev.yml` | Overlay: `rtsp-sim`, `rtsp-feed-open`, `rtsp-feed-auth`, local ports |
| `.env` | Image pins (from `.env.example`) |
| `secrets/` | Created by `make dev-secrets` |

## Start and stop

```bash
make env            # once; then set STREAM_MANAGER_IMAGE in .env to a pinned tag or digest
make dev-secrets    # once; safe to re-run, existing secrets are kept
make dev-up
make dev-ps
make dev-logs
make dev-down       # keeps the volumes (broker persistence, Stream Manager recordings)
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
credential design once an SM change or the relay exists.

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

Register a stream and watch it reach `buffering`:

```bash
curl --noproxy '*' -s -X POST http://127.0.0.1:8080/v1/streams \
  -H 'Content-Type: application/json' \
  -d '{"sensor_id":"cam-open","source_uri":"rtsp://rtsp-sim:8554/cam-open","buffer_length":30}'
curl --noproxy '*' -s http://127.0.0.1:8080/v1/streams
```

Clean up afterwards (`409` while a recording is open):

```bash
curl --noproxy '*' -s -X DELETE http://127.0.0.1:8080/v1/streams/<stream_id>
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
client.subscribe("streams/v1/+/status", qos=1)
client.loop_forever()
PY
```

## Troubleshooting

| Symptom | Cause and fix |
|---------|---------------|
| `set STREAM_MANAGER_IMAGE in .env` | `.env` missing or the image not pinned; see above |
| `curl` returns HTML or times out on `127.0.0.1` | Proxy in the environment; add `--noproxy '*'` |
| Broker exits at start | `secrets/mosquitto/passwd` missing or not owned by UID 1883; run `make dev-secrets` |
| Stream `failed` right after registration | Feeder not running yet, or the camera needs credentials (`cam-auth`). Delete and register again; Stream Manager does not reconnect failed streams (KI-8) |
| `409 history_unavailable` on `records/start` | The requested start minus pre-roll is not in the buffer yet or any more |
| Frame endpoint returns JSON | Send `Accept: image/jpeg` to get image bytes |
| Warning about group `vsaas-cred` | Create it once: `sudo groupadd --system vsaas-cred`, add your user, set `VSAAS_CRED_GID` in `.env`, re-run `make dev-secrets` |
