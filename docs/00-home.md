---
type: index
status: current
confidence: verified
---
# Project knowledge vault

**Start here** for architecture discovery. Populated from repository evidence; notes marked `inferred` or `Unknown` still need confirmation.

## Explore by question

| I need to know… | Open |
|---|---|
| What are the major pieces? | [System overview](architecture/system-overview.md) |
| How are components connected? | [Component map](architecture/component-map.md) |
| What interfaces exist? | [Interface inventory](architecture/interface-inventory.md) |
| Which service owns this? | [Service registry](services/README.md) |
| Which API or message do I use? | [Contract registry](contracts/README.md) |
| What happens end to end? | [Flow registry](flows/README.md) |
| How does it run and how do I test? | [Operations](operations/README.md) |
| What code is copied between services? | [Duplicated code](architecture/code-copies.md) |
| Why was it designed this way? | [Decisions](decisions/README.md) |
| What is planned for later? | [Task registry](tasks/README.md) |
| How does an agent document it? | [Prompts](prompts/README.md) |

## Guidance

- Current implementation must be verified against code and runtime configuration.
- Templates, examples, and automation ideas are **not descriptions of current behavior**.
- Refer to [AGENTS.md](../AGENTS.md) for shared AI instructions.

## Project-specific quick links

Verified from code and configuration (see each note's evidence section).

**Services:** [Camera hub](services/camera-hub.md) · [Camera node](services/camera-node.md) · [Dashboard](services/dashboard.md) · [Detector](services/detector.md) · [skysim](services/skysim.md) *(dev)* · [Example consumer](services/hub-consumer-example.md) *(demo)*

**Contracts:** [Hub WebSocket API](contracts/hub-websocket-api.md) · [Camera frame envelope](contracts/camera-frame-envelope.md) · [Camera node protocol](contracts/camera-node-protocol.md) · [Hub REST API](contracts/hub-rest-api.md) · [Detector → dashboard voxels](contracts/detector-dashboard-socketio.md) · [Dashboard browser Socket.IO](contracts/dashboard-browser-socketio.md) · [Dashboard HTTP API](contracts/dashboard-http-api.md) · [Scene descriptor JSON](contracts/scene-descriptor-json.md) · [skysim viewer API](contracts/skysim-viewer-api.md)

**Flows:** [Live frame streaming](flows/live-frame-streaming.md) · [Hub scenes to dashboard](flows/hub-scenes-to-dashboard.md) · [Detection voxels to dashboard](flows/detection-voxels-to-dashboard.md) · [Synchronised mp4 restart](flows/mp4-sync-restart.md) · [Camera pose update](flows/camera-pose-update.md)

**Default ports:** hub HTTP 8080 / WS 8765 · camera node 8000 · dashboard 5000 · skysim cameras 6000–6003 / viewer 8090 · detector listens on none.

**Architecture & operations:** [Duplicated code across services](architecture/code-copies.md) · [Local development](operations/local-development.md) · [Docker and runtime](operations/docker-runtime.md) · [Testing](operations/testing.md)

**Open issues:** [Documentation audit findings](tasks/documentation-audit-findings.md)
