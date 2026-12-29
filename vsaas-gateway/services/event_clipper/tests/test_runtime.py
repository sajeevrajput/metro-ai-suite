# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import json
import logging
import sqlite3
from pathlib import Path

import pytest
from ec_testkit import CANARY, Clock, FakeLink, FakeSM, write_cameras, write_credential
from starlette.testclient import TestClient

from event_clipper.cameras import CameraWatcher
from event_clipper.health import HealthState, create_app
from event_clipper.publisher import OutboxPublisher
from event_clipper.sm_client import SMError
from event_clipper.store import OutboxMessage, Store, StreamRow
from event_clipper.supervisor import Supervisor
from vsaas_contracts import parse_stream_status

NOW = 1_800_000_000_000


def stored_row(camera_id: str = "cam-1", state: str = "buffering") -> StreamRow:
    return StreamRow(camera_id, "str-1", "rtsp://10.0.0.1/s", None, 30, state, None, NOW)  # type: ignore[arg-type]


# Store


async def test_store_migrates_once(tmp_path: Path, clock: Clock) -> None:
    for _ in range(2):
        store = Store(tmp_path / "state.db", clock)
        await store.open()
        await store.close()
    with sqlite3.connect(tmp_path / "state.db") as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


async def test_commit_is_atomic(store: Store) -> None:
    message = OutboxMessage("streams/v1/cam-1/status", "{}", retain=True)
    await store.commit([stored_row()], [], [message])
    assert list(await store.load_streams()) == ["cam-1"]
    assert store.messages_added.is_set()

    broken = stored_row("cam-2", state="bogus")
    with pytest.raises(sqlite3.IntegrityError):
        await store.commit([broken], ["cam-1"], [message])
    assert list(await store.load_streams()) == ["cam-1"]
    assert await store.queue_depth() == 1


async def test_queue_order_and_delete(store: Store) -> None:
    messages = [OutboxMessage(f"t/{i}", str(i), retain=False) for i in range(3)]
    await store.commit([], [], messages)
    pending = await store.pending_messages(10)
    assert [m.payload for m in pending] == ["0", "1", "2"]
    await store.delete_message(pending[0].id)
    assert await store.queue_depth() == 2
    await store.ping()


# Publisher


async def test_publisher_keeps_order_and_deletes_after_ack(store: Store, link: FakeLink) -> None:
    await store.commit([], [], [OutboxMessage("t/a", "1", True), OutboxMessage("t/a", "", True)])
    link.fail_next = 1
    publisher = OutboxPublisher(store, link)
    assert await publisher.drain_once() is False
    assert await store.queue_depth() == 2
    assert await publisher.drain_once() is True
    assert link.published == [("t/a", b"1", True), ("t/a", b"", True)]
    assert await store.queue_depth() == 0


# Supervisor


def make_supervisor(tmp_path: Path, sm: FakeSM, store: Store, clock: Clock) -> Supervisor:
    watcher = CameraWatcher(tmp_path / "cameras.yaml", ())
    watcher.load_initial()
    return Supervisor(
        watcher=watcher,
        sm=sm,  # type: ignore[arg-type]
        store=store,
        health=HealthState(["supervisor"]),
        credentials_dir=tmp_path,
        default_buffer_sec=30,
        ok_interval_sec=10,
        pending_interval_sec=2,
        clock_ms=clock,
    )


async def statuses(store: Store) -> list[tuple[str, str | None]]:
    result: list[tuple[str, str | None]] = []
    for message in await store.pending_messages(100):
        status = parse_stream_status(message.payload.encode())
        result.append((message.topic, status.state if status else None))
    return result


