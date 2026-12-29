# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Integration tests against the running dev stack.

Prerequisites: make dev-secrets dev-cameras dev-up. Run with make test-integration.
The tests change config/cameras/cameras.yaml and restore it afterwards.
"""

import json
import shutil
import subprocess  # nosec B404 - fixed docker compose commands, no shell
import threading
import time
import urllib.request
from collections.abc import Callable, Iterator
from pathlib import Path

import paho.mqtt.client as mqtt
import pytest
from paho.mqtt.enums import CallbackAPIVersion

pytestmark = pytest.mark.integration

ROOT = Path(__file__).parents[4]
CAMERAS = ROOT / "config" / "cameras" / "cameras.yaml"
DEV_CAMERAS = ROOT / "config" / "cameras" / "cameras.dev.yaml"
SM_URL = "http://127.0.0.1:8080/v1"
TIMEOUT_SEC = 60.0


class Statuses:
    """Collects retained and live messages on the status and health topics."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.messages: list[tuple[str, bytes]] = []

    def on_message(self, _c: mqtt.Client, _u: object, message: mqtt.MQTTMessage) -> None:
        with self.lock:
            self.messages.append((message.topic, bytes(message.payload)))

    def latest(self, topic: str) -> bytes | None:
        with self.lock:
            for seen, payload in reversed(self.messages):
                if seen == topic:
                    return payload
        return None

    def wait(
        self, topic: str, check: Callable[[bytes], bool], timeout: float = TIMEOUT_SEC
    ) -> bytes:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            payload = self.latest(topic)
            if payload is not None and check(payload):
                return payload
            time.sleep(0.5)
        raise AssertionError(f"{topic}: no matching message, last {self.latest(topic)!r}")


def state_is(*states: str) -> Callable[[bytes], bool]:
    return lambda payload: bool(payload) and json.loads(payload)["state"] in states


def compose(*args: str) -> None:
    command = [
        "docker",
        "compose",
        "--env-file",
        ".env",
        "-f",
        "compose.yml",
        "-f",
        "compose.dev.yml",
        *args,
    ]
    subprocess.run(command, cwd=ROOT, check=True, capture_output=True)  # noqa: S603 # nosec B603


def sm_streams() -> list[dict[str, object]]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(f"{SM_URL}/streams", timeout=5) as response:  # nosec B310 - fixed local URL
        return list(json.load(response)["items"])


def write_cameras(text: str) -> None:
    tmp = CAMERAS.with_name(".cameras.yaml.test")
    tmp.write_text(text)
    tmp.replace(CAMERAS)


@pytest.fixture(scope="module")
def statuses() -> Iterator[Statuses]:
    password_file = ROOT / "secrets" / "mqtt" / "uplink-agent"
    if not password_file.is_file():
        pytest.skip("dev secrets missing: run make dev-secrets")
    collected = Statuses()
    client = mqtt.Client(
        CallbackAPIVersion.VERSION2, client_id="it-event-clipper", protocol=mqtt.MQTTv5
    )
    client.username_pw_set("uplink-agent", password_file.read_text())
    client.on_message = collected.on_message
    try:
        client.connect("127.0.0.1", 1883)
    except OSError:
        pytest.skip("dev stack not running: run make dev-up")
    client.subscribe([("streams/v1/+/status", 1), ("health/v1/#", 1)])
    client.loop_start()
    yield collected
    client.loop_stop()
    client.disconnect()


@pytest.fixture
def camera_list() -> Iterator[None]:
    original = CAMERAS.read_text() if CAMERAS.exists() else None
    shutil.copyfile(DEV_CAMERAS, CAMERAS.with_name(".cameras.yaml.test"))
    CAMERAS.with_name(".cameras.yaml.test").replace(CAMERAS)
    yield
    if original is None:
        CAMERAS.unlink(missing_ok=True)
    else:
        write_cameras(original)


def test_dev_cameras_reach_their_states(statuses: Statuses, camera_list: None) -> None:
    statuses.wait("streams/v1/cam-open/status", state_is("buffering"))
    payload = statuses.wait("streams/v1/cam-auth/status", state_is("failed"))
    assert json.loads(payload)["reason"] in ("credentials_missing", "credentials_unsupported")
    health = statuses.wait("health/v1/event-clipper", lambda p: b"online" in p)
    assert json.loads(health)["problems"] == []
    assert {s["sensor_id"] for s in sm_streams()} >= {"cam-open"}


def test_disable_and_enable(statuses: Statuses, camera_list: None) -> None:
    statuses.wait("streams/v1/cam-open/status", state_is("buffering"))
    text = DEV_CAMERAS.read_text()
    write_cameras(
        text.replace(
            "    source_uri: rtsp://rtsp-sim:8554/cam-open",
            "    source_uri: rtsp://rtsp-sim:8554/cam-open\n    enabled: false",
        )
    )
    statuses.wait("streams/v1/cam-open/status", state_is("disabled"))
    assert "cam-open" not in {s["sensor_id"] for s in sm_streams()}

    write_cameras(text)
    statuses.wait("streams/v1/cam-open/status", state_is("buffering"))


def test_remove_clears_retained_status(statuses: Statuses, camera_list: None) -> None:
    statuses.wait("streams/v1/cam-open/status", state_is("buffering"))
    text = DEV_CAMERAS.read_text()
    without_open = text.replace(
        "  - camera_id: cam-open\n    source_uri: rtsp://rtsp-sim:8554/cam-open\n", ""
    )
    write_cameras(without_open)
    statuses.wait("streams/v1/cam-open/status", lambda payload: payload == b"")
    assert "cam-open" not in {s["sensor_id"] for s in sm_streams()}

    write_cameras(text)
    statuses.wait("streams/v1/cam-open/status", state_is("buffering"))


def test_source_outage_recovers(statuses: Statuses, camera_list: None) -> None:
    statuses.wait("streams/v1/cam-open/status", state_is("buffering"))
    compose("stop", "rtsp-feed-open")
    try:
        payload = statuses.wait("streams/v1/cam-open/status", state_is("failed"))
        assert json.loads(payload)["reason"] == "unreachable"
    finally:
        compose("start", "rtsp-feed-open")
    statuses.wait("streams/v1/cam-open/status", state_is("buffering"), timeout=120)


def test_invalid_camera_list_is_rejected(statuses: Statuses, camera_list: None) -> None:
    statuses.wait("streams/v1/cam-open/status", state_is("buffering"))
    write_cameras("schema_version: 1\ncameras:\n  - camera_id: bad/id\n")
    statuses.wait("health/v1/event-clipper", lambda p: b"cameras_reload_failed" in p)
    time.sleep(3)
    latest = statuses.latest("streams/v1/cam-open/status") or b"{}"
    assert json.loads(latest)["state"] == "buffering"
