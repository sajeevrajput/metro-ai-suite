# ADR-031: Camera credentials in per-camera secret files, without a relay

| Field | Value |
|-------|-------|
| Status | Proposed, **blocked** by open item O15 |
| Date | 2026-12-24 (blocked 2026-12-28) |
| Supersedes | ADR-030 (credential-free RTSP only) |
| Design | [edge_lld.md section 17](../../edge_lld.md#17-camera-credentials) |

## Context

Most real cameras require RTSP credentials. ADR-030 allowed only credential-free streams for the
PoC and deferred credentials to an RTSP relay (I22). Both Stream Manager (through the Event
Clipper) and the Analytics App need to open the camera stream, so both need the credential.

## Decision

- Each camera's credential is a JSON file `{credential_ref}.json` in a directory mounted
  read-only into the consumers and read-write only into the provisioning component.
- `cameras.yaml` and every `source_uri` stay free of credentials; URIs with user info are rejected.
- The Event Clipper reads the credential only to register the stream with Stream Manager and
  stores only a short content hash (`cred_version`) to detect rotation.
- Credentials never reach logs, MQTT, metrics, SQLite or error messages.
- The relay stays an optional later change.

## Consequences

- Two components hold camera credentials; viewer-only camera accounts limit the impact.
- The credential travels to Stream Manager over plain HTTP on the internal network (KI-6).
- **Blocked:** spike S2 (2026-12-28) showed that Stream Manager RC-1-2026.03 rejects URIs with
  credentials and has no credential fields. The decision needs either a Stream Manager change or
  the relay (O15). The credential file format and handling stay valid for both options.
