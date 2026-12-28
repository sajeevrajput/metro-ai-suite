# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Analytics App events on `analytics/v1/{camera_id}/events` (parent 4.3, edge LLD 8.1)."""

from typing import Annotated, Final, Literal

from pydantic import Field, JsonValue, TypeAdapter, ValidationError

from vsaas_contracts.common import (
    CameraId,
    ContractError,
    ContractModel,
    EventId,
    EventType,
    UtcTimestamp,
    summarize,
)

MAX_EVENT_BYTES: Final = 16 * 1024

Confidence = Annotated[float, Field(ge=0, le=1)]
UnitFloat = Annotated[float, Field(ge=0, le=1)]
BBox = tuple[UnitFloat, UnitFloat, UnitFloat, UnitFloat]


class _EventBase(ContractModel):
    schema_version: Literal[1]
    event_id: EventId
    camera_id: CameraId


class EventStart(_EventBase):
    """An event with a duration has begun."""

    phase: Literal["start"]
    type: EventType
    start_ts: UtcTimestamp
    confidence: Confidence | None = None
    bbox: BBox | None = Field(default=None, description="Normalised [x, y, w, h]")
    attributes: dict[str, JsonValue] = Field(default_factory=dict)


class EventEnd(_EventBase):
    """An event with a duration has finished; same `event_id` as its start."""

    phase: Literal["end"]
    end_ts: UtcTimestamp


class EventInstant(_EventBase):
    """A point-in-time event without a duration."""

    phase: Literal["instant"]
    type: EventType
    ts: UtcTimestamp
    confidence: Confidence | None = None
    bbox: BBox | None = Field(default=None, description="Normalised [x, y, w, h]")
    attributes: dict[str, JsonValue] = Field(default_factory=dict)


AnalyticsEvent = Annotated[EventStart | EventEnd | EventInstant, Field(discriminator="phase")]

ANALYTICS_EVENT_ADAPTER: Final[TypeAdapter[EventStart | EventEnd | EventInstant]] = TypeAdapter(
    AnalyticsEvent  # type: ignore[arg-type]  # mypy cannot express union special forms here
)


def parse_analytics_event(payload: bytes) -> EventStart | EventEnd | EventInstant:
    """Validate a raw MQTT payload. Raises ContractError for oversized or invalid payloads."""
    if len(payload) > MAX_EVENT_BYTES:
        raise ContractError(f"payload larger than {MAX_EVENT_BYTES} bytes")
    try:
        return ANALYTICS_EVENT_ADAPTER.validate_json(payload)
    except ValidationError as exc:
        raise ContractError(summarize(exc)) from None
