# Architecture Decision Records (edge)

Decisions ADR-001 to ADR-030 are listed in [vsaas_gateway.md section 14](../../vsaas_gateway.md#14-decision-log-adr-index).
Decisions added during the edge design are recorded here as short files (context, decision,
consequences), following the practice stated in the parent document.

| ID | Title | Status |
|----|-------|--------|
| [ADR-031](ADR-031-camera-credentials.md) | Camera credentials in per-camera secret files, without a relay | Proposed, blocked (O15) |
| [ADR-032](ADR-032-single-provisioning-component.md) | One provisioning component writes the camera list and credentials | Proposed |
| [ADR-033](ADR-033-config-reload-by-file-watch.md) | Camera configuration reload by file watch | Proposed |

New ADR: copy an existing file, take the next number, keep it to one page, and add it to this
table and to [edge_lld.md section 1](../../edge_lld.md#1-decisions-this-document-implements).
