# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Camera list: load, validate and watch `cameras.yaml` (edge LLD 4.1, ADR-033)."""

import hashlib
import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from vsaas_contracts import CameraConfig, ContractError, host_allowed, parse_cameras_file
from vsaas_contracts.cameras import MAX_CAMERAS_FILE_BYTES
from vsaas_contracts.common import IpNetwork

log = logging.getLogger(__name__)

PROBLEM_MISSING = "cameras_file_missing"
PROBLEM_RELOAD_FAILED = "cameras_reload_failed"


class CameraListError(ValueError):
    """The camera list is invalid. The message names fields, never values."""


@dataclass(frozen=True)
class CameraList:
    cameras: dict[str, CameraConfig] = field(default_factory=dict)
    digest: str = ""


def _read(path: Path) -> bytes | None:
    try:
        with path.open("rb") as handle:
            return handle.read(MAX_CAMERAS_FILE_BYTES + 1)
    except FileNotFoundError:
        return None


def parse_camera_list(data: bytes, allowed: Sequence[IpNetwork]) -> CameraList:
    try:
        parsed = parse_cameras_file(data)
    except ContractError as exc:
        raise CameraListError(str(exc)) from None
    for camera in parsed.cameras:
        if not host_allowed(camera.source_uri, allowed):
            raise CameraListError(
                f"camera {camera.camera_id}: host not allowed by CAMERA_ALLOWED_CIDRS"
            )
    return CameraList(cameras=parsed.by_id(), digest=hashlib.sha256(data).hexdigest())


class CameraWatcher:
    """Keeps the last valid camera list. A bad or missing file never replaces a good list."""

    def __init__(self, path: Path, allowed: Sequence[IpNetwork]) -> None:
        self._path = path
        self._allowed = tuple(allowed)
        self._seen_digest: str | None = None
        self.current = CameraList()
        self.problem: str | None = None

    def load_initial(self) -> None:
        """First load. Raises CameraListError for an invalid file; a missing file is allowed."""
        data = _read(self._path)
        if data is None:
            self.problem = PROBLEM_MISSING
            log.warning("camera list missing; starting without cameras")
            return
        self.current = parse_camera_list(data, self._allowed)
        self._seen_digest = self.current.digest
        log.info("camera list loaded (%d cameras)", len(self.current.cameras))

    def check(self) -> bool:
        """Reload when the content changed. Returns True when a new list became active."""
        data = _read(self._path)
        if data is None:
            if self.problem != PROBLEM_MISSING:
                log.error("camera list missing; keeping the previous list")
            self.problem = PROBLEM_MISSING
            self._seen_digest = None
            return False
        digest = hashlib.sha256(data).hexdigest()
        if digest == self._seen_digest:
            return False
        self._seen_digest = digest
        try:
            new = parse_camera_list(data, self._allowed)
        except CameraListError as exc:
            self.problem = PROBLEM_RELOAD_FAILED
            log.error("camera list rejected, keeping the previous list: %s", exc)
            return False
        self.problem = None
        if new.digest == self.current.digest:
            return False
        self.current = new
        log.info("camera list reloaded (%d cameras)", len(new.cameras))
        return True
