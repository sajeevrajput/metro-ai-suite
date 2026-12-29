# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import json
from dataclasses import replace

import pytest

from event_clipper.reconcile import (
    Delete,
    Desired,
    Register,
    after_register,
    after_register_error,
    messages_for,
    reconcile,
)
from event_clipper.sm_client import SMError, SMStream
from event_clipper.store import BACKOFF_MAX_MS, BACKOFF_MIN_MS, StreamRow
from vsaas_contracts import parse_stream_status

NOW = 1_800_000_000_000
URI = "rtsp://10.0.0.1/s"


def want(**changes: object) -> Desired:
    return replace(Desired("cam-1", URI, 30, True), **changes)  # type: ignore[arg-type]


def row(camera_id: str = "cam-1", **changes: object) -> StreamRow:
    base = StreamRow(camera_id, "str-1", URI, None, 30, "buffering", None, NOW - 60_000)
    return replace(base, **changes)  # type: ignore[arg-type]


def stream(
    stream_id: str = "str-1", sensor_id: str = "cam-1", state: str = "buffering"
) -> SMStream:
    return SMStream(stream_id=stream_id, sensor_id=sensor_id, state=state)


def test_new_camera_is_registered() -> None:
    plan = reconcile({"cam-1": want()}, [], {}, frozenset(), NOW)
    assert plan.registers == [Register("cam-1", URI, 30)]
    assert plan.rows["cam-1"].state == "registering"
    assert plan.rows["cam-1"].since_ms == NOW


def test_unchanged_buffering_stream_needs_no_write() -> None:
    plan = reconcile({"cam-1": want()}, [stream()], {"cam-1": row()}, frozenset(), NOW)
    assert plan.rows == {}
    assert plan.deletes == []
    assert plan.registers == []


def test_stream_becomes_buffering() -> None:
    current = row(state="registering", backoff_ms=8000)
    plan = reconcile({"cam-1": want()}, [stream()], {"cam-1": current}, frozenset(), NOW)
    new = plan.rows["cam-1"]
    assert (new.state, new.buffering_since_ms, new.backoff_ms) == ("buffering", NOW, BACKOFF_MIN_MS)


@pytest.mark.parametrize("state", ["connecting", "reconnecting"])
def test_connecting_is_registering(state: str) -> None:
    current = row(state="registering")
    plan = reconcile({"cam-1": want()}, [stream(state=state)], {"cam-1": current}, frozenset(), NOW)
    assert plan.rows == {}


def test_failed_stream_is_replaced_with_backoff() -> None:
    plan = reconcile(
        {"cam-1": want()}, [stream(state="failed")], {"cam-1": row()}, frozenset(), NOW
    )
    assert plan.deletes == [Delete("cam-1", "str-1")]
    new = plan.rows["cam-1"]
    assert (new.state, new.reason, new.stream_id) == ("failed", "unreachable", None)
    assert new.next_attempt_ms == NOW + BACKOFF_MIN_MS
    assert new.backoff_ms == 2 * BACKOFF_MIN_MS


def test_backoff_is_capped() -> None:
    current = row(stream_id=None, state="failed", reason="unreachable", backoff_ms=BACKOFF_MAX_MS)
    error = SMError(400, "invalid_request")
    assert after_register_error(current, error, NOW).backoff_ms == BACKOFF_MAX_MS


def test_retry_waits_for_backoff_and_keeps_failed_state() -> None:
    current = row(stream_id=None, state="failed", reason="unreachable", next_attempt_ms=NOW + 1)
    plan = reconcile({"cam-1": want()}, [], {"cam-1": current}, frozenset(), NOW)
    assert plan.registers == []

    plan = reconcile({"cam-1": want()}, [], {"cam-1": current}, frozenset(), NOW + 1)
    assert plan.registers == [Register("cam-1", URI, 30)]
    assert "cam-1" not in plan.rows or plan.rows["cam-1"].state == "failed"


@pytest.mark.parametrize(
    "changes",
    [{"source_uri": "rtsp://10.0.0.9/s"}, {"buffer_length": 60}, {"cred_version": "abc"}],
)
def test_config_change_replaces_stream(changes: dict[str, object]) -> None:
    plan = reconcile({"cam-1": want(**changes)}, [stream()], {"cam-1": row()}, frozenset(), NOW)
    assert plan.deletes == [Delete("cam-1", "str-1")]
    new = plan.rows["cam-1"]
    assert (new.state, new.stream_id) == ("registering", None)
    for key, value in changes.items():
        assert getattr(new, key) == value


