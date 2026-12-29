# Documentation

| Document | Content |
|----------|---------|
| [../vsaas_gateway.md](../vsaas_gateway.md) | Architecture of the whole VSaaS Gateway (edge and cloud), decisions ADR-001 to ADR-030 |
| [../edge_lld.md](../edge_lld.md) | Edge low-level design: Event Clipper, Stream Manager API, MQTT contracts, provisioning, credentials, security checklist, implementation plan |
| [development.md](development.md) | Development setup, tools and why they were chosen, conventions |
| [dev-stack.md](dev-stack.md) | The local Docker stack: services, simulated cameras, secrets, manual checks, troubleshooting |
| [adr/](adr/README.md) | Architecture decision records added for the edge (ADR-031 onwards) |
| [mockups/](mockups/) | Local Console mockups: [Cameras](mockups/local-console-cameras.drawio.png), [Events](mockups/local-console-events.drawio.png) (PNG with the editable draw.io diagram embedded) |

Component documentation:

| Folder | README |
|--------|--------|
| `libs/vsaas_contracts/` | [Contracts library](../libs/vsaas_contracts/README.md) |
| `services/event_clipper/` | [Event Clipper](../services/event_clipper/README.md) |
| `config/` | [Configuration files](../config/README.md) |
| `scripts/` | [Scripts](../scripts/README.md) |
