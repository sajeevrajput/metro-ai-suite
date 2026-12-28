# Configuration

Static configuration files that are committed. Generated or site-specific files go to
`secrets/` or are gitignored.

| Path | Used by | Content |
|------|---------|---------|
| `mosquitto/mosquitto.conf` | `mqtt-broker` | Persistence, single listener on 1883, no anonymous access, password file and ACL locations, 64 KiB packet limit |
| `mosquitto/acl` | `mqtt-broker` | Topic permissions per component ([edge_lld.md 8.6](../edge_lld.md#86-broker-acl-mosquitto)) |
| `cameras/cameras.example.yaml` | Reference and tests | Example camera list ([edge_lld.md 4.1](../edge_lld.md#41-camerasyaml-poc-later-rendered-from-the-device-twin)) |
| `rtsp-sim/mediamtx.yml.tmpl` | `make dev-secrets` | Template of the RTSP simulator config (dev stack only) |

## Broker

- The password file is not here: `make secrets` writes the hashed file to
  `secrets/mosquitto/passwd`, which Compose mounts at `/mosquitto/secrets/passwd`.
- Keep `acl` and [edge_lld.md section 8.6](../edge_lld.md#86-broker-acl-mosquitto) identical.
  Adding a component means a new user in the ACL, a new entry in `MQTT_USERS` in
  `scripts/setup-secrets.sh`, and a new Compose secret.
- A publish that the ACL refuses is answered with "Not authorized" on QoS 1.

## Camera list

- The real file is `cameras/cameras.yaml`. It is written only by the provisioning component and
  is gitignored; the example is for reference and tests.
- The `cameras/` directory (not the file) is mounted into the services, so replacing the file by
  rename is visible inside the containers.
- No credentials in this file: `source_uri` must not contain user info; `credential_ref` names
  the credential file in `secrets/cameras/`.

## RTSP simulator

`make dev-secrets` renders `rtsp-sim/mediamtx.yml.tmpl` into `secrets/rtsp-sim/mediamtx.yml`,
replacing the viewer user and the SHA-256 hash of the simulated camera password. The feeders
publish without credentials; `cam-open` is readable by anyone, `cam-auth` only with the viewer
credential. See [docs/dev-stack.md](../docs/dev-stack.md).
