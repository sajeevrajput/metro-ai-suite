# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Thumbnail ready on `thumbnails/v1/{camera_id}` (edge LLD 8.3)."""

from typing import Literal, Self

from pydantic import model_validator

from vsaas_contracts.common import (
    CameraId,
    ContractModel,
    EventId,
    UtcTimestamp,
    validate_event_id,
)


def thumbnail_filename(event_id: str) -> str:
    """The only allowed thumbnail file name, `{event_id}.jpg` (R1)."""
    return f"{validate_event_id(event_id)}.jpg"


class ThumbnailReady(ContractModel):
    """A thumbnail for the event was written to the thumbnails volume."""

    schema_version: Literal[1] = 1
    event_id: EventId
    camera_id: CameraId
    thumbnail_file: str
    frame_ts: UtcTimestamp | None = None

    @model_validator(mode="after")
    def _check_filename(self) -> Self:
        if self.thumbnail_file != f"{self.event_id}.jpg":
            raise ValueError("thumbnail_file must be {event_id}.jpg")
        return self
