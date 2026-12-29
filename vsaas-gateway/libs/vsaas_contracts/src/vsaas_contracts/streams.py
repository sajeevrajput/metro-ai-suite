# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Stream status on `streams/v1/{camera_id}/status`, retained (edge LLD 8.4)."""

from typing import Final, Literal, Self

from pydantic import ValidationError, model_validator

from vsaas_contracts.common import CameraId, ContractError, ContractModel, UtcTimestamp, summarize

MAX_STREAM_STATUS_BYTES: Final = 4096

StreamState = Literal["registering", "buffering", "failed", "disabled"]
# credentials_unsupported: the camera has a credential but Stream Manager accepts none (O15)
StreamFailReason = Literal[
    "credentials_missing", "credentials_unsupported", "registration_failed", "unreachable"
]


class StreamStatus(ContractModel):
    """State of a camera's Stream Manager stream, as seen by the Event Clipper."""

    schema_version: Literal[1] = 1
    camera_id: CameraId
    state: StreamState
    since: UtcTimestamp
    reason: StreamFailReason | None = None

    @model_validator(mode="after")
    def _check_reason(self) -> Self:
        if (self.state == "failed") != (self.reason is not None):
            raise ValueError("reason is required with state failed and only allowed with it")
        return self


def parse_stream_status(payload: bytes) -> StreamStatus | None:
    """Validate a payload; an empty payload is a cleared retained message and returns None."""
    if not payload:
        return None
    if len(payload) > MAX_STREAM_STATUS_BYTES:
        raise ContractError(f"payload larger than {MAX_STREAM_STATUS_BYTES} bytes")
    try:
        return StreamStatus.model_validate_json(payload)
    except ValidationError as exc:
        raise ContractError(summarize(exc)) from None