async def test_supervisor_lifecycle(tmp_path: Path, sm: FakeSM, store: Store, clock: Clock) -> None:
    write_cameras(tmp_path / "cameras.yaml", {"camera_id": "cam-1", "source_uri": "rtsp://h/s"})
    supervisor = make_supervisor(tmp_path, sm, store, clock)

    assert await supervisor.run_once() is False
    assert sm.calls == [("create", "cam-1", "rtsp://h/s", "30")]
    sm.set_state("cam-1", "buffering")
    clock.advance(2000)
    assert await supervisor.run_once() is True
    assert await statuses(store) == [
        ("streams/v1/cam-1/status", "registering"),
        ("streams/v1/cam-1/status", "buffering"),
    ]

    write_cameras(tmp_path / "cameras.yaml")
    supervisor._watcher.check()
    await supervisor.run_once()
    await supervisor.run_once()
    assert sm.streams == {}
    assert (await statuses(store))[-2:] == [
        ("streams/v1/cam-1/status", "disabled"),
        ("streams/v1/cam-1/status", None),
    ]
    assert await store.load_streams() == {}


async def test_supervisor_keeps_state_while_sm_down(
    tmp_path: Path, sm: FakeSM, store: Store, clock: Clock
) -> None:
    write_cameras(tmp_path / "cameras.yaml", {"camera_id": "cam-1", "source_uri": "rtsp://h/s"})
    supervisor = make_supervisor(tmp_path, sm, store, clock)
    await supervisor.run_once()
    depth = await store.queue_depth()
    sm.down = True
    assert await supervisor.run_once() is False
    assert await store.queue_depth() == depth


async def test_registration_refused(tmp_path: Path, sm: FakeSM, store: Store, clock: Clock) -> None:
    write_cameras(tmp_path / "cameras.yaml", {"camera_id": "cam-1", "source_uri": "rtsp://h/s"})
    sm.create_error = SMError(415, "unsupported_media")
    supervisor = make_supervisor(tmp_path, sm, store, clock)
    await supervisor.run_once()
    rows = await store.load_streams()
    assert (rows["cam-1"].state, rows["cam-1"].reason) == ("failed", "registration_failed")


async def test_credentials_never_leak(
    tmp_path: Path, sm: FakeSM, store: Store, clock: Clock, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    write_credential(tmp_path, "cam-1")
    write_cameras(
        tmp_path / "cameras.yaml",
        {"camera_id": "cam-1", "source_uri": "rtsp://h/s", "credential_ref": "cam-1"},
    )
    supervisor = make_supervisor(tmp_path, sm, store, clock)
    await supervisor.run_once()

    assert sm.calls == []
    rows = await store.load_streams()
    assert rows["cam-1"].reason == "credentials_unsupported"
    assert rows["cam-1"].cred_version is not None

    write_credential(tmp_path, "cam-1", password=CANARY + "-rotated")
    await supervisor.run_once()
    assert (await store.load_streams())["cam-1"].cred_version != rows["cam-1"].cred_version

    payloads = " ".join(m.payload for m in await store.pending_messages(100))
    database = b"".join(p.read_bytes() for p in tmp_path.glob("state.db*"))
    assert CANARY not in payloads
    assert CANARY.encode() not in database
    assert CANARY not in caplog.text


# Health


def test_health_endpoints() -> None:
    clock = [1000.0]
    state = HealthState(["supervisor"], clock=lambda: clock[0])
    client = TestClient(create_app(state))

    assert client.get("/healthz").status_code == 200
    response = client.get("/readyz")
    assert response.status_code == 503
    assert response.json()["checks"]["mqtt_connected"] is False

    state.mqtt_connected = True
    state.sm_checked = True
    state.sm_ok_at = clock[0]
    assert client.get("/readyz").status_code == 200
    assert state.message().status == "online"

    clock[0] += 120
    assert client.get("/healthz").status_code == 503
    assert set(state.problems()) == {"loop_stalled", "sm_unreachable"}
    state.camera_problem = "cameras_reload_failed"
    message = json.loads(state.message().model_dump_json())
    assert message["status"] == "degraded"
    assert "cameras_reload_failed" in message["problems"]
