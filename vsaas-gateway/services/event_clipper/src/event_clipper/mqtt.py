# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""MQTT link: paho-mqtt in its own network thread, bridged to asyncio (edge LLD 8, spike S1)."""

import asyncio
import logging
import threading
from typing import Any, Final, Protocol

import paho.mqtt.client as mqtt
from paho.mqtt.enums import CallbackAPIVersion
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.properties import Properties
from paho.mqtt.reasoncodes import ReasonCode

log = logging.getLogger(__name__)

CLIENT_ID: Final = "event-clipper"
SESSION_EXPIRY_SEC: Final = 7 * 24 * 3600
PUBLISH_TIMEOUT_SEC: Final = 10.0


class PublishError(Exception):
    """The broker did not confirm the message."""


class Publisher(Protocol):
    @property
    def connected(self) -> asyncio.Event: ...

    async def publish(self, topic: str, payload: bytes, retain: bool) -> None: ...


class MqttLink:
    def __init__(
        self,
        host: str,
        port: int,
        username: str,
        password: str,
        will: tuple[str, bytes],
    ) -> None:
        self._host = host
        self._port = port
        self._loop: asyncio.AbstractEventLoop | None = None
        self._lock = threading.Lock()
        self._waiting: dict[int, asyncio.Future[None]] = {}
        self._early: dict[int, ReasonCode | int] = {}
        self._connected = asyncio.Event()
        self.reconnected = asyncio.Event()

        # manual_ack: the P2 consumer acknowledges events only after they are stored
        self._client = mqtt.Client(
            CallbackAPIVersion.VERSION2,
            client_id=CLIENT_ID,
            protocol=mqtt.MQTTv5,
            manual_ack=True,
        )
        self._client.username_pw_set(username, password)
        self._client.will_set(will[0], will[1], qos=1, retain=True)
        self._client.reconnect_delay_set(min_delay=1, max_delay=30)
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._client.on_publish = self._on_publish

    @property
    def connected(self) -> asyncio.Event:
        return self._connected

    def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        properties = Properties(PacketTypes.CONNECT)  # type: ignore[no-untyped-call]
        properties.SessionExpiryInterval = SESSION_EXPIRY_SEC
        self._client.connect_async(
            self._host, self._port, keepalive=30, clean_start=False, properties=properties
        )
        self._client.loop_start()

    async def stop(self, final: tuple[str, bytes] | None = None) -> None:
        if final is not None and self._connected.is_set():
            try:
                await self.publish(final[0], final[1], retain=True)
            except PublishError:
                log.warning("could not publish the final health message")
        self._client.disconnect()
        self._client.loop_stop()

    def _call(self, callback: Any, *args: Any) -> None:
        if self._loop is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(callback, *args)

    def _on_connect(self, _c: mqtt.Client, _u: Any, _f: Any, reason: ReasonCode, _p: Any) -> None:
        if reason.is_failure:
            log.error("broker refused the connection: %s", reason.getName())
            return
        log.info("connected to the broker")
        self._call(self._set_connected, True)

    def _on_disconnect(
        self, _c: mqtt.Client, _u: Any, _f: Any, reason: ReasonCode, _p: Any
    ) -> None:
        log.warning("disconnected from the broker: %s", reason.getName())
        self._call(self._set_connected, False)

    def _set_connected(self, value: bool) -> None:
        if value:
            self._connected.set()
            self.reconnected.set()
        else:
            self._connected.clear()
            with self._lock:
                waiting, self._waiting = self._waiting, {}
                self._early.clear()
            for future in waiting.values():
                if not future.done():
                    future.set_exception(PublishError("disconnected"))

    def _on_publish(
        self, _c: mqtt.Client, _u: Any, mid: int, reason: ReasonCode | int, _p: Any
    ) -> None:
        with self._lock:
            future = self._waiting.pop(mid, None)
            if future is None:
                self._early[mid] = reason
                return
        self._call(_resolve, future, reason)

    async def publish(self, topic: str, payload: bytes, retain: bool) -> None:
        """Publish with QoS 1 and wait for the broker's PUBACK."""
        if not self._connected.is_set():
            raise PublishError("not connected")
        future: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        info = self._client.publish(topic, payload, qos=1, retain=retain)
        if info.rc != mqtt.MQTT_ERR_SUCCESS:
            raise PublishError(mqtt.error_string(info.rc))
        with self._lock:
            early = self._early.pop(info.mid, None)
            if early is None:
                self._waiting[info.mid] = future
        if early is not None:
            _resolve(future, early)
        try:
            await asyncio.wait_for(future, PUBLISH_TIMEOUT_SEC)
        except TimeoutError:
            with self._lock:
                self._waiting.pop(info.mid, None)
            raise PublishError("no PUBACK in time") from None


def _resolve(future: asyncio.Future[None], reason: ReasonCode | int) -> None:
    if future.done():
        return
    if isinstance(reason, ReasonCode) and reason.is_failure:
        future.set_exception(PublishError(reason.getName()))
    else:
        future.set_result(None)
