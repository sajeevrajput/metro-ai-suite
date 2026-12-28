# vsaas_contracts

Shared contracts of the VSaaS Gateway edge services: Pydantic models, parsers and helpers for every
MQTT message, the camera list `cameras.yaml` and the camera credential files, plus JSON Schemas
exported from the models. The design is in [edge_lld.md](../../edge_lld.md) sections 4, 8 and 17.

Every edge service validates its inputs with this package, so all services enforce the same rules.

## Modules

| Module | Contract | Main API |
|--------|----------|----------|
| `events` | Analytics events on `analytics/v1/{camera_id}/events` (`start`, `end`, `instant`) | `parse_analytics_event(bytes)`, `EventStart`, `EventEnd`, `EventInstant` |
| `clips` | Clip status on `clips/v1/{camera_id}/status` | `ClipStatus` |
| `thumbnails` | Thumbnail ready on `thumbnails/v1/{camera_id}` | `ThumbnailReady`, `thumbnail_filename(event_id)` |
| `streams` | Stream status on `streams/v1/{camera_id}/status` (retained) | `StreamStatus`, `parse_stream_status(bytes)` (empty payload = cleared, returns `None`) |
| `health` | Health on `health/v1/{component}` | `Health` |
| `cameras` | `cameras.yaml` | `parse_cameras_file(bytes)`, `dump_cameras_file(CamerasFile)`, `CameraConfig` |
| `credentials` | `{credential_ref}.json` | `read_credential_file(dir, ref)`, `credential_version(bytes)`, `dump_credential(CameraCredential)` |
| `topics` | Topic names and subscription filters | `analytics_events_topic(camera_id)`, ..., `camera_id_from_topic(topic)` |
| `common` | Shared field types and validators | `ContractError`, `validate_camera_id`, `validate_event_id`, `parse_cidrs`, `host_allowed`, `format_utc` |
| `schema` | JSON Schema export | `python -m vsaas_contracts.schema [--check] <dir>` |

## Usage

```python
from vsaas_contracts import ContractError, parse_analytics_event, read_credential_file
from vsaas_contracts.topics import camera_id_from_topic

try:
    event = parse_analytics_event(message.payload)
except ContractError as exc:
    dead_letter(message.topic, reason=str(exc))  # the message holds no input values
else:
    if event.camera_id != camera_id_from_topic(message.topic):
        dead_letter(message.topic, reason="camera_id does not match the topic")

credential, cred_version = read_credential_file(Path("/run/camera-credentials"), "cam-lobby-01")
credential.password.get_secret_value()  # only where the password is actually sent
```

Outgoing messages are built from the models and serialised with `model_dump_json()`; timestamps
come out as `YYYY-MM-DDTHH:MM:SS.mmmZ`.

## Rules enforced

| Item | Rule |
|------|------|
| `camera_id`, `credential_ref` | `^[A-Za-z0-9_-]{1,64}$` (cannot inject `/`, `+`, `#` or `..`) |
| `event_id` | ULID (Crockford base32, 26 characters) or UUID |
| Timestamps | Timezone-aware UTC; other offsets and naive times are rejected |
| `source_uri` | `rtsp` or `rtsps`, a host, no user info, no fragment, no spaces or control characters, at most 2048 characters |
| Camera host allowlist | `host_allowed(uri, parse_cidrs(...))`; with a list set, host names are rejected (not resolved) |
| `recording_id` | Stream Manager pattern `^[A-Za-z0-9_-][A-Za-z0-9._:-]{0,127}$` |
| Thumbnail file name | Exactly `{event_id}.jpg` |
| Sizes | Event payload 16 KiB, stream status 4 KiB, `cameras.yaml` 1 MiB and 256 cameras, credential file 4 KiB |
| Unknown fields | Rejected everywhere (`extra="forbid"`); models are immutable |

## Security properties

- Errors never contain input values: models use `hide_input_in_errors`, and the parsers raise
  `ContractError` built from field locations and messages only, without the original exception chain.
- `CameraCredential.password` is a `SecretStr`: it is masked in `repr`, `str` and `model_dump_json`.
  Only `dump_credential` writes the real value, for the provisioning writer.
- `read_credential_file` opens with `O_NOFOLLOW`, accepts regular files only, limits the size, and
  separates I/O problems (`CredentialFileError`) from invalid content (`ContractError`).
- `cameras.yaml` is parsed with `yaml.safe_load` (no Python object tags).

## JSON Schemas

`schemas/*.schema.json` (draft 2020-12) are generated from the models for consumers outside
Python. After changing a model, run `make schemas` and commit the files; a test and
`make check-schemas` fail when they are out of date.

## Tests

```bash
make test        # from vsaas-gateway/
```

The tests cover valid samples from the design documents, every rejection rule, size limits, path
traversal and symlinks for credential files, and canary checks that passwords and rejected values
never appear in errors or serialised output.
