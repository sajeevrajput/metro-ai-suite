# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import json
import os
from pathlib import Path

import pytest

from vsaas_contracts.common import ContractError
from vsaas_contracts.credentials import (
    MAX_CREDENTIAL_FILE_BYTES,
    CameraCredential,
    CredentialFileError,
    credential_path,
    dump_credential,
    read_credential_file,
)

CANARY = "canary-Pw-7731"


def _write(directory: Path, ref: str, document: object) -> Path:
    path = directory / f"{ref}.json"
    path.write_text(json.dumps(document))
    return path


def test_read_valid_file(tmp_path: Path) -> None:
    _write(tmp_path, "cam-1", {"schema_version": 1, "username": "viewer", "password": CANARY})
    credential, version = read_credential_file(tmp_path, "cam-1")
    assert credential.username == "viewer"
    assert credential.password.get_secret_value() == CANARY
    assert len(version) == 12


def test_version_changes_with_content(tmp_path: Path) -> None:
    _write(tmp_path, "cam-1", {"schema_version": 1, "username": "viewer", "password": "a"})
    _, first = read_credential_file(tmp_path, "cam-1")
    _write(tmp_path, "cam-1", {"schema_version": 1, "username": "viewer", "password": "b"})
    _, second = read_credential_file(tmp_path, "cam-1")
    assert first != second


def test_password_never_shown(tmp_path: Path) -> None:
    credential = CameraCredential(username="viewer", password=CANARY)  # type: ignore[arg-type]
    for text in (repr(credential), str(credential), credential.model_dump_json()):
        assert CANARY not in text


def test_invalid_content_does_not_leak_password(tmp_path: Path) -> None:
    _write(tmp_path, "cam-1", {"schema_version": 1, "username": "", "password": CANARY})
    with pytest.raises(ContractError) as excinfo:
        read_credential_file(tmp_path, "cam-1")
    assert CANARY not in str(excinfo.value)
    assert excinfo.value.__cause__ is None


def test_too_long_password_does_not_leak(tmp_path: Path) -> None:
    secret = CANARY * 30
    _write(tmp_path, "cam-1", {"schema_version": 1, "username": "viewer", "password": secret})
    with pytest.raises(ContractError) as excinfo:
        read_credential_file(tmp_path, "cam-1")
    assert CANARY not in str(excinfo.value)


@pytest.mark.parametrize("ref", ["../cam", "/etc/passwd", "a/b", "", "cam.1", "x" * 65])
def test_path_traversal_rejected(tmp_path: Path, ref: str) -> None:
    with pytest.raises(ContractError):
        credential_path(tmp_path, ref)


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(CredentialFileError, match="missing"):
        read_credential_file(tmp_path, "cam-1")


def test_symlink_rejected(tmp_path: Path) -> None:
    target = _write(tmp_path, "real", {"schema_version": 1, "username": "u", "password": "p"})
    (tmp_path / "cam-1.json").symlink_to(target)
    with pytest.raises(CredentialFileError):
        read_credential_file(tmp_path, "cam-1")


def test_directory_rejected(tmp_path: Path) -> None:
    (tmp_path / "cam-1.json").mkdir()
    with pytest.raises(CredentialFileError):
        read_credential_file(tmp_path, "cam-1")


def test_oversized_file_rejected(tmp_path: Path) -> None:
    (tmp_path / "cam-1.json").write_bytes(b" " * (MAX_CREDENTIAL_FILE_BYTES + 1))
    with pytest.raises(CredentialFileError, match="too large"):
        read_credential_file(tmp_path, "cam-1")


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file modes")
def test_unreadable_file(tmp_path: Path) -> None:
    path = _write(tmp_path, "cam-1", {"schema_version": 1, "username": "u", "password": "p"})
    path.chmod(0)
    with pytest.raises(CredentialFileError, match="unreadable"):
        read_credential_file(tmp_path, "cam-1")


def test_extra_fields_rejected(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "cam-1",
        {"schema_version": 1, "username": "u", "password": "p", "uri": "rtsp://x"},
    )
    with pytest.raises(ContractError):
        read_credential_file(tmp_path, "cam-1")


def test_dump_round_trip(tmp_path: Path) -> None:
    credential = CameraCredential(username="viewer", password=CANARY)  # type: ignore[arg-type]
    (tmp_path / "cam-1.json").write_bytes(dump_credential(credential))
    loaded, _ = read_credential_file(tmp_path, "cam-1")
    assert loaded.password.get_secret_value() == CANARY
