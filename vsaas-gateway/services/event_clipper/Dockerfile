# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

# Build context is vsaas-gateway/ (compose.yml); see .dockerignore at that level.
ARG PYTHON_IMAGE=python:3.12.16-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.14.0

FROM ${UV_IMAGE} AS uv

FROM ${PYTHON_IMAGE} AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /src
COPY pyproject.toml uv.lock ./
COPY libs/vsaas_contracts libs/vsaas_contracts
COPY services/event_clipper services/event_clipper
RUN uv sync --frozen --no-dev --no-editable --package event-clipper

FROM ${PYTHON_IMAGE}
RUN groupadd --system --gid 10001 clipper \
    && useradd --system --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin clipper \
    && install -d -o 10001 -g 10001 -m 0700 /var/lib/event-clipper
COPY --from=build /app/.venv /app/.venv
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
USER 10001:10001
ENTRYPOINT ["event-clipper"]
