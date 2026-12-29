# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Event Clipper: keeps Stream Manager streams in line with the camera list (edge LLD 3-5)."""

# Component layout (edge LLD section 3, P1 decisions D1-D8 in section 20.4):
#
# services/event_clipper/
#   pyproject.toml            # deps: vsaas-contracts (workspace), httpx, paho-mqtt 2.x,
#                             # starlette + uvicorn (D1); settings use plain Pydantic (D2)
#   Dockerfile                # pinned base image, UID 10001, read-only at runtime (D5)
#   src/event_clipper/
#     main.py                 # wiring, task supervision, SIGTERM/SIGINT stop, SIGHUP re-read
#     settings.py             # environment variables (LLD 4.2), validated
#     cameras.py              # load + watch cameras.yaml, CIDR check, keep last good list
#     credentials.py          # read credential files, cred_version (uses vsaas_contracts)
#     sm_client.py            # Stream Manager streams API, SMError
#     store.py                # SQLite: schema migrations, streams table, publish_queue
#     reconcile.py            # pure function: desired vs actual -> actions
#     supervisor.py           # loop: list SM streams, run reconcile, apply actions
#     mqtt.py                 # paho client in its own thread, bridged to asyncio
#     publisher.py            # drains publish_queue (QoS 1, delete after PUBACK)
#     health.py               # /healthz, /readyz, health topic
#     logs.py                 # JSON log lines, uri_for_log() = host + path only
#   tests/
#     ec_testkit.py           # fakes (Stream Manager, MQTT link, clock) and file writers
#     test_*.py               # unit tests, no network
#     integration/            # against the running dev stack (make test-integration)
