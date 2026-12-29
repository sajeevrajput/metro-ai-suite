# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Stream reconciliation rules (edge LLD 5) as pure functions, without I/O."""

from collections import defaultdict
from collections.abc import Mapping, Sequence, Set
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime

from event_clipper.sm_client import SMError, SMStream
from event_clipper.store import BACKOFF_MAX_MS, BACKOFF_MIN_MS, OutboxMessage, StreamRow
from vsaas_contracts import StreamStatus
from vsaas_contracts.streams import StreamFailReason, StreamState
from vsaas_contracts.topics import stream_status_topic


@dataclass(frozen=True)
class Desired:
    """A camera from the camera list, with the result of its credential check."""

    camera_id: str
    source_uri: str
    buffer_length: int
    enabled: bool
    cred_version: str | None = None
    credential_problem: StreamFailReason | None = None


@dataclass(frozen=True)
class Register:
    camera_id: str
    source_uri: str
    buffer_length: int


@dataclass(frozen=True)
class Delete:
    camera_id: str
    stream_id: str


@dataclass
class Plan:
    deletes: list[Delete] = field(default_factory=list)
    registers: list[Register] = field(default_factory=list)
    rows: dict[str, StreamRow] = field(default_factory=dict)
    drops: list[str] = field(default_factory=list)
    foreign: list[str] = field(default_factory=list)


def with_state(
    row: StreamRow, state: StreamState, reason: StreamFailReason | None, now_ms: int
) -> StreamRow:
    if (row.state, row.reason) == (state, reason):
        return row
    return replace(row, state=state, reason=reason, since_ms=now_ms)


def next_backoff(row: StreamRow, now_ms: int) -> StreamRow:
    return replace(
        row,
        next_attempt_ms=now_ms + row.backoff_ms,
        backoff_ms=min(row.backoff_ms * 2, BACKOFF_MAX_MS),
    )


def _apply_desired(row: StreamRow, desired: Desired) -> StreamRow:
    return replace(
        row,
        source_uri=desired.source_uri,
        buffer_length=desired.buffer_length,
        cred_version=desired.cred_version,
    )


def _new_row(desired: Desired, now_ms: int) -> StreamRow:
    return StreamRow(
        camera_id=desired.camera_id,
        stream_id=None,
        source_uri=desired.source_uri,
        cred_version=desired.cred_version,
        buffer_length=desired.buffer_length,
        state="registering",
        reason=None,
        since_ms=now_ms,
    )


def _pick(
    streams: Sequence[SMStream], row: StreamRow | None
) -> tuple[SMStream | None, list[SMStream]]:
    """Keep one stream per camera: ours if known, else a buffering one, else the first."""
    if not streams:
        return None, []
    ranked = sorted(
        streams,
        key=lambda s: (
            row is None or s.stream_id != row.stream_id,
            s.state != "buffering",
            s.stream_id,
        ),
    )
    return ranked[0], ranked[1:]


def _reconcile_enabled(
    plan: Plan,
    desired: Desired,
    row: StreamRow | None,
    streams: Sequence[SMStream],
    busy: bool,
    now_ms: int,
) -> StreamRow:
    base = row or _new_row(desired, now_ms)

    if desired.credential_problem is not None:
        if not busy:
            plan.deletes.extend(Delete(desired.camera_id, s.stream_id) for s in streams)
        updated = replace(_apply_desired(base, desired), stream_id=None, buffering_since_ms=None)
        return with_state(updated, "failed", desired.credential_problem, now_ms)

    keep, extra = _pick(streams, row)
    if not busy:
        plan.deletes.extend(Delete(desired.camera_id, s.stream_id) for s in extra)

    if keep is not None:
        changed = (
            row is None
            or row.stream_id != keep.stream_id
            or row.source_uri != desired.source_uri
            or row.buffer_length != desired.buffer_length
            or row.cred_version != desired.cred_version
        )
        if changed:
            if busy:
                return base
            plan.deletes.append(Delete(desired.camera_id, keep.stream_id))
            updated = replace(
                _apply_desired(base, desired),
                stream_id=None,
                buffering_since_ms=None,
                next_attempt_ms=now_ms,
            )
            return with_state(updated, "registering", None, now_ms)

        if keep.state == "buffering":
            since = base.buffering_since_ms if base.state == "buffering" else now_ms
            updated = replace(
                base, buffering_since_ms=since, backoff_ms=BACKOFF_MIN_MS, last_error=None
            )
            return with_state(updated, "buffering", None, now_ms)
        if keep.state == "failed":
            updated = replace(base, buffering_since_ms=None, last_error="stream failed in SM")
            if not busy:
                plan.deletes.append(Delete(desired.camera_id, keep.stream_id))
                updated = next_backoff(replace(updated, stream_id=None), now_ms)
            return with_state(updated, "failed", "unreachable", now_ms)
        return with_state(replace(base, buffering_since_ms=None), "registering", None, now_ms)

    updated = replace(_apply_desired(base, desired), stream_id=None, buffering_since_ms=None)
    if now_ms >= updated.next_attempt_ms:
        plan.registers.append(
            Register(desired.camera_id, desired.source_uri, desired.buffer_length)
        )
        if updated.state != "failed":
            return with_state(updated, "registering", None, now_ms)
    return updated


