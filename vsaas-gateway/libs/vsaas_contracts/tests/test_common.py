# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import ipaddress

import pytest
from pydantic import TypeAdapter, ValidationError

from vsaas_contracts.common import (
    ContractError,
    RtspUri,
    UtcTimestamp,
    host_allowed,
    parse_cidrs,
    validate_camera_id,
    validate_event_id,
)

ULID = "01JFZ3K8Q2X5V7N9M4B6C8D0E2"
UUID = "0190f3a2-7b1c-7d4e-9f00-123456789abc"

_URI = TypeAdapter(RtspUri)
_TS = TypeAdapter(UtcTimestamp)


@pytest.mark.parametrize("value", [ULID, UUID, UUID.upper()])
def test_event_id_accepts_ulid_and_uuid(value: str) -> None:
    assert validate_event_id(value) == value


@pytest.mark.parametrize(
    "value",
    ["", "01JEXAMPLEULID00000000000", "01JEXAMPLEULID00000000000I", "../x", f"{ULID}/..", "a" * 37],
)
def test_event_id_rejects_other_values(value: str) -> None:
    with pytest.raises(ContractError):
        validate_event_id(value)


@pytest.mark.parametrize("value", ["cam-lobby-01", "CAM_2", "a" * 64])
def test_camera_id_accepts_valid(value: str) -> None:
    assert validate_camera_id(value) == value


@pytest.mark.parametrize("value", ["", "a" * 65, "cam/1", "cam+", "cam#", "cam.1", "../cam"])
def test_camera_id_rejects_invalid(value: str) -> None:
    with pytest.raises(ContractError):
        validate_camera_id(value)


@pytest.mark.parametrize(
    "value",
    [
        "rtsp://10.20.0.21:554/stream1",
        "rtsps://cam.example:322/main?channel=1",
        "rtsp://[fd00::21]/stream",
        "RTSP://10.0.0.1/a",
    ],
)
def test_rtsp_uri_accepts_valid(value: str) -> None:
    assert _URI.validate_python(value) == value


@pytest.mark.parametrize(
    "value",
    [
        "rtsp://user:secret@10.0.0.1/stream",
        "rtsp://user@10.0.0.1/stream",
        "rtsp://:secret@10.0.0.1/stream",
        "http://10.0.0.1/stream",
        "file:///etc/passwd",
        "rtsp:///stream",
        "rtsp://10.0.0.1:99999/stream",
        "rtsp://10.0.0.1:0/stream",
        "rtsp://10.0.0.1/stream#frag",
        "rtsp://10.0.0.1/st ream",
        "rtsp://10.0.0.1/stream\n",
        "rtsp://" + "a" * 2050,
    ],
)
def test_rtsp_uri_rejects_invalid(value: str) -> None:
    with pytest.raises(ValidationError):
        _URI.validate_python(value)


def test_rtsp_uri_error_does_not_echo_credentials() -> None:
    with pytest.raises(ValidationError) as excinfo:
        _URI.validate_python("rtsp://user:canary-pw-1234@10.0.0.1/stream")
    assert "canary-pw-1234" not in str(excinfo.value.errors(include_input=False))


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026-12-05T10:15:32.120Z", "2026-12-05T10:15:32.120Z"),
        ("2026-12-05T10:15:32+00:00", "2026-12-05T10:15:32.000Z"),
        ("2026-12-05T10:15:32.123456Z", "2026-12-05T10:15:32.123Z"),
    ],
)
def test_utc_timestamp_round_trip(value: str, expected: str) -> None:
    parsed = _TS.validate_python(value)
    assert _TS.dump_json(parsed).decode() == f'"{expected}"'


@pytest.mark.parametrize("value", ["2026-12-05T10:15:32", "2026-12-05T11:15:32+01:00"])
def test_utc_timestamp_rejects_naive_and_offsets(value: str) -> None:
    with pytest.raises(ValidationError):
        _TS.validate_python(value)


def test_parse_cidrs() -> None:
    assert parse_cidrs("") == ()
    assert parse_cidrs(" 10.20.0.0/24 , fd00::/64 ") == (
        ipaddress.ip_network("10.20.0.0/24"),
        ipaddress.ip_network("fd00::/64"),
    )


@pytest.mark.parametrize("value", ["10.20.0.1/24", "not-a-cidr", "10.0.0.0/33"])
def test_parse_cidrs_rejects_invalid(value: str) -> None:
    with pytest.raises(ContractError):
        parse_cidrs(value)


def test_host_allowed() -> None:
    allowed = parse_cidrs("10.20.0.0/24,fd00::/64")
    assert host_allowed("rtsp://10.20.0.21/s", allowed)
    assert host_allowed("rtsp://[fd00::21]/s", allowed)
    assert not host_allowed("rtsp://10.21.0.1/s", allowed)
    assert not host_allowed("rtsp://169.254.169.254/s", allowed)
    assert not host_allowed("rtsp://cam.example/s", allowed)
    assert host_allowed("rtsp://cam.example/s", ())
