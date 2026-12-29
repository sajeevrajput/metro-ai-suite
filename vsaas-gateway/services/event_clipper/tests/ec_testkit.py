# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Test helpers for the Event Clipper (fakes and file writers)."""

import asyncio
import json
from collections.abc import Mapping
from pathlib import Path

from event_clipper.mqtt import PublishError
from event_clipper.sm_client import SMError, SMStream

CANARY = "canary-Cam-Pw-4417"


class Clock:
    def __init__(self, start_ms: int = 1_800_000_000_000) -> None:
        self.now = start_ms

    def __call__(self) -> int:
        return self.now

    def advance(self, ms: int) -> None:
        self.now += ms


class FakeSM:
    """In-memory stand-in for StreamManagerClient."""

    def __init__(self) -> None:
        self.streams: dict[str, SMStream] = {}
        self.down = False
        self.create_error: SMError | None = None
        self.new_state = "connecting"
        self.calls: list[tuple[str, ...]] = []
        self._next = 0

    def set_state(self, sensor_id: str, state: str) -> None:
        for stream_id, stream in list(self.streams.items()):
            if stream.sensor_id == sensor_id:
                self.streams[stream_id] = stream.model_copy(update={"state": state})

    def add(self, sensor_id: str, state: str = "buffering") -> str:
        self._next += 1
        stream_id = f"str-{self._next}"
        self.streams[stream_id] = SMStream(stream_id=stream_id, sensor_id=sensor_id, state=state)
        return stream_id

    async def list_streams(self) -> list[SMStream]:
        if self.down:
            raise SMError(None, "unreachable", "ConnectError")
        return list(self.streams.values())

    async def create_stream(self, sensor_id: str, source_uri: str, buffer_length: int) -> SMStream:
        self.calls.append(("create", sensor_id, source_uri, str(buffer_length)))
        if self.create_error is not None:
            raise self.create_error
        stream_id = self.add(sensor_id, self.new_state)
        return self.streams[stream_id]

    async def delete_stream(self, stream_id: str) -> None:
        self.calls.append(("delete", stream_id))
        self.streams.pop(stream_id, None)


class FakeLink:
    def __init__(self) -> None:
        self._connected = asyncio.Event()
        self._connected.set()
        self.published: list[tuple[str, bytes, bool]] = []
        self.fail_next = 0

    @property
    def connected(self) -> asyncio.Event:
        return self._connected

    async def publish(self, topic: str, payload: bytes, retain: bool) -> None:
        if self.fail_next:
            self.fail_next -= 1
            raise PublishError("not authorized")
        self.published.append((topic, payload, retain))


def write_cameras(path: Path, *cameras: Mapping[str, object]) -> None:
    lines = ["schema_version: 1", "cameras:" if cameras else "cameras: []"]
    for camera in cameras:
        lines.append(f"  - camera_id: {camera['camera_id']}")
        lines += [f"    {key}: {value}" for key, value in camera.items() if key != "camera_id"]
    tmp = path.with_suffix(".tmp")
    tmp.write_text("\n".join(lines) + "\n")
    tmp.replace(path)


def write_credential(directory: Path, ref: str, password: str = CANARY) -> None:
    document = {"schema_version": 1, "username": "viewer", "password": password}
    (directory / f"{ref}.json").write_text(json.dumps(document))
