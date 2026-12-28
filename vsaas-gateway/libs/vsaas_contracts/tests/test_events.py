# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import json
from typing import Any

import pytest

from vsaas_contracts.common import ContractError
from vsaas_contracts.events import (
    MAX_EVENT_BYTES,
    EventEnd,
    EventInstant,
    EventStart,
    parse_analytics_event,
)

ULID = "01JFZ3K8Q2X5V7N9M4B6C8D0E2"

# Sample payloads from parent section 4.3
START: dict[str, Any] = {
    "schema_version": 1,
    "event_id": ULID,
    "phase": "start",
    "camera_id": "cam-lobby-01",
    "type": "person.zone_enter",
    "start_ts": "2026-12-05T10:15:32.120Z",
    "confidence": 0.91,
    "bbox": [0.42, 0.31, 0.08, 0.27],
    "attributes": {},
}
END: dict[str, Any] = {
    "schema_version": 1,
    "event_id": ULID,
    "phase": "end",
    "camera_id": "cam-lobby-01",
    "end_ts": "2026-12-05T10:15:41.800Z",
}
INSTANT: dict[str, Any] = {
    "schema_version": 1,
    "event_id": ULID,
    "phase": "instant",
    "camera_id": "cam-lobby-01",
    "type": "vehicle.line_cross",
    "ts": "2026-12-05T10:15:32.120Z",
}


def _raw(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload).encode()


def test_parses_each_phase() -> None:
    assert isinstance(parse_analytics_event(_raw(START)), EventStart)
    assert isinstance(parse_analytics_event(_raw(END)), EventEnd)
    assert isinstance(parse_analytics_event(_raw(INSTANT)), EventInstant)


def test_start_fields() -> None:
    event = parse_analytics_event(_raw(START))
    assert isinstance(event, EventStart)
    assert event.bbox == (0.42, 0.31, 0.08, 0.27)
    assert event.start_ts.isoformat() == "2026-12-05T10:15:32.120000+00:00"


def test_attributes_pass_through() -> None:
    event = parse_analytics_event(_raw({**START, "attributes": {"zone": "A", "n": [1, 2]}}))
    assert isinstance(event, EventStart)
    assert event.attributes == {"zone": "A", "n": [1, 2]}


@pytest.mark.parametrize(
    "change",
    [
        {"schema_version": 2},
        {"phase": "update"},
        {"event_id": "../../etc"},
        {"camera_id": "cam/1"},
        {"type": "Person Enter"},
        {"start_ts": "2026-12-05T10:15:32"},
        {"start_ts": "2026-12-05T11:15:32+01:00"},
        {"confidence": 1.5},
        {"bbox": [0.1, 0.2, 0.3]},
        {"bbox": [0.1, 0.2, 0.3, 1.2]},
        {"unexpected": True},
    ],
)
def test_rejects_invalid_start(change: dict[str, Any]) -> None:
    with pytest.raises(ContractError):
        parse_analytics_event(_raw({**START, **change}))


def test_rejects_missing_required_field() -> None:
    payload = dict(END)
    del payload["end_ts"]
    with pytest.raises(ContractError):
        parse_analytics_event(_raw(payload))


@pytest.mark.parametrize("raw", [b"", b"not json", b"[]", b"null"])
def test_rejects_non_objects(raw: bytes) -> None:
    with pytest.raises(ContractError):
        parse_analytics_event(raw)


def test_rejects_oversized_payload() -> None:
    payload = {**START, "attributes": {"blob": "x" * MAX_EVENT_BYTES}}
    with pytest.raises(ContractError, match="larger than"):
        parse_analytics_event(_raw(payload))


def test_error_message_does_not_echo_input() -> None:
    with pytest.raises(ContractError) as excinfo:
        parse_analytics_event(_raw({**START, "camera_id": "canary-value/with-slash"}))
    assert "canary-value" not in str(excinfo.value)
    assert excinfo.value.__cause__ is None
