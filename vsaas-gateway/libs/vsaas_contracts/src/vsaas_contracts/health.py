# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Component health on `health/v1/{component}`, retained, also used as Last Will (edge LLD 8.5)."""

from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from vsaas_contracts.common import ContractModel, UtcTimestamp

COMPONENT_PATTERN = r"^[a-z0-9-]{1,32}$"

Component = Annotated[str, StringConstraints(pattern=COMPONENT_PATTERN)]
ProblemCode = Annotated[str, StringConstraints(pattern=r"^[a-z0-9_]{1,64}$")]
HealthState = Literal["online", "degraded", "offline"]


class Health(ContractModel):
    """Health of one edge component. Problems are short codes, never free text or values."""

    schema_version: Literal[1] = 1
    component: Component
    status: HealthState
    ts: UtcTimestamp | None = None
    problems: tuple[ProblemCode, ...] = Field(default=(), max_length=32)
