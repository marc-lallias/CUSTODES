---
type: runbook
status: current
confidence: inferred
---
# Scenario: detector demo (no cameras, no real hub)

The detector against two stand-ins from `services/detector/tools`: `mock-hub` (a simulated hub) and `mock-dashboard`. The real hub and dashboard are not involved. Profile `detector-demo` in `compose.yaml`.

## Start

```bash
docker compose --profile detector-demo up -d --build detector-demo
```

`detector-demo` depends on `mock-hub` and `mock-dashboard`, so all three start. Then open the stand-in dashboard at **http://localhost:5001** (5000 belongs to the real dashboard; change it with `MOCK_DASHBOARD_PORT` in `.env`).

## Check and stop

```bash
docker compose --profile detector-demo ps
docker compose --profile detector-demo logs -f detector-demo      # connects to ws://mock-hub:8765
docker compose --profile detector-demo stop
```

## Without Docker

From `services/detector/`, with `requirements-dev.txt` installed:

```bash
python -m tools.demo --seconds 20
```

This uses ports 8765 and 5000 by default (`--hub-port`, `--dash-port`), which clash with a running hub or dashboard. Not run.

## Verification

- The isolated smoke test verified that `detector-demo` connected to `ws://mock-hub:8765`. Not run on host ports.

Related: [Running index](README.md) · [Detector](../services/detector.md)
