# ADR-033: Camera configuration reload by file watch

| Field | Value |
|-------|-------|
| Status | Proposed |
| Date | 2026-12-24 |
| Design | [edge_lld.md section 4.1](../../edge_lld.md#41-camerasyaml-poc-later-rendered-from-the-device-twin) |

## Context

After provisioning changes `cameras.yaml` or a credential file, the Event Clipper and the
Analytics App must pick up the change. Sending them a signal (`SIGHUP`) from the provisioning
container would need the Docker socket or a shared PID namespace, which the security rules forbid.

## Decision

- Consumers compare a content hash of `cameras.yaml` every `CAMERAS_WATCH_SEC` (default 5 s) and
  reload when it changes. A reload that fails validation is rejected as a whole and the previous
  list stays active.
- The `cameras` directory is mounted, not the single file, because the writer replaces the file by
  rename and a single-file bind mount would keep showing the old file.
- Credential changes are detected through `cred_version` when a stream is (re-)registered or the
  list is reloaded.
- `SIGHUP` remains as a manual trigger.

## Consequences

- No container needs the Docker socket or elevated rights to reload another one.
- A change takes effect within a few seconds, not immediately.
- Reload errors are reported in `health/v1/event-clipper` and the logs.
