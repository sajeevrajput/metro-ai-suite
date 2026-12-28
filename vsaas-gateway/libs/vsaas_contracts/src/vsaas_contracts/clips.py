# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Clip status on `clips/v1/{camera_id}/status` (edge LLD 8.2)."""

from typing import Literal, Self

from pydantic import model_validator

from vsaas_contracts.common import CameraId, ContractModel, EventId, RecordingId, UtcTimestamp

ClipState = Literal["recording", "saved", "failed"]
ClosedBy = Literal["analytics", "timeout"]
ClipFailReason = Literal[
    "history_unavailable",
    "capacity_exhausted",
    "storage_full",
    "stream_not_ready",
    "recording_lost",
    "finalize_timeout",
    "sm_unreachable",
    "retries_exhausted",
]


class ClipStatus(ContractModel):
    """State of the clip recorded for one event."""

    schema_version: Literal[1] = 1
    event_id: EventId
    camera_id: CameraId
    clip_id: RecordingId | None = None
    status: ClipState
    start_ts: UtcTimestamp
    end_ts: UtcTimestamp | None = None
    clip_start_ts: UtcTimestamp | None = None
    clip_end_ts: UtcTimestamp | None = None
    closed_by: ClosedBy | None = None
    partial: bool = False
    reason: ClipFailReason | None = None

    @model_validator(mode="after")
    def _check_status_fields(self) -> Self:
        if self.end_ts is not None and self.end_ts < self.start_ts:
            raise ValueError("end_ts must not be before start_ts")
        if self.closed_by is not None and self.end_ts is None:
            raise ValueError("closed_by requires end_ts")
        if (self.status == "failed") != (self.reason is not None):
            raise ValueError("reason is required with status failed and only allowed with it")
        if self.status in ("recording", "saved") and self.clip_id is None:
            raise ValueError(f"clip_id is required with status {self.status}")
        if self.status == "saved":
            if self.end_ts is None or self.closed_by is None:
                raise ValueError("status saved requires end_ts and closed_by")
            if self.clip_start_ts is None or self.clip_end_ts is None:
                raise ValueError("status saved requires clip_start_ts and clip_end_ts")
            if self.clip_end_ts < self.clip_start_ts:
                raise ValueError("clip_end_ts must not be before clip_start_ts")
        elif self.clip_start_ts is not None or self.clip_end_ts is not None:
            raise ValueError("clip_start_ts and clip_end_ts are only allowed with status saved")
        return self
