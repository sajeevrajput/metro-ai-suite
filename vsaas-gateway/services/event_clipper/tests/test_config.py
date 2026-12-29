# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

import json
import logging
from pathlib import Path

import pytest
from ec_testkit import write_cameras, write_credential

from event_clipper import credentials
from event_clipper.cameras import (
    PROBLEM_MISSING,
    PROBLEM_RELOAD_FAILED,
    CameraListError,
    CameraWatcher,
)
from event_clipper.credentials import check_credential
from event_clipper.logs import JsonFormatter, uri_for_log
from event_clipper.settings import Settings, SettingsError, read_secret_file
from vsaas_contracts import CameraConfig, parse_cidrs

CAM = {"camera_id": "cam-1", "source_uri": "rtsp://10.0.0.1/s"}


# Settings


def test_settings_defaults() -> None:
    settings = Settings.from_env({})
    assert settings.mqtt_host == "mqtt-broker"
    assert settings.health_host == "127.0.0.1"
    assert settings.allowed_networks == ()


def test_settings_from_env() -> None:
    settings = Settings.from_env(
        {"MQTT_PORT": "1884", "SM_URL": "http://sm:8080/v1/", "CAMERA_ALLOWED_CIDRS": "10.0.0.0/8"}
    )
    assert settings.mqtt_port == 1884
    assert settings.sm_url == "http://sm:8080/v1"
    assert len(settings.allowed_networks) == 1


@pytest.mark.parametrize(
    ("env", "field"),
    [
        ({"MQTT_PORT": "0"}, "MQTT_PORT"),
        ({"SM_URL": "http://user:pw@sm/v1"}, "SM_URL"),
        ({"SM_URL": "ftp://sm/v1"}, "SM_URL"),
        ({"CAMERA_ALLOWED_CIDRS": "10.0.0.1/8"}, "CAMERA_ALLOWED_CIDRS"),
        ({"STREAM_CHECK_PENDING_SEC": "20"}, "SETTINGS"),
        ({"LOG_LEVEL": "TRACE"}, "LOG_LEVEL"),
    ],
)
def test_settings_rejects(env: dict[str, str], field: str) -> None:
    with pytest.raises(SettingsError, match=field):
        Settings.from_env(env)


def test_settings_error_hides_values() -> None:
    with pytest.raises(SettingsError) as excinfo:
        Settings.from_env({"SM_URL": "http://user:secret-value@sm/v1"})
    assert "secret-value" not in str(excinfo.value)


def test_read_secret_file(tmp_path: Path) -> None:
    path = tmp_path / "pw"
    path.write_text("s3cret\n")
    assert read_secret_file(path) == "s3cret"
    path.write_text("")
    with pytest.raises(SettingsError, match="empty"):
        read_secret_file(path)
    path.write_text("x" * 2000)
    with pytest.raises(SettingsError, match="too large"):
        read_secret_file(path)
    with pytest.raises(SettingsError, match="cannot read"):
        read_secret_file(tmp_path / "missing")


# Camera list


def test_dev_camera_list_is_valid() -> None:
    dev_file = Path(__file__).parents[3] / "config" / "cameras" / "cameras.dev.yaml"
    watcher = CameraWatcher(dev_file, ())
    watcher.load_initial()
    assert sorted(watcher.current.cameras) == ["cam-auth", "cam-open"]


def test_missing_file_at_start(tmp_path: Path) -> None:
    watcher = CameraWatcher(tmp_path / "cameras.yaml", ())
    watcher.load_initial()
    assert watcher.current.cameras == {}
    assert watcher.problem == PROBLEM_MISSING


def test_invalid_file_at_start_refuses(tmp_path: Path) -> None:
    path = tmp_path / "cameras.yaml"
    path.write_text("schema_version: 2\n")
    with pytest.raises(CameraListError):
        CameraWatcher(path, ()).load_initial()


def test_reload_cycle(tmp_path: Path) -> None:
    path = tmp_path / "cameras.yaml"
    write_cameras(path, CAM)
    watcher = CameraWatcher(path, ())
    watcher.load_initial()
    assert list(watcher.current.cameras) == ["cam-1"]
    assert watcher.check() is False

    write_cameras(path, CAM, {"camera_id": "cam-2", "source_uri": "rtsp://10.0.0.2/s"})
    assert watcher.check() is True
    assert sorted(watcher.current.cameras) == ["cam-1", "cam-2"]

    path.write_text("cameras: [\n")
    assert watcher.check() is False
    assert watcher.problem == PROBLEM_RELOAD_FAILED
    assert sorted(watcher.current.cameras) == ["cam-1", "cam-2"]

    path.unlink()
    assert watcher.check() is False
    assert watcher.problem == PROBLEM_MISSING
    assert sorted(watcher.current.cameras) == ["cam-1", "cam-2"]

    write_cameras(path, CAM)
    assert watcher.check() is True
    assert watcher.problem is None


def test_allowlist_rejects_whole_list(tmp_path: Path) -> None:
    path = tmp_path / "cameras.yaml"
    write_cameras(path, CAM)
    watcher = CameraWatcher(path, parse_cidrs("10.0.0.0/24"))
    watcher.load_initial()
    write_cameras(path, CAM, {"camera_id": "cam-x", "source_uri": "rtsp://192.168.1.5/s"})
    assert watcher.check() is False
    assert watcher.problem == PROBLEM_RELOAD_FAILED
    assert list(watcher.current.cameras) == ["cam-1"]


# Credentials


def test_credential_checks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def cam(ref: str | None) -> CameraConfig:
        return CameraConfig(camera_id="cam-1", source_uri="rtsp://10.0.0.1/s", credential_ref=ref)

    assert check_credential(cam(None), tmp_path).problem is None
    assert check_credential(cam("cam-1"), tmp_path).problem == "credentials_missing"

    write_credential(tmp_path, "cam-1")
    result = check_credential(cam("cam-1"), tmp_path)
    assert result.problem == "credentials_unsupported"
    assert result.version is not None
    assert len(result.version) == 12

    monkeypatch.setattr(credentials, "SM_ACCEPTS_CREDENTIALS", True)
    result = check_credential(cam("cam-1"), tmp_path)
    assert result.problem is None
    assert result.version is not None


# Logging


def test_uri_for_log_strips_secrets() -> None:
    assert uri_for_log("rtsp://u:pw@10.0.0.1:554/s?token=x") == "rtsp://10.0.0.1:554/s"


def test_json_formatter_allow_list() -> None:
    record = logging.LogRecord("x", logging.INFO, __file__, 1, "hello %s", ("you",), None)
    record.camera_id = "cam-1"
    record.username = "should-not-appear"
    entry = json.loads(JsonFormatter().format(record))
    assert entry["msg"] == "hello you"
    assert entry["camera_id"] == "cam-1"
    assert "username" not in entry
