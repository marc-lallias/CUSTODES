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
| How do I start the whole thing, or one part of it? | [Running CUSTODES](running/README.md) (one note per scenario, terminal commands) |
| How do I choose or add a simulation scenario? | [Simulation scenarios](running/simulation-scenarios.md) |
| Which Docker command do I need? | [Docker commands](operations/docker-commands.md) · [Docker development](operations/docker-development.md) |
| How do the Compose files and the Dockerfiles work? | [Docker Compose architecture](operations/docker-compose-architecture.md) · [Dockerfiles](operations/dockerfiles.md) |
| What must be up before what, and what happens when it goes down? | [Startup dependencies](architecture/startup-dependencies.md) |
| Where did a file go in the 2026-11 reorganization? | [Reorganization report](architecture/reorganization-report.md) · [Target repository layout](architecture/target-repository-layout.md) |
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

**Repository layout (since 2026-11-01):** application services in `services/` (`camera-hub`, `camera-node`, `dashboard`, `detector`,
`skysim`, `hub-consumer`), camera descriptors and sample videos in `infra/cameras/`, cross-service tests in `tests/`, the whole
stack in the root `compose.yaml` (`docker compose up --build`). Research code is in `research/`, developer tools in `tools/`.
Before/after: [Repository inventory (before)](architecture/repository-inventory.md) · [Service dependency map (before)](architecture/service-dependency-map.md) · [Reorganization report](architecture/reorganization-report.md).

**Services:** [Camera hub](services/camera-hub.md) · [Camera node](services/camera-node.md) · [Dashboard](services/dashboard.md) · [Detector](services/detector.md) · [skysim](services/skysim.md) *(dev)* · [Example consumer](services/hub-consumer-example.md) *(demo)*

**Contracts:** [Hub WebSocket API](contracts/hub-websocket-api.md) · [Camera frame envelope](contracts/camera-frame-envelope.md) · [Camera node protocol](contracts/camera-node-protocol.md) · [Hub REST API](contracts/hub-rest-api.md) · [Detector → dashboard voxels](contracts/detector-dashboard-socketio.md) · [Dashboard browser Socket.IO](contracts/dashboard-browser-socketio.md) · [Dashboard HTTP API](contracts/dashboard-http-api.md) · [Scene descriptor JSON](contracts/scene-descriptor-json.md) · [skysim viewer API](contracts/skysim-viewer-api.md)

**Flows:** [Live frame streaming](flows/live-frame-streaming.md) · [Hub scenes to dashboard](flows/hub-scenes-to-dashboard.md) · [Detection voxels to dashboard](flows/detection-voxels-to-dashboard.md) · [Synchronised mp4 restart](flows/mp4-sync-restart.md) · [Camera pose update](flows/camera-pose-update.md)

**Default ports:** hub HTTP 8080 / WS 8765 · camera node 8000 · dashboard 5000 · skysim cameras 6000–6003 / viewer 8090 · detector listens on none.

**Running:** [Running index](running/README.md) · [Full stack](running/full-stack-mock-cameras.md) · [Simulation](running/simulation.md) · [Simulation scenarios](running/simulation-scenarios.md) · [Detector demo](running/detector-demo.md) · [Dev overlay](running/development-overlay.md) · [Isolated copy](running/isolated-copy.md) · [Hybrid](running/hybrid-native.md) · [Raspberry Pi](running/raspberry-pi.md)

**Docker:** [Docker commands](operations/docker-commands.md) · [Docker development](operations/docker-development.md) · [Compose architecture](operations/docker-compose-architecture.md) · [Dockerfiles](operations/dockerfiles.md) · [Docker and runtime inventory](operations/docker-runtime.md) · [Startup dependencies](architecture/startup-dependencies.md)

**Architecture & operations:** [Duplicated code across services](architecture/code-copies.md) · [Local development](operations/local-development.md) · [Testing](operations/testing.md) · [Target repository layout](architecture/target-repository-layout.md) · [ADR 0001: one root Compose project](decisions/0001-single-root-compose-project.md)

**Open issues:** [Documentation audit findings](tasks/documentation-audit-findings.md)
