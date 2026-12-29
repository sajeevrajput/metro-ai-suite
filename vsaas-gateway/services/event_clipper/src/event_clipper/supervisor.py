# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Stream supervisor: makes SM's streams match the camera list (edge LLD 5)."""

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable, Set
from pathlib import Path

from event_clipper.cameras import CameraWatcher
from event_clipper.credentials import check_credential
from event_clipper.health import HealthState
from event_clipper.logs import uri_for_log
from event_clipper.reconcile import (
    Desired,
    after_register,
    after_register_error,
    messages_for,
    reconcile,
)
from event_clipper.sm_client import SMError, StreamManagerClient
from event_clipper.store import Store, StreamRow

log = logging.getLogger(__name__)


def wall_clock_ms() -> int:
    return time.time_ns() // 1_000_000


class Supervisor:
    def __init__(
        self,
        *,
        watcher: CameraWatcher,
        sm: StreamManagerClient,
        store: Store,
        health: HealthState,
        credentials_dir: Path,
        default_buffer_sec: int,
        ok_interval_sec: float,
        pending_interval_sec: float,
        open_recordings: Callable[[], Set[str]] = frozenset,
        clock_ms: Callable[[], int] = wall_clock_ms,
    ) -> None:
        self._watcher = watcher
        self._sm = sm
        self._store = store
        self._health = health
        self._credentials_dir = credentials_dir
        self._default_buffer = default_buffer_sec
        self._ok_interval = ok_interval_sec
        self._pending_interval = pending_interval_sec
        self._open_recordings = open_recordings
        self._clock_ms = clock_ms
        self._foreign_logged: set[str] = set()
        self.wake = asyncio.Event()
        self.recheck = asyncio.Event()

    def desired(self) -> dict[str, Desired]:
        result = {}
        for camera_id, camera in self._watcher.current.cameras.items():
            check = check_credential(camera, self._credentials_dir)
            result[camera_id] = Desired(
                camera_id=camera_id,
                source_uri=camera.source_uri,
                buffer_length=camera.buffer_length_sec or self._default_buffer,
                enabled=camera.enabled,
                cred_version=check.version,
                credential_problem=check.problem,
            )
        return result

    async def run_once(self) -> bool:
        """One reconcile cycle. Returns True when every enabled camera is settled."""
        desired = self.desired()
        try:
            streams = await self._sm.list_streams()
        except SMError as exc:
            self._health.sm_checked = True
            log.warning("Stream Manager not available: %s", exc, extra={"error_code": exc.code})
            return False
        self._health.sm_checked = True
        self._health.sm_ok_at = time.monotonic()

        rows = await self._store.load_streams()
        now = self._clock_ms()
        plan = reconcile(desired, streams, rows, self._open_recordings(), now)

        for sensor in plan.foreign:
            if sensor not in self._foreign_logged:
                self._foreign_logged.add(sensor)
                log.info("ignoring a stream of another SM user", extra={"camera_id": sensor})

        for delete in plan.deletes:
            context = {"camera_id": delete.camera_id, "stream_id": delete.stream_id}
            try:
                await self._sm.delete_stream(delete.stream_id)
                log.info("stream deleted", extra=context)
            except SMError as exc:
                log.warning("stream delete failed: %s", exc, extra=context)

        new_rows = dict(plan.rows)
        for register in plan.registers:
            row = new_rows.get(register.camera_id) or rows[register.camera_id]
            new_rows[register.camera_id] = await self._register(row)

        messages = messages_for(rows, new_rows, plan.drops, self._clock_ms())
        try:
            await self._store.commit(list(new_rows.values()), plan.drops, messages)
            self._health.db_ok = True
        except Exception:
            self._health.db_ok = False
            raise
        for row in new_rows.values():
            before = rows.get(row.camera_id)
            if before is None or (before.state, before.reason) != (row.state, row.reason):
                log.info(
                    "stream %s",
                    row.state,
                    extra={"camera_id": row.camera_id, "state": row.state, "reason": row.reason},
                )

        effective = {**rows, **new_rows}
        return all(
            camera_id in effective and effective[camera_id].state == "buffering"
            for camera_id, wanted in desired.items()
            if wanted.enabled and wanted.credential_problem is None
        )

    async def _register(self, row: StreamRow) -> StreamRow:
        context = {"camera_id": row.camera_id, "uri": uri_for_log(row.source_uri)}
        try:
            stream = await self._sm.create_stream(row.camera_id, row.source_uri, row.buffer_length)
        except SMError as exc:
            log.warning("stream registration failed: %s", exc, extra=context)
            return after_register_error(row, exc, self._clock_ms())
        log.info("stream registered", extra={**context, "stream_id": stream.stream_id})
        return after_register(row, stream, self._clock_ms())

    async def watch_cameras(self, interval_sec: float) -> None:
        """Reload the camera list on change (ADR-033); `recheck` (SIGHUP) forces a check."""
        while True:
            self._health.beat("camera_watch")
            if self._watcher.check():
                self.wake.set()
            self._health.camera_problem = self._watcher.problem
            self.recheck.clear()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.recheck.wait(), timeout=interval_sec)

    async def run(self) -> None:
        while True:
            self._health.beat("supervisor")
            self.wake.clear()
            try:
                settled = await self.run_once()
            except Exception:
                log.exception("supervisor cycle failed")
                settled = False
            interval = self._ok_interval if settled else self._pending_interval
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.wake.wait(), timeout=interval)
