# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import json

import httpx
import pytest

from event_clipper.sm_client import SMError, StreamManagerClient

BASE = "http://sm.test:8080/v1"
STREAM = {
    "stream_id": "str-wZp4NL6MR5eQrs6rVEYeEg",
    "sensor_id": "cam-open",
    "state": "buffering",
    "sync_confidence": "ntp_synced",
    "buffer": {"capacity": 30},
    "creation_ts": "2026-12-28T10:50:54.654319180Z",
}


def client_for(handler: object) -> StreamManagerClient:
    return StreamManagerClient(BASE, transport=httpx.MockTransport(handler))  # type: ignore[arg-type]


async def test_list_streams_ignores_unknown_fields_and_parses_nanoseconds() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, json={"items": [STREAM], "next_cursor": None})

    streams = await client_for(handler).list_streams()
    assert seen == ["http://sm.test:8080/v1/streams"]
    assert streams[0].stream_id == STREAM["stream_id"]
    assert streams[0].creation_ts is not None
    assert streams[0].creation_ts.microsecond == 654319


async def test_list_streams_follows_cursor() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("cursor") == "next":
            return httpx.Response(200, json={"items": [STREAM], "next_cursor": None})
        return httpx.Response(200, json={"items": [STREAM], "next_cursor": "next"})

    assert len(await client_for(handler).list_streams()) == 2


async def test_create_stream_sends_body() -> None:
    bodies: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(201, json={**STREAM, "state": "connecting"})

    stream = await client_for(handler).create_stream("cam-open", "rtsp://sim:8554/cam-open", 30)
    assert stream.state == "connecting"
    assert bodies == [
        {"sensor_id": "cam-open", "source_uri": "rtsp://sim:8554/cam-open", "buffer_length": 30}
    ]


@pytest.mark.parametrize(
    ("status", "body", "code", "unreachable"),
    [
        (400, {"error_code": "invalid_request", "error_detail": "bad"}, "invalid_request", False),
        (409, {"error_code": "stream_exists", "error_detail": "x"}, "stream_exists", False),
        (415, {"error_code": "unsupported_media"}, "unsupported_media", False),
        (429, {"error_code": "capacity_exhausted"}, "capacity_exhausted", False),
        (500, {"error_code": "internal_error"}, "internal_error", True),
        (502, "not json", "http_error", True),
    ],
)
async def test_errors(status: int, body: object, code: str, unreachable: bool) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        if isinstance(body, str):
            return httpx.Response(status, text=body)
        return httpx.Response(status, json=body)

    with pytest.raises(SMError) as excinfo:
        await client_for(handler).create_stream("cam", "rtsp://h/s", 30)
    assert excinfo.value.status == status
    assert excinfo.value.code == code
    assert excinfo.value.unreachable is unreachable


async def test_transport_error_is_unreachable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(SMError) as excinfo:
        await client_for(handler).list_streams()
    assert excinfo.value.status is None
    assert excinfo.value.unreachable


async def test_invalid_response_and_bad_stream_ids() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"items": [{**STREAM, "stream_id": "../x"}]})

    with pytest.raises(SMError, match="invalid_response"):
        await client_for(handler).list_streams()


async def test_delete_treats_404_as_done() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error_code": "stream_not_found"})

    await client_for(handler).delete_stream("str-1")


async def test_delete_with_open_recording_fails() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(409, json={"error_code": "active_dependency"})

    with pytest.raises(SMError):
        await client_for(handler).delete_stream("str-1")


def test_client_ignores_proxy_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.invalid:1")
    client = StreamManagerClient(BASE)
    assert client._client._trust_env is False
