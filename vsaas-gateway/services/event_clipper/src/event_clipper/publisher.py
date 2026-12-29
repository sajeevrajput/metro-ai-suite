# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Outbox publisher: sends queued messages in order and deletes each one after PUBACK."""

import asyncio
import contextlib
import logging
from collections.abc import Callable
from typing import Final

from event_clipper.mqtt import Publisher, PublishError
from event_clipper.store import Store

log = logging.getLogger(__name__)

BATCH: Final = 50
IDLE_SEC: Final = 5.0
RETRY_MIN_SEC: Final = 0.5
RETRY_MAX_SEC: Final = 10.0


class OutboxPublisher:
    def __init__(self, store: Store, link: Publisher) -> None:
        self._store = store
        self._link = link
        self.last_error: str | None = None

    async def drain_once(self) -> bool:
        """Publish everything queued. Returns False when a publish failed."""
        while True:
            batch = await self._store.pending_messages(BATCH)
            if not batch:
                return True
            for message in batch:
                payload = message.payload.encode()
                try:
                    await self._link.publish(message.topic, payload, message.retain)
                except PublishError as exc:
                    self.last_error = str(exc)
                    context = {"topic": message.topic}
                    log.warning("publish failed, will retry: %s", exc, extra=context)
                    return False
                await self._store.delete_message(message.id)
            self.last_error = None

    async def run(self, beat: Callable[[], None]) -> None:
        delay = RETRY_MIN_SEC
        while True:
            beat()
            if not self._link.connected.is_set():
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._link.connected.wait(), timeout=IDLE_SEC)
                continue
            self._store.messages_added.clear()
            try:
                ok = await self.drain_once()
            except Exception:
                log.exception("outbox publisher error")
                ok = False
            if ok:
                delay = RETRY_MIN_SEC
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._store.messages_added.wait(), timeout=IDLE_SEC)
            else:
                await asyncio.sleep(delay)
                delay = min(delay * 2, RETRY_MAX_SEC)
