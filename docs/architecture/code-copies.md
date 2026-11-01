---
type: architecture
status: current
confidence: verified
---
# Duplicated code across services

Several modules are copied between services instead of shared as a package. A change to the "original" does **not** update the copies, and no test fails when they drift, except where noted. Check this table before changing a wire protocol.

Each status below came from running `diff -q` / `sha256sum` on this checkout. Re-check before relying on it.

| Original | Copy | Status | Guard |
|---|---|---|---|
| `camera_service/service/hub/hub_ws.py` | `detector/detection-service/tools/mock_hub/hub_ws.py` | identical | `tests/test_integration.py:24,34` pins the **copy's** SHA-256. A hub change leaves the copy stale without failing |
| `camera_service/service/hub/protocol.py` | `detector/detection-service/detector/protocol.py` | identical | none |
| `camera_service/service/hub/protocol.py` | `detector/detection-service/tools/mock_hub/protocol.py` | **differs** | none |
| `camera_service/service/hub/consumer.py` | `detector/detection-service/tests/consumer.py` | identical | used by `test_the_reference_consumer_accepts_the_simulated_hub` |
| `camera_service/service/hub/consumer.py` | `camera_service/service/consumer/consumer.py` | **differs** (the Docker `consumer` image uses this one) | none |
| `dashboard_service/service/send_voxels.py` | `detector/detection-service/tests/send_voxels.py` | identical | detector tests |
| `camera_service/service/hub/sources/{base,file_source,remote_source}.py` | `camera_service/service/hub/{base,file_source,remote_source}.py` | **differ**; only `sources/` is imported (`registry.py:16-18`) | none |
| `detection_service/src/map_manager.py`, `visualize.py` | `camera_service/service/hub/map_manager.py`, `visualize.py` | identical | none |
| `notebook/src/*.py` | `detection_service/src/*.py` | `camera`, `coordinates`, `geometry`, `map_manager` **differ**; `scene`, `visualize` identical; each folder has one file the other lacks (`diagnose_basemap.py`, `exemple_voxel_detector.py`) | none |

The detector's `tools/mock_hub/registry.py` and `store.py` are stand-ins written for the detector, not copies (detector README, "Tests").

## Change impact

- **Frame header or WebSocket op change:** update the hub, `detector/detection-service/detector/protocol.py`, `tools/mock_hub/*`, `pi_camera_node.py`, `skysim/node_server.py` and both consumers. Then refresh the SHA-256 in `tests/test_integration.py`. See [Camera frame envelope](../contracts/camera-frame-envelope.md) and [Hub WebSocket API](../contracts/hub-websocket-api.md).
- **Voxel event change:** update `send_voxels.py` and its test copy, plus [the voxel contract](../contracts/detector-dashboard-socketio.md).

Related: [Component map](component-map.md) · [Audit findings](../tasks/documentation-audit-findings.md).
