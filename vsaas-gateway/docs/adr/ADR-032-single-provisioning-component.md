# ADR-032: One provisioning component writes the camera list and credentials

| Field | Value |
|-------|-------|
| Status | Proposed |
| Date | 2026-12-24 |
| Design | [edge_lld.md section 16](../../edge_lld.md#16-camera-provisioning) |

## Context

The Event Clipper registers cameras in Stream Manager, and the Analytics App reads the same
cameras directly. Two independently maintained camera lists drift apart. Sensor Manager can
discover cameras, but its IDs are IP-based, its discovery is unauthenticated, and its API has no
authentication and needs host networking.

## Decision

- A single provisioning component is the only writer of `cameras.yaml` and the credential files.
- Front ends: a CLI first; the Local Console later calls the same core through an internal API.
- Sensor Manager is used only during provisioning, as a suggestion list. Every camera needs
  explicit operator approval; discovery never adds or removes cameras on its own.
- The operator chooses a stable `camera_id`; the Sensor Manager ID is kept as `sensor_device_id`.
- After writing, the component verifies the result by reading the retained stream status on MQTT
  and rolls back on failure.

## Consequences

- Event Clipper and Analytics App see the same cameras by construction.
- Sensor Manager is not in the runtime path, so its host networking and missing authentication
  matter only while provisioning.
- The provisioning component needs a read-only broker user (`provisioner`).
- The Local Console phase adds a new trust boundary that must be threat-modelled first.
