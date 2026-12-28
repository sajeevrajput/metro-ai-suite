# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Per-camera credential files `{credential_ref}.json` (edge LLD 17)."""

import hashlib
import json
import os
import stat
from pathlib import Path
from typing import Annotated, Final, Literal

from pydantic import Field, SecretStr, StringConstraints, TypeAdapter, ValidationError

from vsaas_contracts.common import ContractError, ContractModel, CredentialRef, summarize

MAX_CREDENTIAL_FILE_BYTES: Final = 4096
CREDENTIAL_FIELD_MAX_LENGTH: Final = 256

_REF_ADAPTER: Final = TypeAdapter(CredentialRef)


class CredentialFileError(ContractError):
    """The credential file is missing, unreadable, not a regular file or too large."""


class CameraCredential(ContractModel):
    """Camera login. The password is a SecretStr: it is masked in repr, str and model_dump."""

    schema_version: Literal[1] = 1
    username: Annotated[
        str, StringConstraints(min_length=1, max_length=CREDENTIAL_FIELD_MAX_LENGTH)
    ]
    password: SecretStr = Field(min_length=1, max_length=CREDENTIAL_FIELD_MAX_LENGTH)


def credential_version(raw: bytes) -> str:
    """Short content hash stored as `cred_version`; a change triggers re-registration."""
    return hashlib.sha256(raw).hexdigest()[:12]


def credential_path(base_dir: Path, credential_ref: str) -> Path:
    """`{base_dir}/{credential_ref}.json`; the reference pattern rules out path traversal."""
    try:
        ref = _REF_ADAPTER.validate_python(credential_ref)
    except ValidationError as exc:
        raise ContractError(f"credential_ref {summarize(exc)}") from None
    return base_dir / f"{ref}.json"


def parse_credential(raw: bytes) -> CameraCredential:
    if len(raw) > MAX_CREDENTIAL_FILE_BYTES:
        raise ContractError(f"credential file larger than {MAX_CREDENTIAL_FILE_BYTES} bytes")
    try:
        return CameraCredential.model_validate_json(raw)
    except ValidationError as exc:
        raise ContractError(summarize(exc)) from None


def read_credential_file(base_dir: Path, credential_ref: str) -> tuple[CameraCredential, str]:
    """Read and validate a credential file without following symlinks.

    Returns the credential and its `cred_version`. Raises CredentialFileError when the file
    cannot be used and ContractError when its content is invalid.
    """
    path = credential_path(base_dir, credential_ref)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        raise CredentialFileError(f"credential file for {credential_ref!r} is missing") from None
    except OSError:
        raise CredentialFileError(f"credential file for {credential_ref!r} is unreadable") from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise CredentialFileError(f"credential file for {credential_ref!r} is not a file")
        raw = os.read(fd, MAX_CREDENTIAL_FILE_BYTES + 1)
    finally:
        os.close(fd)
    if len(raw) > MAX_CREDENTIAL_FILE_BYTES:
        raise CredentialFileError(f"credential file for {credential_ref!r} is too large")
    return parse_credential(raw), credential_version(raw)


def dump_credential(credential: CameraCredential) -> bytes:
    """Serialise with the real password, for the provisioning writer only."""
    document = {
        "schema_version": credential.schema_version,
        "username": credential.username,
        "password": credential.password.get_secret_value(),
    }
    return json.dumps(document, indent=2).encode() + b"\n"
