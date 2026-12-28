# Scripts

| Script | Make target | Purpose |
|--------|-------------|---------|
| `setup-secrets.sh` | `make secrets`, `make dev-secrets` | Creates `secrets/` for the stack |

## setup-secrets.sh

```bash
./scripts/setup-secrets.sh          # runtime secrets
./scripts/setup-secrets.sh --dev    # plus the simulated camera credential and simulator config
```

Needs `.env` (for `MOSQUITTO_IMAGE`) and Docker. Existing secrets are kept, so re-running is safe.

| Creates | Details |
|---------|---------|
| `secrets/mqtt/<user>` | Random broker password per component (24 random bytes, URL-safe base64), mode 0400, owned by the service UID: `event-clipper` 10001, `provisioner` 10002; `analytics-app` and `uplink-agent` stay with the current user until their services exist |
| `secrets/mosquitto/passwd` | Hashed broker password file (`mosquitto_passwd -U`), owned by the broker UID 1883, mode 0400 |
| `secrets/cameras/` | Credential directory, mode 0750 with group `vsaas-cred` (0700 if the group does not exist) |
| `secrets/cameras/cam-auth.json` | `--dev` only: credential of the simulated camera, mode 0640 |
| `secrets/rtsp-sim/mediamtx.yml` | `--dev` only: simulator config with the password hash, mode 0644 |

How it protects the values:

- Nothing is printed except file paths; values are never passed as command-line arguments.
- Password generation, hashing and ownership changes run in a throwaway root container of the
  pinned Mosquitto image, without network, because the files end up owned by UIDs the current
  user cannot read back. Compose file secrets keep the host owner and mode, so this ownership is
  what lets each service read only its own password.
- The plain-text password list used for hashing is deleted on exit, also on errors.
- `umask 077` applies to everything the script creates.
- `.env` is read with `sed`, not sourced, so it cannot execute code.

Rotation is not automated yet. To rotate a broker password, delete its file (files owned by a
service UID need root, e.g. a throwaway container) and run the script again, then restart the
broker and the service.

The `vsaas-cred` group must be created once by an administrator:
`sudo groupadd --system vsaas-cred`, add the users that run the stack, set `VSAAS_CRED_GID` in
`.env`, and re-run the script.
