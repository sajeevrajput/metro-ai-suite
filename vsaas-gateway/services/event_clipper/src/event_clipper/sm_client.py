# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Stream Manager streams API client (edge LLD 2.1)."""

import logging
from typing import Annotated, Any, Final

import httpx
from pydantic import AwareDatetime, BaseModel, ConfigDict, StringConstraints, ValidationError

from vsaas_contracts.common import RECORDING_ID_PATTERN

log = logging.getLogger(__name__)

MAX_PAGES: Final = 100
DETAIL_MAX_LENGTH: Final = 200

# Same ID pattern as recordings in the SM OpenAPI; IDs end up in URL paths.
StreamId = Annotated[str, StringConstraints(pattern=RECORDING_ID_PATTERN)]


class SMError(Exception):
    """A failed Stream Manager call. `status` is None when SM could not be reached."""

    def __init__(self, status: int | None, code: str, detail: str = "") -> None:
        super().__init__(f"{status or '-'} {code}: {detail}".strip())
        self.status = status
        self.code = code
        self.detail = detail

    @property
    def unreachable(self) -> bool:
        return self.status is None or self.status >= 500


class SMStream(BaseModel):
    """The fields the Event Clipper uses; unknown fields from SM are ignored."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    stream_id: StreamId
    sensor_id: str
    state: str
    sync_confidence: str | None = None
    creation_ts: AwareDatetime | None = None


class _StreamPage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    items: list[SMStream]
    next_cursor: str | None = None


class StreamManagerClient:
    def __init__(self, base_url: str, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url,
            transport=transport,
            trust_env=False,
            follow_redirects=False,
            timeout=httpx.Timeout(15.0, connect=2.0),
            headers={"Accept": "application/json"},
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            response = await self._client.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise SMError(None, "unreachable", type(exc).__name__) from None
        if response.status_code >= 400:
            code, detail = "http_error", ""
            try:
                body = response.json()
                code = str(body.get("error_code") or code)
                detail = str(body.get("error_detail") or "")[:DETAIL_MAX_LENGTH]
            except (ValueError, AttributeError):
                pass
            raise SMError(response.status_code, code, detail)
        return response

    async def list_streams(self) -> list[SMStream]:
        streams: list[SMStream] = []
        params: dict[str, str] = {}
        for _ in range(MAX_PAGES):
            response = await self._request("GET", "/streams", params=params)
            page = _parse(_StreamPage, response)
            streams.extend(page.items)
            if not page.next_cursor:
                return streams
            params = {"cursor": page.next_cursor}
        raise SMError(None, "invalid_response", "too many pages")

    async def create_stream(self, sensor_id: str, source_uri: str, buffer_length: int) -> SMStream:
        body = {"sensor_id": sensor_id, "source_uri": source_uri, "buffer_length": buffer_length}
        response = await self._request("POST", "/streams", json=body)
        return _parse(SMStream, response)

    async def delete_stream(self, stream_id: str) -> None:
        """Delete a stream; an already deleted stream counts as success."""
        try:
            await self._request("DELETE", f"/streams/{stream_id}")
        except SMError as exc:
            if exc.status != 404:
                raise


def _parse[T: BaseModel](model: type[T], response: httpx.Response) -> T:
    try:
        return model.model_validate_json(response.content)
    except ValidationError:
        raise SMError(response.status_code, "invalid_response", model.__name__) from None
