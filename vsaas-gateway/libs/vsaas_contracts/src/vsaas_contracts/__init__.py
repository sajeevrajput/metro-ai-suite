# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Message and configuration contracts of the VSaaS Gateway edge services (edge LLD 4, 8, 17)."""

from vsaas_contracts.cameras import CameraConfig, CamerasFile, dump_cameras_file, parse_cameras_file
from vsaas_contracts.clips import ClipStatus
from vsaas_contracts.common import (
    SCHEMA_VERSION,
    ContractError,
    format_utc,
    host_allowed,
    parse_cidrs,
    validate_camera_id,
    validate_event_id,
)
from vsaas_contracts.credentials import (
    CameraCredential,
    CredentialFileError,
    credential_path,
    credential_version,
    dump_credential,
    parse_credential,
    read_credential_file,
)
from vsaas_contracts.events import EventEnd, EventInstant, EventStart, parse_analytics_event
from vsaas_contracts.health import Health
from vsaas_contracts.streams import StreamStatus, parse_stream_status
from vsaas_contracts.thumbnails import ThumbnailReady, thumbnail_filename

__all__ = [
    "SCHEMA_VERSION",
    "CameraConfig",
    "CameraCredential",
    "CamerasFile",
    "ClipStatus",
    "ContractError",
    "CredentialFileError",
    "EventEnd",
    "EventInstant",
    "EventStart",
    "Health",
    "StreamStatus",
    "ThumbnailReady",
    "credential_path",
    "credential_version",
    "dump_cameras_file",
    "dump_credential",
    "format_utc",
    "host_allowed",
    "parse_analytics_event",
    "parse_cameras_file",
    "parse_cidrs",
    "parse_credential",
    "parse_stream_status",
    "read_credential_file",
    "thumbnail_filename",
    "validate_camera_id",
    "validate_event_id",
]
