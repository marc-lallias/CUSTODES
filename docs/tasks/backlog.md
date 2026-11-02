---
type: backlog
status: proposed
confidence: inferred
updated: 2026-11-01
---
# Backlog

This list records **ideas and planned work**, not running automation or implemented features. Every item marked *Proposed* needs a human decision. Items that touch runtime data, containers, volumes or Git history need **explicit owner approval** before anything runs.

## Done

| Item | Status | Evidence |
|---|---|---|
| Document existing services and contracts | Done (initial pass) | [audit findings](documentation-audit-findings.md) |
| Standardize Docker startup for individual and full stack | Done by the 2026-11-01 reorganization: one root `compose.yaml`, project `custodes` | [ADR 0001](../decisions/0001-single-root-compose-project.md), [docker-runtime](../operations/docker-runtime.md) |

## Follow-ups from the 2026-11-01 reorganization (all PROPOSED)

| # | Proposed item | Why | Steps (approval-gated) | Dependencies | Status |
|---|---|---|---|---|---|
| B1 | **Move the legacy runtime data** to the new service folders | `services/camera-hub/run.sh` refuses to start while the hub state is at the old path. The native dashboard looks for `video_source/` in its own folder | `mv camera_service/service/hub/state services/camera-hub/state`, then `mv dashboard_service/service/video_source services/dashboard/video_source` (from the repo root). Then decide about the six old venvs and the research caches (`detection_service/basemap_cache`, `notebook/basemap_cache`, `detection_service/pics`, `notebook/step*.png`) | owner approval; no native hub running | Proposed |
| B2 | **Recreate the two old containers from `compose.yaml`, then remove the temporary symlinks** | `skysim` (project `skysim`) and `detection-service-detector-1` (project `detection-service`, `network_mode: host`) still run from the old layout. The symlinks `detector/detection-service` and `simulator/skysim` exist only for them | 1) `docker compose -p skysim stop` and `docker compose -p detection-service stop` (or `down`, **never `-v`**). 2) From the repo root: `docker compose --profile sim up -d skysim` and `docker compose up -d detector` (the detector starts `hub` too, through `depends_on`; add `--no-deps` with `.env` `HUB_URL`/`DASHBOARD_URL` if its peers run elsewhere). 3) Check that they work, then remove the old containers and the two symlinks, after a second approval | owner approval; decide whether the full default stack should run on this host | Proposed |
| B3 | **A shared `packages/` for the copied protocol code** | The detector keeps byte copies of hub/dashboard code (`tools/mock_hub/hub_ws.py`, `detector/protocol.py`, `tests/consumer.py`, `tests/send_voxels.py`), and one copy has already drifted. The geometry code is duplicated in `research/detection_service/src` and `research/notebook/src` | Choose an owner per module, extract it into `packages/<name>/`, install it in each image and venv, and replace the copies and the SHA pin | decision on authoritative copies ([code-copies](../architecture/code-copies.md)); Docker build contexts would have to widen (each one is currently its service folder) | Proposed |
| B4 | **A production profile or overlay** | `compose.yaml` mixes real services with mocks (`pi-mock-1/2` in the default profile), uses a placeholder `DASHBOARD_SECRET_KEY` default (`change-me`), has a commented GPU block, and binds every port on all interfaces | e.g. a `compose.prod.yaml` or profile without the mocks, with a required secret, pinned image tags and real camera nodes. Design not started | decisions on deployment target, secrets handling, TLS/proxy | Proposed |
| B5 | **Fix the pre-existing broken tests** | Failures are documented in [Testing](../operations/testing.md): `test_tiles.py`/`test_orientation.py` (ImportError `geo.CameraConfig`), `test_edge.py`/`test_dashboard.sh` (`camera_1`/`camera_3` not in the descriptor), `integration_test.sh` (`POST /api/cameras` → 405), detector `test_config.py` (`debug.enabled: true` committed), detector network-guard test (IPv6 `::1`), and the suite rewriting `services/detector/docs/consumer_output.txt` | Decide per test whether the test or the code/data is wrong, then fix | [audit findings](documentation-audit-findings.md) #5b, #11, #20–#23 | Proposed |
| B6 | **Delete `archive/` after review** | `archive/detection-service.zip`, `archive/simulator.zip` (delivery archives) and `archive/scene-1.json` (byte-identical duplicate of the skysim scene) are kept but referenced by nothing | review the contents, then `git rm -r archive/` in a reviewed commit | owner review | Proposed |
| B7 | Commit the reorganization | Nothing is committed. On 2026-11-01 the moves were not staged either ([audit](documentation-audit-findings.md) #32) | review the diff, stage, and commit on branch `obsidian` | owner approval | Proposed |
| B8 | Narrow the broad `.gitignore` patterns | `*state*`, `*cache*`, `*pics*`, `*video_source*` hide any new file whose name contains those words | replace them with explicit paths | none | Proposed |
| B9 | Give `detector-demo` its own image tag | It shares `detector:latest` with `detector` but builds without `TORCH` (inferred risk, [audit](documentation-audit-findings.md) #29) | e.g. drop its `build:` and reuse `detector`'s image, or tag it separately | none | Proposed |

## Earlier ideas (still open)

| Idea | Priority | Dependencies | Status |
|---|---|---|---|
| Resolve the remaining [audit findings](documentation-audit-findings.md): unhandled detector events, stale hub modules, missing `vendor/`, pose docs, `sync_restart` subscriptions | Next | Human decisions per item | Proposed |
| Create contract consistency checks | Later | Confirmed schemas and endpoint ownership | Proposed |
| Enable test result reporting from agents | Later | Safe test boundaries ([Testing](../operations/testing.md)) | Proposed |

See [Automation ideas](automation-ideas.md).
