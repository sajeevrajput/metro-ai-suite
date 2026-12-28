# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

SHELL := /usr/bin/env bash
.SHELLFLAGS := -euo pipefail -c
.DEFAULT_GOAL := help

UV ?= uv
UV_RUN := $(UV) run --locked --all-packages
COMPOSE ?= docker compose
COMPOSE_DEV := $(COMPOSE) --env-file .env -f compose.yml -f compose.dev.yml

PY_PATHS := libs/vsaas_contracts/src libs/vsaas_contracts/tests
SCHEMA_DIR := libs/vsaas_contracts/schemas

.PHONY: help sync lock lint format typecheck test scan schemas check-schemas secrets dev-secrets \
	env dev-up dev-down dev-ps dev-logs

help: ## List the targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-14s %s\n", $$1, $$2}'

sync: ## Create or update the Python environment from uv.lock
	$(UV) sync --locked --all-packages

lock: ## Re-resolve uv.lock after a dependency change
	$(UV) lock

lint: ## Ruff lint and format check, mypy
	$(UV_RUN) ruff check .
	$(UV_RUN) ruff format --check .
	$(UV_RUN) mypy $(PY_PATHS)

format: ## Apply ruff fixes and formatting
	$(UV_RUN) ruff check --fix .
	$(UV_RUN) ruff format .

test: ## Unit and contract tests
	$(UV_RUN) pytest

scan: ## Bandit security scan of the Python sources
	$(UV_RUN) bandit -q -c pyproject.toml -r libs

schemas: ## Regenerate the JSON Schemas from the contract models
	$(UV_RUN) python -m vsaas_contracts.schema $(SCHEMA_DIR)

check-schemas: ## Fail if the committed JSON Schemas are out of date
	$(UV_RUN) python -m vsaas_contracts.schema --check $(SCHEMA_DIR)

secrets: ## Create secrets/ for the runtime stack (values are never printed)
	./scripts/setup-secrets.sh

dev-secrets: ## Same as secrets, plus the simulated camera credential and RTSP simulator config
	./scripts/setup-secrets.sh --dev

env: .env ## Create .env from .env.example (then pin the images)

.env:
	cp .env.example .env
	@echo "Created .env: set STREAM_MANAGER_IMAGE to a pinned version or digest"

dev-up: .env ## Start broker, Stream Manager and the simulated cameras
	$(COMPOSE_DEV) up -d

dev-down: ## Stop the dev stack (volumes are kept)
	$(COMPOSE_DEV) down

dev-ps: ## Show the dev stack
	$(COMPOSE_DEV) ps

dev-logs: ## Follow the dev stack logs
	$(COMPOSE_DEV) logs -f --tail 100