def test_open_recording_blocks_changes() -> None:
    plan = reconcile(
        {"cam-1": want(source_uri="rtsp://10.0.0.9/s")},
        [stream()],
        {"cam-1": row()},
        frozenset({"cam-1"}),
        NOW,
    )
    assert plan.deletes == []
    assert plan.rows == {}


def test_unknown_stream_for_our_camera_is_replaced() -> None:
    plan = reconcile({"cam-1": want()}, [stream()], {}, frozenset(), NOW)
    assert plan.deletes == [Delete("cam-1", "str-1")]


def test_duplicates_keep_ours() -> None:
    streams = [stream("str-0", state="buffering"), stream("str-1", state="connecting")]
    plan = reconcile({"cam-1": want()}, streams, {"cam-1": row(state="registering")}, set(), NOW)
    assert plan.deletes == [Delete("cam-1", "str-0")]


def test_disabled_camera() -> None:
    plan = reconcile({"cam-1": want(enabled=False)}, [stream()], {"cam-1": row()}, set(), NOW)
    assert plan.deletes == [Delete("cam-1", "str-1")]
    assert plan.rows["cam-1"].state == "disabled"


def test_removed_camera_is_disabled_then_dropped() -> None:
    plan = reconcile({}, [stream()], {"cam-1": row()}, set(), NOW)
    assert plan.deletes == [Delete("cam-1", "str-1")]
    assert plan.rows["cam-1"].state == "disabled"

    plan = reconcile({}, [], {"cam-1": plan.rows["cam-1"]}, set(), NOW)
    assert plan.drops == ["cam-1"]


@pytest.mark.parametrize("problem", ["credentials_missing", "credentials_unsupported"])
def test_credential_problem(problem: str) -> None:
    plan = reconcile(
        {"cam-1": want(credential_problem=problem)}, [stream()], {"cam-1": row()}, set(), NOW
    )
    assert plan.registers == []
    assert plan.deletes == [Delete("cam-1", "str-1")]
    assert (plan.rows["cam-1"].state, plan.rows["cam-1"].reason) == ("failed", problem)


def test_foreign_streams_are_left_alone() -> None:
    plan = reconcile(
        {"cam-1": want()}, [stream(), stream("str-9", "other")], {"cam-1": row()}, set(), NOW
    )
    assert plan.foreign == ["other"]
    assert plan.deletes == []


def test_after_register() -> None:
    pending = row(stream_id=None, state="registering")
    assert after_register(pending, stream(state="connecting"), NOW).stream_id == "str-1"
    assert after_register(pending, stream(state="buffering"), NOW).state == "buffering"
    failed = row(stream_id=None, state="failed", reason="unreachable")
    assert after_register(failed, stream(state="connecting"), NOW).state == "failed"


@pytest.mark.parametrize(
    ("error", "state"),
    [
        (SMError(None, "unreachable"), "registering"),
        (SMError(503, "storage_unavailable"), "registering"),
        (SMError(409, "stream_exists"), "registering"),
        (SMError(415, "unsupported_media"), "failed"),
        (SMError(429, "capacity_exhausted"), "failed"),
    ],
)
def test_after_register_error(error: SMError, state: str) -> None:
    pending = row(stream_id=None, state="registering")
    result = after_register_error(pending, error, NOW)
    assert result.state == state
    assert result.next_attempt_ms > NOW
    if state == "failed":
        assert result.reason == "registration_failed"


def test_messages_only_on_change_and_drop_sequence() -> None:
    old = {"cam-1": row(), "cam-2": row("cam-2"), "cam-3": row("cam-3", state="disabled")}
    new = {
        "cam-1": row(backoff_ms=4000),
        "cam-2": row("cam-2", state="failed", reason="unreachable", since_ms=NOW),
    }
    messages = messages_for(old, new, ["cam-3"], NOW)
    assert [m.topic for m in messages] == ["streams/v1/cam-2/status", "streams/v1/cam-3/status"]
    status = parse_stream_status(messages[0].payload.encode())
    assert status is not None
    assert status.reason == "unreachable"
    assert messages[1].payload == ""
    assert messages[1].retain

    dropped = messages_for({"cam-4": row("cam-4")}, {}, ["cam-4"], NOW)
    assert json.loads(dropped[0].payload)["state"] == "disabled"
    assert dropped[1].payload == ""
