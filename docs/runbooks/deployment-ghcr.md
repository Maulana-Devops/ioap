# IOAP Deployment Preparation (GHCR + Docker Compose)

**Status:** PREPARATION ONLY (Day 6 Stage 5). No deployment was executed. No server was accessed.

## Scope
- Target service for IOAP-owned image build/publish: `notification-gateway` only.
- Upstream images remain official pinned images (Prometheus, Grafana, Node Exporter, Alertmanager).
- This document does not contain secrets, tokens, server IPs, usernames, or credentials.

## 1. Prerequisites (Server / Target Host)
- Linux host with Docker Engine and Docker Compose plugin (`docker compose`) installed.
- Sufficient resources for MVP stack (small single-host): recommend >= 2 vCPU, >= 2 GB free RAM headroom, >= 5 GB free disk for images/volumes/logs (adjust per environment).
- Network access to pull images from GHCR (and Docker Hub for upstream images).
- Local firewall rules managed by owner/admin; expose only required ports and prefer localhost binds as in compose.
- Persistent disk for Docker volumes (`ioap_prometheus_data`, `ioap_grafana_data`, `ioap_alertmanager_data`).

## 2. Required Runtime Inputs (Owner-Managed, Not in Git)
- `.env` file (from `.env.example`) with non-secret values and required admin password value managed locally.
- Alertmanager secret files under `monitoring/alertmanager/secrets/` (see `monitoring/alertmanager/secrets/README.md`).
- Alertmanager runtime rendered config under `monitoring/alertmanager/runtime/` (generated locally by render flow; do not commit).
- For notification gateway secret-file mounts, ensure required token files exist locally with least-privilege permissions.

**Never** bake secrets into images, build args, compose files committed to Git, or CI logs.

## 3. GHCR Authentication (Least Privilege)
- Use a GitHub credential with minimum scope needed to pull packages (`read:packages`) on the target host.
- Authenticate without exposing credentials in shell history/logs where possible:
  - Preferred: provide token via stdin to `docker login ghcr.io -u <github-username> --password-stdin`.
- Do not store long-lived credentials in repo files. Use host-managed secret storage.

## 4. Image & Tag Strategy
- IOAP-owned image: `ghcr.io/<github-owner>/ioap-notification-gateway`
- Preferred deployment tag: immutable SHA tag (`sha-<full-git-sha>`), published by CI on push to `main`/`master`.
- `latest` may exist for convenience but must not be the only deployment reference.
- Upstream images remain pinned in `docker-compose.yml` (do not use floating tags).

## 5. Deployment Procedure (Owner-Executed, When Authorized)
1. Obtain approved release commit/SHA and confirm CI passed.
2. On target host, place repository/config files needed for compose (no secrets committed).
3. Create/populate local `.env` and required secret/runtime files (owner-managed).
4. Authenticate to GHCR (read-only pull credential).
5. Set image reference to immutable tag (preferred: deploy override file or environment-specific compose override; do not hardcode secrets).
6. Pull image(s):
   - `docker compose pull notification-gateway` (after image reference is set)
   - `docker compose pull` for upstream services as needed.
7. Start/update stack:
   - `docker compose up -d` (owner-approved deployment window only).
8. Verify health:
   - `docker compose ps`
   - `docker inspect --format '{{json .State.Health}}' <container>` (or equivalent)
   - Check Prometheus/Grafana/Alertmanager/Gateway health endpoints locally.
9. Verify logs (no secret values):
   - `docker compose logs --tail=200 notification-gateway`

## 6. Rollback
- Keep previous known-good immutable SHA tag recorded.
- Roll back by changing image tag back to previous SHA and running `docker compose up -d notification-gateway` (owner-approved).
- Do not delete volumes during rollback.
- If config change caused issue, restore previous config from backup/approved revision and re-render runtime config as needed.

## 7. Backup / Recovery Dependency
- Before deployment changes, ensure a recent valid config-first backup exists and has passed verify (see `docs/runbooks/backup-recovery.md`).
- Backup is config-first only; Docker volumes are out of scope.

## 8. Current Blockers (Stage 5)
- Repository has no Git commits and no remote configured; GitHub Actions/GHCR publish cannot be triggered without owner-authorized commit/push/remote setup.
- Local Docker daemon access is not available in this environment (permission denied on Docker socket); local image build/inspect/smoke test could not be executed here.
- GHCR namespace/authentication not verifiable from this environment without remote/credentials.

## 9. Safety Notes
- No `docker compose down -v`, no volume deletion, no prune.
- Do not restart/recreate running monitoring services during audit/prep.
- Do not expose secrets in docs, logs, or CI.
