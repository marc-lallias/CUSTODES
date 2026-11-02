---
type: architecture
status: current
confidence: verified
---
# Duplicated code across services

Several modules are copied between services instead of shared as a package. A change to the "original" does **not** update the copies, and no test fails when they drift, except where noted. Check this table before changing a wire protocol.

Each status below came from running `diff -q` and `sha256sum` on this checkout on 2026-11-01, after the reorganization, with the new paths. Re-check before relying on it. The reorganization moved these files without editing them, so the moves themselves changed no status.

| Original | Copy | Status | Guard |
|---|---|---|---|
| `services/camera-hub/hub_ws.py` | `services/detector/tools/mock_hub/hub_ws.py` | identical (SHA-256 `4ecb64f0…600f` for both) | `services/detector/tests/test_integration.py:24,34` pins the **copy's** SHA-256. A hub change leaves the copy stale without failing |
| `services/camera-hub/protocol.py` | `services/detector/detector/protocol.py` | identical | none |
| `services/camera-hub/protocol.py` | `services/detector/tools/mock_hub/protocol.py` | **differs** | none |
| `services/camera-hub/consumer.py` | `services/detector/tests/consumer.py` | identical | used by `test_the_reference_consumer_accepts_the_simulated_hub` |
| `services/camera-hub/consumer.py` | `services/hub-consumer/consumer.py` | **differs** (the Docker `consumer` image, `services/hub-consumer/Dockerfile`, uses this one) | none |
| `services/dashboard/send_voxels.py` | `services/detector/tests/send_voxels.py` | identical | detector tests (`tests/test_outputs.py`) |
| `services/camera-hub/sources/{base,file_source,remote_source}.py` | `services/camera-hub/{base,file_source,remote_source}.py` | **differ**; only `sources/` is imported (`registry.py:16-18`) | none |
| `research/detection_service/src/map_manager.py`, `visualize.py` | `services/camera-hub/map_manager.py`, `visualize.py` | identical | none |
| `research/notebook/src/*.py` | `research/detection_service/src/*.py` | all six shared modules **differ**: `camera`, `coordinates`, `geometry`, `map_manager`, `scene`, `visualize`; each folder has one file the other lacks (`diagnose_basemap.py` in `research/notebook/src`, `exemple_voxel_detector.py` in `research/detection_service/src`) | none |

Correction (2026-11-01): earlier versions of this table listed `scene` and `visualize` as identical between `research/notebook/src` and `research/detection_service/src` (then `notebook/src` and `detection_service/src`). The re-run shows both differ, and the committed versions at `HEAD` (old paths) differ as well, so this is a correction of the table, not a change made by the move.

The detector's `tools/mock_hub/registry.py` and `store.py` are stand-ins written for the detector, not copies (`services/detector/README.md`, "Tests").

## Change impact

- **Frame header or WebSocket op change:** update the hub, `services/detector/detector/protocol.py`, `services/detector/tools/mock_hub/*`, `services/camera-node/pi_camera_node.py`, `services/skysim/skysim/node_server.py` and both consumers. Then refresh the SHA-256 in `services/detector/tests/test_integration.py`. See [Camera frame envelope](../contracts/camera-frame-envelope.md) and [Hub WebSocket API](../contracts/hub-websocket-api.md).
- **Voxel event change:** update `services/dashboard/send_voxels.py` and its test copy, plus [the voxel contract](../contracts/detector-dashboard-socketio.md).

Related: [Component map](component-map.md) · [Audit findings](../tasks/documentation-audit-findings.md).
