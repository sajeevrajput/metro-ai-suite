# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Health: /healthz, /readyz and the retained health topic (edge LLD 8.5, 12)."""

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable, Iterable, Iterator
from datetime import UTC, datetime
from typing import Final

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from event_clipper.mqtt import Publisher, PublishError
from vsaas_contracts import Health
from vsaas_contracts.topics import health_topic

log = logging.getLogger(__name__)

COMPONENT: Final = "event-clipper"
TOPIC: Final = health_topic(COMPONENT)
LOOP_MAX_AGE_SEC: Final = 60.0
SM_MAX_AGE_SEC: Final = 30.0
PUBLISH_INTERVAL_SEC: Final = 5.0


class HealthState:
    def __init__(self, loops: Iterable[str], clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._beats = {name: clock() for name in loops}
        self.mqtt_connected = False
        self.db_ok = True
        self.sm_ok_at: float | None = None
        self.sm_checked = False
        self.camera_problem: str | None = None

    def beat(self, name: str) -> None:
        self._beats[name] = self._clock()

    def beater(self, name: str) -> Callable[[], None]:
        return lambda: self.beat(name)

    def alive(self) -> dict[str, bool]:
        now = self._clock()
        return {name: now - beat <= LOOP_MAX_AGE_SEC for name, beat in self._beats.items()}

    def sm_ok(self) -> bool:
        return self.sm_ok_at is not None and self._clock() - self.sm_ok_at <= SM_MAX_AGE_SEC

    def readiness(self) -> dict[str, bool]:
        return {
            "mqtt_connected": self.mqtt_connected,
            "database": self.db_ok,
            "stream_manager": self.sm_ok(),
            "loops": all(self.alive().values()),
        }

    def problems(self) -> tuple[str, ...]:
        found = set()
        if self.camera_problem:
            found.add(self.camera_problem)
        if self.sm_checked and not self.sm_ok():
            found.add("sm_unreachable")
        if not self.db_ok:
            found.add("database_error")
        if not all(self.alive().values()):
            found.add("loop_stalled")
        return tuple(sorted(found))

    def message(self) -> Health:
        problems = self.problems()
        return Health(
            component=COMPONENT,
            status="degraded" if problems else "online",
            ts=datetime.now(UTC),
            problems=problems,
        )


def offline_payload() -> bytes:
    return Health(component=COMPONENT, status="offline").model_dump_json().encode()


def create_app(state: HealthState) -> Starlette:
    async def healthz(_: Request) -> JSONResponse:
        loops = state.alive()
        ok = all(loops.values())
        return JSONResponse({"alive": ok, "loops": loops}, status_code=200 if ok else 503)

    async def readyz(_: Request) -> JSONResponse:
        checks = state.readiness()
        ok = all(checks.values())
        return JSONResponse({"ready": ok, "checks": checks}, status_code=200 if ok else 503)

    return Starlette(routes=[Route("/healthz", healthz), Route("/readyz", readyz)])


class _Server(uvicorn.Server):
    @contextlib.contextmanager
    def capture_signals(self) -> Iterator[None]:
        # The service handles SIGTERM / SIGHUP itself.
        yield


def create_server(state: HealthState, host: str, port: int) -> uvicorn.Server:
    config = uvicorn.Config(
        create_app(state),
        host=host,
        port=port,
        lifespan="off",
        access_log=False,
        server_header=False,
        date_header=False,
        log_config=None,
    )
    return _Server(config)


async def publish_health(state: HealthState, link: Publisher, reconnected: asyncio.Event) -> None:
    """Publish the retained health message on change and after every reconnect."""
    last: tuple[str, tuple[str, ...]] | None = None
    while True:
        state.beat("health")
        state.mqtt_connected = link.connected.is_set()
        message = state.message()
        current = (message.status, message.problems)
        if link.connected.is_set() and (current != last or reconnected.is_set()):
            reconnected.clear()
            try:
                await link.publish(TOPIC, message.model_dump_json().encode(), retain=True)
                if current != last:
                    problems = list(message.problems)
                    log.info("health %s", message.status, extra={"problems": problems})
                last = current
            except PublishError:
                last = None
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(reconnected.wait(), timeout=PUBLISH_INTERVAL_SEC)
