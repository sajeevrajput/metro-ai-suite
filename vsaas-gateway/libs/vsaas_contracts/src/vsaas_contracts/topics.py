# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""MQTT topic names (edge LLD 8). Camera IDs are validated, so they cannot inject `+`, `#`, `/`."""

import re
from typing import Final

from vsaas_contracts.common import ContractError, validate_camera_id
from vsaas_contracts.health import COMPONENT_PATTERN

ANALYTICS_EVENTS_FILTER: Final = "analytics/v1/+/events"
CLIP_STATUS_FILTER: Final = "clips/v1/+/status"
THUMBNAILS_FILTER: Final = "thumbnails/v1/+"
STREAM_STATUS_FILTER: Final = "streams/v1/+/status"
HEALTH_FILTER: Final = "health/v1/#"


def analytics_events_topic(camera_id: str) -> str:
    return f"analytics/v1/{validate_camera_id(camera_id)}/events"


def clip_status_topic(camera_id: str) -> str:
    return f"clips/v1/{validate_camera_id(camera_id)}/status"


def thumbnail_topic(camera_id: str) -> str:
    return f"thumbnails/v1/{validate_camera_id(camera_id)}"


def stream_status_topic(camera_id: str) -> str:
    return f"streams/v1/{validate_camera_id(camera_id)}/status"


def health_topic(component: str) -> str:
    if not re.fullmatch(COMPONENT_PATTERN, component):
        raise ContractError("component must match " + COMPONENT_PATTERN)
    return f"health/v1/{component}"


def camera_id_from_topic(topic: str) -> str | None:
    """Camera ID segment of a per-camera topic (`<kind>/v1/{camera_id}/...`), or None."""
    parts = topic.split("/")
    if len(parts) < 3 or parts[1] != "v1":
        return None
    try:
        return validate_camera_id(parts[2])
    except ContractError:
        return None
