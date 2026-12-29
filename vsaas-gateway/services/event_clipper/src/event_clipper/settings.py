# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Settings from environment variables (edge LLD 4.2)."""

from collections.abc import Mapping
from pathlib import Path
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from vsaas_contracts import ContractError, parse_cidrs
from vsaas_contracts.common import IpNetwork

MAX_SECRET_BYTES = 1024


class SettingsError(ValueError):
    """The environment does not hold a valid configuration."""


class Settings(BaseModel):
    """Every field maps to the upper-case environment variable of the same name."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    mqtt_host: str = Field(default="mqtt-broker", min_length=1, max_length=253)
    mqtt_port: int = Field(default=1883, ge=1, le=65535)
    mqtt_username: str = Field(default="event-clipper", min_length=1, max_length=64)
    mqtt_password_file: Path = Path("/run/secrets/event_clipper_mqtt")
    sm_url: str = "http://stream-manager:8080/v1"
    cameras_file: Path = Path("/etc/vsaas/cameras/cameras.yaml")
    cameras_watch_sec: float = Field(default=5.0, gt=0, le=3600)
    camera_credentials_dir: Path = Path("/run/camera-credentials")
    camera_allowed_cidrs: str = ""
    sm_buffer_length_sec: int = Field(default=30, ge=5, le=300)
    stream_check_ok_sec: float = Field(default=10.0, gt=0, le=3600)
    stream_check_pending_sec: float = Field(default=2.0, gt=0, le=3600)
    state_db: Path = Path("/var/lib/event-clipper/state.db")
    health_host: str = "127.0.0.1"
    health_port: int = Field(default=8081, ge=1, le=65535)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    @field_validator("sm_url")
    @classmethod
    def _check_sm_url(cls, value: str) -> str:
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("must be an http(s) URL with a host")
        if "@" in parts.netloc or parts.query or parts.fragment:
            raise ValueError("must not contain user info, a query or a fragment")
        return value.rstrip("/")

    @field_validator("camera_allowed_cidrs")
    @classmethod
    def _check_cidrs(cls, value: str) -> str:
        try:
            parse_cidrs(value)
        except ContractError as exc:
            raise ValueError(str(exc)) from None
        return value

    @model_validator(mode="after")
    def _check_intervals(self) -> Self:
        if self.stream_check_pending_sec > self.stream_check_ok_sec:
            raise ValueError("STREAM_CHECK_PENDING_SEC must not exceed STREAM_CHECK_OK_SEC")
        return self

    @property
    def allowed_networks(self) -> tuple[IpNetwork, ...]:
        return parse_cidrs(self.camera_allowed_cidrs)

    @classmethod
    def from_env(cls, environ: Mapping[str, str]) -> "Settings":
        values = {
            name: environ[key] for name in cls.model_fields if (key := name.upper()) in environ
        }
        try:
            return cls.model_validate(values)
        except ValidationError as exc:
            problems = []
            for error in exc.errors(include_input=False, include_url=False):
                name = ".".join(str(item) for item in error["loc"]).upper() or "SETTINGS"
                problems.append(f"{name}: {error['msg']}")
            raise SettingsError("; ".join(problems)) from None


def read_secret_file(path: Path) -> str:
    """Read a password file; one trailing newline is ignored. The value is never logged."""
    try:
        with path.open("rb") as handle:
            raw = handle.read(MAX_SECRET_BYTES + 1)
    except OSError:
        raise SettingsError(f"cannot read secret file {path}") from None
    if len(raw) > MAX_SECRET_BYTES:
        raise SettingsError(f"secret file {path} is too large")
    try:
        value = raw.decode("utf-8").removesuffix("\n")
    except UnicodeDecodeError:
        raise SettingsError(f"secret file {path} is not UTF-8") from None
    if not value:
        raise SettingsError(f"secret file {path} is empty")
    return value
