# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""The camera list `cameras.yaml` (edge LLD 4.1). Contains no secrets."""

from typing import Annotated, Final, Literal, Self

import yaml
from pydantic import Field, ValidationError, model_validator

from vsaas_contracts.common import (
    CameraId,
    ContractError,
    ContractModel,
    CredentialRef,
    RtspUri,
    SensorDeviceId,
    summarize,
)

MAX_CAMERAS: Final = 256
MAX_CAMERAS_FILE_BYTES: Final = 1024 * 1024
BUFFER_LENGTH_MIN_SEC: Final = 5
BUFFER_LENGTH_MAX_SEC: Final = 300

BufferLengthSec = Annotated[int, Field(ge=BUFFER_LENGTH_MIN_SEC, le=BUFFER_LENGTH_MAX_SEC)]


class CameraConfig(ContractModel):
    """One camera. `buffer_length_sec` None means the service default."""

    camera_id: CameraId
    source_uri: RtspUri
    credential_ref: CredentialRef | None = None
    sensor_device_id: SensorDeviceId | None = None
    buffer_length_sec: BufferLengthSec | None = None
    enabled: bool = True


class CamerasFile(ContractModel):
    """Content of `cameras.yaml`."""

    schema_version: Literal[1]
    cameras: tuple[CameraConfig, ...] = Field(default=(), max_length=MAX_CAMERAS)

    @model_validator(mode="after")
    def _check_unique(self) -> Self:
        camera_ids = [camera.camera_id for camera in self.cameras]
        if len(camera_ids) != len(set(camera_ids)):
            raise ValueError("camera_id values must be unique")
        refs = [camera.credential_ref for camera in self.cameras if camera.credential_ref]
        if len(refs) != len(set(refs)):
            raise ValueError("credential_ref values must be unique (one credential per camera)")
        return self

    def by_id(self) -> dict[str, CameraConfig]:
        return {camera.camera_id: camera for camera in self.cameras}


def parse_cameras_file(data: bytes) -> CamerasFile:
    """Parse and validate the YAML content of `cameras.yaml`. Raises ContractError."""
    if len(data) > MAX_CAMERAS_FILE_BYTES:
        raise ContractError(f"file larger than {MAX_CAMERAS_FILE_BYTES} bytes")
    try:
        document = yaml.safe_load(data)
    except yaml.YAMLError:
        raise ContractError("not valid YAML") from None
    if not isinstance(document, dict):
        raise ContractError("top level must be a mapping")
    try:
        return CamerasFile.model_validate(document)
    except ValidationError as exc:
        raise ContractError(summarize(exc)) from None


def dump_cameras_file(cameras: CamerasFile) -> bytes:
    """Serialise to YAML; fields that are None are left out."""
    document = cameras.model_dump(mode="json", exclude_none=True)
    return yaml.safe_dump(document, sort_keys=False, allow_unicode=False).encode()
