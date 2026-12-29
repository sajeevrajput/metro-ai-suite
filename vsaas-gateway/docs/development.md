# Development Guide

How to set up a development machine, which tools the project uses and why, and the rules that
apply to all code in this folder.

## Prerequisites

| Requirement | Notes |
|-------------|-------|
| Linux host | Ubuntu 24.04 is used for development |
| Python 3.12 | `requires-python = ">=3.12,<3.13"` |
| GNU Make | All commands go through the `Makefile` |
| Docker Engine + Compose v2 | Dev stack, ShellCheck and the secrets script |
| uv | See below |

## Install uv

If uv is already installed system-wide, nothing is needed. Otherwise install it into a private
virtual environment; this needs no `sudo` and leaves the system Python untouched (Ubuntu 24.04
refuses `pip install` into the system Python):

```bash
python3 -m venv ~/.local/share/vsaas-tools
~/.local/share/vsaas-tools/bin/pip install uv
export PATH="$HOME/.local/share/vsaas-tools/bin:$PATH"   # add to ~/.bashrc
```

Without the `PATH` change, pass it per call: `make lint UV=~/.local/share/vsaas-tools/bin/uv`.
A `make: uv: No such file or directory` error (exit code 2) means uv is not on `PATH`.

## Setup

```bash
cd vsaas-gateway
make sync                 # creates .venv from uv.lock
make lint test scan       # all checks must pass before a commit
```

Optional pre-commit hooks (run from the repository root):

```bash
uvx pre-commit run -c vsaas-gateway/.pre-commit-config.yaml --all-files
```

## Daily workflow

| Task | Command |
|------|---------|
| Format and fix | `make format` |
| Check | `make lint test scan check-schemas` |
| Add or change a dependency | edit the package's `pyproject.toml`, then `make lock sync` and commit `uv.lock` |
| Change a contract model | edit `libs/vsaas_contracts`, then `make schemas` and commit the JSON files |
| Run one test | `uv run --locked --all-packages pytest libs/vsaas_contracts/tests/test_events.py -k oversized` |
| Integration tests | `make dev-cameras dev-up`, then `make test-integration` (marked `integration`, skipped by `make test`) |
| Rebuild and restart a service | `make dev-up` (builds changed images) |

Every `make` target uses `uv run --locked`: if `pyproject.toml` and `uv.lock` disagree the command
fails instead of silently installing other versions.

## Tools and why they were chosen

### Environment and packaging

| Tool | Use | Reason |
|------|-----|--------|
| uv | Environment, dependency resolution, `uv.lock`, running tools | Fast; the lock file pins every direct and transitive dependency with hashes, so every machine and CI installs the same versions (pinned dependencies are a security requirement). The LLD Dockerfiles also install with uv |
| uv workspace | One environment and one lock for all packages | The services share `vsaas_contracts`; one lock keeps them on the same Pydantic version. The root `pyproject.toml` is not a package; it holds shared tool settings and dev tools |
| uv_build | Build backend of the packages | Ships with uv; no extra build dependency |
| Version ranges + lock | `pydantic>=2.11,<3` in `pyproject.toml`, exact versions in `uv.lock` | Ranges state compatibility, the lock decides what is installed; upper bounds block breaking majors |

### Code quality

| Tool | Use | Reason |
|------|-----|--------|
| Ruff | Lint and format | One tool instead of flake8, isort, pyupgrade and black; the repository standard. Rule sets: `E`, `W`, `F` (basics), `I` (imports), `B` (likely bugs), `UP` (Python 3.12 syntax), `S` (security checks), `SIM`, `RUF`, `N` (naming), `PT` (pytest style). `S101` (assert) is allowed in tests only |
| mypy (strict) + Pydantic plugin | Type checking of code and tests | Contracts sit at trust boundaries; strict typing finds wrong types before runtime. The plugin checks model constructors, so an unknown field fails at check time |
| pytest | Tests | Repository standard. `--import-mode=importlib` lets every package keep its own `tests/` without module name clashes; `--strict-markers` rejects misspelt markers |
| pytest-asyncio (`asyncio_mode = "auto"`) | Async tests | The Event Clipper is an asyncio service (P1 onwards); auto mode is the repository convention |

### Event Clipper runtime libraries