def reconcile(
    desired: Mapping[str, Desired],
    streams: Sequence[SMStream],
    rows: Mapping[str, StreamRow],
    open_recordings: Set[str],
    now_ms: int,
) -> Plan:
    """Compare the camera list with SM and the stored rows; return what to change."""
    plan = Plan()
    by_sensor: dict[str, list[SMStream]] = defaultdict(list)
    for stream in streams:
        by_sensor[stream.sensor_id].append(stream)

    owned = set(desired) | set(rows)
    plan.foreign = sorted(sensor for sensor in by_sensor if sensor not in owned)

    for camera_id in sorted(owned):
        wanted = desired.get(camera_id)
        row = rows.get(camera_id)
        sm_streams = by_sensor.get(camera_id, [])
        busy = camera_id in open_recordings

        if wanted is not None and wanted.enabled:
            new = _reconcile_enabled(plan, wanted, row, sm_streams, busy, now_ms)
        else:
            if not busy:
                plan.deletes.extend(Delete(camera_id, s.stream_id) for s in sm_streams)
            if wanted is None:
                if row is None:
                    continue
                if not sm_streams:
                    plan.drops.append(camera_id)
                    continue
                base = row
            else:
                base = _apply_desired(row or _new_row(wanted, now_ms), wanted)
            updated = replace(base, stream_id=None, buffering_since_ms=None)
            new = with_state(updated, "disabled", None, now_ms)

        if new != row:
            plan.rows[camera_id] = new
    return plan


def after_register(row: StreamRow, stream: SMStream, now_ms: int) -> StreamRow:
    updated = replace(row, stream_id=stream.stream_id, last_error=None)
    if stream.state == "buffering":
        return with_state(replace(updated, buffering_since_ms=now_ms), "buffering", None, now_ms)
    if row.state == "failed":
        return updated
    return with_state(updated, "registering", None, now_ms)


def after_register_error(row: StreamRow, error: SMError, now_ms: int) -> StreamRow:
    """SM down: keep the published state and retry later. SM refused: report it."""
    updated = next_backoff(replace(row, stream_id=None, last_error=error.code), now_ms)
    if error.unreachable or error.code == "stream_exists":
        return updated
    return with_state(updated, "failed", "registration_failed", now_ms)


def status_message(row: StreamRow) -> OutboxMessage:
    status = StreamStatus(
        camera_id=row.camera_id,
        state=row.state,
        since=datetime.fromtimestamp(row.since_ms / 1000, UTC),
        reason=row.reason,
    )
    return OutboxMessage(stream_status_topic(row.camera_id), status.model_dump_json(), retain=True)


def clear_message(camera_id: str) -> OutboxMessage:
    """An empty retained payload removes the retained status from the broker."""
    return OutboxMessage(stream_status_topic(camera_id), "", retain=True)


def messages_for(
    old: Mapping[str, StreamRow],
    new_rows: Mapping[str, StreamRow],
    drops: Sequence[str],
    now_ms: int,
) -> list[OutboxMessage]:
    """Status messages for every published change; a dropped camera ends disabled and cleared."""
    messages = []
    for camera_id, row in sorted(new_rows.items()):
        before = old.get(camera_id)
        if before is None or (before.state, before.reason, before.since_ms) != (
            row.state,
            row.reason,
            row.since_ms,
        ):
            messages.append(status_message(row))
    for camera_id in drops:
        before = old.get(camera_id)
        if before is not None and before.state != "disabled":
            messages.append(status_message(with_state(before, "disabled", None, now_ms)))
        messages.append(clear_message(camera_id))
    return messages
