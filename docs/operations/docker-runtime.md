---
type: operations
status: proposed
confidence: unknown
---
# Docker and runtime inventory

## Compose files

| Path | Services declared | Purpose | Evidence |
|---|---|---|---|
| To discover | — | — | — |

## Dockerfiles

| Path | Builds service | Build context | Evidence |
|---|---|---|---|
| To discover | — | — | — |

## Networks, ports and environment

Map runtime connectivity and environment *names*, not sensitive values. Do not read real `.env` files.

## Volumes and persistence

Only record host/container paths and whether each is stateful. **Never move, rename, prune, mount over or delete a persistent volume during inventory.**

## Individual vs full-stack startup

Document existing working commands once verified. Any future normalization proposal belongs under [Tasks](../tasks/README.md).
