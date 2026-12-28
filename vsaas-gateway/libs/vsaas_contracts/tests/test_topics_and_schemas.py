# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

from pathlib import Path

import pytest

from vsaas_contracts.common import ContractError
from vsaas_contracts.schema import build_schemas, main
from vsaas_contracts.topics import (
    analytics_events_topic,
    camera_id_from_topic,
    clip_status_topic,
    health_topic,
    stream_status_topic,
    thumbnail_topic,
)

SCHEMA_DIR = Path(__file__).parents[1] / "schemas"


def test_topics() -> None:
    assert analytics_events_topic("cam-1") == "analytics/v1/cam-1/events"
    assert clip_status_topic("cam-1") == "clips/v1/cam-1/status"
    assert thumbnail_topic("cam-1") == "thumbnails/v1/cam-1"
    assert stream_status_topic("cam-1") == "streams/v1/cam-1/status"
    assert health_topic("event-clipper") == "health/v1/event-clipper"


@pytest.mark.parametrize("camera_id", ["+", "#", "cam/1", "", "cam 1"])
def test_topics_reject_wildcards(camera_id: str) -> None:
    with pytest.raises(ContractError):
        analytics_events_topic(camera_id)
    with pytest.raises(ContractError):
        health_topic(camera_id)


def test_camera_id_from_topic() -> None:
    assert camera_id_from_topic("analytics/v1/cam-1/events") == "cam-1"
    assert camera_id_from_topic("analytics/v2/cam-1/events") is None
    assert camera_id_from_topic("analytics/v1/cam.1/events") is None
    assert camera_id_from_topic("analytics") is None


def test_committed_schemas_are_current() -> None:
    assert main(["--check", str(SCHEMA_DIR)]) == 0, "run make schemas"


def test_every_schema_has_dialect_and_title() -> None:
    for name, content in build_schemas().items():
        assert '"$schema": "https://json-schema.org/draft/2020-12/schema"' in content, name
        assert '"title"' in content, name
