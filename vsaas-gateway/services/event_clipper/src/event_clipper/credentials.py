# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Camera credential checks (edge LLD 17.3). Only the content hash is kept, never the password."""

from dataclasses import dataclass
from pathlib import Path

from vsaas_contracts import CameraConfig, ContractError, read_credential_file
from vsaas_contracts.streams import StreamFailReason

# Stream Manager RC-1-2026.03 accepts no credentials (edge LLD 2.1, O15).
SM_ACCEPTS_CREDENTIALS = False


@dataclass(frozen=True)
class CredentialCheck:
    version: str | None = None
    problem: StreamFailReason | None = None


def check_credential(camera: CameraConfig, credentials_dir: Path) -> CredentialCheck:
    if camera.credential_ref is None:
        return CredentialCheck()
    try:
        _, version = read_credential_file(credentials_dir, camera.credential_ref)
    except ContractError:
        return CredentialCheck(problem="credentials_missing")
    if not SM_ACCEPTS_CREDENTIALS:
        return CredentialCheck(version=version, problem="credentials_unsupported")
    return CredentialCheck(version=version)