| Library | Use | Reason |
|---------|-----|--------|
| httpx | Stream Manager client | Async, typed, explicit timeouts, `trust_env=False` keeps proxies away from SM; `MockTransport` makes the client testable without a server |
| paho-mqtt 2.x | Broker connection | Supports manual acknowledgement, needed in P2 to acknowledge events only after they are stored; aiomqtt does not (spike S1). Runs in its own thread, bridged to asyncio |
| Starlette + uvicorn | `/healthz`, `/readyz` (later `/metrics`) | Small and maintained; FastAPI adds nothing for three routes; the standard-library `http.server` is not meant for production |
| sqlite3 (standard library) | State and MQTT outbox | Embedded, transactional, no server or credentials; see edge LLD 9 |

### Security

| Tool | Use | Reason |
|------|-----|--------|
| Bandit (`make scan`) | Python security static analysis | Required by the repository CI scans; overlaps with Ruff's `S` rules but is the tool reviewers expect |
| Gitleaks (pre-commit) | Blocks commits that contain secrets | The design handles camera and broker passwords; a leaked secret is the most likely serious mistake |
| detect-private-key (pre-commit) | Blocks private keys | Cheap second check, relevant once TLS keys exist |
| ShellCheck (pre-commit, or `docker run koalaman/shellcheck:v0.11.0`) | Shell script checks | Repository rule for every script; quoting errors in a script that writes secrets are a real risk |
| `.gitignore` | Excludes `secrets/`, `.env`, the real `cameras.yaml`, SQLite files, caches | Keeps secrets and state out of git by default |
| `.env.example` + `${VAR:?}` in Compose | Image pins only | `.env` holds no secrets and is never committed; a missing pin fails instead of falling back to `:latest` |

### Workflow

| Tool | Use | Reason |
|------|-----|--------|
| Makefile | Single entry point (`make help`) | Repository standard; hides the long `uv run` and `docker compose` commands; recipes run in Bash strict mode |
| pre-commit config | Whitespace, YAML/JSON/TOML syntax, Ruff, ShellCheck, Gitleaks | Matches the other projects in the repository. `files: (^|/)vsaas-gateway/` makes it work both in this checkout and in the upstream monorepo. mypy, pytest and Bandit run through `make` because they need the uv environment |
| JSON Schema export | `make schemas`, checked by a test and `make check-schemas` | Teams outside Python (Analytics App, cloud) can validate messages; the models stay the single source |
| REUSE.toml | License metadata for files that cannot carry a header (generated schemas, `uv.lock`, Markdown) | Repository licensing rule |

### Not yet in place

| Item | When |
|------|------|
| CI workflow | Separate change in the repository `.github/workflows/`, with actions pinned to commit SHAs |
| Trivy image scan | P3, with the image hardening review |
| Coverage report | With the service code |

## Conventions

- **License header** on every source file (Python, YAML, shell, Makefile, TOML):
  `SPDX-FileCopyrightText: (C) <year> Intel Corporation` and `SPDX-License-Identifier: Apache-2.0`.
- **Python 3.12**, fully typed; mypy strict must pass.
- **Validate at trust boundaries** with the `vsaas_contracts` models; raise `ContractError`
  messages that never contain input values.
- **No secrets** in code, `.env`, images, logs, MQTT payloads, error messages or test fixtures
  other than generated canaries.
- **Shell scripts:** `#!/usr/bin/env bash`, `set -euo pipefail`, quote every variable, ShellCheck clean.
- **Containers:** pinned image versions, non-root user, read-only root filesystem, `cap_drop: [ALL]`,
  `no-new-privileges`; no Docker socket, no host networking, no published Stream Manager port.
- **Documents:** when code has to differ from [edge_lld.md](../edge_lld.md), update the LLD in the
  same change; record new decisions in [adr/](adr/README.md).
- Run the repository security review (`.github/skills/security-review/SKILL.md`) on changes that
  touch credentials, input parsing, Dockerfiles, Compose files or CI.

## Adding a package

1. Create it under `libs/` or `services/` with its own `pyproject.toml` (build backend `uv_build`).
2. `libs/*` and `services/*` are workspace members already. Add the source and test folders to
   `PY_PATHS` in the `Makefile`.
3. Add it to `known-first-party` in the Ruff isort settings.
4. Shared test helpers go in a uniquely named module in the package's `tests/` folder
   (the Event Clipper uses `ec_testkit.py`) and that folder in `pythonpath` of the pytest settings.
5. A service image builds from the `vsaas-gateway/` context; check `.dockerignore` so secrets and
   local state never enter the build.
6. `make lock sync lint test`.
