# IOAP — Infrastructure Operations & Automation Platform

IOAP (Infrastructure Operations & Automation Platform) is a modular Functional MVP / portfolio project for monitoring, alerting, notification delivery, baseline automation, and config-first backup for small Linux environments.

## Project Status

**Functional MVP / Portfolio Project — Not Production Ready.**

- Core monitoring, alerting, and notification-gateway components are implemented in this repository.
- Isolated mock end-to-end (E2E) evidence exists for the main alert-notification flow (see [Testing Evidence](#testing-evidence)).
- This project is **not** production-ready: there is no production cutover, no real external provider verification, and operational/security hardening gaps remain.

## Project Overview

### Problem

Small teams often manage Linux servers with fragmented tools and manual workflows. Common issues include limited observability, inconsistent alert routing, manual operations, and weak backup/validation discipline.

### MVP objective

Provide a lightweight, modular baseline that covers:

- Monitoring and alerting (Prometheus, Grafana, Alertmanager, Node Exporter)
- Notification gateway (Telegram + generic webhook adapters)
- Localhost Ansible baseline automation
- Config-first backup script and runbook
- CI workflow for validation checks

### Out of scope (MVP)

Kubernetes/multi-cluster orchestration, complex HA, multi-tenancy/advanced RBAC, full remote production automation, and production deployment/cutover.

## Architecture

```text
Prometheus -> Alertmanager -> IOAP Notification Gateway -> Channel Adapters (Telegram / Generic Webhook)
```

- **Prometheus**: scrapes metrics and evaluates alert rules.
- **Alertmanager**: groups/routes alerts and can send webhook events to the gateway.
- **Notification Gateway**: validates/authenticates webhook requests, normalizes events, applies idempotency + TTL, retries transient failures, and dispatches to adapters.
- **Adapters**: Telegram and generic webhook.

> Evidence note: current E2E evidence is from **isolated environments using mock adapters**. It does not represent deployed-environment E2E or production cutover.

## Features and Modules

| Module | Implemented (repository) | Tested / Evidence | Not Verified / Limitations |
| --- | --- | --- | --- |
| Infrastructure Monitoring | Prometheus config + alert rules, Alertmanager template/render flow, Grafana provisioning + dashboard, Node Exporter, Docker Compose stack definition | Docker Compose config validation in CI workflow; Stage 8B isolated preflight/static wiring checks | Runtime production monitoring; live production scrape/alert evidence |
| Alerting | Prometheus rules and Alertmanager routing/template wiring to gateway | Stage 8B isolated mock E2E: Alertmanager -> Gateway firing/resolved flow verified | Production cutover/routing on live environment; real provider delivery |
| Notification Gateway | FastAPI webhook endpoint, auth, normalization, idempotency + TTL, retry/backoff, Telegram adapter, generic webhook adapter, logging/redaction controls | Unit tests in repository; Stage 8B isolated mock E2E: 40 cases, 32 PASS, 0 FAIL, 5 BLOCKED, 3 NOT TESTED; Gate 2A TTL PASS; Gate 2B timeout PASS; Gate 2C C1 network_error PASS | In-flight duplicate E2E; auth-misconfiguration 503 E2E; runtime log/redaction verification (blocked); real external providers |
| Grafana Dashboard | Prometheus datasource provisioning and node overview dashboard JSON | Config/provisioning files present (config-level evidence) | Runtime dashboard visual/load verification in a running environment |
| Infrastructure Automation | Ansible localhost baseline (`ansible.cfg`, local inventory, `site.yml`, `baseline-audit.yml`, `system_baseline` role, README) | Ansible syntax-check in CI workflow | Remote managed-host automation and production operations (out of MVP scope) |
| Backup and Recovery | Config-first backup script, backup tests, backup/restore runbook | Backup pytest included in CI workflow; script/tests present | Actual restore drill evidence on a clean target; off-host backup execution evidence |
| CI/CD | GitHub Actions workflow for tests/lint/compileall/Compose config/Ansible syntax-check/image build; GHCR publish job is gated/prepared | Workflow definition present in repository | Public GitHub Actions run evidence, GHCR publish execution, and deployment execution not verified |

## Repository Structure

```text
ioap/
├── .github/workflows/ci.yml        # CI validation/build workflow (GHCR publish job prepared/gated)
├── automation/
│   ├── ansible/                    # Localhost Ansible baseline
│   └── scripts/                    # Reserved (empty)
├── backup/
│   ├── scripts/                    # Config-first backup script
│   └── config/                     # Reserved (empty)
├── docs/
│   ├── assets/screenshots/         # Visual evidence snapshots (documentation snapshots)
│   ├── reports/                    # Development/stage reports
│   └── runbooks/                   # Backup/deployment runbooks
├── monitoring/
│   ├── alertmanager/               # Alertmanager template/render script/secrets README
│   ├── grafana/                    # Provisioning and dashboard JSON
│   └── prometheus/                 # Prometheus config and alert rules
├── notification-gateway/           # FastAPI gateway app, tests, Dockerfile, deps
├── tests/                          # Repository-level tests (including mock servers)
├── docker-compose.yml              # Monitoring + gateway stack definition (MVP)
├── docker-compose.stage4b-mock.yml # Mock/test override
├── .env.example                    # Placeholder environment template (no secrets)
├── .gitignore
├── LICENSE
└── README.md
```

## Installation and Configuration

### Prerequisites

- Linux environment (development used: Debian/WSL2)
- Python 3.11+
- Docker Engine + Docker Compose (for running the stack)

### Local setup

```bash
git clone https://github.com/Maulana-Devops/ioap
cd ioap
cp .env.example .env
python3 -m venv .venv
source .venv/bin/activate
pip install -r notification-gateway/requirements.txt
```

### Configuration and secrets

- `.env.example` contains placeholders/names only.
- Store real values in a local `.env` or an approved secret manager/CI secrets mechanism.
- Do not commit `.env`, tokens, passwords, private keys, or runtime secrets.
- Alertmanager/gateway secret handling uses secret files/mounts as documented in the project.

## Verification / Demo (Safe)

> Non-production verification only. Do not run production deployment/cutover actions without explicit approval.

```bash
# Gateway tests
cd notification-gateway
python -m pytest -q

# Backup tests (from repository root)
cd ..
python -m pytest -q tests/test_backup_ioap.py

# Lint / syntax (if tools are installed)
python -m ruff check --config notification-gateway/pyproject.toml \
  notification-gateway/app notification-gateway/tests backup/scripts/ioap_backup.py tests/test_backup_ioap.py
python -m compileall -q notification-gateway/app notification-gateway/tests backup/scripts tests/test_backup_ioap.py

# Compose config validation (requires Docker Compose)
# Set required placeholder values locally as needed; do not print secrets.
docker compose -f docker-compose.yml config -q
docker compose -f docker-compose.yml -f docker-compose.stage4b-mock.yml config -q
```

For an end-to-end demo, use an isolated mock environment only. The available E2E evidence in this project is isolated/mock-based and is not a deployed production demo.

## Testing Evidence

Summary of available evidence (not rerun by this README update):

- **Stage 8B isolated mock E2E:** 40 test cases total — 32 PASS, 0 FAIL, 5 BLOCKED, 3 NOT TESTED. Closure decision: **Functional MVP GO**; **Production Readiness NO-GO**.
- **Gate 2A (TTL expiry, isolated mock):** PASS. Identical event re-sent after TTL expiry was delivered again (expiry observed after 901 seconds; in-memory idempotency).
- **Gate 2B (timeout delivery, isolated mock):** PASS. Gateway returned HTTP 502 for mixed channel result; webhook channel timed out (`error_class=timeout`, `retryable=true`, `attempts=2`, `http_status=null`); Telegram succeeded.
- **Gate 2C C1 (network/transport error, isolated mock):** FUNCTIONAL PASS (C1 scope only). Connection-refused scenario produced `error_class=network_error`, `retryable=true`, `attempts=2`, `http_status=null`; Telegram succeeded; webhook mock received no HTTP request.

Public validation summary: [Day 7 Functional MVP Validation](docs/reports/day7-functional-mvp-validation.md).

Detailed development/stage reports available in this repository are in `docs/reports/` (Day 1–Day 4 and Day 7). Gate 2A/2B/2C and final acceptance audit artifacts were used as source evidence for the Day 7 public summary but are not published as raw internal audit artifacts in this repository.

## Visual Evidence

The following images are documentation snapshots derived from the isolated test evidence summarized in the [Day 7 Functional MVP Validation](docs/reports/day7-functional-mvp-validation.md) report. They are not UI/runtime screenshots.

### Stage 8B — Isolated Mock E2E Closure Summary

![Stage 8B E2E Summary](docs/assets/screenshots/stage8b-e2e-summary.png)

*Caption:* Stage 8B isolated mock E2E closure summary showing **32 PASS / 0 FAIL / 5 BLOCKED / 3 NOT TESTED** (40 total), with decision **Functional MVP: GO** and **Production Readiness: NO-GO**.
Isolated mock E2E evidence (documentation snapshot), not production/runtime UI.

### Gate 2A — TTL Expiry (900s) Verification

![Gate 2A TTL Verification](docs/assets/screenshots/gate-02a-ttl.png)

*Caption:* Gate 2A TTL expiry verification (PASS): identical event was delivered again after TTL expiry (observed after 901 seconds), with no restart and no production change.
Isolated mock E2E evidence (documentation snapshot), not production/runtime UI.

### Gate 2B — Timeout Handling Verification

![Gate 2B Timeout Verification](docs/assets/screenshots/gate-02b-timeout.png)

*Caption:* Gate 2B timeout delivery verification (PASS): gateway returned HTTP 502 for mixed result; webhook timed out (`error_class=timeout`, `retryable=true`, `attempts=2`, `http_status=null`) while Telegram succeeded.
Isolated mock E2E evidence (documentation snapshot), not production/runtime UI.

### Gate 2C C1 — Network/Transport Error Verification

![Gate 2C Network Error Verification](docs/assets/screenshots/gate-02c-network-error.png)

*Caption:* Gate 2C C1 connection-refused/network error verification (FUNCTIONAL PASS): gateway returned HTTP 502 with `delivered=false`; webhook classified as `network_error` (`retryable=true`, `attempts=2`, `http_status=null`) while Telegram succeeded.
Isolated mock E2E evidence (documentation snapshot), not production/runtime UI.

## Known Limitations

- Not production-ready; no production cutover.
- E2E evidence is isolated/mock only; real Telegram/generic webhook provider delivery is not verified.
- Idempotency is in-memory/single-process (restart/TTL/multi-replica risks remain for production).
- Runtime log/redaction verification is blocked (no runtime log access evidence).
- In-flight duplicate E2E and auth-misconfiguration 503 E2E are not verified.
- GHCR publish and deployment execution are not verified.
- Actual restore drill evidence is not verified.
- Ansible scope is localhost baseline only.

## Security Notes

- Do not commit `.env`, tokens, passwords, private keys, or runtime secrets.
- Use `.env.example` as a template only.
- Webhook authentication uses configured secret/token files or environment-backed configuration patterns.
- Logging includes redaction/sanitization controls, but runtime log redaction has not been independently verified.
- Treat backup artifacts as sensitive until their contents are verified.

## Roadmap / Development History

| Day | Focus | Outcome | Notes |
| --- | --- | --- | --- |
| 1 | Repository foundation | Complete | Repo structure, base docs, env template, initial CI baseline |
| 2 | Monitoring base | Implemented | Prometheus/Grafana/Node Exporter config + compose; runtime verification may be environment-dependent |
| 3 | Alerting base | Implemented | Prometheus rules + Alertmanager template/render wiring; runtime delivery tests were controlled/pending |
| 4 | Notification gateway | Implemented | FastAPI gateway, Telegram + generic webhook adapters, normalization/auth/idempotency/retry, tests and mock integration tooling |
| 5 | Ansible baseline | Implemented (localhost MVP) | Local inventory/playbooks/role; no remote SSH or privilege escalation |
| 6 | Backup + CI/deploy prep | Implemented/prepared | Backup script/tests/runbook, CI validation/build workflow, GHCR publish job prepared but not execution-verified |
| 7 | Integration hardening / portfolio packaging | Partially evidenced | Isolated mock E2E evidence exists (Stage 8B, Gate 2A/2B/2C); deployed-environment demo and production readiness remain open |

## License

This project is licensed under the MIT License. See the [LICENSE](./LICENSE) file for details.
