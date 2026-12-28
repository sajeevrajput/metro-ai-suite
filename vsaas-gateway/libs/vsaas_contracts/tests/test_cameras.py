# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

from pathlib import Path

import pytest

from vsaas_contracts.cameras import (
    MAX_CAMERAS,
    MAX_CAMERAS_FILE_BYTES,
    dump_cameras_file,
    parse_cameras_file,
)
from vsaas_contracts.common import ContractError

EXAMPLE = Path(__file__).parents[3] / "config" / "cameras" / "cameras.example.yaml"

VALID = b"""
schema_version: 1
cameras:
  - camera_id: cam-1
    source_uri: rtsp://10.0.0.1/s
    credential_ref: cam-1
  - camera_id: cam-2
    source_uri: rtsp://10.0.0.2/s
    enabled: false
"""


def test_example_file_is_valid() -> None:
    cameras = parse_cameras_file(EXAMPLE.read_bytes())
    assert [c.camera_id for c in cameras.cameras] == ["cam-lobby-01", "cam-door-02"]


def test_defaults() -> None:
    cameras = parse_cameras_file(VALID).by_id()
    assert cameras["cam-1"].enabled is True
    assert cameras["cam-1"].buffer_length_sec is None
    assert cameras["cam-2"].credential_ref is None
    assert cameras["cam-2"].enabled is False


def test_dump_round_trip() -> None:
    cameras = parse_cameras_file(VALID)
    assert parse_cameras_file(dump_cameras_file(cameras)) == cameras


def test_empty_list_is_valid() -> None:
    assert parse_cameras_file(b"schema_version: 1\ncameras: []\n").cameras == ()


def _one(**fields: object) -> bytes:
    lines = ["schema_version: 1", "cameras:", "  - camera_id: cam-1"]
    lines.append("    source_uri: " + str(fields.pop("source_uri", "rtsp://10.0.0.1/s")))
    lines += [f"    {key}: {value}" for key, value in fields.items()]
    return "\n".join(lines).encode()


@pytest.mark.parametrize(
    "fields",
    [
        {"source_uri": "rtsp://user:pw@10.0.0.1/s"},
        {"source_uri": "http://10.0.0.1/s"},
        {"credential_ref": "../../etc/passwd"},
        {"credential_ref": "a/b"},
        {"buffer_length_sec": 4},
        {"buffer_length_sec": 301},
        {"sensor_device_id": "bad id"},
        {"password": "x"},
    ],
)
def test_rejects_invalid_camera(fields: dict[str, object]) -> None:
    with pytest.raises(ContractError):
        parse_cameras_file(_one(**fields))


def test_rejects_duplicate_camera_ids() -> None:
    data = VALID.replace(b"camera_id: cam-2", b"camera_id: cam-1")
    with pytest.raises(ContractError, match="unique"):
        parse_cameras_file(data)


def test_rejects_duplicate_credential_refs() -> None:
    data = VALID + b"    credential_ref: cam-1\n"
    with pytest.raises(ContractError, match="unique"):
        parse_cameras_file(data)


@pytest.mark.parametrize(
    "data",
    [b"", b"- a\n- b\n", b"schema_version: 2\ncameras: []\n", b"cameras: [\n", b"just text"],
)
def test_rejects_bad_documents(data: bytes) -> None:
    with pytest.raises(ContractError):
        parse_cameras_file(data)


def test_rejects_python_tags() -> None:
    with pytest.raises(ContractError):
        parse_cameras_file(b"!!python/object/apply:os.system ['true']\n")


def test_limits() -> None:
    with pytest.raises(ContractError, match="larger than"):
        parse_cameras_file(b"#" * (MAX_CAMERAS_FILE_BYTES + 1))
    entries = "".join(
        f"  - camera_id: c{i}\n    source_uri: rtsp://10.0.0.1/s\n" for i in range(MAX_CAMERAS + 1)
    )
    with pytest.raises(ContractError):
        parse_cameras_file(f"schema_version: 1\ncameras:\n{entries}".encode())
