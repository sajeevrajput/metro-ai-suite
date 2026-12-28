# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Export the contracts as JSON Schema files.

Usage: python -m vsaas_contracts.schema [--check] <output-dir>
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Final

from pydantic import TypeAdapter

from vsaas_contracts.cameras import CamerasFile
from vsaas_contracts.clips import ClipStatus
from vsaas_contracts.credentials import CameraCredential
from vsaas_contracts.events import ANALYTICS_EVENT_ADAPTER
from vsaas_contracts.health import Health
from vsaas_contracts.streams import StreamStatus
from vsaas_contracts.thumbnails import ThumbnailReady

JSON_SCHEMA_DIALECT: Final = "https://json-schema.org/draft/2020-12/schema"

_SCHEMAS: Final[dict[str, TypeAdapter[Any]]] = {
    "analytics-event": ANALYTICS_EVENT_ADAPTER,
    "clip-status": TypeAdapter(ClipStatus),
    "thumbnail-ready": TypeAdapter(ThumbnailReady),
    "stream-status": TypeAdapter(StreamStatus),
    "health": TypeAdapter(Health),
    "cameras-file": TypeAdapter(CamerasFile),
    "camera-credential": TypeAdapter(CameraCredential),
}


def build_schemas() -> dict[str, str]:
    """File name to file content for every contract."""
    files = {}
    for name, adapter in _SCHEMAS.items():
        schema = {"$schema": JSON_SCHEMA_DIALECT, "title": name, **adapter.json_schema()}
        files[f"{name}.schema.json"] = json.dumps(schema, indent=2, sort_keys=True) + "\n"
    return files


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_dir", type=Path)
    parser.add_argument("--check", action="store_true", help="fail if files are out of date")
    args = parser.parse_args(argv)

    files = build_schemas()
    if args.check:
        stale = [
            name
            for name, content in files.items()
            if not (args.output_dir / name).is_file()
            or (args.output_dir / name).read_text() != content
        ]
        if stale:
            print(f"out of date: {', '.join(stale)}; run make schemas", file=sys.stderr)
            return 1
        return 0

    args.output_dir.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        (args.output_dir / name).write_text(content)
    return 0


if __name__ == "__main__":
    sys.exit(main())
