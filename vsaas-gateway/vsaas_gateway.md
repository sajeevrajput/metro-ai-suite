# VSaaS Gateway – Architecture Design Document

| Field        | Value                          |
|--------------|--------------------------------|
| Status       | Draft v0.19                    |
| Last updated | 2026-12-22                     |
| Owner        | _TBD_                          |
| Reviewers    | _TBD_                          |

> This is a living document. Sections marked **[OPEN]** need decisions. Proposed decisions are tracked in the [Decision Log](#14-decision-log-adr-index).
>
> Editable draw.io copies of every diagram are in [diagrams/](diagrams/), one file per diagram, named by section. The Mermaid blocks here are the source; update both together.
>
> Low-level design of the edge (Event Clipper ↔ Stream Manager): [edge_lld.md](edge_lld.md).

## Table of Contents

- [Summary (current state)](#summary-current-state)
- [1. Overview](#1-overview)
  - [1.1 Goals](#11-goals) · [1.2 Non-goals](#12-non-goals-v1-open) · [1.3 Key quality attributes](#13-key-quality-attributes)
- [2. Naming Proposal](#2-naming-proposal)
- [3. System Context](#3-system-context)
- [4. Edge Architecture (VSaaS Gateway)](#4-edge-architecture-vsaas-gateway)
  - [4.1 Component diagram](#41-component-diagram)
  - [4.2 Integration boundaries](#42-integration-boundaries)
  - [4.3 Analytics App – event contract (MQTT)](#43-analytics-app--event-contract-mqtt)
  - [4.4 Stream Manager – clip APIs and Event Vault](#44-stream-manager--clip-apis-and-event-vault)
  - [4.5 Event Clipper](#45-event-clipper)
  - [4.6 Uplink Agent (edge → cloud sync)](#46-uplink-agent-edge--cloud-sync)
  - [4.7 Capacity sizing](#47-capacity-sizing--why-camera-count-matters)
  - [4.8 Device Agent (fleet management)](#48-device-agent-fleet-management)
  - [4.9 Local Console (edge operator UI)](#49-local-console-edge-operator-ui-open)
- [5. Cloud Architecture (Command Hub)](#5-cloud-architecture-command-hub)
  - [5.1 Component diagram](#51-component-diagram)
  - [5.2 Cloud neutrality strategy](#52-cloud-neutrality-strategy)
  - [5.3 Clip Cache](#53-clip-cache-open)
  - [5.4 Clip upload priority policy](#54-clip-upload-priority-policy-hybrid-open--tune-values)
  - [5.5 Live view (future option, not in scope)](#55-live-view-future-option-not-in-scope)
  - [5.6 Multi-tenancy explained](#56-multi-tenancy-explained)
- [6. Key Flows](#6-key-flows)
  - [6.1 Event detection → clip save → thumbnail → sync](#61-event-detection--clip-save--thumbnail--sync)
    - [6.1.1 Thumbnail sync to the cloud](#611-thumbnail-sync-to-the-cloud-open)
  - [6.2 User views a clip](#62-user-views-a-clip-cache-hit--miss)
  - [6.3 Gateway provisioning (zero-touch)](#63-gateway-provisioning-zero-touch)
  - [6.4 Live view flow (future option)](#64-live-view-flow-future-option)
  - [6.5 Clip lifecycle (edge)](#65-clip-lifecycle-edge)
- [7. Data Model](#7-data-model-initial)
- [8. Technology Stack](#8-technology-stack-proposed)
- [9. Frontend](#9-frontend)
- [10. Security & Privacy](#10-security--privacy)
  - [10.1 Trust boundaries](#101-trust-boundaries)
  - [10.2 Threat register (STRIDE)](#102-threat-register-stride)
  - [10.3 Design rules](#103-design-rules)
  - [10.4 Direct-to-storage upload](#104-direct-to-storage-upload)
- [11. Observability & Operations](#11-observability--operations)
- [12. Deployment](#12-deployment)
  - [12.1 Edge](#121-edge) · [12.2 Cloud](#122-cloud) · [12.3 Docker Compose → Kubernetes migration](#123-docker-compose--kubernetes-migration)
- [13. Phased Roadmap](#13-phased-roadmap-proposal)
- [14. Decision Log (ADR index)](#14-decision-log-adr-index)
- [15. Open Questions](#15-open-questions)
- [16. Glossary](#16-glossary)
- [17. Known Issues and Limitations](#17-known-issues-and-limitations)
- [Appendix A – Resume Notes](#appendix-a--resume-notes-working-context)
  - [A.1 Discussion history](#a1-discussion-history)
  - [A.2 Explanations already given](#a2-explanations-already-given-summaries)
  - [A.3 Pending questions](#a3-pending-questions-to-the-user-latest-round)
  - [A.4 Next steps](#a4-next-steps)
  - [A.5 Working conventions](#a5-working-conventions)

## Summary (current state)

- **Edge (VSaaS Gateway)**, five containers around a local MQTT broker:
  - **Analytics App** (black box, DLStreamer): reads cameras directly and publishes events over MQTT.
  - **Event Clipper**: the only component that drives Stream Manager (SM) (ADR-029). It registers and watches the camera streams in SM, starts a recording at event `start` (with pre-roll from SM's rolling buffer) and stops it after the post-roll at event `end`. Once the recording is ready, it takes the thumbnail frame from it and publishes clip status.
  - **Stream Manager** (black box): keeps a rolling buffer of each registered camera, records on request (start/stop), owns the **Event Vault**, and serves clip and frame downloads from finished recordings.
  - PoC uses RTSP streams **without credentials** only (ADR-030).
  - **Uplink Agent**: the only cloud-facing component. It syncs events and clip status through its SQLite outbox, receives cloud commands and uploads clips on demand.
  - **Device Agent**: health, configuration and OTA updates.
  - **Local Console** (optional, proposed): operator UI on the site LAN for offline viewing and clip playback (4.9).
- **Cloud (Command Hub)**, cloud-neutral (containers, S3 API, PostgreSQL, Redis, OIDC, MQTT 5), starting on AWS. Platform: Docker Compose (PoC) → managed containers or Kubernetes (MVP) → Kubernetes (GA) (12.2). The object store is the **Clip Cache**, served through CDN signed URLs.
- **Key principles:**
  - outbound-only gateway connectivity;
  - metadata and thumbnails go to the cloud in near real time, clips on demand. A hybrid priority auto-upload can be a future extension;
  - multi-tenant data model from day one;
  - Python everywhere.
- **Security:** threat model with 14 threats and design rules R1–R14 (section 10); fix first R1–R4 and R6.
- **Known issues:** thumbnails arrive only after the clip is saved (KI-1, KI-2) and several Stream Manager limitations (section 17).
- **Out of scope:** live view, from the cloud or on the site LAN. It is kept as a future option only (5.5, ADR-028).
- **Biggest open items:**
  - Analytics adapter for the loitering-detection app (I21) and RTSP relay for cameras with credentials (I22);
  - remaining Stream Manager API gaps (edge LLD O4);
  - Analytics App phase support (I1); Stream Manager limitations (section 17, I16, I20);
  - clip policy and overlapping events (I13, I14);
  - broker choice (ADR-008);
  - camera count and uplink bandwidth.

---

## 1. Overview

**VSaaS Gateway** is a hybrid edge-cloud Video Surveillance as a Service platform, comparable to:

| Product                         | Pattern borrowed                                                        |
|---------------------------------|-------------------------------------------------------------------------|
| Verkada Command Connector       | Brings existing third-party cameras into a cloud console via an edge box |
| Rhombus Relay                   | Edge box handles camera ingest + AI; cloud only gets what it needs       |
| Avigilon Alta Cloud Connector   | Outbound-only secure tunnel, on-demand cloud retrieval of footage        |

**Industry comparison (to verify against vendor trust centres / sub-processor lists):**

| Vendor | Cloud hosting (public info) |
|--------|-----------------------------|
| Verkada, Rhombus | AWS |
| Avigilon Alta | Mostly AWS (varies by product line) |
| Genetec (Stratocast, Security Center SaaS) | Microsoft Azure |
| Eagle Eye Networks | Own data centres in many countries |
| Cisco Meraki MV | Meraki-operated cloud |

Common patterns: video stays at the edge by default; outbound-only TLS on 443; paid cloud-archive add-on; customer-selectable data region; SOC 2 Type II / ISO 27001. Takeaways for this design:

- Starting on AWS matches the closest peers; neutrality (5.2) serves data residency and dedicated or on-prem customers.
- Edge-first storage (Event Vault, clips on demand).
- Gap: **local streaming** (browser plays live video directly from the gateway on the site LAN). Not in scope; kept as a future option (5.5).
- Regions (Q13) and SOC 2 (section 13, GA) are early sales requirements; SOC 2 Type II needs months of evidence, so controls should run from the Pilot phase.

### 1.1 Goals

- Run **AI analytics at the edge** (**Analytics App**, DLStreamer-based) to detect events from camera streams.
- Save **event clips** at the edge: the **Event Clipper** starts and stops **Stream Manager** recordings per event, kept in its **Event Vault**.
- **Sync event metadata** and **thumbnails** to the cloud in near real time.
- Let the cloud **fetch clips on demand** from the edge and present them in a web frontend.
- Keep the cloud side **cloud-neutral**, starting on AWS.

### 1.2 Non-goals (v1) **[OPEN]**

- Full continuous cloud recording (cloud archive of 24/7 footage).
- Live view, from the cloud or on the site LAN (future option, 5.5).
- Event Search feature
- Training/retraining models in the cloud.
- Mobile apps (web-first).
- Access control / alarm panel integration.

### 1.3 Key quality attributes

| Attribute      | Target (proposed, to validate)                                            |
|----------------|---------------------------------------------------------------------------|
| Event latency  | Event visible in cloud UI < 5 s after detection (metadata). Thumbnail follows when the clip is saved: event length + post-roll + save (known issue KI-1, section 17) |
| Clip latency   | Clip playable in UI < 15 s after user request (cache miss, good uplink)   |
| Offline        | Edge operates fully offline; buffers ≥ 7 days(configurable) of events for later sync    |
| Bandwidth      | No continuous video upload; only metadata, thumbnails, requested clips    |
| Security       | Outbound-only connectivity from edge, mTLS, encryption at rest & in transit |
| Scale          | _TBD_ cameras per gateway, _TBD_ gateways per tenant (see [4.7 Capacity sizing](#47-capacity-sizing--why-camera-count-matters)) |
| Live view      | Not in scope; kept as a future option (5.5) |

---


## 3. System Context

```mermaid
flowchart LR
    subgraph Site["Customer Site"]
        CAM1["IP Camera 1<br/>RTSP / ONVIF"]
        CAM2["IP Camera N<br/>RTSP / ONVIF"]
        GW["VSaaS Gateway<br/>(edge appliance)"]
        CAM1 -- RTSP --> GW
        CAM2 -- RTSP --> GW
    end

    subgraph Cloud["Cloud (AWS initially, cloud-neutral design)"]
        HUB["Command Hub<br/>(APIs, device mgmt, events)"]
        CACHE[("Clip Cache<br/>S3-compatible object store")]
        DB[("Cloud DB<br/>events, devices, tenants")]
        HUB --- CACHE
        HUB --- DB
    end

    USER["Operator / Admin<br/>Web Browser"]

    GW -- "Outbound only<br/>mTLS (MQTT / gRPC / WSS)" --> HUB
    GW -- "Clip upload<br/>HTTPS presigned URL" --> CACHE
    USER -- HTTPS --> HUB
    USER -- "Signed URL / CDN" --> CACHE
```


**Diagram summary**

| Component | Role |
|-----------|------|
| IP cameras | Existing third-party cameras; stream video over RTSP(exact cameras to be identified) |
| VSaaS Gateway | Edge appliance at the customer site: records, detects events, keeps clips, talks to the cloud |
| Command Hub | Cloud APIs, device management, event storage and search |
| Cloud DB | Tenants, sites, gateways, cameras, events (metadata only) |
| Clip Cache | Object store holding clips uploaded from the edge |
| Operator / Admin | Uses the web UI in a browser |

Flow:

1. Cameras stream RTSP to the gateway on the local network.
2. The gateway opens an **outbound** mTLS connection to the Command Hub, sends events over it, and receives commands back on the same connection.
3. When a clip is needed, the gateway uploads it **directly** to the Clip Cache with a presigned URL.
4. Users log in to the Command Hub over HTTPS and play clips from the Clip Cache through the CDN with short-lived signed URLs.


---

## 4. Edge Architecture (VSaaS Gateway)

### 4.1 Component diagram

```mermaid
flowchart TB
    subgraph Cameras
        C1["Camera 1"]
        C2["Camera N"]
    end

    subgraph GW["VSaaS Gateway"]
        direction TB
        AA["Analytics App<br/>(DLStreamer, event detection)<br/><i>black box</i>"]
        BUS{{"Local MQTT Broker"}}
        EC["Event Clipper<br/>streams + recordings in SM"]

        subgraph SMB["Stream Manager (black box)"]
            SM["Rolling buffer + Recording APIs"]
            EV[("Event Vault<br/>saved event clips")]
            SM --> EV
        end

        UP["Uplink Agent<br/>cloud sync, commands, uploads"]
        OB[("Outbox<br/>SQLite, owned by Uplink Agent")]
        MGMT["Device Agent<br/>health, config, OTA"]
        THUMBS[("Thumbnails volume<br/>shared, read-only for Uplink Agent")]
        LC["Local Console<br/>LAN operator UI (optional)"]
    end

    C1 -- RTSP --> SM
    C2 -- RTSP --> SM
    C1 -- RTSP --> AA
    C2 -- RTSP --> AA
    AA -- "events" --> BUS
    BUS -- "events" --> EC
    EC -- "register streams;<br/>records start / stop" --> SM
    EC -- "clip status" --> BUS
    EC -- "thumbnail: GET frame<br/>from saved clip" --> SM
    EC -- "writes JPEG<br/>(frame from Stream Manager)" --> THUMBS
    BUS -- "events + clip status" --> UP
    UP --- OB
    UP -- "GET clip<br/>(on cloud command)" --> SM
    THUMBS -- "reads" --> UP
    UP <--> CLOUD["Command Hub"]
    MGMT <--> CLOUD
    BUS -- "events + clip status" --> LC
    LC -- "GET clip" --> SM
    THUMBS -- "reads" --> LC
    LANUSER["On-site operator<br/>(browser on site LAN)"] -- "HTTPS, LAN only" --> LC
```

**Diagram summary**

| Component | Role |
|-----------|------|
| Cameras | Video sources; each serves two RTSP sessions (Stream Manager and Analytics App) |
| Analytics App (black box) | Runs DLStreamer detection; publishes events |
| Local MQTT Broker | Message hub inside the gateway; decouples producers from consumers |
| Event Clipper | Registers and watches camera streams in Stream Manager; starts a recording at event start and stops it after post-roll; once ready, takes its thumbnail frame; publishes clip status and "thumbnail ready" |
| Stream Manager (black box) | Keeps a rolling buffer per camera; records on request into the **Event Vault**; serves clip and frame downloads |
| Uplink Agent + Outbox | Only cloud-facing component: store-and-forward sync, commands, clip uploads |
| Thumbnails volume | Shared folder: Event Clipper writes (frames produced by Stream Manager, 4.3.1); Uplink Agent and Local Console read only |
| Device Agent | Health, configuration and OTA updates |
| Local Console (optional) | Operator UI on the site LAN: events, clips, thumbnails, health; works offline (4.9) |
| Command Hub | Cloud side (section 5) |

Flow:

1. Each camera streams RTSP to Stream Manager (rolling buffer, streams registered by the Event Clipper) and to Analytics App (detection).
2. Analytics App publishes events (`start` / `end` / `instant`) to the local broker. It saves no images and knows nothing about Stream Manager.
3. Event Clipper receives the events. At `start` it starts a Stream Manager recording (with pre-roll from the buffer); at `end` + post-roll it stops it. Once the recording is ready, it publishes clip status `saved`, takes the frame at the middle of the event (`mid_ts`) and writes it to the thumbnails volume (4.3.1). Details: [edge_lld.md](edge_lld.md).
4. Uplink Agent receives events **and** clip status, commits them to its outbox, reads the thumbnail, and syncs everything to the Command Hub.
5. On a cloud command (or the 5.4 auto-upload policy), Uplink Agent downloads the clip from Stream Manager and uploads it.
6. Device Agent reports health to the cloud and applies config and OTA updates.
7. Optional **Local Console**: keeps its own index of events and clip status from the local broker, plays clips from Stream Manager and thumbnails from the shared volume, and serves on-site operators over HTTPS on the LAN only (4.9).

**Why the Uplink Agent subscribes to both events and clip status:** they carry different facts that become true at different times, and the cloud needs both.

| Message | Source | Arrives | Cloud uses it for |
|---------|--------|---------|-------------------|
| Event (`start` / `end` / `instant`) | Analytics App | Immediately at detection | Timeline, alerts/notifications, thumbnail, search; includes events that never get a clip |
| Clip status (`recording` / `saved` / `failed`) | Event Clipper | `recording` soon after `start`; `saved` after event end + post-roll + finalising | Learning the `clip_id` needed for download, "clip available / saving / failed" in the UI, triggering auto-upload (5.4), reporting failures |

If the Uplink Agent waited for clip status only, alerts would be delayed by 30 s or more, and events without a clip would never reach the cloud. Analogy: the event is the *news flash*; the clip status is the *evidence locker number*.

Alternatives considered:

| Option | How | Trade-off |
|--------|-----|-----------|
| **A. Subscribe to both (chosen)** | As shown above | Fast alerts and complete clip info; two subscriptions |
| B. Event Clipper republishes enriched events | Uplink Agent listens only to Event Clipper | Alerts depend on Event Clipper being up (coupling, single point of failure) |
| C. Lookup by `event_id` | Uplink Agent receives only events; on a cloud command it asks Stream Manager for the clip by `event_id` | No clip status needed, but Stream Manager must support lookup by `event_id`; auto-upload and clip state become harder |

### 4.2 Integration boundaries

**Analytics App** and **Stream Manager** are treated as **black boxes**. Their internals (DLStreamer pipelines, models, recording format, Event Vault storage) are out of scope for this document. The VSaaS Gateway integrates with them through these contracts:

| Contract | Producer → Consumer | Mechanism | Section |
|----------|---------------------|-----------|---------|
| Event stream | Analytics App → Event Clipper, Uplink Agent | MQTT on local broker | 4.3 |
| Stream registration and supervision | Event Clipper → Stream Manager | Local HTTP `POST/GET/DELETE /v1/streams` | 4.4 |
| Recording start / stop | Event Clipper → Stream Manager | Local HTTP `POST /v1/records/start`, `/v1/records/stop` | 4.4 |
| Clip download | Uplink Agent, Local Console → Stream Manager | Local HTTP `GET /v1/retrieve/{recording_id}/clip` | 4.4 |
| Stream status | Event Clipper → Uplink Agent, Device Agent, Local Console | MQTT on local broker (`streams/v1/{camera_id}/status`, retained) | edge LLD 8.4 |
| Clip status | Event Clipper → Uplink Agent | MQTT on local broker | 4.5 |
| Frame from the saved clip (thumbnails) | Event Clipper → Stream Manager | Local HTTP `GET /v1/retrieve/{recording_id}/frame` on the finished clip | 4.3.1, 4.4 |
| Thumbnail ready | Event Clipper → Uplink Agent, Local Console | MQTT on local broker | 4.3.1 |

Responsibility split:

| Component | Owns | Does **not** do |
|-----------|------|-----------------|
| Analytics App | Detection, event messages (with `bbox`) | Clips, images, cloud |
| Event Clipper | Registering and watching camera streams in Stream Manager; starting and stopping recordings per event; post-roll timing; clip status; thumbnails from Stream Manager on the thumbnails volume; deleting expired recordings (KI-9) | Decoding or storing video, talking to cloud |
| Stream Manager | Rolling buffer, recording, **Event Vault**, pre-roll from the buffer, clip and frame APIs | Deciding *when* to record; reconnecting streams; deleting recordings |
| Uplink Agent | Everything cloud-facing: sync, commands, uploads | Deciding which clips are saved |

Practice: write all contracts down as versioned specs (JSON Schema for MQTT messages, OpenAPI for Stream Manager APIs) and build **contract tests + mocks** of both black boxes, so Event Clipper, Uplink Agent and the cloud can be developed without real cameras or GPUs.

Known facts (v0.4):

- **We own the MQTT event contract** (topic + payload); Analytics App implements it.
- Analytics App reads video **directly from cameras**, so each camera serves at least 2 RTSP sessions (Stream Manager + Analytics App). Verify camera session limits during camera qualification.
- **Stream Manager owns the Event Vault**. Recording is session-based: a recording is started (with `start_ts` in the past and a pre-roll from the rolling buffer) and later stopped. It also serves clips for download.
- **Pre-roll** comes from Stream Manager's rolling buffer (5–300 s, `pre_event_duration`); **post-roll** is applied by the Event Clipper by calling stop later (v0.19). Stream Manager never deletes recordings (KI-9).
- **The Event Clipper owns all calls that change Stream Manager state** (streams and recordings, ADR-029); the Analytics App has no Stream Manager settings.
- Stream Manager has **no live snapshot API**. It returns a frame (JPEG/PNG) **only from a finished recording** (`GET /v1/retrieve/{recording_id}/frame`); while the recording is `recording` or `finalizing` it answers `409 record_not_ready`. Verified in the Stream Manager source (2026-12-16). Affects thumbnails (4.3.1); a future live view could not use it either (5.5).

### 4.3 Analytics App – event contract (MQTT)

Analytics App publishes events with timestamps to the **local MQTT broker** on the gateway. The contract below is **defined by us**; Analytics App timing behaviour is not known yet, so this is the proposed spec to hand to that team.

- Topic: `analytics/v1/{camera_id}/events`
- The Analytics App publishes metadata only and **saves no images**; thumbnails come from Stream Manager (4.3.1).
- QoS 1 (at-least-once). Event Clipper and Uplink Agent each subscribe with a **persistent session** (fixed client ID, `clean_start=false`) so neither misses events while restarting; both de-duplicate.
- Event lifecycle via a `phase` field (pattern similar to ONVIF event states):

| `phase` | When published | Event Clipper | Uplink Agent |
|---------|----------------|---------------|--------------|
| `start` | As soon as the event is detected | Store event; start a Stream Manager recording with pre-roll | Persist to outbox + sync to cloud immediately (fast alerts) |
| `end` | When the event finishes; same `event_id` | Stop the recording at `end_ts` + post-roll | Sync `end_ts` update |
| `instant` | Point-in-time events with no duration | Start a recording with pre-roll; stop it after post-roll | Persist + sync |

If no `end` arrives within `max_event_duration` (e.g. 5 min), the Event Clipper closes the event itself (`end_ts = start_ts + max_event_duration`), stops the recording, and reports the end time in the clip status message.

Sample payloads:

```json
{
  "schema_version": 1,
  "event_id": "01JEXAMPLEULID000000000000",
  "phase": "start",
  "camera_id": "cam-lobby-01",
  "type": "person.zone_enter",
  "start_ts": "2026-12-05T10:15:32.120Z",
  "confidence": 0.91,
  "bbox": [0.42, 0.31, 0.08, 0.27],
  "attributes": {}
}
```

```json
{
  "schema_version": 1,
  "event_id": "01JEXAMPLEULID000000000000",
  "phase": "end",
  "camera_id": "cam-lobby-01",
  "end_ts": "2026-12-05T10:15:41.800Z"
}
```

| Field | Required | Notes |
|-------|----------|-------|
| `schema_version` | Yes | Enables evolving the payload safely |
| `event_id` | Yes | ULID/UUIDv7 generated by Analytics App; links `start` and `end` |
| `phase` | Yes | `start` / `end` / `instant` |
| `camera_id` | Yes | Must use the **same camera IDs** as Stream Manager |
| `type` | Yes (start/instant) | Event type, e.g. `person.zone_enter` |
| `start_ts` / `end_ts` | Yes (per phase) | UTC ISO 8601, ms precision, NTP-synced clock |
| `confidence` | Optional | 0–1 |
| `bbox` | Recommended (start/instant) | Normalised box `[x, y, w, h]` (0–1) of the main detected object at `start`. The thumbnail is taken mid-event (4.3.1), so the box may not match it (KI-11) |
| `attributes` | Optional | Free-form (zone, object class, etc.), passed through to cloud |

Rules for event consumers (Event Clipper and Uplink Agent):

- **Persist first, then acknowledge** the MQTT message (Uplink Agent: outbox row; Event Clipper: open-event state).
- Validate the schema; send malformed messages to a local dead-letter table and do not drop them silently.
- De-duplicate on (`event_id`, `phase`).
- **Clock alignment is critical**: clips are saved by timestamp, so Analytics App and Stream Manager must share an NTP-synced clock. Monitor drift.

#### 4.3.1 Thumbnails (made by Stream Manager at clip save)

**Decision (ADR-026):** the Analytics App saves no images. The thumbnail is made **when the clip is saved at the end of the event**: once Stream Manager has finished the clip, the Event Clipper takes the frame at the **middle of the event** (`mid_ts`) from that clip and places the JPEG on the thumbnails volume (D1). The Event Clipper also publishes the "thumbnail ready" message. The full flow is in 6.1; the sync to the cloud is in 6.1.1.

Frame time: `mid_ts = start_ts + (end_ts − start_ts) / 2`. The middle of the event is more likely to show the object fully in view than the first frame, where it is often only entering the scene.

Why:

- One component owns all stored video and images (Stream Manager); the Analytics App stays a pure detector with a simple contract.
- Works with today's Stream Manager API (frames only from finished recordings) and needs no extra recordings.
- Main-stream quality; the thumbnail matches the clip and doubles as its poster frame.

Accepted trade-offs, tracked as known issues in section 17:

- **KI-1:** the thumbnail arrives only after the event ends, plus post-roll and save time (seconds; minutes for loitering). Alerts go out first without an image and are updated later.
- **KI-2:** events that get no clip (clip policy, merged events, failed saves) get no thumbnail.
- No detection box burnt into the image; the UI draws it from `bbox`.

Stream Manager constraint (verified in its source): `GET /v1/retrieve/{recording_id}/frame` works only when the recording is `ready` (stopped and finalised); there is no frame API on the live buffer. Mechanisms:

| Variant | How | Thumbnail ready after `start` | Status |
|---------|-----|-------------------------------|--------|
| **D1. Frame from the saved clip (chosen)** | After clip status `saved`, retrieve the frame at `mid_ts` from the clip | Event length + post-roll + save/finalise (seconds to minutes) | **Chosen**; works today |
| D2. Short thumbnail recording at `start` | Start a recording at `start_ts`, stop it after about one keyframe interval, retrieve the frame when `ready`, delete the recording | ~2–3 s (to confirm by spike) | Future improvement for KI-1; costs a recorder slot and a small write per event |
| D3. Stream Manager saves the thumbnail itself | An option on `POST /v1/records/start` that also saves the frame at a given timestamp from the buffer, or a frame API on the live buffer (e.g. `GET /v1/streams/{stream_id}/frame?timestamp=...`) | ~1–2 s | Future improvement for KI-1 and KI-2; feature request (I16) |

D2 and D3 can only give a frame near `start_ts` (the middle is not known yet at `start`). If adopted, the mid-event frame could replace it after the clip is saved.

Rejected alternatives:

| Alternative | Why rejected |
|-------------|--------------|
| Analytics App writes the detection JPEG | Decision: the Analytics App saves no images |
| Thumbnail inside the MQTT event | Same decision; also large messages (~50 KB) in the broker |
| Event Clipper decodes video itself | Breaks its "small, no video" role (4.5); needs ffmpeg and a time-range download API |

**Future improvement – D2 flow** (not implemented; kept for when KI-1 is addressed):

```mermaid
sequenceDiagram
    autonumber
    participant AA as Analytics App
    participant BR as Local MQTT Broker
    participant EC as Event Clipper
    participant SM as Stream Manager
    participant TH as Thumbnails volume
    participant UP as Uplink Agent

    AA->>BR: event start (event_id, start_ts, bbox)
    BR->>EC: event start
    BR->>UP: event start (sent to cloud at once, no image yet)
    Note over EC: wait ~1 keyframe interval after start_ts
    EC->>SM: POST /v1/records/start (stream_id, start_ts, purpose=thumbnail)
    SM-->>EC: recording_id
    EC->>SM: POST /v1/records/stop (recording_id)
    loop until ready (409 record_not_ready → retry)
        EC->>SM: GET /v1/retrieve/{recording_id}/frame?timestamp=start_ts&format=jpeg
    end
    SM-->>EC: image/jpeg
    EC->>TH: write {event_id}.jpg (atomic)
    EC->>SM: DELETE /v1/records/{recording_id}
    EC->>BR: thumbnail ready (event_id, filename)
    BR->>UP: thumbnail ready → event update to cloud
```

**Diagram summary**

- **Participants:** Analytics App, Local MQTT Broker, Event Clipper, Stream Manager, Thumbnails volume, Uplink Agent.
- **Flow** (step numbers match the diagram):
  - **1–3:** Analytics App publishes `start` without a thumbnail. The Uplink Agent sends it to the cloud immediately, so the alert is not delayed.
  - **4–6:** Event Clipper waits until Stream Manager has buffered about one keyframe interval past `start_ts` (a recording needs at least one complete video slice), then starts a short recording at `start_ts` and stops it straight away. This recording runs alongside any clip recording on the same stream.
  - **7–8:** Event Clipper asks for the frame at `start_ts`. While the recording is still finalising, Stream Manager answers `409 record_not_ready`, so Event Clipper retries with a short delay.
  - **9–10:** Event Clipper writes `{event_id}.jpg` to the thumbnails volume (temp file, then rename) and deletes the short recording.
  - **11–12:** Event Clipper publishes "thumbnail ready". The Uplink Agent sends the thumbnail to the cloud as an event update; the Local Console picks it up too.
- **With D3:** steps 4–8 and 10 collapse into one frame request on the live buffer.

Thumbnail details (chosen design, D1):

- Message `thumbnails/v1/{camera_id}`: `{ "schema_version": 1, "event_id": "...", "camera_id": "...", "thumbnail_file": "{event_id}.jpg" }`. Filename only (R1).
- The Analytics App includes a normalised `bbox` in `start` (4.3). It describes the object at `start`, not at `mid_ts`, so the UI draws it only if it still fits (KI-11, I17).
- `mid_ts` lies between `start_ts` and `end_ts`, so it is always inside the clip; request `match=nearest`.
- `instant` events (no duration) use their own timestamp. Events closed by `max_event_duration` use the `end_ts` set by the Event Clipper.
- Frame choice depends on NTP-aligned clocks between Analytics App and Stream Manager (R11); Stream Manager also refuses to record a stream that is not NTP-synced.
- If the clip save fails or the frame cannot be retrieved, the event stays without a thumbnail and the failure is logged.
- Events merged into one clip (I14) each get a frame from that clip, taken at their own `mid_ts`.

Only if D2 is adopted later:

- **Recorder slots:** Stream Manager runs a limited number of recordings at once (default 15, all streams together). Thumbnail recordings must not starve clip recordings: queue them, cap how many run at once, and skip thumbnails during event storms.
- If `start_ts` is already outside the buffer (`409 history_unavailable`), skip the thumbnail.
- **Always delete** the short recording, also on errors; Stream Manager does not delete recordings by itself and stops recording when its storage quota is full (`507 storage_full`).

### 4.4 Stream Manager – clip APIs and Event Vault

Stream Manager keeps a **rolling buffer** of each registered camera, records on request, **owns the Event Vault**, and serves clips and frames from finished recordings. The real API is session-based (verified 2026-12-16/22); the earlier proposed `POST /api/v1/clips` shape is dropped (KI-10 resolved). Full call details, error codes and the per-event state machine are in [edge_lld.md](edge_lld.md) sections 2 and 6.

| Call | Caller | Purpose |
|------|--------|---------|
| `POST /v1/streams` `{sensor_id, source_uri, buffer_length}` | Event Clipper | Register a camera (`sensor_id` = `camera_id`); SM keeps 5–300 s of it |
| `GET /v1/streams`, `DELETE /v1/streams/{stream_id}` | Event Clipper | Watch stream state; replace `failed` streams (SM never reconnects, KI-8) |
| `POST /v1/records/start` `{stream_id, start_ts, pre_event_duration, metadata}` | Event Clipper | Start a recording at event `start`; it begins at `start_ts − pre_event_duration`, taken from the buffer |
| `POST /v1/records/stop` `{recording_id}` | Event Clipper | Stop **now**; called at `end_ts` + post-roll |
| `GET /v1/records`, `DELETE /v1/records/{recording_id}` | Event Clipper | Wait for `ready`, recover after restarts, delete expired recordings (KI-9) |
| `GET /v1/retrieve/{recording_id}/clip` | Uplink Agent, Local Console | Download the clip (MP4) |
| `GET /v1/retrieve/{recording_id}/frame` | Event Clipper | Thumbnail frame from the finished recording |

`clip_id` = SM `recording_id`. Recording states: `recording` → `finalizing` → `ready`.

**Why the recording starts at event `start`:** the buffer is short (default 30 s). For an event longer than the buffer, its beginning is gone by the time `end` arrives, so a "save the window at the end" call cannot work. Analogy: a dashcam that keeps only the last 30 seconds; you press *save* during the incident, and *stop* a little after it ends.

**Clip download** (Uplink Agent on a cloud command):

```http
GET /v1/retrieve/{recording_id}/clip
Accept: video/mp4
```

| Response | Meaning | Caller action |
|----------|---------|---------------|
| `200` + MP4 body | Clip available | Upload |
| `404` | Unknown or deleted from Event Vault | Report `unavailable` to cloud |
| `409 record_not_ready` | Still recording or finalising | Retry later |
| `5xx` / timeout | Stream Manager error | Retry with backoff |

**Frame from a finished recording (used for thumbnails)**, called by Event Clipper once the recording is ready:

```http
GET /v1/retrieve/{recording_id}/frame?timestamp=2026-12-05T10:15:32.120Z&format=jpeg&match=nearest
Accept: image/jpeg
```

| Parameter | Values | Notes |
|-----------|--------|-------|
| `timestamp` | UTC timestamp | Moment of the frame: the middle of the event (`mid_ts`, 4.3.1) |
| `format` | `jpeg` (default) / `png` | Image format |
| `match` | `nearest` (default) / `exact` | Nearest frame, or fail if no frame at exactly that time |

| Response | Meaning | Caller action |
|----------|---------|---------------|
| `200` + image | Frame found (header `X-Frame-Timestamp` gives the actual frame time) | Write to thumbnails volume, publish "thumbnail ready" |
| `409 record_not_ready` | Recording still `recording` or `finalizing` | Retry after a short delay |
| `404 recording_not_found` | Unknown or deleted recording | Continue without thumbnail; log |
| `400 invalid_timestamp` | Bad timestamp | Bug; log |

Stream Manager behaviour and how the design handles it:

| Behaviour | Today | How we handle it |
|-----------|-------|------------------|
| Idempotency | `records/start` is **not** idempotent | Event Clipper tags each recording with `metadata.event_id` and adopts it after a crash (edge LLD 6.5) |
| Pre-roll | `pre_event_duration` from the buffer; `409 history_unavailable` if out of buffer | Fallback without pre-roll; clip marked `partial` (edge LLD 6.3) |
| Post-roll | Not in SM; stop takes effect when called | Event Clipper calls stop at `end_ts + POST_ROLL_SEC` |
| Completion signal | No notification; poll recording state | Event Clipper polls until `ready` |
| Concurrency | Limited recordings at once (default 15), `429 capacity_exhausted` | Retry while the start is still in the buffer; merging open (I14) |
| Retention | No automatic deletion; `507 storage_full` at quota | Event Clipper janitor deletes its expired recordings (edge LLD 11) |
| Stream failures | No reconnect (KI-8) | Event Clipper re-registers; open recording is lost |
| Credentials in RTSP URL | Not accepted (KI-7) | PoC uses credential-free streams (ADR-030); relay option (I22) |
| Pin / delete | Delete exists; no pin | Pin kept by our side later (6.5) |
| Overlapping events | Separate recordings per event in the PoC | Merge **[OPEN]** (I14) |
| Thumbnail saved by Stream Manager (D3) | **Not available**: frames only from finished recordings | Feature request (I16) |

#### 4.4.1 Event Vault storage guidance (for Stream Manager team)

The Event Vault is Stream Manager's internal storage; these are recommendations, not decisions for this document:

- Do **not** store video in a database; media on filesystem (ext4/XFS, date-partitioned), metadata in an embedded DB (e.g. SQLite WAL).
- Separate quotas for continuous recording vs. saved event clips.
- Watermark-based clean-up (e.g. disk > 85 %): delete oldest expired clips first; never delete pinned clips.
- Disk health (SMART) and write-endurance monitoring; surveillance-grade HDD or high-TBW SSD.
- Encryption at rest (LUKS / dm-crypt with TPM-sealed key).

### 4.5 Event Clipper

Small, separate container that **subscribes to Analytics App events and drives Stream Manager**: it registers and watches the camera streams, and starts and stops one recording per qualifying event (ADR-029). It stores no video and never talks to the cloud. Low-level design: [edge_lld.md](edge_lld.md).

Why a separate container (not a sidecar of Analytics App, not inside Uplink Agent):

- Clips are saved even when the Uplink Agent or the internet is down.
- Not tied to Analytics App restarts or updates; can serve several analytics apps later.
- Single responsibility, easy to test against mocks.

Responsibilities:

1. Subscribe to `analytics/v1/+/events` (QoS 1, persistent session).
2. **Stream supervision:** register every camera from the camera list (`cameras.yaml` in the PoC, device twin later) in Stream Manager, watch their state, re-register failed streams, and publish stream status (edge LLD 5).
3. Track events in a small SQLite store so restarts don't lose them. On `start` / `instant` → **start a recording** with pre-roll; on `end` (or `max_event_duration` timeout) → **stop it at `end_ts` + post-roll**, then wait until it is `ready`.
4. Apply an optional **clip policy** **[OPEN]**: which event types/cameras get clips, minimum confidence, cooldown/merge window to avoid event storms (e.g. same camera within 10 s → one clip).
5. Retry on errors with backoff; after N failures, mark the clip failed and raise an alert. Malformed events go to a dead-letter table.
6. Publish **clip status** on `clips/v1/{camera_id}/status`:

```json
{
  "schema_version": 1,
  "event_id": "01JEXAMPLEULID000000000000",
  "clip_id": "rec-7f3a",
  "camera_id": "cam-lobby-01",
  "status": "saved",
  "start_ts": "2026-12-05T10:15:32.120Z",
  "end_ts": "2026-12-05T10:15:41.800Z",
  "clip_start_ts": "2026-12-05T10:15:26.950Z",
  "clip_end_ts": "2026-12-05T10:15:46.900Z",
  "closed_by": "analytics",
  "partial": false
}
```

`status`: `recording` | `saved` | `failed` (with `reason`). `clip_id` is the Stream Manager `recording_id`. Full field list in edge LLD 8.2.

7. Expose health and metrics: events received, recordings started/saved/failed, event-end-to-saved latency, stream states.
8. **Thumbnails (4.3.1, D1):** once the recording is `ready`, retrieve the frame at the middle of the event (`mid_ts`) from it (`GET /v1/retrieve/{clip_id}/frame`, retry on `409 record_not_ready`), write `{event_id}.jpg` atomically to the thumbnails volume, publish `thumbnails/v1/{camera_id}`. The Event Clipper is the only publisher of thumbnails (R1). Never decodes video itself.
9. **Retention:** delete its own recordings in Stream Manager after the Event Vault retention (KI-9), and old thumbnails.

#### 4.5.1 Why the Event Clipper keeps state

The Event Clipper stores no video, but it keeps a small to-do list: one SQLite row per event that is not finished yet. It covers its part of the clip lifecycle in 6.5: **Pending → Recording → Stopping → Finalizing → Saved / Failed**. After Saved (and the thumbnail) the row can be removed; Uploading, Synced, Pinned and Expired belong to the Uplink Agent and Stream Manager. Analogy: a restaurant order ticket stays on the rail from the moment guests sit down until the food is served, and the next waiter can pick it up after a shift change.

Why events are kept **open** (`start` received, no `end` yet):

| Reason | Detail |
|--------|--------|
| `end` is incomplete | `end` carries only `event_id` and `end_ts` (4.3); `start_ts`, `camera_id` and `type` arrived with `start` |
| Some events never end | If the Analytics App crashes or a message is lost, only the list of open events allows closing them after `max_event_duration` and saving anyway |
| Restarts mid-event | Open events are persisted before the MQTT ack, so an `end` after a restart still finds its `start` |
| Clip policy and merging | Filtering and merging overlapping events on a camera (I13, I14) need to know which events are open |
| Duplicates | MQTT is at-least-once; state lets repeated `start` / `end` messages be ignored |
| Real Stream Manager API | Recordings are started and stopped (ADR-029), so each open event must keep its `recording_id` to stop it at `end` + post-roll |

Why recordings are tracked as **recording / stopping / finalizing / saved / failed**:

| Reason | Detail |
|--------|--------|
| Saving is asynchronous | After stop, Stream Manager finalises the recording; the Event Clipper polls until `ready` |
| Retries and alerts | Attempts are counted for backoff; after N failures the event is **Failed** and an alert is raised |
| Clip status needs `clip_id` | The `saved` message maps `event_id` → `clip_id`, which the Uplink Agent needs to download the clip |
| Thumbnail after save | Step 8 starts only at `saved` and needs `clip_id`, `start_ts` and `end_ts` to compute `mid_ts` (D1, 6.1 steps 21–27) |
| No double work after restart | Open recordings are adopted again by `metadata.event_id` instead of being started twice (edge LLD 6.5) |
| Metrics | Event-to-clip latency, failed saves and open-event counts (step 7) |
| Clip clean-up | Stream Manager never deletes recordings (KI-9); the list of saved clips and their age supports the retention job |

Without this state:

| Situation | Stateless | With state |
|-----------|-----------|------------|
| Normal `start` → `end` | Recording cannot be stopped (no `recording_id`) | Correct recording stopped after post-roll |
| Analytics App crashes mid-event | Clip never saved | Closed by timeout and saved |
| Event Clipper restarts mid-event | `end` for an unknown event; no clip | Open event restored from SQLite |
| Duplicate `end` | Saved twice | Second one ignored |
| Stream Manager briefly down | Save lost | Retried, then Failed + alert |
| Clip ready later | Nobody makes the thumbnail | Thumbnail triggered at `saved` |

Keep finished rows for a short time to catch late duplicates, then delete them.

### 4.6 Uplink Agent (edge → cloud sync)

Responsibilities (cloud-facing only):

- **Subscribe to events and clip status** on the local MQTT broker and store them in its own **outbox** (SQLite) for store-and-forward.
- **Push event metadata, thumbnails and clip status** to Command Hub in near real time. The thumbnail follows once the clip is saved (event end + post-roll + save, 4.3.1) and is sent as an event update through the outbox (6.1.1); events without a clip have no thumbnail (KI-1, KI-2).
- **Receive commands** from Command Hub (upload clip, config change, reboot); every command is signature-checked (R2).
- **Upload clips** on command (or proactively by the 5.4 policy): download from Stream Manager by `clip_id`, then upload to Clip Cache via presigned URL.
- **Store-and-forward** during offline periods.
- Does **not** decide which clips are saved (Event Clipper does).

Industry practices to apply:

- **Outbox pattern:** acknowledge an MQTT message only after it is committed to the outbox; a sender loop drains the outbox to the cloud. No event is lost between local broker and cloud.
- **At-least-once delivery + idempotency:** `event_id` (ULID/UUIDv7) together with tenant and gateway is the idempotency key; cloud upserts on `(tenant_id, gateway_id, event_id)` (R6).
- **Exponential backoff with jitter**, bounded queue, priority lanes (alerts > routine events > bulk uploads).
- **Bandwidth shaping:** configurable upload rate limit per site; resumable/multipart uploads for clips.
- **Heartbeat** (e.g. every 30 s) with health summary: camera status, disk, CPU/GPU, pipeline FPS, queue depth.

Transport options **[OPEN]**:

| Option                                  | Pros                                                        | Cons                                       |
|-----------------------------------------|-------------------------------------------------------------|--------------------------------------------|
| **MQTT 5 over TLS** (EMQX / HiveMQ / AWS IoT Core) | IoT standard, QoS 1, persistent sessions, small overhead, bidirectional | Need broker; AWS IoT Core is AWS-specific (use plain MQTT 5 to stay neutral) |
| gRPC bidirectional stream               | Strong typing (protobuf), efficient                         | Long-lived streams through LBs need care   |
| WebSocket (WSS)                         | Firewall-friendly (443), simple                             | Need own framing/ack semantics             |

Recommendation: **MQTT 5 over TLS on port 443 (ALPN)** for control/events, **HTTPS presigned PUT** for clip bytes. Broker choice is open — see [4.6.1](#461-broker-choice-explained-open).

#### 4.6.1 Broker choice explained **[OPEN]**

The **protocol** (MQTT 5) is the important neutral contract; the **broker** is the server that devices connect to. As long as the gateway only speaks standard MQTT 5 and our own topic/message design, the broker can be swapped later.

| Criterion                 | AWS IoT Core (managed)                                      | EMQX (self-hosted on K8s)                         | Mosquitto (self-hosted)               |
|---------------------------|-------------------------------------------------------------|---------------------------------------------------|---------------------------------------|
| Ops effort                | None (fully managed, auto-scales)                           | Medium (cluster, upgrades, monitoring)           | Low, but single node only (no clustering) |
| Cost model                | Pay per connection-minute + per message                     | Infra cost + optional enterprise license         | Infra cost only                       |
| Scale                     | Very high                                                   | Very high (clustered)                            | Small/medium (thousands of devices)   |
| Device auth               | X.509 certs, built-in registry                              | X.509, JWT, plugins                               | X.509, password file/plugins          |
| Extras                    | Device Shadow, Jobs, Fleet Provisioning, Rules → AWS services | Rules engine, data bridges (Kafka, PG, etc.)     | Minimal                               |
| Lock-in risk              | **High if** Shadow/Jobs/Fleet Provisioning APIs are used; low if used as plain MQTT | Low                                               | Low                                   |
| Licensing                 | Commercial service                                          | Verify current terms (licensing changed in recent versions) | EPL/EDL (open source)          |

Recommended approach regardless of choice:

1. Gateway speaks **plain MQTT 5** only; no provider SDK on the device.
2. Implement **twin (desired/reported config), jobs (commands), and provisioning in our own Device Service**, not with IoT Core Shadow/Jobs.
3. Define our own topic namespace, e.g. `vsaas/{tenant_id}/{gateway_id}/events`, `.../thumbnails`, `.../cmd`, `.../cmd/ack`, `.../health`.
4. Run a short **spike** with both IoT Core and EMQX (connect 1 real + 1k simulated gateways) to compare cost, latency, and ops effort before deciding.

Rule of thumb: IoT Core wins for a small team that wants zero broker operations; EMQX wins once cost-at-scale or multi-cloud deployment becomes a hard requirement.

### 4.7 Capacity sizing – why camera count matters

Camera count per gateway drives almost every edge sizing decision:

| Dimension            | Driven by camera count because…                                                  | Example (16 cams, 1080p H.264 @ 4 Mbps main, 720p sub @ 10 fps analytics) |
|----------------------|----------------------------------------------------------------------------------|----------------------------------------------------------------------------|
| Decode capacity      | Every analytics stream must be decoded; iGPU/GPU decoders have finite sessions   | 16 sub-stream decodes → fits Intel iGPU; 64 may need Arc GPU             |
| Inference throughput | Total inferences/s = cams × analytics FPS × models per frame                      | 16 × 10 fps = 160 inf/s per model → needs NPU/iGPU, not CPU-only         |
| Disk write rate      | Stream Manager records all main streams continuously                              | 16 × 4 Mbps = 64 Mbps ≈ **~690 GB/day**                                  |
| Disk capacity        | Retention hours × total bitrate                                                   | 24 h of Stream Manager recording ≈ 690 GB; + Event Vault clips                                 |
| Disk endurance       | Continuous writes wear SSDs                                                       | ~250 TB/year written → surveillance HDD or high-TBW SSD                  |
| Uplink bandwidth     | Clip uploads scale with cameras/events                                            | Busy site: hundreds of clips/day                                          |
| Edge DB choice       | Event write rate and concurrent writers                                           | SQLite fine; reconsider beyond ~32–64 cams                               |
| Cloud side           | Event ingest rate, storage, broker connections scale with total cameras           | 1k gateways × 16 cams = 16k cameras                                       |

Action: define **2–3 hardware SKUs** (e.g. S = 8 cams, M = 16, L = 32) and benchmark Analytics App + Stream Manager on each before committing. Decode, inference and recording load belong to those two black boxes; their teams should provide per-camera resource figures.

### 4.8 Device Agent (fleet management)

- Config sync (desired vs. reported state, "device shadow/twin" pattern).
- OTA updates of containers and models: signed artifacts, staged rollout, automatic rollback (A/B).
- Options: k3s + GitOps (Flux/Argo), balena, Mender, AWS IoT Greengrass (lock-in). **[OPEN]**

### 4.9 Local Console (edge operator UI) **[OPEN]**

An optional web UI served **by the gateway on the site LAN**. It complements the cloud UI; the cloud stays the source of truth for configuration and users.

Why add it:

| Need | How the Local Console helps |
|------|-----------------------------|
| Internet down | Guards can still see events and play clips on site |
| Footage must stay on site (privacy customers) | Viewing without uploading clips to the cloud |
| Installation and troubleshooting | Installer checks cameras, streams and health before the gateway is claimed or online |
| Industry parity | Partly closes the "local streaming" gap (section 1); live video itself is a future option (5.5) |

Scope:

| Function | Data source | Phase |
|----------|-------------|-------|
| Event timeline and search (this site only) | Own SQLite index, fed from the local broker (events + clip status), retention = Event Vault retention | Pilot |
| Clip playback and export | Stream Manager clip API (`GET /v1/retrieve/{recording_id}/clip`), streamed to the browser with HTTP range support | Pilot |
| Thumbnails | Thumbnails volume, read-only (R1) | Pilot |
| Gateway and camera health | Device Agent health topic on the local broker | Pilot |
| Configuration changes | **Not offered**; configuration stays cloud-managed (device twin) to keep one source of truth. Exception: installer setup before claiming | – |

Authentication and authorisation:

- **Online:** OIDC login through the cloud (same users, roles and per-camera permissions); tokens verified locally with cached public keys.
- **Offline:** cloud-issued **offline tokens** (signed, valid up to N days) or a user list with hashed credentials pushed in the device twin; plus one **break-glass** local admin set at provisioning. Lockout after failed attempts.
- **Audit:** every view or export is written to a local audit log and synced to the cloud through the Uplink Agent outbox (SOC 2, section 10).

TLS for a LAN address **[OPEN]**:

| Option | How | Trade-off |
|--------|-----|-----------|
| **A. Public certificate per gateway (recommended)** | Cloud gives each gateway a hostname (e.g. `gw-<id>.local.<our-domain>`) that resolves to its LAN IP, obtains a public certificate via DNS-01 and pushes it in the device twin | Browser trusts it with no warnings; needs DNS automation in the cloud |
| B. Private CA | Customer installs our root certificate on operator PCs | Works offline; extra IT step per PC |
| C. Self-signed | Generated on the gateway | Browser warnings; trains users to ignore them; not recommended |

Security rules (extends R14):

- Listen on the **site LAN interface only**; never on the camera VLAN; never exposed to the internet (no port forwarding). ADR-001 still holds for the internet.
- Secure session cookies, CSRF protection, Content Security Policy, rate limiting, account lockout.
- Proxy all clip requests: the browser never talks to Stream Manager or cameras directly.
- Same least-privilege rules as other containers (R4): own MQTT credential (subscribe only), read-only Stream Manager role, read-only thumbnails volume.

Resource impact: light. Reuse the cloud React SPA codebase with a "local mode" build to limit frontend work. Live view (local or cloud) is not included; see the future option in 5.5.

---

## 5. Cloud Architecture (Command Hub)

The **Command Hub** receives metadata from many gateways, serves the web UI, and fetches video clips from the edge only when they are needed.

**Main design idea:** lightweight metadata always flows to the cloud; heavy video stays on the edge until a priority rule (5.4) or a user asks for it. This keeps bandwidth and storage costs low while still giving users fast search and alerts.

```mermaid
flowchart LR
    E[Edge] -- "metadata: always, real-time" --> C[Command Hub]
    C -- "upload command" --> E
    E -- "clips: by priority or on demand" --> S[(Object Store/CDN)]
    S --> U[User]
```

**Diagram summary**

- **Components:** the **Edge** (VSaaS Gateway), the **Command Hub** (cloud services), the **Object Store / CDN** (Clip Cache) and the **User** (browser).
- **Flow:**
  1. The edge always sends small metadata (events, thumbnails, health) to the Command Hub in real time.
  2. When a clip is needed, the Command Hub sends an upload command back to the edge.
  3. The edge uploads the clip to the object store, either automatically for high-priority events (5.4) or on demand.
  4. The user plays the clip from the CDN.
- **Point of the diagram:** heavy video stays at the edge unless someone needs it.

Three data paths through the cloud (see diagram in 5.1):

| Path | Flow | Notes |
|------|------|-------|
| **1. Edge → cloud (control + metadata)** | Uplink Agent → MQTT Broker (mTLS, outbound) → Internal Event Bus → Device / Event / Notification services | Gateway starts the connection, so no inbound ports and works behind NAT |
| **2. User → cloud (API)** | React SPA → API Gateway (OIDC authN, rate limit) → Device / Event / Media services | Real-time updates to the browser over WSS/SSE |
| **3. Clip retrieval (media)** | Media Service → upload command via broker → gateway uploads with presigned PUT to Object Storage → browser plays via CDN signed URL | Video never passes through the services; Redis tracks clip request state |

### 5.1 Component diagram

```mermaid
flowchart TB
    subgraph Clients
        WEB["Web Frontend<br/>(React SPA)"]
    end

    subgraph Edge
        UPA["Uplink Agent(s)"]
    end

    subgraph Hub["Command Hub (containers; Kubernetes as target)"]
        GWAPI["API Gateway / Ingress<br/>authN, rate limit"]
        BROKER["MQTT Broker<br/>(EMQX / IoT Core)"]
        DEVSVC["Device Service<br/>provisioning, twin, health"]
        EVSVC["Event Service<br/>ingest, query, search"]
        MEDSVC["Media Service<br/>clip requests, cache, URLs"]
        NOTIF["Notification Service<br/>email, push, webhook"]
        IAM["Identity<br/>(OIDC: Keycloak / Cognito)"]
        Q{{"Internal Event Bus<br/>(NATS / Kafka / SQS+SNS)"}}
    end

    subgraph Data
        PG[("PostgreSQL<br/>tenants, devices, events")]
        REDIS[("Redis<br/>sessions, clip request state")]
        OBJ[("Object Storage<br/>S3 / MinIO / GCS / Blob<br/>= Clip Cache")]
        CDN["CDN<br/>signed URLs"]
        KMS[("KMS / Device CA<br/>command signing, device certs")]
    end

    WEB --> GWAPI
    WEB -- "realtime updates (WSS/SSE)" --> GWAPI
    GWAPI --> IAM
    GWAPI --> DEVSVC
    GWAPI --> EVSVC
    GWAPI --> MEDSVC

    UPA <-- "mTLS" --> BROKER
    UPA -- "presigned PUT" --> OBJ
    BROKER --> Q
    Q --> DEVSVC
    Q --> EVSVC
    Q --> NOTIF
    Q -- "upload_complete / upload_failed" --> MEDSVC
    MEDSVC -- "upload command (signed)" --> BROKER

    DEVSVC --> PG
    EVSVC --> PG
    MEDSVC --> PG
    MEDSVC --> REDIS
    MEDSVC --> OBJ
    DEVSVC -- "device certs" --> KMS
    MEDSVC -- "sign commands" --> KMS
    OBJ --> CDN
    CDN --> WEB
```

**Diagram summary**

| Group | Component | Role |
|-------|-----------|------|
| Clients | Web Frontend (React SPA) | Operator UI: timeline, search, clip player, health |
| Edge | Uplink Agent(s) | One per gateway; the only edge component that talks to the cloud |
| Command Hub | API Gateway / Ingress | Single entry point for browsers; authentication and rate limiting |
| | Identity (OIDC) | User login and tokens (Keycloak / Cognito) |
| | MQTT Broker | Device-facing front door; holds the gateways' outbound connections |
| | Internal Event Bus | Fans gateway messages out to services; buffers and allows replay |
| | Device Service | Provisioning, device twin (desired / reported config), health |
| | Event Service | Stores and searches events |
| | Notification Service | Email, push and webhook alerts |
| | Media Service | Clip requests, upload commands, presigned and signed URLs |
| Data and security | PostgreSQL | Tenants, devices, events, clips metadata |
| | Redis | Sessions and clip request state (dedupe) |
| | Object Storage | The Clip Cache |
| | CDN | Delivers clips to browsers with signed URLs |
| | KMS / Device CA | Signs cloud commands; issues device certificates |

Flow:

1. **Edge → cloud:** Uplink Agent ↔ MQTT Broker over mTLS. The broker forwards messages to the Event Bus, which delivers them to the Device, Event, Notification and Media services. Services persist to PostgreSQL.
2. **User → cloud:** the SPA calls the API Gateway, which checks the token with Identity and routes to the services. Real-time updates go back over WSS/SSE.
3. **Clip retrieval:** the Media Service signs an upload command (KMS) and sends it via the broker. The Uplink Agent uploads the clip straight to Object Storage with a presigned PUT. `upload_complete` returns through the bus; the Media Service updates Redis and gives the browser a CDN signed URL. The browser streams from the CDN.
4. **Device identity:** the Device Service issues and rotates gateway certificates through the Device CA (6.3).

### 5.2 Cloud neutrality strategy

| Concern          | AWS (start)                    | Neutral abstraction                         | Alternatives (GCP / Azure / on-prem) |
|------------------|--------------------------------|---------------------------------------------|--------------------------------------|
| Compute          | Docker Compose on EC2 (PoC) → ECS Fargate or EKS (MVP) | OCI containers; Kubernetes + Helm as target | Cloud Run / Container Apps / GKE / AKS / k3s |
| Object storage   | S3                             | S3 API (SDK with endpoint override)         | GCS (S3 interop) / Azure Blob (via adapter) / MinIO |
| Relational DB    | RDS / Aurora PostgreSQL        | PostgreSQL wire protocol                    | Cloud SQL / Azure PG / self-hosted   |
| Cache            | ElastiCache Redis              | Redis protocol (or Valkey)                  | Memorystore / Azure Cache            |
| Messaging        | IoT Core / MSK / SQS           | MQTT 5 + NATS or Kafka API                  | EMQX / Confluent / Event Hubs (Kafka API) |
| Identity         | Cognito                        | OIDC                                        | Keycloak / Auth0 / Entra ID          |
| CDN              | CloudFront                     | Signed URL abstraction                      | Cloud CDN / Front Door / Cloudflare  |
| IaC              | Terraform                      | Terraform modules per provider              | Terraform / OpenTofu                 |
| Secrets          | Secrets Manager / KMS          | External Secrets Operator                   | Vault                                |

Practice: implement a thin **ports-and-adapters (hexagonal)** layer for storage, messaging, and identity so provider swaps are config + adapter, not rewrites. Avoid using provider features that have no equivalent (e.g. Lambda-only workflows) in the core path.

### 5.3 Clip Cache **[OPEN]**

Recommendation: the **object store itself is the cache**, with lifecycle rules — no separate cache tier needed initially.

- Key: `tenant/{tenant_id}/gw/{gateway_id}/cam/{camera_id}/{yyyy}/{mm}/{dd}/{clip_id}.mp4`
- Lifecycle: expire cached clips after N days (e.g. 7–30) unless "pinned" (evidence/bookmark) → move to longer-retention class.
- Serve via CDN with **short-lived signed URLs** (never public buckets).
- Redis holds only **clip request state** (pending/uploading/ready) and dedupes concurrent requests for the same clip.
- **Hybrid upload policy** (decided): high-priority clips auto-upload; others on demand. See 5.4.

### 5.4 Clip upload priority policy (hybrid) **[OPEN – tune values]**

Priority is computed **at the edge** per event, so it works even when offline, using a simple, explainable score. Admins configure inputs; nothing is magic.

| Input                     | Source                                   | Example weight |
|---------------------------|------------------------------------------|----------------|
| Rule severity             | Admin sets per rule: low / medium / high / critical | 0 / 20 / 50 / 80 |
| Armed schedule            | Rule active window (e.g. after-hours)    | +20 if inside armed window |
| Notification triggered    | Event generated a user alert             | +30 (user will very likely open it) |
| Camera criticality        | Admin flags camera as critical (e.g. entrance, cash desk) | +10 |
| Object class              | person/vehicle vs. other                 | +0 to +10 |
| Confidence                | Model confidence                         | −20 if < threshold |

Policy:

- `score ≥ 70` → **auto-upload immediately** (priority lane).
- `40 ≤ score < 70` → **auto-upload when bandwidth is idle** (background lane).
- `score < 40` → **on demand only**.
- **Daily upload budget per site** (GB/day, configurable). When exhausted, only the immediate lane continues; others revert to on-demand.
- Metadata is **always** sent regardless of score; the thumbnail follows for every event that has a saved clip (KI-1, KI-2).

Start simple (rule severity + notification triggered), then add inputs based on real usage data (e.g. which clips users actually open).

### 5.5 Live view (future option, not in scope)

**Decision (ADR-028):** live view is **not part of this design**. There is no cloud live view and no Local Console live view, and no Live Relay, `live_start` command or live topic. This section keeps the earlier ideas so the feature can be added later without starting over.

What adopting it would add: a Live Relay service in the cloud, signed `live_start` / `live_renew` commands (R2), a `.../live/{camera_id}` topic with ACLs (R6), per-tenant limits on live streams (R10), a viewer in the SPA, and a media source on the gateway. The reference flow is in 6.4.

**Option 1 – 1 fps snapshots from the cloud.** Demand-driven: frames flow only while someone is watching.

1. User opens live view → Command Hub sends `live_start(camera_id, ttl=60s)` command to the gateway.
2. Uplink Agent obtains one JPEG frame per second (~30–80 KB). Stream Manager has **no snapshot API**, so the source is **[OPEN]**:

| Option | How | Pros | Cons |
|--------|-----|------|------|
| **A. Camera ONVIF snapshot (recommended first)** | Uplink Agent calls the camera's ONVIF `GetSnapshotUri` HTTP URL every second | No decode on gateway; no extra RTSP session; most ONVIF Profile S cameras support it | Quality/latency varies by camera model; some cameras lack it |
| B. Analytics App publishes frames | On a `live_start` control message, Analytics App publishes 1 fps JPEG on `analytics/v1/{camera_id}/live` | Already decoding; can overlay detections | Requires feature in Analytics App |
| C. Uplink Agent grabs from RTSP | Opens the camera sub-stream only while someone watches, extracts 1 fps (ffmpeg) | Works with any RTSP camera | Extra RTSP session + decode load |

Recommended: A with C as fallback for cameras without snapshot support; B if Analytics App team can add it cheaply.
3. Uplink Agent publishes frames on `vsaas/{tenant}/{gw}/live/{camera_id}` (MQTT QoS 0) or a dedicated WebSocket.
4. Cloud **Live Relay** fans out frames to browsers via WebSocket.
5. While at least one viewer is connected, the Live Relay renews the lease every ~30 s; if no renewal, gateway stops after TTL. Prevents runaway bandwidth.
6. Optional: overlay bounding boxes from latest analytics metadata.

Bandwidth: ~0.25–0.65 Mbps per camera being watched. Multiple viewers of the same camera share a single upstream feed.

**Option 2 – full-motion live view from the cloud.** WebRTC (gateway as WebRTC peer, TURN relay in the cloud for NAT traversal). Keep the `live_start` / lease command contract from option 1 so the transport can be upgraded.

**Option 3 – live view on the site LAN (Local Console).** 1 fps with the same ONVIF snapshot method as option 1 A. Full motion through a media relay (e.g. MediaMTX, go2rtc) that remuxes RTSP to WebRTC/HLS without transcoding for H.264, or a Stream Manager live API if one exists. H.265 cameras need the H.264 sub-stream or transcoding (browser support varies). Share one RTSP session per camera across viewers and check camera session limits (4.2).

**Option 4 – local streaming from the cloud UI.** The cloud UI detects that the operator is on the site LAN and plays from the Local Console with a short-lived cloud-issued token; it falls back to the cloud path otherwise.

Questions to answer if this is revived: do the target cameras support an ONVIF snapshot URI, is full-motion needed on site, and what are the camera session limits.

### 5.6 Multi-tenancy explained

A **tenant** = one customer organization (e.g. "Acme Retail"), owning its sites, gateways, cameras, users, and footage.

| Model             | What it means                                                       | When it fits                                      |
|-------------------|---------------------------------------------------------------------|---------------------------------------------------|
| **Multi-tenant**  | One cloud deployment serves many customers; data isolated logically | SaaS product sold to many customers (Verkada, Rhombus model) |
| Single-tenant     | Separate cloud deployment (or account) per customer                 | Very few large customers, or strict isolation demands |

Recommendation: **design multi-tenant from day one even if the first deployment has one customer.** Put `tenant_id` on every DB row, object key, MQTT topic, and auth token. Retrofitting this later means touching every table, API, and permission check. Larger customers can still get a dedicated deployment of the same code later ("silo" option) if required.

Isolation enforced at: DB (PostgreSQL row-level security), object storage (key prefix + IAM policy), broker (topic ACLs per gateway cert), API (tenant from token, never from request body).

---

## 6. Key Flows

### 6.1 Event detection → clip save → thumbnail → sync

```mermaid
sequenceDiagram
    autonumber
    participant CAM as Camera
    participant AA as Analytics App
    participant BR as Local MQTT Broker
    participant EC as Event Clipper
    participant SM as Stream Manager
    participant TH as Thumbnails volume
    participant UP as Uplink Agent
    participant HUB as Command Hub

    CAM->>SM: RTSP (rolling buffer, stream registered by Event Clipper)
    CAM->>AA: RTSP (direct)
    AA->>BR: event phase=start (event_id, camera_id, type, start_ts, bbox)
    par Event Clipper
        BR->>EC: event start
        EC->>SM: POST /v1/records/start (stream_id, start_ts, pre_event_duration)
        SM-->>EC: recording_id
        EC->>BR: clip status recording (event_id, clip_id)
    and Uplink Agent
        BR->>UP: event start
        UP->>UP: commit to outbox, then MQTT ack
        UP->>HUB: event metadata, no thumbnail yet (QoS 1)
        HUB-->>UP: ack (idempotent on tenant + gateway + event_id)
    end
    AA->>BR: event phase=end (event_id, end_ts)
    par Event Clipper
        BR->>EC: event end
        Note over EC: wait until end_ts + post-roll
        EC->>SM: POST /v1/records/stop (recording_id)
        loop until state ready
            EC->>SM: GET /v1/records/{recording_id}
        end
        EC->>BR: clip status saved (event_id, clip_id)
    and Uplink Agent
        BR->>UP: event end
        UP->>HUB: event update (end_ts)
    end
    BR->>UP: clip status saved
    UP->>HUB: clip available (event_id, clip_id)
    loop until ready (409 record_not_ready → retry)
        EC->>SM: GET /v1/retrieve/{clip_id}/frame?timestamp=mid_ts&format=jpeg
    end
    SM-->>EC: image/jpeg
    EC->>TH: write {event_id}.jpg (atomic)
    EC->>BR: thumbnail ready (event_id, filename)
    BR->>UP: thumbnail ready
    UP->>TH: read {event_id}.jpg
    UP->>HUB: event update (thumbnail)
```

**Diagram summary**

- **Participants:** Camera, Analytics App, Local MQTT Broker, Event Clipper, Stream Manager, Thumbnails volume, Uplink Agent, Command Hub.
- **Flow** (step numbers match the diagram):
  - **1–2:** the camera streams to Stream Manager (rolling buffer; the Event Clipper registered the stream at startup) and to Analytics App (detection).
  - **3:** Analytics App detects something and publishes an event with `phase=start`.
  - **4–11, in parallel:**
    - Event Clipper stores the event and starts a Stream Manager recording from `start_ts` minus the pre-roll (taken from the buffer). It publishes clip status `recording`.
    - Uplink Agent commits it to its outbox, then sends the metadata to the Command Hub. The hub acknowledges idempotently, so a resend cannot create a duplicate.
    - **The alert reaches the cloud here, without a thumbnail and before any clip exists.**
  - **12:** the event finishes; Analytics App publishes `phase=end`.
  - **13–18, in parallel:**
    - Event Clipper waits for the post-roll, stops the recording, polls until Stream Manager reports it `ready`, and publishes clip status `saved`.
    - Uplink Agent sends the end time to the hub.
  - **19–20:** Uplink Agent receives the clip status and tells the hub the clip is available (with its `clip_id` = `recording_id`). The clip itself stays at the edge.
  - **21–22:** Event Clipper asks Stream Manager for the frame at the middle of the event (`mid_ts`, 4.3.1) from the saved recording. If it is still finalising, Stream Manager answers `409 record_not_ready` and Event Clipper retries.
  - **23–27:** Event Clipper writes `{event_id}.jpg` to the thumbnails volume and publishes "thumbnail ready". The Uplink Agent reads the file and sends it to the hub as an event update; the UI replaces its placeholder. Details in 6.1.1.
- **Known issue:** the thumbnail only arrives at step 27, after the event has ended and the clip is saved (KI-1, section 17). Events without a clip never reach steps 13–27, so they have no thumbnail (KI-2).
- Error paths (stream not ready, SM busy, buffer too short, lost recordings): [edge_lld.md](edge_lld.md) sections 6 and 10.

### 6.1.1 Thumbnail sync to the cloud **[OPEN]**

Detail of 6.1 steps 21–27: how a thumbnail travels from the gateway to the browser. Transport and size cap are open (ADR-027).

```mermaid
sequenceDiagram
    autonumber
    participant EC as Event Clipper
    participant SM as Stream Manager
    participant TH as Thumbnails volume
    participant LB as Local MQTT Broker
    participant UP as Uplink Agent
    participant OB as Outbox (SQLite)
    participant CB as Cloud MQTT Broker
    participant ES as Event Service
    participant S3 as Object Storage
    participant DB as PostgreSQL
    actor U as Browser

    Note over EC,U: Earlier: event start already synced, UI shows a placeholder (6.1 steps 1–11)
    EC->>SM: GET /v1/retrieve/{clip_id}/frame?timestamp=mid_ts (retry on 409)
    SM-->>EC: JPEG
    EC->>TH: write {event_id}.jpg (temp file, then rename)
    EC->>LB: thumbnails/v1/{camera_id} (event_id, thumbnail_file)
    LB->>UP: thumbnail ready
    UP->>UP: check filename == {event_id}.jpg (R1)
    UP->>OB: insert row (event_id, kind=thumbnail), commit
    UP-->>LB: MQTT ack (only after commit)
    loop Sender loop (thumbnail lane, after alerts, before clips)
        UP->>OB: next pending row
        UP->>TH: read {event_id}.jpg, check JPEG + size cap
        UP->>CB: publish vsaas/{t}/{gw}/thumbnails (binary JPEG, event_id, QoS 1)
        CB-->>UP: PUBACK (received, not processed)
        UP->>OB: mark sent
    end
    CB->>ES: via event bus
    ES->>ES: validate JPEG, tenant/gateway from topic
    ES->>S3: PUT {tenant}/{gw}/thumbs/{event_id}.jpg
    ES->>DB: upsert event SET thumbnail_key (tenant, gw, event_id)
    ES-->>U: "event updated" (WebSocket/SSE)
    U->>S3: GET thumbnail via CDN signed URL
```

**Diagram summary**

- **Participants:** Event Clipper, Stream Manager, Thumbnails volume, Local MQTT Broker, Uplink Agent, Outbox, Cloud MQTT Broker, Event Service, Object Storage, PostgreSQL, Browser.
- **Flow** (step numbers match the diagram):
  - **1–3, make the file:** after the clip is saved, the Event Clipper gets the frame at `mid_ts` from it (retrying on `409 record_not_ready`) and writes `{event_id}.jpg` atomically.
  - **4–5, announce it:** the Event Clipper publishes "thumbnail ready" with the filename only, never the image (R1).
  - **6–8, don't lose it:** the Uplink Agent checks the filename, commits an outbox row, and only then acknowledges. A reboot or outage loses nothing.
  - **9–13, send it:** the sender loop reads the file at send time (the outbox holds a reference, not the bytes), checks it is a JPEG within the size cap, and publishes it on `vsaas/{tenant}/{gateway}/thumbnails` with QoS 1. The PUBACK means the broker has it, not that it was processed. Thumbnails wait behind alerts and go before clip uploads; while offline, rows wait and go out later.
  - **14–17, store it:** the Event Service takes tenant and gateway from the topic (bound to the gateway certificate, R6), never from the payload. It checks the JPEG, stores it in object storage and upserts `thumbnail_key` on (`tenant_id`, `gateway_id`, `event_id`). A resend overwrites the same object.
  - **18–19, show it:** the browser is told the event changed and loads the image through the CDN with a signed URL.
- **Analogy:** a phone call followed by a posted photo. The call (event) goes out at once; the photo goes into the outbox tray and the courier delivers it when the road is open. The office files it under the case number, so a second delivery replaces the first.

Rules:

- A thumbnail may arrive before its event (separate lanes). The Event Service creates the event row with the thumbnail key and fills in the rest when the event arrives.
- If the file is missing or invalid at send time, log it, drop the row, and leave the event without a thumbnail (like KI-3).
- Keep thumbnail files on the volume longer than the longest expected offline backlog.
- Metrics: thumbnails pending, sent and failed; age of the oldest pending row.
- Thumbnails are never public; CDN signed URLs scoped to the tenant (R6).

Decisions **[OPEN]** (ADR-027):

| Topic | Proposal | Alternative / reason |
|-------|----------|----------------------|
| Transport | Raw binary JPEG over MQTT 5, QoS 1, `event_id` in a user property | Presigned PUT like clips: no large MQTT messages, but an extra round trip and a second channel |
| Size cap | ≤ 100 KB; scale down to ~640 px wide on the edge when larger | A main-stream 1080p frame can be 150–400 KB; AWS IoT Core accepts at most 128 KB per message, SQS 256 KB |
| Lane | After alerts, before clip uploads | A thumbnail backlog must not delay alerts |
| Who scales down | Uplink Agent (Local Console keeps the full-size file) | Event Clipper, so every reader gets the small file |

### 6.2 User views a clip (cache hit / miss)

```mermaid
sequenceDiagram
    autonumber
    actor U as User (Browser)
    participant API as Command Hub API
    participant MED as Media Service
    participant R as Redis
    participant OBJ as Clip Cache (S3)
    participant CDN as CDN
    participant BR as MQTT Broker
    participant UP as Uplink Agent
    participant SM as Stream Manager

    U->>API: GET /events/{id}/clip
    API->>MED: resolve clip
    MED->>OBJ: HEAD object
    alt Cache hit
        MED-->>U: 200 signed CDN URL
    else Cache miss
        MED->>R: SETNX clip_request:{clip_id} = pending
        MED->>BR: signed command upload_clip(clip_id, presigned PUT URL)
        MED-->>U: 202 Accepted (status: pending)
        BR->>UP: upload_clip command
        UP->>SM: GET /v1/retrieve/{clip_id}/clip
        alt Clip in Event Vault
            SM-->>UP: clip.mp4
            UP->>OBJ: PUT clip (multipart, resumable)
            UP->>BR: upload_complete(clip_id, sha256)
            BR->>MED: upload_complete
            MED->>R: state = ready
            MED-->>U: push via WSS/SSE: clip ready + signed URL
        else Not found / expired
            SM-->>UP: 404
            UP->>BR: upload_failed(clip_id, unavailable)
            BR->>MED: upload_failed
            MED-->>U: push: clip unavailable
        end
    end
    U->>CDN: stream MP4 / HLS (signed URL)
    CDN->>OBJ: fetch object (first time only)
    CDN-->>U: video bytes
```

**Diagram summary**

- **Participants:** User (browser), Command Hub API, Media Service, Redis, Clip Cache (S3), CDN, MQTT Broker, Uplink Agent, Stream Manager.
- **Flow** (step numbers match the diagram):
  - **1–3:** the user opens a clip. The Media Service checks whether the clip is already in the Clip Cache.
  - **4 (cache hit):** the browser immediately gets a CDN signed URL.
  - **5–9 (cache miss):**
    - The Media Service marks the request as pending in Redis (so concurrent viewers don't trigger duplicate uploads).
    - It sends a **signed** `upload_clip` command with a presigned PUT URL to the gateway, and tells the browser `202 pending`.
    - The Uplink Agent fetches the clip from Stream Manager.
  - **10–15 (clip found):**
    - The Uplink Agent uploads it directly to the Clip Cache and reports `upload_complete` with a `sha256`.
    - The Media Service marks it ready and pushes "clip ready + signed URL" to the browser.
  - **16–19 (clip expired at the edge):** Stream Manager returns 404, and the user is told the clip is unavailable.
  - **20–22:** the browser streams from the CDN. The CDN fetches from storage once and caches it.
- **Simplification:** broker → Media Service messages actually pass through the Internal Event Bus (5.1).

> Variant to consider: for low-latency preview while uploading, stream HLS segments as they arrive, or use WebRTC through a TURN relay (as in the live view future option, 5.5).

### 6.3 Gateway provisioning (zero-touch)

```mermaid
sequenceDiagram
    autonumber
    actor A as Installer / Admin
    participant GW as VSaaS Gateway
    participant HUB as Command Hub
    participant CA as Device CA / PKI

    Note over GW: Factory: unique device ID + bootstrap cert (ideally in TPM)
    A->>HUB: Claim gateway (one-time claim code) into tenant
    GW->>HUB: Connect with bootstrap cert
    HUB->>HUB: Verify claim, bind gateway → tenant
    GW->>CA: CSR (key generated in TPM)
    CA-->>GW: Operational cert (tenant + gateway in subject, short-lived, auto-rotated)
    GW->>HUB: Reconnect with operational cert (mTLS)
    HUB->>CA: Revoke bootstrap cert
    HUB-->>GW: Desired config (cameras, rules, models)
    GW-->>HUB: Reported state + heartbeat
```

**Diagram summary**

- **Participants:** Installer / Admin, VSaaS Gateway, Command Hub, Device CA / PKI.
- **Before step 1:** the factory gives each gateway a unique ID and a **bootstrap certificate**, ideally in the TPM. This certificate only allows enrolment.
- **Flow** (step numbers match the diagram):
  - **1:** the admin claims the gateway into their tenant with a one-time claim code.
  - **2–3:** the gateway connects with its bootstrap certificate. The hub checks the claim and binds the gateway to the tenant.
  - **4–5:** the gateway generates a key inside the TPM and requests an **operational certificate**. The certificate names the tenant and gateway (used by broker ACLs, R6) and is short-lived and auto-rotated.
  - **6–7:** the gateway reconnects with mTLS using the new certificate. The bootstrap certificate is revoked.
  - **8–9:** the hub sends the desired configuration (cameras, rules, models). The gateway reports its actual state and starts heartbeats.
- **Result:** no manual network or certificate setup on site ("zero-touch").

### 6.4 Live view flow (future option)

> Not part of the current design (5.5, ADR-028). Kept as the reference flow if live view is added later.

```mermaid
sequenceDiagram
    autonumber
    actor U as User (Browser)
    participant LR as Live Relay (Cloud)
    participant BR as MQTT Broker
    participant UP as Uplink Agent
    participant CAM as Camera (ONVIF snapshot)

    U->>LR: WSS subscribe live(camera_id), authz per camera
    alt First viewer for this camera
        LR->>BR: signed live_start(camera_id, ttl=60s)
        BR->>UP: live_start
    end
    loop Every 1 s while lease valid
        UP->>CAM: HTTP GET snapshot URI (option A, see 5.5)
        CAM-->>UP: JPEG frame
        UP->>BR: publish live/{camera_id} (QoS 0)
        BR->>LR: frame
        LR-->>U: frame over WSS (fan-out to all viewers)
    end
    loop Every 30 s
        LR->>BR: live_renew(camera_id)
    end
    U->>LR: close / leave page
    Note over UP,CAM: No renewal → stop after TTL
```

**Diagram summary**

- **Participants:** User (browser), Live Relay (cloud), MQTT Broker, Uplink Agent, Camera.
- **Flow** (step numbers match the diagram):
  - **1:** the browser subscribes to a camera over WSS. The Live Relay checks the user may view that camera.
  - **2–3:** only for the **first** viewer of that camera, the Live Relay sends a signed `live_start` with a 60 s lease to the gateway.
  - **4–8, every second:** the Uplink Agent fetches one JPEG snapshot from the camera and publishes it. The Live Relay sends it to **all** viewers of that camera, so the upstream bandwidth is the same for 1 or 100 viewers.
  - **9, every 30 s:** the Live Relay renews the lease while anyone is watching.
  - **10:** when the last viewer leaves, renewals stop and the gateway stops after the TTL. No runaway bandwidth.

### 6.5 Clip lifecycle (edge)

```mermaid
stateDiagram-v2
    [*] --> Pending: event start / instant (Event Clipper)
    Pending --> Pending: stream not ready / SM busy (retry)
    Pending --> Recording: records/start OK
    Pending --> Failed: start left the buffer and event ended
    Recording --> Stopping: end + post-roll / max duration
    Recording --> Failed: recording lost (stream failed, SM restart)
    Stopping --> Finalizing: records/stop OK
    Finalizing --> Saved: recording ready
    Finalizing --> Failed: finalize timeout
    Failed --> [*]
    Saved --> Uploading: upload command / auto-upload policy
    Uploading --> Saved: failure (retry with backoff)
    Uploading --> Synced: upload_complete acked
    Saved --> Expired: Event Vault retention elapsed
    Synced --> Expired: Event Vault retention elapsed
    Saved --> Pinned: user bookmark / legal hold
    Synced --> Pinned: user bookmark / legal hold
    Pinned --> Expired: hold released + retention elapsed
    Expired --> [*]: Event Clipper deletes the recording
```

**Diagram summary**

| State | Meaning |
|-------|---------|
| Pending | Event known; recording not started yet (stream not ready, Stream Manager busy or down) |
| Recording | Stream Manager is recording (started with pre-roll from its buffer) |
| Stopping | Event ended and post-roll elapsed; Event Clipper is calling stop |
| Finalizing | Stopped; Stream Manager is finishing the file |
| Saved | Recording is `ready` in the Event Vault at the edge |
| Uploading | Uplink Agent is uploading the clip to the Clip Cache |
| Synced | Clip is in the cloud and in the Event Vault |
| Pinned | Protected from deletion (bookmark or legal hold) |
| Failed | Could not record (buffer passed, recording lost, retries exhausted); an alert is raised |
| Expired | Event Vault retention elapsed; the Event Clipper janitor deletes the recording (KI-9) |

Flow:

1. Every event starts in **Pending**; the Event Clipper starts a recording at once and moves it to **Recording**. If the start fails, it retries while the event start is still in Stream Manager's buffer; after that it records without pre-roll (`partial`) or, if the event already ended, gives up (**Failed**).
2. At `end` + post-roll (or `max_event_duration`) the recording moves to **Stopping**, then **Finalizing**, then **Saved** when Stream Manager reports `ready`. A recording lost on a stream failure or Stream Manager restart ends in **Failed**.
3. An upload command or the auto-upload policy moves a saved clip to **Uploading**. Success gives **Synced**; failure returns it to **Saved** for a retry.
4. Saved or Synced clips can be **Pinned**. Otherwise they **Expire** when Event Vault retention runs out and are deleted at the edge.
5. The cloud copy has its own lifecycle (5.3).
6. Exact transitions, retries and timeouts: [edge_lld.md](edge_lld.md) section 6.

---

## 7. Data Model (initial)

```mermaid
erDiagram
    TENANT ||--o{ SITE : has
    SITE ||--o{ GATEWAY : has
    GATEWAY ||--o{ CAMERA : manages
    CAMERA ||--o{ RULE : configured_with
    CAMERA ||--o{ EVENT : produces
    RULE ||--o{ EVENT : triggers
    EVENT }o--o| CLIP : "covered by"
    CLIP ||--o| CLIP_CACHE_ENTRY : "cached as"
    TENANT ||--o{ USER : has
    USER ||--o{ AUDIT_LOG : performs

    TENANT {
        uuid id
        string name
    }
    SITE {
        uuid id
        uuid tenant_id
        string name
        string timezone
    }
    GATEWAY {
        string id
        uuid tenant_id
        uuid site_id
        string sw_version
        string status
        timestamp last_seen
    }
    CAMERA {
        string id
        uuid tenant_id
        string gateway_id
        string name
        string rtsp_main
        string rtsp_sub
        string status
    }
    RULE {
        string id
        uuid tenant_id
        string camera_id
        string type
        json params
        bool enabled
    }
    EVENT {
        string id
        uuid tenant_id
        string gateway_id
        string camera_id
        string rule_id
        string type
        timestamp start_ts
        timestamp end_ts
        float confidence
        json objects
        string clip_id
        string thumbnail_key
    }
    CLIP {
        string id
        uuid tenant_id
        string event_id
        string camera_id
        timestamp start_ts
        timestamp end_ts
        string sha256
        int size_bytes
        string state
    }
    CLIP_CACHE_ENTRY {
        string clip_id
        uuid tenant_id
        string object_key
        timestamp uploaded_at
        timestamp expires_at
        bool pinned
    }
    USER {
        uuid id
        uuid tenant_id
        string email
        string role
    }
    AUDIT_LOG {
        string id
        uuid tenant_id
        uuid user_id
        string action
        string clip_id
        timestamp ts
    }
```

**Diagram summary**

| Entity | Holds |
|--------|-------|
| TENANT | One customer organisation; owner of everything below |
| SITE | A physical location of a tenant, with its timezone |
| GATEWAY | One VSaaS Gateway at a site; version, status, last seen |
| CAMERA | A camera managed by a gateway; RTSP URLs and status |
| RULE | A detection rule on a camera (type, parameters); drives severity in 5.4 |
| EVENT | One detection: type, times, confidence, objects; links to its clip and its thumbnail in object storage (6.1.1) |
| CLIP | Clip metadata from Stream Manager: time window, hash, size, lifecycle state (6.5) |
| CLIP_CACHE_ENTRY | Where the clip sits in the Clip Cache and when it expires or is pinned |
| USER | A person in a tenant, with a role |
| AUDIT_LOG | Who viewed or exported which clip, and when (section 10) |

Relationships:

- **Ownership chain:** tenant → sites → gateways → cameras.
- **Rules and events:** a camera has rules and produces events; each event is triggered by a rule.
- **Clips:** an event may be covered by a clip (several overlapping events can share one, I14). A clip is cached at most once in the cloud.
- **Users:** a tenant has users, and every user action on footage is written to the audit log.
- **Tenant isolation:** every table carries `tenant_id` for row-level security (5.6, R6).

Notes:

- IDs: **ULID / UUIDv7** generated at the edge (time-sortable, globally unique, no cloud round-trip).
- `CLIP.id` is the `clip_id` = Stream Manager `recording_id`; the clip file itself lives in the Event Vault (edge) and, once uploaded, in Clip Cache (cloud).
- Version all edge↔cloud message schemas (`schema_version`); define them in **Protobuf or JSON Schema** in a shared repo.

---

## 8. Technology Stack (proposed)

Decision: **Python everywhere** unless benchmarks show a real bottleneck. This is reasonable because the heavy lifting is not in Python:

| Component        | Language / libs                                         | Where the heavy work actually runs                    | Python risk |
|------------------|---------------------------------------------------------|-------------------------------------------------------|-------------|
| Analytics App    | Black box (DLStreamer-based)                            | Out of scope                                          | n/a |
| Stream Manager   | Black box (owns Event Vault)                            | Out of scope                                          | n/a |
| Event Clipper    | Python asyncio, `aiomqtt`, `httpx`, SQLite (open-event state) | I/O bound, very light                           | Low |
| Uplink Agent     | Python asyncio, `aiomqtt`/`paho-mqtt`, `httpx` (cloud + Stream Manager download API) | Network I/O bound            | Low |
| Uplink outbox    | SQLite (`sqlite3` / SQLAlchemy)                         | SQLite C library                                      | Low |
| Cloud APIs       | Python, FastAPI, Pydantic, SQLAlchemy/asyncpg           | PostgreSQL, S3                                        | Low – scale horizontally |
| Event ingest     | Python consumer workers                                 | Broker / DB                                           | Medium at very high rates – scale out workers |
| Local Console    | Python, FastAPI + SQLite index; React SPA "local mode" build | Browser                                         | Low |
| Frontend         | TypeScript + React                                      | Browser                                               | n/a |

Practices: Python 3.12+, `uv` for dependency management, `ruff` + `mypy`/Pylance strict typing, Pydantic models shared for message schemas (or generated from JSON Schema/Protobuf), pytest, container images per service.

---

## 9. Frontend

- SPA (React/Next.js or similar) with: site/camera tree, **event timeline**, filters (type, camera, time, confidence), thumbnail grid, clip player, gateway health dashboard.
- Realtime updates via WebSocket or Server-Sent Events.
- Playback: MP4 progressive for short clips; HLS (hls.js) for longer/segmented.
- Live view: not in scope; future option (5.5).
- **Local mode:** the same SPA, built for the Local Console (4.9), served by the gateway on the site LAN.
- Accessibility & timezone handling: store UTC, render in site timezone.

---

## 10. Security & Privacy

| Area                 | Practice                                                                                  |
|----------------------|-------------------------------------------------------------------------------------------|
| Network              | Outbound-only from edge (443); no port forwarding; cameras on isolated VLAN               |
| Device identity      | Per-device X.509 certs, keys in TPM; short-lived certs with auto-rotation                 |
| Transport            | TLS 1.3, mTLS for device channels                                                         |
| Data at rest         | LUKS on edge; SSE-KMS on object storage; encrypted DB volumes                             |
| Access               | OIDC SSO, RBAC per tenant/site/camera, MFA for admins                                     |
| Media access         | Short-lived signed URLs; tenant isolation in object key prefix + IAM policy               |
| Supply chain         | Signed container images (cosign), SBOM, secure boot, signed OTA                           |
| Camera credentials   | Encrypted on edge, never sent to cloud in plaintext                                       |
| Local APIs           | Stream Manager APIs and MQTT broker bound to the internal container network only; per-service credentials and topic ACLs |
| Audit                | Immutable audit log: who viewed/exported which clip, when                                 |
| Privacy              | Privacy masking zones, configurable retention, GDPR/CCPA data-subject requests, no face recognition by default **[OPEN]** |
| Multi-tenancy        | Tenant ID on every row/object/topic; enforce in DB (row-level security) and broker ACLs   |

The table above lists baseline practices. Sections 10.1–10.4 add a threat model and the design rules it requires.

### 10.1 Trust boundaries

```mermaid
flowchart LR
    CAM["Cameras<br/>(weak devices)"] -- "B0: camera VLAN" --> GW
    subgraph GW["Gateway (physical, at customer site)"]
        BB["Black boxes:<br/>Analytics App, Stream Manager"]
        LOC["Local MQTT broker +<br/>Stream Manager API"]
        UP["Uplink Agent"]
        DA["Device Agent (OTA)"]
        LC["Local Console (optional)"]
    end
    GW -- "B1: internet, mTLS" --> HUB["Command Hub"]
    HUB --- T["Tenant A / Tenant B data<br/>B2: tenant isolation"]
    USER["Users"] -- "B3: login + signed URLs" --> HUB
    LAN["On-site operator<br/>(site LAN)"] -- "B4: site LAN, HTTPS" --> LC
```

**Diagram summary**

- **Components:**
  - Cameras (usually the weakest devices on site).
  - The gateway and its internal parts: the two black boxes, the local broker and Stream Manager API, the Uplink Agent, the Device Agent and the optional Local Console.
  - The Command Hub, tenant data, cloud users and on-site operators.
- **Boundaries:** each place where data crosses from one trust level to another:
  - **B0**, camera VLAN to gateway.
  - **Local**, between containers inside the gateway.
  - **B1**, gateway to cloud over the internet.
  - **B2**, between tenants inside the cloud.
  - **B3**, users to cloud.
  - **B4**, on-site operators to the Local Console over the site LAN (only if the Local Console is deployed).
- **How to read it:** every arrow crossing a boundary needs authentication, authorisation and input validation on the receiving side. The table below lists the main concern for each boundary; 10.2 lists the threats and 10.3 the rules.

| Boundary | Between | Main concern |
|----------|---------|--------------|
| B0 | Cameras ↔ gateway | Weak camera credentials; gateway can pivot into the camera VLAN and customer LAN |
| Local | Containers inside the gateway | Black boxes and a flat local bus; one compromised container affects all |
| B1 | Gateway ↔ cloud | Forged or replayed commands; a stolen or rogue gateway |
| B2 | Tenant ↔ tenant | Cross-tenant access through application bugs |
| B3 | User ↔ cloud | Account takeover, leaked signed URLs, insider access |
| B4 | On-site operator ↔ Local Console | Inbound listener on the gateway; offline authentication; anyone on the site LAN can reach the login page |

### 10.2 Threat register (STRIDE)

Severity: **H** = fix before PoC/MVP, **M** = fix before pilot, **L** = track.

| # | Boundary | STRIDE | Threat | Sev | Mitigation (design rule) |
|---|----------|--------|--------|-----|--------------------------|
| T1 | Local | Info disclosure, Tampering | A forged "thumbnail ready" message carries a filename pointing at an arbitrary file; the Uplink Agent or Local Console reads and uploads it | **H** | R1 |
| T2 | B1 | Spoofing, Elevation | A compromised broker or service publishes commands (upload, config, reboot, OTA) to the fleet | **H** | R2 |
| T3 | B1 / B0 | Elevation (SSRF) | `upload_clip` URL or camera URL from cloud config points to an internal host; the gateway sends requests into the customer LAN | **H** | R3 |
| T4 | Local | Spoofing, Tampering, DoS | A compromised Analytics App or Stream Manager publishes fake events, reads all topics, deletes or pins clips, fills the disk | **H** | R4 |
| T5 | B0 | Elevation | A compromised gateway reaches cameras and the customer LAN | **H** | R5 |
| T6 | B2 | Info disclosure, Tampering | Cross-tenant access via broker ACL on topic, `event_id` collisions, RLS context leak, shared Redis/S3 prefixes, tenant taken from request | **H** | R6 |
| T7 | B1 | Spoofing | Claim hijacking: attacker claims a gateway serial before the owner | M | R7 |
| T8 | B0 / B1 | Info disclosure | Camera credentials spread across components and the cloud config path | M | R8 |
| T9 | B1 | Tampering | Untrusted edge data trusted by the cloud (free-form `attributes` → stored XSS; oversized payloads) | M | R9 |
| T10 | B1 | DoS | Rogue gateway floods events; outbox or Event Vault growth | M | R10 |
| T11 | Local / B1 | Tampering | Clock tampering breaks clip windows and certificate validity | M | R11 |
| T12 | B1 | DoS | Short-lived certificate expires during a long offline period; gateway cannot reconnect | M | R12 |
| T13 | B3 | Info disclosure, Repudiation | Insider or support access to footage; deletion requests miss caches; leaked signed URLs or logs | M | R13 |
| T14 | B4 | Spoofing, Elevation, Info disclosure | The Local Console adds an inbound LAN listener: password guessing, stolen offline tokens, web attacks (XSS, CSRF), access from the camera VLAN | M | R14 |

### 10.3 Design rules

**R1 – Thumbnail filenames are not paths.**
- Only the Event Clipper may publish `thumbnails/v1/+` (topic ACL) and write the thumbnails volume; it builds the filename from `event_id` itself.
- Readers accept only `{event_id}.jpg` resolved inside one fixed directory. Reject `..`, absolute paths and symlinks.
- Mount the shared volume **read-only** for the Uplink Agent and Local Console.
- Check the file is a real JPEG and under a size limit.

**R2 – Signed commands.**
- Sign every cloud command (key in KMS/HSM). The gateway verifies the signature, expiry or nonce (replay protection), and that the target `gateway_id` is its own.
- OTA artifacts have their own signature. The gateway refuses older versions (anti-rollback). The OTA signing key stays offline or in an HSM.

**R3 – Outbound allowlist.**
- The Uplink Agent accepts presigned URLs only for the configured storage domains: HTTPS only, no redirects.
- Camera and ONVIF URLs must resolve inside the camera VLAN range.
- Gateway firewall egress allows only broker, storage and NTP endpoints, plus camera traffic (see R5).

**R4 – Least privilege inside the gateway.**
- One MQTT credential per component with topic ACLs (e.g. Analytics App publishes only `analytics/v1/+/events`).
- Per-service tokens for the Stream Manager API (closes I5 "Auth?"). Separate roles for save, download, frame retrieval (thumbnails) and delete/pin. Event Clipper gets save and frame retrieval only. Stream Manager has **no authentication or TLS today** (I20), so until it does, reach it only over the internal container network and block every other container that has no need for it.
- Containers run non-root, read-only filesystem, dropped capabilities, seccomp. Only the Analytics App gets GPU access. No container, including the Device Agent where possible, gets the Docker socket.

**R5 – Network segmentation.**
- Gateway has no route from the camera VLAN to the rest of the customer LAN, and no inbound listeners.
- Camera qualification checks credential strength and firmware; block default passwords during onboarding.

**R6 – Tenant isolation, enforced in every layer.**
- **Broker:** derive tenant and gateway from the **client certificate**, not the topic (ACL such as `vsaas/${cert.tenant}/${cert.gateway}/#`).
- **Cloud ingest:** key idempotency on `(tenant_id, gateway_id, event_id)`, never `event_id` alone.
- **PostgreSQL:** set tenant context per transaction (safe with connection pooling such as PgBouncer); automated tests for RLS.
- **Redis and object storage:** tenant-namespaced keys; issue URLs scoped by IAM policy, not by prefix alone.
- **API:** tenant from the token only; authorise each real-time (WebSocket/SSE) subscription per camera; no tokens in URLs.
- **Tests:** an automated cross-tenant test for every endpoint.

**R7 – Safe provisioning.** One-time claim codes with short validity and an owner confirmation step; revoke the bootstrap certificate after enrolment.

**R8 – Camera credentials.** Choose one flow **[OPEN]** (entered locally on the gateway, or encrypted to a gateway key the cloud cannot read). Store in a TPM-protected secret store, never env files; one credential per camera, readable only by components that need it.

**R9 – Validate edge input in the cloud.** Schema validation, size limits and rate limits on ingest (not only at the edge); escape `attributes` in the UI; cap the dead-letter table size.

**R10 – Abuse limits.** Per-gateway publish rate limits and quotas at the broker; bounded outbox and Event Vault (drop or alert, never grow unbounded).

**R11 – Trusted time.** Authenticated NTP (NTS) or an internal time source; alert on drift (> 500 ms, see section 11); allow small skew in certificate checks.

**R12 – Certificate lifetime vs outage.** Certificate lifetime must exceed the maximum offline period (7 days buffering), or allow renewal with the expired certificate inside a grace window. Revocation list enforced at the broker.

**R13 – Privacy and insiders.**
- Support access is time-limited, customer-approved and logged; the audit log is append-only.
- A deletion request removes the clip from the edge Event Vault, the cloud cache and the CDN.
- Never log full presigned URLs (the signature is the permission).

**R14 – Local Console (4.9).** Site LAN interface only (never camera VLAN or internet); TLS with a trusted certificate; cloud OIDC online, signed offline tokens or twin-pushed hashed credentials offline, break-glass admin; lockout and rate limiting; CSRF, CSP, secure cookies; proxy all media; read-only roles toward Stream Manager and the thumbnails volume; audit every view and export. Record as a LAN-only exception to ADR-001 (ADR-025).

### 10.4 Direct-to-storage upload

Clips go from the gateway straight to object storage (presigned PUT, 5.1, 6.2). Required safeguards:

- Short-lived URL, single object key, PUT only; tenant prefix chosen by the Media Service.
- Size limit where the provider supports it (presigned POST policy), plus a post-upload size check.
- `sha256` check from `upload_complete`.
- Storage event notifications as a second signal and a periodic reconcile, so a lost `upload_complete` never leaves an upload unnoticed.
- Optional **proxy fallback** endpoint for sites that cannot reach storage directly; the command contract stays the same.
- Compromised-gateway playbook: revoke its certificate, disable its commands, quarantine its data.

---

## 11. Observability & Operations

- **Edge:** OpenTelemetry metrics (pipeline FPS, inference latency, dropped frames, queue depth, disk usage, GPU/NPU util), structured logs shipped with backpressure, crash dumps.
- **Cloud:** Prometheus/Grafana (or managed equivalents), Loki/OpenSearch for logs, distributed tracing across `event_id`.
- **Fleet health:** last-seen, version distribution, camera offline alerts, disk-full prediction.
- **SLOs:** event delivery latency, event-to-clip-saved latency, clip fetch success rate, gateway uptime.
- **Time sync:** NTP (chrony) on gateway is mandatory; alert on clock drift > 500 ms.

---

## 12. Deployment

### 12.1 Edge

```mermaid
flowchart LR
    subgraph HW["Gateway Hardware (Intel CPU + iGPU / NPU / Arc)"]
        OS["Immutable OS<br/>(Ubuntu Core / Yocto / Flatcar)"]
        RT["Container Runtime<br/>(Docker / k3s)"]
        OS --> RT
        RT --> S2["analytics-app"]
        RT --> S3["stream-manager (+ Event Vault volume)"]
        RT --> S7["event-clipper"]
        RT --> S4["uplink-agent"]
        RT --> S5["device-agent"]
        RT --> S6["mqtt-broker (local)"]
        RT --> S8["local-console (optional)"]
        THUMBS[("thumbs volume<br/>rw: event-clipper<br/>ro: uplink-agent, local-console")]
        S7 -- rw --> THUMBS
        THUMBS -- ro --> S4
        THUMBS -- ro --> S8
    end
```

**Diagram summary**

| Layer | Component | Role |
|-------|-----------|------|
| Hardware | Intel CPU + iGPU / NPU / Arc | Video decode and AI inference (sized per 4.7) |
| OS | Immutable OS | Read-only base system with atomic updates and rollback; reduces tampering and drift |
| Runtime | Docker or k3s | Runs and restarts the containers; target of OTA updates (4.8) |
| Containers | analytics-app, stream-manager | The two black boxes; stream-manager owns the Event Vault volume |
| | event-clipper, uplink-agent, device-agent | Our services (4.5, 4.6, 4.8) |
| | mqtt-broker (local) | Local message hub between the containers |
| | local-console (optional) | Operator UI on the site LAN (4.9); the only container with a listener outside the container network |
| Storage | thumbs volume | Shared folder: event-clipper writes (frames produced by Stream Manager); uplink-agent and local-console read only (R1) |

**How it fits together:** the OS boots and starts the container runtime, which runs the six containers, plus the optional local-console. The containers talk to each other only over the internal container network (local broker and Stream Manager API). The only shared file storage is the thumbnails volume. The local-console is the only container that listens outside the container network, and only on the site LAN interface (R14).

### 12.2 Cloud

Kubernetes is the **target** platform, not a day-one requirement. The real requirement is containerised, stateless services on open protocols (5.2). Platform per phase **[OPEN]** (ADR-019):

| Phase | Platform | Why |
|-------|----------|-----|
| **0 – PoC** | Docker Compose on one VM | Fastest to build and debug |
| **1 – MVP** | ECS Fargate **or** EKS, chosen by team skills | Managed, reliable, scales |
| **3 – GA / multi-cloud** | Managed Kubernetes + Helm + GitOps (Argo CD / Flux) | Portability; dedicated customer deployments ("silo", 5.6) |

Kubernetes becomes worth it with many services/replicas, autoscaling, multi-cloud or on-prem deployments, or self-hosted EMQX/NATS/Keycloak (official Helm charts).

- Environments: dev → staging → prod; one namespace (or account) per environment; per-region deployments for data residency **[OPEN]**.
- Terraform for infra; separate state per environment.

### 12.3 Docker Compose → Kubernetes migration

Difficulty is **low to medium if the day-one rules are followed**: the migration is packaging and operations work, not an application rewrite.

Day-one rules (keep the move cheap):

- One container image per service; all config via environment variables; secrets never baked into images.
- No local state in services: data lives in PostgreSQL, Redis or object storage.
- Health endpoints (`/healthz`, `/readyz`); logs to stdout; metrics via OpenTelemetry.
- Use the **same backing services in Compose as in production**: PostgreSQL, Redis, MinIO (S3 API), EMQX or Mosquitto, NATS, Keycloak (OIDC). Code then only changes endpoints, not SDKs.
- Services retry connections on startup instead of relying on Compose `depends_on` ordering.
- Ports-and-adapters for storage, messaging and identity (5.2).

What changes during migration:

| Concern | Docker Compose (PoC) | Kubernetes (MVP/GA) | Effort |
|---------|----------------------|---------------------|--------|
| Service definitions | `docker-compose.yml` | Helm charts (Kompose can generate a first draft) | Low |
| Config | `.env` file | ConfigMaps | Low |
| Secrets | `.env` / files | Secrets via External Secrets Operator (Secrets Manager / Vault) | Low–Medium |
| Health checks | `healthcheck:` | Liveness / readiness probes (same endpoints) | Low |
| Ingress + TLS | Traefik / nginx container | Ingress controller + cert-manager, or cloud load balancer | Medium |
| Databases | PostgreSQL / Redis containers with volumes | Managed RDS / ElastiCache; **data migration** if PoC data must be kept | Medium |
| Object storage | MinIO | S3 (endpoint change only) | Low |
| Broker / event bus | Single EMQX / NATS container | Clustered EMQX / NATS (Helm) or managed IoT Core / SQS | Medium |
| Scaling | Manual, single host | Multiple replicas + HPA autoscaling | Low **if stateless** |
| Deployment | `docker compose up` | CI/CD + GitOps | Medium |
| Observability | Container logs | Prometheus / Grafana / Loki or managed equivalents | Medium |

Traps that make migration hard (avoid in the PoC):

- Files written to container disk (e.g. temporary clip storage) instead of object storage.
- Hard-coded hostnames or ports instead of config.
- **Scheduled jobs** that run inside every service replica (e.g. cache clean-up) → use Kubernetes CronJobs or leader election.
- **In-memory state shared between requests**: sessions, clip request state. With several replicas, keep it in Redis or use sticky sessions.
- Assuming a single MQTT broker node (persistent sessions and shared subscriptions behave differently in a cluster; test early).

Tip: run a local Kubernetes (kind / k3d) in CI from the MVP onwards and deploy the Helm charts there, so Compose and Kubernetes do not drift apart.

---

## 13. Phased Roadmap (proposal)

| Phase | Scope                                                                                       |
|-------|---------------------------------------------------------------------------------------------|
| **0 – PoC**   | 1 gateway, 2–4 cameras, DLStreamer person/vehicle detection, local clips, SQLite, simple uplink to cloud, basic UI list + playback; cloud on Docker Compose (one VM) |
| **1 – MVP**   | Cloud on ECS Fargate or EKS (12.2); outbox + store-and-forward, hybrid clip upload (severity-based), S3 cache with lifecycle, OIDC auth, multi-tenant data model, provisioning, health dashboard |
| **2 – Pilot** | OTA updates, rules editor in UI, notifications, tuned upload scoring + budgets, audit log, metrics/SLOs; **Local Console** basics (events, clips, thumbnails, health, offline login) |
| **3 – GA**    | Kubernetes + Helm + GitOps everywhere, second cloud provider validation, HA broker, data residency, compliance (SOC 2), scale testing |

Live view (cloud or local) is not scheduled in any phase; it is a future option (5.5).

---

## 14. Decision Log (ADR index)

| ID      | Decision                                              | Status    |
|---------|-------------------------------------------------------|-----------|
| ADR-001 | Outbound-only edge connectivity to the internet (LAN-only Local Console is a recorded exception, ADR-025) | Proposed  |
| ADR-002 | Analytics App & Stream Manager are black boxes; integrate via MQTT events + clip API | Accepted |
| ADR-003 | Event Vault owned by Stream Manager; Uplink Agent keeps its own SQLite outbox | Accepted |
| ADR-004 | Transport: MQTT 5/TLS for control, HTTPS for media    | Proposed  |
| ADR-005 | Object store as Clip Cache with lifecycle rules       | Proposed  |
| ADR-006 | Containers + S3 API + PostgreSQL + OIDC for neutrality; Kubernetes as target platform | Proposed  |
| ADR-007 | Transactional outbox + idempotent cloud ingest        | Proposed  |
| ADR-008 | Broker: self-hosted EMQX vs AWS IoT Core (spike first)| Open      |
| ADR-009 | Edge orchestration / OTA tooling                      | Open      |
| ADR-010 | Python everywhere; revisit per component on benchmarks| Accepted  |
| ADR-011 | Multi-tenant data model from day one (`tenant_id`)    | Proposed  |
| ADR-012 | Hybrid clip upload with edge-computed priority score  | Accepted (values TBD) |
| ADR-013 | 1 fps demand-driven snapshot live view; WebRTC later  | Deferred (future option, 5.5; ADR-028) |
| ADR-014 | Clips recorded per event at the edge: the Event Clipper starts a Stream Manager recording at event start and stops it after post-roll (revised v0.19; was "save API at event end") | Accepted |
| ADR-015 | We own the Analytics App MQTT event contract (`start`/`end`/`instant`) | Proposed |
| ADR-016 | Live view frames from camera ONVIF snapshot (no Stream Manager snapshot API) | Deferred (future option, 5.5; ADR-028) |
| ADR-017 | Event Clipper is a separate container (not a sidecar, not inside Uplink Agent) | Accepted |
| ADR-018 | Uplink Agent subscribes to both events and clip status (fast alerts + clip IDs) | Proposed |
| ADR-019 | Cloud platform per phase: Docker Compose (PoC) → ECS Fargate or EKS (MVP) → Kubernetes (GA) | Open |
| ADR-020 | Signed cloud commands and signed OTA with anti-rollback (R2) | Proposed |
| ADR-021 | Gateway trust model: per-component MQTT credentials, authenticated Stream Manager API, hardened containers (R4) | Proposed |
| ADR-022 | Tenant and gateway identity derived from client certificate; idempotency keyed on tenant + gateway + event_id (R6) | Proposed |
| ADR-023 | Direct-to-storage clip upload with safeguards, plus optional proxy fallback (10.4) | Proposed |
| ADR-024 | Edge outbound allowlist and thumbnail filenames as `{event_id}.jpg` only (R1, R3) | Proposed |
| ADR-025 | Optional Local Console on the gateway: LAN-only, view and export only, cloud-managed config, offline login (4.9, R14) | Proposed |
| ADR-026 | Thumbnails are made by Stream Manager when the clip is saved at the end of the event: the Event Clipper takes the frame at the middle of the event (`mid_ts`) from the saved clip (D1) and publishes "thumbnail ready"; the Analytics App saves no images. Delay and missing thumbnails for unclipped events accepted as known issues KI-1/KI-2; D2/D3 are future improvements (4.3.1, section 17) | Accepted |
| ADR-027 | Thumbnail sync: outbox row per thumbnail, raw JPEG over MQTT QoS 1 with a size cap, stored in object storage by the Event Service, served through CDN signed URLs (6.1.1) | Proposed |
| ADR-028 | Live view is removed from scope (cloud and Local Console); no Live Relay, `live_start` command or live topic. Kept as a future option only (5.5, 6.4). Supersedes ADR-013 and ADR-016 | Accepted |
| ADR-029 | The Event Clipper owns all integration with Stream Manager: registers and watches camera streams (re-registers failed ones), starts and stops one recording per event, deletes expired recordings. The Analytics App has no Stream Manager knowledge (4.4, 4.5, [edge_lld.md](edge_lld.md)) | Accepted |
| ADR-030 | PoC supports only RTSP streams without credentials; camera URIs with user info are rejected. Credentials wait for the RTSP relay option (I22, KI-7) | Accepted |

Practice: keep each ADR as a short markdown file (context, decision, consequences) under `docs/adr/`.

---

## 15. Open Questions

### Answered (v0.2)
- ~~Live view?~~ → **Removed from scope (v0.18)**; kept as a future option (5.5).
- ~~Clip upload policy?~~ → Hybrid; scoring model proposed (5.4), values to tune.
- ~~Stack?~~ → Python everywhere unless benchmarks prove otherwise (8).
- Broker → explained (4.6.1); decision after spike.
- Tenancy → explained (5.6); recommendation: multi-tenant data model from day one. **Confirm.**

### Product / scope
1. Target scale: cameras per gateway (see 4.7 for why it matters), gateways per customer, total cameras in year 1? A rough bracket (e.g. 8 / 16 / 32) is enough to start.
2. Which event types are required for v1 (person, vehicle, line-cross, loitering, intrusion, LPR, face)?
3. Is any **continuous recording** to cloud ever expected, or only event clips?
4. Is this sold as SaaS to many customers, or for a single organization initially?

### Analytics App / Stream Manager interface
- ~~I3. Who defines MQTT contract?~~ → **We do** (4.3).
- ~~I6. Snapshot endpoint?~~ → **No**; thumbnail options 4.3.1, live view options 5.5.
- ~~I7. Analytics App video source?~~ → **Directly from cameras**.
- ~~I9. Pre/post-roll?~~ → Pre-roll from Stream Manager's rolling buffer (`pre_event_duration`); post-roll by the Event Clipper calling stop later (v0.19).
- I1. Can Analytics App emit `start` / `end` / `instant` phases as proposed in 4.3, with a normalised `bbox` in `start`? (Its timing behaviour is not known yet.)
- ~~I2. Can Analytics App write the detection frame as a JPEG?~~ → Not wanted: the Analytics App saves no images; Stream Manager produces thumbnails (ADR-026).
- I4. Default Event Vault retention, and is it separate from continuous-recording retention?
- ~~I5. Save API: sync or async? Idempotent? Auth?~~ → No save API; session-based `records/start` / `records/stop`, not idempotent (handled with `metadata.event_id`), no authentication (4.4, edge LLD 2). Remaining gaps tracked as edge LLD O4.
- I8. Are `camera_id` values shared and identical across both components? → Partly answered: the Event Clipper registers streams with `sensor_id` = `camera_id` from its camera list (`cameras.yaml` in the PoC). The Analytics App must use the same IDs; long-term owner of the camera list is the device twin.
- ~~I10. How does the Uplink Agent learn post-roll?~~ → Not needed; the Event Clipper applies post-roll and reports the real clip window in clip status.
- ~~I11. Do target cameras support ONVIF snapshot URI (live view option A)?~~ → Not needed while live view is out of scope (5.5).
- ~~I12. How does Stream Manager signal a clip is saved?~~ → It does not; the Event Clipper polls the recording state until `ready`.
- I13. Clip policy: save a clip for **every** event, or filter by type/camera/confidence (4.5 step 4)?
- I14. Overlapping events on the same camera: one merged clip or separate clips? PoC: separate recordings per event; each uses one of Stream Manager's concurrent recording slots (default 15 for all cameras).
- I15. Confirm the name **Event Clipper** (alternatives: Clip Trigger, Clip Orchestrator).
- I16. ~~Can Stream Manager return a frame at a timestamp?~~ → **Only from finished recordings** (`GET /v1/retrieve/{recording_id}/frame`, verified). Future (KI-1, KI-2): can the Stream Manager team let `records/start` also save a thumbnail, or add a frame API on the live buffer (D3)? That would remove the thumbnail delay without extra recordings.
- I17. Can the Analytics App put the object's `bbox` near the middle of the event into `end` (it would need a short track history)? Otherwise the UI cannot place the box on the mid-event thumbnail (KI-11).
- I21. **[OPEN]** Analytics adapter for the loitering-detection app: a small service that turns its `object_tracking/<N>/loiterstatus` rows (1/s, no event IDs) into our `start` / `end` contract, with the loitering app running without `SM_URL` (edge LLD O1).
- I22. **[OPEN]** RTSP relay (e.g. MediaMTX) in front of the cameras: logs in once per camera and re-serves credential-free streams to Stream Manager and the Analytics App; also reduces camera RTSP sessions (KI-7, edge LLD O2).

### Edge
5. Who sets rule severity for upload priority — installer, customer admin, or both?
6. Gateway hardware target (Intel Core Ultra w/ NPU, Xeon, Arc GPU)? Disk size?
7. Camera fleet: brands, codecs (H.264/H.265), ONVIF support, resolution/FPS?
8. Required retention: continuous recording hours and Event Vault clip days?
9. Pre-roll / post-roll defaults and max clip duration?
10. ~~Should the gateway also expose a **local UI**?~~ → Proposed as the optional **Local Console** (4.9). Confirm scope and phase.

### Cloud
11. Cloud clip retention (cache TTL) and evidence/legal hold requirements?
12. Speed-to-market vs. neutrality: OK to use AWS IoT Core initially behind an abstraction?
13. Data residency requirements (regions/countries)?
14. Identity: own user store, or integrate with customer SSO (SAML/OIDC)?

### Non-functional
15. Typical site uplink bandwidth (affects the auto-upload budget)?
16. Compliance targets (SOC 2, ISO 27001, GDPR, NDAA)?
17. Team familiarity: has anyone operated an MQTT broker or AWS IoT Core before (input to ADR-008)? Kubernetes (input to ADR-019)?

### Security
18. Camera credential flow: entered locally on the gateway, or managed from the cloud (R8)? Is "cloud cannot read camera passwords" a requirement?
19. Maximum expected offline period per gateway, to set certificate lifetime (R12)?
20. ~~Does Stream Manager support per-caller authentication and separate roles (R4, I5)?~~ → **No authentication or TLS** (verified in the Stream Manager source and the loitering app docs). Rely on network isolation; ask the Stream Manager team for authentication.
21. Can Analytics App run with restricted privileges (non-root, read-only filesystem, own MQTT credential) (R4)?
22. ~~Is a local on-site UI required (R14)?~~ → See Q10; inbound LAN listener accepted as exception if the Local Console is confirmed (ADR-025).
23. Can the broker derive tenant and gateway from the certificate (EMQX / IoT Core policy variables) (R6)?
24. Customer-facing requirements for support access and data-subject deletion (R13)?

### Local Console
25. Who uses it: guards (daily viewing), installers (setup), or both? Is it in every SKU or an add-on?
26. Offline login policy: how many days may an offline token stay valid; is a break-glass local admin acceptable to customers?
27. ~~Is full-motion local live view required, and do target cameras offer an H.264 stream?~~ → Out of scope with live view (5.5).
28. TLS approach for the LAN address: public certificate per gateway (option A) acceptable, or must it work fully offline from day one (private CA)?

### Thumbnail sync
29. Thumbnail transport: raw JPEG over MQTT, or presigned PUT (6.1.1, ADR-027)? Depends on the broker message limit (ADR-008).
30. Thumbnail size cap and resolution (proposal ≤ 100 KB, ~640 px wide), and which edge component scales down?

---

## 16. Glossary

| Term          | Meaning                                                          |
|---------------|------------------------------------------------------------------|
| DLStreamer    | Intel Deep Learning Streamer – GStreamer-based inference framework |
| Pre/post-roll | Video included before/after the event timestamps                 |
| Outbox        | Pattern to reliably publish messages alongside DB writes         |
| Device twin   | Desired vs. reported config state for a device                   |
| fMP4 / CMAF   | Fragmented MP4 segment format used by HLS/DASH                   |
| NAT           | Router maps many private IPs to one public IP; blocks unsolicited inbound connections |
| Broker        | MQTT server that routes published messages to topic subscribers  |
| QoS 1         | MQTT "at least once" delivery with acknowledgement               |

---

## 17. Known Issues and Limitations

Accepted or open limitations of the current design. Review them before the Pilot; each has a workaround and a path to remove it.

### Thumbnails (accepted, ADR-026)

| ID | Issue | Impact | Workaround | Fix path |
|----|-------|--------|------------|----------|
| KI-1 | Thumbnail is made only when the clip is saved at the end of the event, from the saved clip (4.3.1 D1, 6.1) | Alerts, push/email notifications and the timeline show no image for the length of the event plus post-roll and save time (seconds; minutes for loitering; up to `max_event_duration`) | Send the alert at once with type, camera and time; the UI shows a placeholder and swaps in the image when the "thumbnail ready" update arrives; notifications link to the event | D2 (short recording at `start`) or D3 (Stream Manager saves the thumbnail itself, I16) |
| KI-2 | Events without a clip get no thumbnail | Events filtered by the clip policy (I13), events whose clip failed, and Local Console views of those events have no image | Show an event-type icon; merged events share the thumbnail of their clip (I14) | D3 |
| KI-3 | Thumbnail depends on the clip save succeeding | A failed save loses both the clip and the thumbnail | Save retries with backoff and an alert (4.5) | D3 |
| KI-4 | Frame is chosen by timestamp across two components | With clock drift the frame may miss a fast-moving object | NTP and drift alerts (R11) | – |
| KI-11 | `bbox` is from `start`, the thumbnail from the middle of the event (`mid_ts`) | The detection box may not line up with the object in the thumbnail | UI hides the box, or draws it only for short events **[OPEN]** | `bbox` near `mid_ts` in `end` (I17) |

### Stream Manager (open; verified 2026-12-16 in its source and the Intel loitering-detection docs)

| ID | Issue | Impact | Workaround | Fix path |
|----|-------|--------|------------|----------|
| KI-5 | Frames only from finished recordings | Root cause of KI-1 | – | D3 feature request (I16) |
| KI-6 | No authentication or TLS on the API | Any container on its network can start, stop or delete recordings | Internal container network only; restrict who can reach it (R4) | Ask the Stream Manager team (I20) |
| KI-7 | No credentials allowed in RTSP URLs | Most real cameras require credentials | PoC: credential-free streams only (ADR-030) | RTSP relay (I22) or a Stream Manager change |
| KI-8 | Streams do not reconnect; an open recording is lost on stream failure or Stream Manager restart | Missing clips and thumbnails | Event Clipper re-registers failed streams and marks lost recordings `failed` with an alert (edge LLD 5, 6.4) | Ask the Stream Manager team; continuation recordings (edge LLD O5) |
| KI-9 | No automatic deletion; new recordings fail with `507 storage_full` when the quota is reached | Event Vault fills up and clipping stops | Event Clipper janitor deletes its recordings past retention (edge LLD 11) | – |
| ~~KI-10~~ | ~~The clip API in 4.4 is our earlier proposed shape~~ | Resolved v0.19: 4.4, 4.5, 6.1, 6.5 aligned with the real session-based API (ADR-029) | – | – |
| KI-12 | Pre-roll depends on the rolling buffer | An event whose recording cannot start while its start is still in the buffer (stream not ready, SM busy) gets a `partial` clip or none | Retry and fallback rules (edge LLD 6.3); size the buffer and SM concurrency per camera count | Merge overlapping events (I14) |

---

## Appendix A – Resume Notes (working context)

> Purpose: lets the design discussion resume on any device or with any assistant. Paste this appendix (or the whole doc) as context and continue from **A.4 Next steps**.

### A.1 Discussion history

| Date       | Topic                                   | Outcome |
|------------|-----------------------------------------|---------|
| 2026-12-05 | Initial design draft (v0.1)             | Full doc structure, names, 8 Mermaid diagrams, ADR list |
| 2026-12-05 | First round of inputs (v0.2)            | Live view = 1 fps (MVP if easy); hybrid clip upload (priority basis unclear → scoring model 5.4); Python everywhere; broker undecided (4.6.1); tenancy explained (5.6); sizing explained (4.7) |
| 2026-12-05 | Explained outbound-only connectivity    | See A.2.1. User has limited web-networking background → keep explanations simple, with analogies + diagrams |
| 2026-12-05 | Explained MQTT vs WebSocket             | See A.2.2 |
| 2026-12-05 | Why clips on demand vs real-time upload | See A.2.3. Awaiting answers to A.3 Q1–Q4 |
| 2026-12-06 | Renamed components (v0.3)               | Insight Engine → **Analytics App**, Media Manager → **Stream Manager**. Both are black boxes: Analytics App publishes timestamped events over MQTT; Stream Manager exposes clip download API by camera + time window. Uplink Agent gains Event Collector + Clip Extractor. New questions I1–I9 in section 15 |
| 2026-12-06 | Interface answers                       | We own MQTT contract → proposed `start`/`end`/`instant` phases (4.3); Stream Manager has no snapshot API → thumbnail options (4.3.1, recommend Analytics App writes JPEG) and live view options (5.5, recommend camera ONVIF snapshot); Stream Manager applies pre/post-roll; retention configurable; Analytics App reads cameras directly. Remaining: I1, I2, I4, I5, I8, I10, I11 |
| 2026-12-06 | Clip ownership redesign (v0.4)          | User proposed a separate container to trigger clips. Discussed options (sidecar / separate service / inside Stream Manager / inside Uplink Agent). Final: **Stream Manager owns the Event Vault** and has a save-clip API; new **Event Clipper** container subscribes to events and calls it; **Uplink Agent** is cloud-facing only and downloads clips from Stream Manager on cloud command. Edge Vault renamed **Event Vault**. Eager/lazy question resolved (ADR-014). New questions I12–I15 |
| 2026-12-06 | Why Uplink Agent gets events + clip status (v0.5) | Explained (see 4.1 note, A.2.4); option A kept, alternatives B/C documented; ADR-018. Added Summary section at top |
| 2026-12-08 | Cloud architecture walkthrough (v0.6)   | Explained section 5 (see A.2.5); added overview with three data paths and main design idea flowchart at the start of section 5 |
| 2026-12-08 | Internal event bus, MQTT vs Kafka, Kubernetes (v0.7) | Explained why an internal event bus is needed and MQTT broker vs Kafka (A.2.6). Kubernetes made the target platform, not a requirement: Compose (PoC) → ECS Fargate/EKS (MVP) → Kubernetes (GA); migration guidance in 12.3; ADR-006 reworded, ADR-019 added |
| 2026-12-09 | Presigned URLs, direct upload, security review (v0.8) | Explained presigned PUT / CDN signed URL and direct-to-storage trade-offs (A.2.7). Security review of the whole design → threat model in 10.1–10.4 (T1–T14, rules R1–R14); ADR-020 to ADR-024; open questions 18–24 |
| 2026-12-09 | Editable diagrams and consistency check (v0.9) | All 12 Mermaid diagrams exported as editable draw.io files in `diagrams/`. Diagram fixes: 4.1 adds thumbnails volume and ONVIF snapshot link; 5.1 adds Live Relay, KMS / Device CA and the upload_complete path to Media Service; 6.1 idempotency key; 6.2 adds CDN and signed command; 6.3 claim code, certificate subject, bootstrap revoke; 6.4 signed `live_start` and authz; 7 adds `tenant_id` everywhere, `gateway_id` on EVENT and AUDIT_LOG; 12.1 adds thumbs volume. Text fixes: 4.6 idempotency key and signed commands; 5.5 lease renewal by Live Relay. Added a "Diagram summary" (components + flow) under every diagram |
| 2026-12-09 | Thumbnails at save time, outbox, vendors, SOC 2 (v0.10) | Explained: thumbnail at save-API time is too late for alerts (keep option A; ONVIF-at-start as fallback; Stream Manager poster frame as an extra); why the Uplink Agent needs the outbox (4.6, ADR-007); vendor cloud hosting; SOC 2. Added Industry comparison note to section 1; local streaming logged as **[OPEN]** gap |
| 2026-12-10 | Edge operator UI (v0.11) | Added optional **Local Console** (4.9): LAN-only operator UI for offline viewing, clip playback, local live view; config stays cloud-managed; offline login; TLS options. Updated diagrams 4.1, 10.1 (new boundary B4), 12.1 and their draw.io copies; T14/R14 reworked; ADR-001 clarified, ADR-025 added; roadmap Pilot/GA; Q10/Q22 resolved as proposed; new questions 25–28. Added Table of Contents. Generator script kept as `diagrams/gen_drawio.py` |
| 2026-12-16 | DLStreamer thumbnails, thumbnail option D (v0.12) | Explained a DLStreamer loitering pipeline that also writes the thumbnail (option A is feasible). Thumbnails at save-API time rejected (too late, misses events without clips). Added option D: Event Clipper asks Stream Manager for the frame at `start_ts` (4.3.1, new sequence diagram + draw.io file); proposed frame-at-time API (4.4); contracts, responsibilities, Event Clipper step 8, R1, R4, diagrams 4.1 and 12.1 updated; ADR-026; question I16 |
| 2026-12-16 | Stream Manager frame constraint (v0.13) | Traced the Intel loitering-detection app and the Stream Manager source: frames come **only from finished recordings** (`GET /v1/retrieve/{recording_id}/frame`, `409 record_not_ready` otherwise); no authentication. Option D split into D1 (clip poster frame), D2 (short thumbnail recording, interim) and D3 (live-buffer frame, feature request). Updated 4.2, 4.3.1 (new D2 sequence diagram + draw.io), 4.4, 4.5 step 8, R4, ADR-026, I2, I16, I20 |
| 2026-12-16 | Thumbnails owned by Stream Manager (v0.14) | **Decision:** the Analytics App saves no images; Stream Manager produces thumbnails, the Event Clipper requests them on `start` and writes them to the thumbnails volume (D2 now, D3 target where Stream Manager saves the thumbnail itself). Event contract: `thumbnail_path` replaced by `bbox`. Updated Summary, 1.3, 4.1, 4.2, 4.3, 4.3.1 (decision + rejected alternatives), 4.4, 4.5, 4.6, 6.1, 12.1 and draw.io copies; T1/R1 reworked; ADR-024, ADR-026 (Accepted); I1, I2, I16, Q21 |
| 2026-12-16 | Thumbnail at clip save, known issues (v0.15) | **Decision:** thumbnail is made when the clip is saved at the end of the event (D1: frame at `start_ts` from the saved clip). D2/D3 kept as future improvements. 6.1 sequence diagram extended with the thumbnail steps (and draw.io copy); new section 17 Known Issues (KI-1 to KI-10, including Stream Manager limitations). Updated Summary, TOC, 1.3, 4.1, 4.2, 4.3.1, 4.4, 4.5, 4.6, 5.4, R4, ADR-026, I16 |
| 2026-12-17 | Why the Event Clipper keeps state (v0.16) | Explained why Event Clipper tracks open and requested/saving/saved/failed events; added as 4.5.1 (A.2.10) |
| 2026-12-17 | Mid-event thumbnail, thumbnail sync (v0.17) | **Decision:** thumbnail frame at the middle of the event (`mid_ts`); the Event Clipper gets it from Stream Manager and publishes "thumbnail ready". New 6.1.1 thumbnail sync to the cloud (diagram + draw.io), `EVENT.thumbnail_key`, ADR-027 (proposed), KI-11, I17, questions 29–30. Updated 4.2, 4.3, 4.3.1, 4.4, 4.5, 4.5.1, 4.6, 4.6.1, 6.1, 7, ADR-026 (A.2.11) |
| 2026-12-17 | Live view removed from scope (v0.18) | **Decision:** live view (cloud 1 fps, full-motion, and Local Console live view) is out of scope and kept as a future option only (5.5, 6.4; ADR-028 supersedes ADR-013 and ADR-016). Removed the Live Relay from 5.1, the ONVIF snapshot and live view links from 4.1, and live view from the Uplink Agent, Local Console, tech stack, security rules, roadmap and questions (I11, Q15, Q27). Diagrams 4.1 and 5.1 and their draw.io copies updated; the 6.4 flow is kept as a reference (A.2.12) |
| 2026-12-22 | Edge implementation start, Stream Manager glue (v0.19) | Implementation plan: edge first (M0 skeleton/contracts, M1 Event Clipper, M2 Uplink Agent, M3 hardening, M4 Device Agent). **Decisions:** the Event Clipper owns all Stream Manager integration (stream registration and supervision, recording start at `start`, stop at `end` + post-roll, retention) and the Analytics App knows nothing about Stream Manager (ADR-029); PoC uses credential-free RTSP only (ADR-030). New low-level design [edge_lld.md](edge_lld.md). Aligned 4.1, 4.2, 4.3, 4.4 (real API), 4.5, 4.5.1, 4.9, 6.1, 6.2, 6.5; ADR-014 revised; KI-7/8/9 workarounds, KI-10 resolved, KI-12 added; I5, I9, I10, I12 answered; I21 (Analytics adapter) and I22 (RTSP relay) open (A.2.13) |

### A.2 Explanations already given (summaries)

#### A.2.1 How the cloud "asks" the edge for data over an outbound connection

- Customer firewalls/NAT block **new inbound** connections but allow **outbound** (443).
- A TCP connection is **two-way** once open; "client asks, server answers" is only an HTTP convention.
- The router keeps a **connection table**; replies on a connection opened from inside are allowed through.
- Gateway dials out at boot, subscribes to its command topic, sends heartbeats (~30 s) to keep the NAT entry alive, reconnects if dropped.
- Cloud sends `upload_clip` command down that pipe → gateway opens another outbound HTTPS PUT to object storage → acks.
- Analogy: gateway places a phone call to the cloud and stays on the line; the cloud speaks on the same call.

#### A.2.2 MQTT vs WebSocket

- **WebSocket** = raw two-way pipe (upgraded HTTPS). You build addressing, acks, retries, offline queueing, presence, multi-server routing yourself.
- **MQTT** = messaging system on top of a pipe: topics, QoS 1 acks, persistent sessions (queues while offline), Last Will (offline detection), ACLs, tiny overhead; needs a broker.
- They combine: **MQTT over WebSocket** works through strict proxies.
- Recommendation: **Gateway ↔ Cloud = MQTT** (WSS fallback); **Cloud ↔ Browser = WebSocket/SSE**; **clips = HTTPS upload**. WebSocket-only for the gateway is acceptable for a single-server PoC but leads to re-inventing MQTT later.

#### A.2.3 Why metadata in real time but clips on demand

- Size: metadata ~1 KB, thumbnail ~50 KB, 30 s 1080p clip ~15 MB (~15,000× metadata).
- Example: 16 cams × 50 events/day ≈ 12 GB/day upload; bursts saturate site uplink and delay newer events.
- Many clips are never viewed → wasted upload/storage cost; cost scales linearly with cameras (1,000 sites ≈ 360 TB/month).
- Privacy: some customers require footage to stay on site.
- **Real-time clip upload benefits:** evidence survives gateway theft or failure, instant playback, simpler cloud flow.
- **Proposal (pending confirmation):** make it a per-site policy with no architecture change:

| Site policy         | Behaviour |
|---------------------|-----------|
| `on_demand`         | Metadata + thumbnail only; clips on request |
| `hybrid` (default)  | Priority score (5.4) decides immediate / idle / on-demand |
| `all_realtime`      | Every clip uploaded immediately |

#### A.2.4 Why the Uplink Agent receives both events and clip status

- Events arrive **immediately** and drive alerts, the timeline and thumbnails, including events with no clip.
- Clip status arrives **later** and gives the `clip_id` needed for download, plus the clip state for the UI and auto-upload.
- Alternatives: the Event Clipper republishes enriched events (coupling), or lookup by `event_id` in Stream Manager (depends on I5). Option A was kept (ADR-018).

#### A.2.5 Cloud architecture walkthrough (section 5)

- Three data paths: edge → cloud (MQTT → event bus → services), user → cloud (SPA → API Gateway → services), clip retrieval (upload command → presigned PUT → CDN).
- Neutrality: containers + open protocols (S3 API, PostgreSQL, Redis, MQTT 5, OIDC, Terraform) behind a thin ports-and-adapters layer; Kubernetes as target platform.
- Clip Cache = object store with lifecycle rules + signed URLs; Redis dedupes concurrent clip requests.
- Upload priority scored at the edge: ≥ 70 immediate, 40–69 when idle, < 40 on demand; daily budget per site.
- Live view: 1 fps snapshots under a renewable lease; one upstream feed shared by all viewers (removed from scope in v0.18, see 5.5).
- Multi-tenancy: `tenant_id` everywhere; isolation in DB (RLS), object keys + IAM, broker ACLs, API (tenant from token).
- Main idea: metadata always, video only when needed.

#### A.2.6 Internal event bus and MQTT broker vs Kafka

- Event bus = company mail room: one gateway message fans out to Event, Notification and Device services; messages wait if a service is down; absorbs reconnect bursts; spreads work across replicas; new services subscribe without changing others; isolates services from the broker choice (ADR-008).
- MQTT broker = postal service for devices (many clients, shaky links, Last Will, tiny protocol; messages deleted after delivery).
- Kafka = company logbook for services (messages kept for days, readers pull and keep a bookmark, **replay** after bugs, consumer groups).
- Use both: MQTT at the edge boundary, a durable bus inside. Bus options: direct MQTT subscriptions (PoC) → NATS JetStream or SQS+SNS (MVP) → Kafka only if volume/analytics require it.

#### A.2.7 Presigned URLs and direct-to-storage upload

- Both are temporary, narrow links to a private bucket. Presigned PUT = drop-off pass for the gateway (write one object, minutes). CDN signed URL = pickup ticket for the browser (read one object, minutes). The signature covers key, method, expiry and the cloud's secret.
- Direct upload pros: services never carry video bytes, cheaper, scales on its own, faster, resumable multipart, no storage credentials on the gateway.
- Direct upload cons: no inspection in transit, weaker size/type control, an upload can succeed without the cloud learning of it, storage must be reachable from sites, harder metering, split debugging, URL leakage.
- Decision: direct by default with safeguards and an optional proxy fallback (10.4, ADR-023).

#### A.2.8 Security review summary

- Gateway is a physical box at the customer site that runs third-party black boxes and bridges the camera network to the internet.
- Top risks: `thumbnail_path` as a file-read primitive, unsigned commands/OTA, SSRF through cloud-supplied URLs, flat local trust, camera-network pivot, cross-tenant access (10.2).
- Fix first: R1, R2, R3, R4, R6, then camera-credential flow (R8) and certificate lifetime (R12).

#### A.2.9 Thumbnails: DLStreamer and option D

- DLStreamer has no loitering element; use `gvadetect` → `gvatrack` → `gvapython`. The Python step checks the person's feet in a zone, measures dwell time, and on trigger writes the JPEG (atomic) before publishing `start`. Watch out for track loss (grace period), ID switches (cooldown) and the GPU → CPU frame copy cost.
- Thumbnail at the save-API call is too late (event end; minutes for loitering) and misses events without clips.
- Event Clipper should not decode video; Stream Manager has the recording, so it should produce the frame. Event Clipper only requests it at `start` (option D, ADR-026).
- Stream Manager can return frames **only from finished recordings**. A fast thumbnail therefore needs a short extra recording per event (D2) until Stream Manager can save the thumbnail itself (D3).
- **Decision (v0.14):** the Analytics App saves no images; Stream Manager produces all thumbnails (ADR-026).
- **Decision (v0.15):** the thumbnail is made when the clip is saved at the end of the event (D1). The delay and the missing thumbnails for events without a clip are known issues KI-1/KI-2 (section 17).

#### A.2.10 Why the Event Clipper keeps state

- Open state: `end` lacks `start_ts`; `max_event_duration` timeouts; restarts; clip policy and merges; duplicates; `recording_id` for the real start/stop API.
- Save state: async `202`; retries and Failed alerts; `event_id` → `clip_id` for clip status; thumbnail only after `saved`; resume after restart; metrics; clip clean-up (KI-9).
- Small SQLite to-do list, no video; Event Clipper owns Open → Saved / Failed in 6.5 (4.5.1).
- How the Intel loitering-detection app uses Stream Manager: one `gvapython` step publishes loitering rows (1/s, QoS 0, no event IDs) and calls `POST /v1/streams` at startup, `POST /v1/records/start` (with `start_ts`, `pre_event_duration`, metadata) on the first loiterer and `POST /v1/records/stop` 3 s after the last one leaves; one recording per camera; no thumbnails.

#### A.2.11 Thumbnail sync to the cloud and mid-event frame

- Live view frames (5.5, 6.4; now a future option) and event thumbnails are separate paths; live frames would skip the outbox (QoS 0), thumbnails go through it.
- **Decision:** thumbnail at `mid_ts = start_ts + (end_ts − start_ts) / 2`, from the saved clip, requested and published by the Event Clipper. The `bbox` from `start` may not match (KI-11, I17).
- Sync (6.1.1): "thumbnail ready" → outbox row → sender loop reads the file → raw JPEG over MQTT QoS 1 → Event Service stores it in object storage and upserts `thumbnail_key` → browser via CDN signed URL. Idempotent on tenant + gateway + `event_id`; accepts a thumbnail before its event.
- Open: transport (MQTT vs presigned PUT), size cap (~100 KB, broker limits), who scales down (ADR-027, questions 29–30).
- A Jira feature "Event thumbnail sync from edge gateway to cloud" was drafted from this design.

#### A.2.12 Live view removed from scope

- Everything live view is out: the cloud 1 fps view, full-motion (WebRTC), and live view in the Local Console. The design keeps no Live Relay, `live_start` / `live_renew` commands or `.../live/{camera_id}` topic.
- The earlier ideas stay in 5.5 as options 1–4 (cloud 1 fps, cloud full-motion, local, local streaming from the cloud UI) and the 6.4 flow, so the feature can be added later without starting over.
- What reviving it adds: Live Relay, signed commands (R2), topic ACLs (R6), stream limits (R10), a media source on the gateway (camera snapshot, RTSP grab or relay) and an SPA viewer.
- Closed questions: I11 (ONVIF snapshot support), 27 (local full-motion). ADR-013 and ADR-016 are Deferred; ADR-028 records the decision.

#### A.2.13 How Stream Manager fits with an analytics app

- Stream Manager does not attach to the analytics pipeline. It opens its own RTSP session to each camera and keeps a rolling buffer; whoever calls its REST API decides when to record.
- In the loitering-detection app the glue sits inside the pipeline (`loitering_events` gvapython element, enabled by `SM_URL` and per-camera `source_uri`), so adding Stream Manager to a running app means recreating the pipeline server and relaunching the pipelines.
- In the VSaaS Gateway the glue is the Event Clipper (ADR-029): Analytics App, Stream Manager and Event Clipper have independent lifecycles and no start order is required (the Event Clipper retries). Useful order: broker → Stream Manager → Event Clipper → Analytics App.
- Because the buffer is short (default 30 s), the recording must start at event `start`, not at `end`. Analogy: a dashcam that keeps only the last 30 seconds.
- Open: adapter that turns loitering rows into our event contract (I21); RTSP relay for camera credentials and session limits (I22).

### A.3 Pending questions to the user (latest round)

1. Typical customer uplink: fibre (100+ Mbps) or DSL/4G?
2. Is **evidence protection against gateway theft/failure** a must-have? (If yes, high-priority clips always upload immediately.)
3. Will customers pay for cloud storage (premium tier)?
4. Any customers requiring footage to **stay on site**?
5. Confirm multi-tenant data model from day one (5.6).
6. Rough camera count bracket per gateway (8 / 16 / 32).
7. Remaining items in section 15.

### A.4 Next steps

- [ ] Get answers to section 15 I1, I4, I8, I13–I16; then finalize 4.3, 4.3.1. If Stream Manager supports lookup by `event_id`, revisit ADR-018 (option C).
- [ ] **Implementation M0:** repo skeleton under `vsaas-gateway/edge/`, `vsaas_contracts` (Pydantic + JSON Schema), dev compose with broker, Stream Manager (pinned tag), RTSP and Analytics simulators.
- [ ] **Implementation M1:** Event Clipper per [edge_lld.md](edge_lld.md); then M2 Uplink Agent (LLD section to be added).
- [ ] Decide I21 (Analytics adapter) and I22 (RTSP relay); close edge LLD O4–O8 with the Stream Manager team.
- [ ] Get answers to A.3; then update 1.1 Goals, 1.3 Bandwidth target, 5.4 (add three site policies), ADR-012.
- [ ] Decide whether to add a short **Networking primer** appendix (A.2.1 + A.2.2 expanded with diagrams) — offered, not yet confirmed.
- [ ] Decide whether to move the MQTT vs WebSocket comparison into section 4.6 — offered, not yet confirmed.
- [ ] Plan broker spike (IoT Core vs EMQX) for ADR-008.
- [ ] Decide MVP cloud platform (ECS Fargate vs EKS) based on team Kubernetes experience (ADR-019).
- [ ] Security: implement R1–R4 and R6 in the contracts and PoC (4.3, 4.4, 6.2); answer open questions 18–24; review threat register 10.2 with the Analytics App and Stream Manager teams.
- [ ] Local Console: answer questions 25, 26 and 28.
- [ ] Thumbnail sync (6.1.1): spike broker and event bus message limits; decide transport and size cap (ADR-027, questions 29–30); ask the Analytics App team about I17.
- [ ] Thumbnails (KI-1, later): raise D3 (thumbnail saved on `records/start` or live-buffer frame) and authentication with the Stream Manager team; spike D2 only if the thumbnail delay becomes a problem.
- [x] Align 4.4, 4.5, 6.1 and 6.5 with the real Stream Manager API (done v0.19, ADR-029).
- [ ] Define hardware SKUs (S/M/L) and benchmark Analytics App + Stream Manager (4.7).
- [ ] Split ADRs into `docs/adr/` files once decisions stabilise.

### A.5 Working conventions

- Single living document: `vsaas_gateway.md`; bump **Status** version on each content round; keep the Table of Contents in sync when headings change. Low-level details live in `edge_lld.md` (its own version, linked to the parent version).
- Diagrams: Mermaid in this document is the source; editable draw.io copies are in `diagrams/` (one file per diagram, named by section), generated by `diagrams/gen_drawio.py`. Update both when a diagram changes; regenerate only the changed files so manual edits in other draw.io files are kept. Keep component names from section 2.
- Mark undecided items **[OPEN]**; record decisions in section 14.
- User prefers simple explanations with analogies for networking topics.
