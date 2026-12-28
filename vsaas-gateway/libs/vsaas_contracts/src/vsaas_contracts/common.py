# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Shared field types, validators and error handling for the edge contracts."""

import ipaddress
import re
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Annotated, Final
from urllib.parse import urlsplit

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    PlainSerializer,
    StringConstraints,
    TypeAdapter,
    ValidationError,
)

SCHEMA_VERSION: Final = 1

ID_PATTERN: Final = r"^[A-Za-z0-9_-]{1,64}$"
SENSOR_DEVICE_ID_PATTERN: Final = r"^[A-Za-z0-9._:\-]{1,256}$"
RECORDING_ID_PATTERN: Final = r"^[A-Za-z0-9_-][A-Za-z0-9._:-]{0,127}$"  # SM OpenAPI RecordingId
EVENT_TYPE_PATTERN: Final = r"^[a-z0-9_]+(\.[a-z0-9_]+)*$"
MAX_URI_LENGTH: Final = 2048

_ULID_RE: Final = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")
_UUID_RE: Final = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE
)

IpNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network


class ContractError(ValueError):
    """A payload or file does not match its contract. The message never contains input values."""


def summarize(exc: ValidationError) -> str:
    """Describe validation errors by location and message only, without the rejected input."""
    parts = []
    for error in exc.errors(include_input=False, include_url=False, include_context=False):
        loc = ".".join(str(item) for item in error["loc"]) or "<root>"
        parts.append(f"{loc}: {error['msg']}")
    return "; ".join(parts)


class ContractModel(BaseModel):
    """Base of all contract models: unknown fields are rejected, inputs never appear in errors."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


def _check_event_id(value: str) -> str:
    if _ULID_RE.fullmatch(value) or _UUID_RE.fullmatch(value):
        return value
    raise ValueError("must be a ULID or a UUID")


def _require_utc(value: datetime) -> datetime:
    if value.utcoffset() != timedelta(0):
        raise ValueError("must be in UTC")
    return value.astimezone(UTC)


def format_utc(value: datetime) -> str:
    """Format as `YYYY-MM-DDTHH:MM:SS.mmmZ`."""
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _check_rtsp_uri(value: str) -> str:
    if any(ord(char) < 0x21 or ord(char) == 0x7F for char in value):
        raise ValueError("must not contain spaces or control characters")
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        raise ValueError("is not a valid URI") from None
    if parts.scheme not in ("rtsp", "rtsps"):
        raise ValueError("scheme must be rtsp or rtsps")
    if "@" in parts.netloc:
        raise ValueError("must not contain user info; credentials belong in the credential file")
    if not parts.hostname:
        raise ValueError("must contain a host")
    if port == 0:
        raise ValueError("port must be 1-65535")
    if parts.fragment:
        raise ValueError("must not contain a fragment")
    return value


CameraId = Annotated[str, StringConstraints(pattern=ID_PATTERN)]
CredentialRef = Annotated[str, StringConstraints(pattern=ID_PATTERN)]
SensorDeviceId = Annotated[str, StringConstraints(pattern=SENSOR_DEVICE_ID_PATTERN)]
RecordingId = Annotated[str, StringConstraints(pattern=RECORDING_ID_PATTERN)]
EventType = Annotated[str, StringConstraints(pattern=EVENT_TYPE_PATTERN, max_length=64)]
EventId = Annotated[str, StringConstraints(max_length=36), AfterValidator(_check_event_id)]
RtspUri = Annotated[
    str,
    StringConstraints(min_length=1, max_length=MAX_URI_LENGTH),
    AfterValidator(_check_rtsp_uri),
]
UtcTimestamp = Annotated[
    AwareDatetime,
    AfterValidator(_require_utc),
    PlainSerializer(format_utc, return_type=str, when_used="json"),
]

_CAMERA_ID_ADAPTER: Final = TypeAdapter(CameraId)
_EVENT_ID_ADAPTER: Final = TypeAdapter(EventId)


def validate_camera_id(value: str) -> str:
    """Return `value` if it is a valid camera ID, else raise ContractError."""
    try:
        return _CAMERA_ID_ADAPTER.validate_python(value)
    except ValidationError as exc:
        raise ContractError(f"camera_id {summarize(exc)}") from None


def validate_event_id(value: str) -> str:
    """Return `value` if it is a valid event ID (ULID or UUID), else raise ContractError."""
    try:
        return _EVENT_ID_ADAPTER.validate_python(value)
    except ValidationError as exc:
        raise ContractError(f"event_id {summarize(exc)}") from None


def parse_cidrs(value: str) -> tuple[IpNetwork, ...]:
    """Parse a comma-separated CIDR list such as `10.20.0.0/24,10.21.0.0/24`; empty means none."""
    networks = []
    for item in value.split(","):
        item = item.strip()
        if not item:
            continue
        try:
            networks.append(ipaddress.ip_network(item, strict=True))
        except ValueError:
            raise ContractError(f"invalid CIDR {item!r}") from None
    return tuple(networks)


def host_allowed(uri: str, allowed: Sequence[IpNetwork]) -> bool:
    """Check the URI host against an allowlist (R3). An empty allowlist allows every host.

    Host names are rejected when an allowlist is set: they are not resolved here, and resolving
    them would let DNS decide which addresses the gateway connects to.
    """
    if not allowed:
        return True
    host = urlsplit(uri).hostname
    if host is None:
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return any(address in network for network in allowed)
