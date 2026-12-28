# VSaaS Gateway – Edge

Services that run on the VSaaS gateway at the customer site. They take events from the
Analytics App, keep the matching video as clips in Stream Manager, make thumbnails, and (later)
send events and clips to the cloud.

The architecture is in [vsaas_gateway.md](vsaas_gateway.md); the edge low-level design and the
implementation plan are in [edge_lld.md](edge_lld.md).

> **Status:** phase P0 (foundations) is done: tooling, shared contracts, dev stack and spikes.
> The Event Clipper (P1–P3) and the provisioning CLI (P4) are not implemented yet.
> See [edge_lld.md section 20](edge_lld.md#20-implementation-plan).

## Components

| Component | Role | Status |
|-----------|------|--------|
| [vsaas_contracts](libs/vsaas_contracts/README.md) | Validated models for the MQTT messages, the camera list and the camera credential files; JSON Schemas | Done (P0) |
| MQTT broker (Mosquitto) | Local message bus between the edge components; per-component users and topic ACL | Configured (P0) |
| Stream Manager | Rolling buffer per camera, recordings, clips and frames (external image) | Integrated in the dev stack (P0) |
| Event Clipper | Registers camera streams, records one clip per event, writes thumbnails | Planned (P1–P3) |
| Provisioning CLI | Discovers cameras with Sensor Manager, writes the camera list and credentials | Planned (P4) |
| Analytics App | Detects events and publishes them over MQTT (external) | Integration planned (P5) |

## Layout

```
vsaas-gateway/
  README.md                 # this file
  edge_lld.md               # edge low-level design and implementation plan
  vsaas_gateway.md          # architecture (parent document)
  docs/                     # development guide, dev stack guide, ADRs
  libs/vsaas_contracts/     # shared contracts library
  config/                   # broker, camera list example, RTSP simulator template
  scripts/                  # setup scripts (secrets)
  compose.yml               # runtime stack
  compose.dev.yml           # dev overlay: simulated cameras, local ports
  Makefile                  # all commands: make help
  pyproject.toml, uv.lock   # Python workspace and lock file
```

Generated and local-only (gitignored): `.env`, `secrets/`, `config/cameras/cameras.yaml`, `.venv/`.

## Quick start

Prerequisites: Linux, Docker Engine with Compose v2, Python 3.12, GNU Make,
[uv](docs/development.md#install-uv), and a local Stream Manager image.

```bash
make env            # creates .env; then pin STREAM_MANAGER_IMAGE in .env
make sync           # Python environment from uv.lock
make lint test scan # checks
make dev-secrets    # broker passwords, simulated camera credential (values are never printed)
make dev-up         # broker, Stream Manager, simulated cameras
make dev-down
```

Details: [docs/development.md](docs/development.md) and [docs/dev-stack.md](docs/dev-stack.md).

## Make targets

| Target | Purpose |
|--------|---------|
| `make help` | List the targets |
| `make sync` / `make lock` | Install from `uv.lock` / re-resolve after a dependency change |
| `make lint` / `make format` | Ruff and mypy / apply Ruff fixes and formatting |
| `make test` | Unit and contract tests |
| `make scan` | Bandit security scan |
| `make schemas` / `make check-schemas` | Regenerate / verify the JSON Schemas |
| `make env` | Create `.env` from `.env.example` |
| `make secrets` / `make dev-secrets` | Create `secrets/` for the runtime / dev stack |
| `make dev-up` / `make dev-down` / `make dev-ps` / `make dev-logs` | Manage the dev stack |

## Security

- Secrets live only in `secrets/` (created by `make secrets`), never in `.env`, images, logs or git.
- Camera URIs never contain credentials; camera passwords are kept in per-camera files (edge LLD 17).
- Containers run read-only, without Linux capabilities and as non-root users; Stream Manager and
  the broker are not published outside the host in the dev stack, and not at all in production.
- The security checklist for development is in [edge_lld.md section 18](edge_lld.md#18-security-checklist-sdle).

## Documentation

See [docs/README.md](docs/README.md).

## License

Apache-2.0. Copyright (C) 2026 Intel Corporation.
