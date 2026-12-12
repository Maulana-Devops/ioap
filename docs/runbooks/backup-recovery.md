# IOAP Backup & Recovery (Day 6) — Config-First

## Purpose

This runbook defines the minimal **config-first** backup for IOAP (Functional MVP). It backs up source/configuration needed to reconstruct the project, not runtime state.

## Scope (config-first, allowlist)

Included (explicit allowlist):
- `README.md`, `.env.example`, `.gitignore`
- `docker-compose.yml`, `docker-compose.stage4b-mock.yml`
- `.github/workflows/`
- `automation/ansible/` (playbooks, roles, inventory, config, docs)
- `automation/scripts/` (if present)
- `docs/`
- `monitoring/prometheus/`
- `monitoring/grafana/provisioning/` and `monitoring/grafana/dashboards/`
- `monitoring/alertmanager/alertmanager.yml.tmpl`
- `monitoring/alertmanager/render_config.py`
- `monitoring/alertmanager/secrets/README.md` (README only)
- `notification-gateway/app/`, `notification-gateway/tests/`, `Dockerfile`, `.dockerignore`, `pyproject.toml`, `requirements.txt`
- `backup/config/` (if present), `backup/scripts/`, `backup/README.md` (if present)
- `tests/`

## Required files (minimum for a valid backup)

Backup creation fails before finalization if any required file is missing. The archive/verify step also rejects archives missing required files.

Required minimum (based on implemented IOAP components):
- `README.md`, `.env.example`, `.gitignore`, `docker-compose.yml`
- `.github/workflows/ci.yml`
- `monitoring/prometheus/prometheus.yml`, `monitoring/prometheus/rules/node-alerts.yml`
- `monitoring/alertmanager/alertmanager.yml.tmpl`, `monitoring/alertmanager/render_config.py`, `monitoring/alertmanager/secrets/README.md`
- `monitoring/grafana/provisioning/datasources/prometheus.yml`, `monitoring/grafana/provisioning/dashboards/dashboards.yml`, `monitoring/grafana/dashboards/ioap-node-overview.json`
- `notification-gateway/app/main.py`, `notification-gateway/Dockerfile`, `notification-gateway/pyproject.toml`, `notification-gateway/requirements.txt`
- `automation/ansible/ansible.cfg`, `automation/ansible/inventories/local/hosts.yml`, `automation/ansible/playbooks/site.yml`, `automation/ansible/playbooks/baseline-audit.yml`, `automation/ansible/roles/system_baseline/defaults/main.yml`, `automation/ansible/roles/system_baseline/tasks/main.yml`
- `backup/scripts/ioap_backup.py`
- `docs/runbooks/backup-recovery.md`

Optional paths (included when present, not required): `automation/scripts/`, `backup/config/`, `backup/README.md`, other allowlisted docs/tests/source files.

## Exclusions (always win)

- `.env` and `.env.*` (except `.env.example`)
- `monitoring/alertmanager/secrets/*` (except `README.md`)
- `monitoring/alertmanager/runtime/`
- `automation/runtime/` (runtime state)
- `backup/artifacts/`
- `.git/`
- `.pytest_cache/`, `.ruff_cache/`, `__pycache__/`, `*.pyc`
- `*.log`, `*.tmp`, `*.temp`, `*.swp`, `*~`
- Docker named volumes / runtime container data

Symlinks inside backup scope are **rejected** (fail-closed).

## Limitations

- **Config-first only.** Does **not** back up Docker named volumes (`ioap_prometheus_data`, `ioap_grafana_data`, `ioap_alertmanager_data`).
- Does **not** back up runtime state (Prometheus TSDB, Grafana DB state, Alertmanager runtime state, in-memory gateway state, `automation/runtime/`).
- Does **not** back up secrets. Secret values must be stored/recovered separately using approved secure procedures.
- Not an off-site/disaster-recovery backup by itself. Copy artifacts to secure off-host storage per owner policy.

## Commands

Run from repository root (or pass `--repo-root`):

```bash
python3 backup/scripts/ioap_backup.py create
python3 backup/scripts/ioap_backup.py list
python3 backup/scripts/ioap_backup.py verify --archive backup/artifacts/<archive>.tar.gz
```

Options:
- `--repo-root <path>`: explicit repo root (useful for tests/automation).
- `--output-dir <path>`: artifacts directory (default: `<repo>/backup/artifacts`).
- `create --retention N`: keep N valid backup sets (default 7).
- `create --retention-dry-run`: show retention decisions without deleting.
- `verify --keep-temp`: keep extracted temp dir for local debugging.

## Archive / manifest / integrity

- Archive: `ioap-config-<UTC_TIMESTAMP>-<SHORT_ID>.tar.gz`
- Checksum: `<archive>.tar.gz.sha256` (SHA-256)
- Completion marker: `<archive>.tar.gz.ok` (written atomically last)
- Manifest: `manifest.json` inside archive (`ioap.backup.manifest.v1`) with deterministic file list + per-file SHA-256/size.

A backup set is valid only when archive + checksum + marker exist and match.

## Retention

- Default: keep last **7 valid** backup sets.
- Runs only after a new backup is created and validated.
- Deletes only IOAP backup sets matching the strict name pattern inside `backup/artifacts/`.
- Never deletes non-IOAP files and never auto-deletes orphan/invalid files.
- Does not delete old backups if the new backup fails.

## Restore verification (safe)

`verify` performs:
1. Archive name/pair validation.
2. SHA-256 checksum verification **before** extraction.
3. Safe member inspection before extraction (rejects non-canonical names like `./foo`, empty/ambiguous paths, traversal/absolute paths, backslashes, links/devices/FIFOs, directories, and unknown/non-regular types).
4. Extraction only to a unique `/tmp/ioap-restore-verify-*` directory (0700).
5. Manifest schema/size/hash verification and extra-file detection.
6. Sensitive/runtime path checks.
7. Required-file coverage check (archive must contain minimum required IOAP config files).
8. Temp directory cleanup (unless `--keep-temp`).

**No production restore.** It never extracts into the repository and never restores Docker volumes.

## Operator notes

- Do not copy `.env` or `monitoring/alertmanager/secrets/*` into backup artifacts.
- Keep `backup/artifacts/` protected; treat any accidental sensitive copy as an incident.
- After restore verification to a new environment, regenerate local secrets/runtime config (`.env`, Alertmanager secrets, rendered runtime config) using approved local procedures.
- For Docker state recovery, recreate services from config and accept MVP data-loss boundaries unless a separate approved volume backup procedure exists.
