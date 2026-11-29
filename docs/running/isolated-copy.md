---
type: runbook
status: current
confidence: verified
---
# Scenario: isolated copy and smoke test

A throw-away copy of the stack next to a live one. `infra/compose.isolated.yaml` removes fixed container names and published ports, tags images `custodes-isolated/*` (so building does not retag the live images), and puts hub state, detector debug, skysim output and consumer captures on tmpfs. Nothing persistent is written.

## Smoke test (recommended)

```bash
tests/smoke/compose-smoke.sh              # builds, starts project custodes-smoke, checks, tears down
tests/smoke/compose-smoke.sh --no-build   # reuse the custodes-isolated/* images
tests/smoke/compose-smoke.sh --keep       # leave it running to look around
```

## By hand

```bash
DC="docker compose -f compose.yaml -f infra/compose.isolated.yaml -p custodes-isolated"
$DC --profile '*' up -d --build
$DC ps
$DC exec hub curl -fsS http://localhost:8080/api/health      # no published ports: use exec
$DC --profile '*' down                                       # tmpfs only, nothing to lose
```

## Hub unit test, without any stack

```bash
docker run --rm -v "$PWD":/repo:ro -w /repo --entrypoint python \
    custodes-isolated/camera-hub:latest services/camera-hub/tests/test_import.py
```

It checks scene-file import (both camera shapes, the `scene_id` guard, the shared skysim scene) on temporary folders. On 2026-11-25: 5/5 passed.

## Verification

- Smoke test: 27/27 passed ([Testing](../operations/testing.md)). `test_import.py`: 5/5 on 2026-11-25.

Related: [Running index](README.md) · [Testing](../operations/testing.md)
