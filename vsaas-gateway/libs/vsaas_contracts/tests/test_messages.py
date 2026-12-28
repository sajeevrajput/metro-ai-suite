# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import json
from typing import Any

import pytest
from pydantic import ValidationError

from vsaas_contracts.clips import ClipStatus
from vsaas_contracts.common import ContractError
from vsaas_contracts.health import Health
from vsaas_contracts.streams import StreamStatus, parse_stream_status
from vsaas_contracts.thumbnails import ThumbnailReady, thumbnail_filename

ULID = "01JFZ3K8Q2X5V7N9M4B6C8D0E2"

# Sample from edge LLD 8.2
SAVED: dict[str, Any] = {
    "schema_version": 1,
    "event_id": ULID,
    "camera_id": "cam-lobby-01",
    "clip_id": "rec-7f3a",
    "status": "saved",
    "start_ts": "2026-12-05T10:15:32.120Z",
    "end_ts": "2026-12-05T10:15:41.800Z",
    "clip_start_ts": "2026-12-05T10:15:26.950Z",
    "clip_end_ts": "2026-12-05T10:15:46.900Z",
    "closed_by": "analytics",
    "partial": False,
    "reason": None,
}


def test_saved_clip_round_trip() -> None:
    clip = ClipStatus.model_validate(SAVED)
    assert json.loads(clip.model_dump_json()) == SAVED


def test_recording_clip_without_end() -> None:
    clip = ClipStatus(
        event_id=ULID,
        camera_id="cam-lobby-01",
        clip_id="rec-1",
        status="recording",
        start_ts=SAVED["start_ts"],
    )
    assert clip.end_ts is None


def test_failed_clip_without_recording() -> None:
    clip = ClipStatus.model_validate(
        {
            "event_id": ULID,
            "camera_id": "cam-lobby-01",
            "status": "failed",
            "start_ts": SAVED["start_ts"],
            "reason": "history_unavailable",
        }
    )
    assert clip.clip_id is None


@pytest.mark.parametrize(
    "change",
    [
        {"clip_id": None},
        {"end_ts": None, "closed_by": None},
        {"closed_by": None},
        {"clip_start_ts": None},
        {"clip_end_ts": "2026-12-05T10:15:20.000Z"},
        {"end_ts": "2026-12-05T10:15:30.000Z"},
        {"reason": "recording_lost"},
        {"status": "recording"},
        {"status": "failed"},
        {"reason": "unknown"},
        {"clip_id": "rec/1"},
    ],
)
def test_clip_rules(change: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ClipStatus.model_validate({**SAVED, **change})


def test_thumbnail_filename() -> None:
    assert thumbnail_filename(ULID) == f"{ULID}.jpg"
    with pytest.raises(ContractError):
        thumbnail_filename("../x")


def test_thumbnail_ready_requires_event_filename() -> None:
    ThumbnailReady(event_id=ULID, camera_id="cam-1", thumbnail_file=f"{ULID}.jpg")
    with pytest.raises(ValidationError):
        ThumbnailReady(event_id=ULID, camera_id="cam-1", thumbnail_file="../other.jpg")


def test_stream_status_reason_rules() -> None:
    since = "2026-12-24T09:00:03Z"
    StreamStatus.model_validate({"camera_id": "cam-1", "state": "buffering", "since": since})
    StreamStatus.model_validate(
        {"camera_id": "cam-1", "state": "failed", "since": since, "reason": "unreachable"}
    )
    with pytest.raises(ValidationError):
        StreamStatus.model_validate({"camera_id": "cam-1", "state": "failed", "since": since})
    with pytest.raises(ValidationError):
        StreamStatus.model_validate(
            {"camera_id": "cam-1", "state": "buffering", "since": since, "reason": "unreachable"}
        )


def test_parse_stream_status() -> None:
    assert parse_stream_status(b"") is None
    status = parse_stream_status(
        b'{"schema_version":1,"camera_id":"cam-1","state":"disabled","since":"2026-12-24T09:00:03Z"}'
    )
    assert status is not None
    assert status.state == "disabled"
    with pytest.raises(ContractError):
        parse_stream_status(b'{"camera_id":"cam-1"}')
    with pytest.raises(ContractError):
        parse_stream_status(b"x" * 5000)


def test_health_problem_codes() -> None:
    Health(component="event-clipper", status="degraded", problems=("cameras_reload_failed",))
    with pytest.raises(ValidationError):
        Health(component="event-clipper", status="degraded", problems=("free text: /etc",))
    with pytest.raises(ValidationError):
        Health(component="Event Clipper", status="online")
