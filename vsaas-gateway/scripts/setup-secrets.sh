#!/usr/bin/env bash
# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

# Creates secrets/ for the gateway stack (edge LLD 13, 17). Existing secrets are kept.
# Secret values are never printed and never passed as command-line arguments.
#
#   secrets/mqtt/<user>          broker password per component, mode 0400, owned by its service UID
#   secrets/mosquitto/passwd     hashed broker password file, owned by the broker UID
#   secrets/cameras/             camera credential files, mode 0750, group vsaas-cred
#
# --dev also creates the simulated camera credential (secrets/cameras/cam-auth.json) and the
# RTSP simulator config (secrets/rtsp-sim/mediamtx.yml).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SECRETS="${ROOT}/secrets"
CRED_GROUP="vsaas-cred"
# <mqtt user>:<owner uid or "-" for the current user until the service exists>
MQTT_USERS="analytics-app:- event-clipper:10001 provisioner:10002 uplink-agent:-"

dev=false
case "${1:-}" in
  "") ;;
  --dev) dev=true ;;
  *)
    echo "usage: $0 [--dev]" >&2
    exit 2
    ;;
esac

# Read one key from .env without sourcing it.
env_value() {
  local key="$1"
  if [[ ! -f "${ROOT}/.env" ]]; then
    echo "missing ${ROOT}/.env (run make env)" >&2
    exit 1
  fi
  sed -n "s/^${key}=//p" "${ROOT}/.env" | tail -n 1
}

umask 077
mkdir -p "${SECRETS}/mqtt" "${SECRETS}/mosquitto" "${SECRETS}/cameras"
chmod 0700 "${SECRETS}" "${SECRETS}/mqtt" "${SECRETS}/mosquitto"

mosquitto_image="$(env_value MOSQUITTO_IMAGE)"
if [[ -z "${mosquitto_image}" ]]; then
  echo "MOSQUITTO_IMAGE is not set in .env" >&2
  exit 1
fi

# Runs as root in a throwaway container without network, because the files end up owned by
# service UIDs that the current user cannot read back.
# shellcheck disable=SC2016 # expanded by the container shell
mqtt_script='
set -eu
umask 077
plain=/mosquitto-secrets/passwd.plain
trap "rm -f $plain" EXIT
: > "$plain"
for entry in $MQTT_USERS; do
  user=${entry%%:*}
  owner=${entry#*:}
  file="/mqtt/$user"
  if [ ! -s "$file" ]; then
    head -c 24 /dev/urandom | base64 | tr -d "\n=" | tr "+/" "-_" > "$file"
  fi
  printf "%s:%s\n" "$user" "$(cat "$file")" >> "$plain"
  if [ "$owner" = "-" ]; then owner="$HOST_UID"; fi
  chown "$owner:$owner" "$file"
  chmod 0400 "$file"
done
mosquitto_passwd -U "$plain"
mv "$plain" /mosquitto-secrets/passwd
chown 1883:1883 /mosquitto-secrets/passwd
chmod 0400 /mosquitto-secrets/passwd
'
docker run --rm --network none --user 0 --security-opt no-new-privileges:true \
  -e MQTT_USERS="${MQTT_USERS}" -e HOST_UID="$(id -u)" \
  -v "${SECRETS}/mqtt:/mqtt" -v "${SECRETS}/mosquitto:/mosquitto-secrets" \
  --entrypoint sh "${mosquitto_image}" -c "${mqtt_script}"
echo "broker passwords: ${SECRETS}/mqtt, ${SECRETS}/mosquitto/passwd"

if [[ "${dev}" == true ]]; then
  python3 - "${SECRETS}" "${ROOT}/config/rtsp-sim/mediamtx.yml.tmpl" <<'PY'
import base64
import hashlib
import json
import os
import secrets
import sys
from pathlib import Path

secrets_dir, template = Path(sys.argv[1]), Path(sys.argv[2])

cred_file = secrets_dir / "cameras" / "cam-auth.json"
if cred_file.exists():
    credential = json.loads(cred_file.read_text())
else:
    credential = {"schema_version": 1, "username": "viewer", "password": secrets.token_urlsafe(24)}
    fd = os.open(cred_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as handle:
        json.dump(credential, handle, indent=2)
        handle.write("\n")
cred_file.chmod(0o640)

# MediaMTX accepts "sha256:" + base64(sha256(password)), so the plain password stays out of it.
digest = base64.b64encode(hashlib.sha256(credential["password"].encode()).digest()).decode()
config = (
    template.read_text()
    .replace("__VIEWER_USER__", credential["username"])
    .replace("__VIEWER_PASS_SHA256__", "sha256:" + digest)
)
out = secrets_dir / "rtsp-sim" / "mediamtx.yml"
out.parent.mkdir(mode=0o700, exist_ok=True)
tmp = out.with_name(out.name + ".tmp")
tmp.write_text(config)
tmp.chmod(0o644)  # read by the simulator's non-root user; holds only the password hash
tmp.replace(out)
PY
  echo "simulated camera credential: ${SECRETS}/cameras/cam-auth.json"
fi

if getent group "${CRED_GROUP}" >/dev/null; then
  chgrp -R "${CRED_GROUP}" "${SECRETS}/cameras"
  chmod 0750 "${SECRETS}/cameras"
else
  chmod 0700 "${SECRETS}/cameras"
  echo "warning: group ${CRED_GROUP} does not exist; create it (sudo groupadd --system" \
    "${CRED_GROUP}), add your user, set VSAAS_CRED_GID in .env and re-run" >&2
fi
