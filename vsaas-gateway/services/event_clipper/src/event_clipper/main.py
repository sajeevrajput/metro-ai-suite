# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Entry point: wires the components and runs them until SIGTERM / SIGINT."""

import asyncio
import contextlib
import logging
import os
import signal
import sys

from event_clipper import logs
from event_clipper.cameras import CameraListError, CameraWatcher
from event_clipper.health import TOPIC, HealthState, create_server, offline_payload, publish_health
from event_clipper.mqtt import MqttLink
from event_clipper.publisher import OutboxPublisher
from event_clipper.settings import Settings, SettingsError, read_secret_file
from event_clipper.sm_client import StreamManagerClient
from event_clipper.store import Store
from event_clipper.supervisor import Supervisor, wall_clock_ms

log = logging.getLogger("event_clipper")

LOOPS = ("supervisor", "camera_watch", "publisher", "health")
EXIT_CONFIG = 2


async def run(settings: Settings) -> None:
    password = read_secret_file(settings.mqtt_password_file)
    watcher = CameraWatcher(settings.cameras_file, settings.allowed_networks)
    watcher.load_initial()

    store = Store(settings.state_db, wall_clock_ms)
    await store.open()
    health = HealthState(LOOPS)
    sm = StreamManagerClient(settings.sm_url)
    link = MqttLink(
        settings.mqtt_host,
        settings.mqtt_port,
        settings.mqtt_username,
        password,
        will=(TOPIC, offline_payload()),
    )
    del password
    supervisor = Supervisor(
        watcher=watcher,
        sm=sm,
        store=store,
        health=health,
        credentials_dir=settings.camera_credentials_dir,
        default_buffer_sec=settings.sm_buffer_length_sec,
        ok_interval_sec=settings.stream_check_ok_sec,
        pending_interval_sec=settings.stream_check_pending_sec,
    )
    publisher = OutboxPublisher(store, link)
    server = create_server(health, settings.health_host, settings.health_port)

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGTERM, stop.set)
    loop.add_signal_handler(signal.SIGINT, stop.set)
    loop.add_signal_handler(signal.SIGHUP, supervisor.recheck.set)

    link.start()
    watch = supervisor.watch_cameras(settings.cameras_watch_sec)
    tasks = [
        asyncio.create_task(supervisor.run(), name="supervisor"),
        asyncio.create_task(watch, name="camera_watch"),
        asyncio.create_task(publisher.run(health.beater("publisher")), name="publisher"),
        asyncio.create_task(publish_health(health, link, link.reconnected), name="health"),
        asyncio.create_task(server.serve(), name="http"),
    ]
    stopper = asyncio.create_task(stop.wait(), name="stop")
    log.info("event clipper started")
    try:
        done, _ = await asyncio.wait([*tasks, stopper], return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            if task is not stopper:
                error = task.exception() if not task.cancelled() else None
                log.error("task %s stopped unexpectedly: %r", task.get_name(), error)
                raise SystemExit(1)
    finally:
        log.info("event clipper stopping")
        server.should_exit = True
        for task in [*tasks, stopper]:
            task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.gather(*tasks, stopper, return_exceptions=True)
        await link.stop(final=(TOPIC, offline_payload()))
        await sm.aclose()
        await store.close()


def main() -> int:
    os.umask(0o077)
    try:
        settings = Settings.from_env(os.environ)
    except SettingsError as exc:
        logs.configure("INFO")
        log.error("invalid configuration: %s", exc)
        return EXIT_CONFIG
    logs.configure(settings.log_level)
    try:
        asyncio.run(run(settings))
    except (SettingsError, CameraListError) as exc:
        log.error("cannot start: %s", exc)
        return EXIT_CONFIG
    except SystemExit as exc:
        return int(exc.code or 0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
