# IOAP — Infrastructure Operations & Automation Platform

## 1. Project overview

**IOAP (Infrastructure Operations & Automation Platform)** is a modular platform for monitoring, operating, and automating Linux infrastructure. It is designed to be practical for small IT teams, schools, communities, and small organizations that need reliable operations without the complexity of large-scale platforms.

This repository contains a **functional MVP** targeted for completion in **7 days** with an allocation of **6–8 hours per day**. IOAP is still an MVP (not production-ready) and is being validated incrementally.

## 2. Problem statement

Small teams often manage Linux servers with fragmented tools and ad-hoc scripts. Common pain points include:

- Limited visibility into system health and service status.
- Alerting that is noisy, inconsistent, or hard to route to the right channel.
- Manual, error-prone operational tasks (provisioning, patching, routine checks).
- No consistent, auditable automation and backup workflow.
- Tooling that is too heavy (e.g., Kubernetes-centric stacks) for small environments.

IOAP aims to provide a lightweight, modular baseline that covers the essentials: monitoring, alerting, notification delivery, and automation.

## 3. MVP objectives

- Establish a clean, modular repository structure for the platform.
- Provide a runnable foundation for monitoring and alerting components (Prometheus, Grafana, Alertmanager, Node Exporter) via Docker Compose.
- Implement a minimal **Notification Gateway** that receives alerts (from Alertmanager) and delivers them to supported channels.
- Support at least **Telegram** and **one additional channel** for notifications (MVP scope).
- Provide basic Ansible automation and operational scripts for managed Linux hosts.
- Provide basic backup scripts/configuration templates.
- Set up CI to validate configuration and code quality early.

**Out of scope for MVP:** Kubernetes, multi-cluster orchestration, advanced RBAC/multi-tenancy, and complex HA setups.

## 4. Architecture overview

IOAP is intentionally modular. Each capability lives in its own directory and can evolve independently.

### Planned notification flow

```text
Prometheus → Alertmanager → IOAP Notification Gateway → Platform Adapters
```

- **Prometheus**: collects metrics and evaluates alert rules.
- **Alertmanager**: handles grouping, routing, inhibition, and silencing.
- **IOAP Notification Gateway**: formats messages, performs delivery attempts, applies retry policy, and records delivery logs.
- **Platform Adapters**: channel-specific integrations (Telegram + one additional channel in MVP).

### CI/CD separation (principle)

Two responsibilities are kept separate:

1. **IOAP Platform Pipeline**: validates, tests, builds, and (later) deploys IOAP application components.
2. **Managed Infrastructure Automation**: validates and executes Ansible against managed Linux hosts.

Application deployment and infrastructure changes must not be mixed in the same pipeline/workflow.

## 5. Technology stack

- **OS (development):** Debian 13 (WSL2)
- **Target managed infrastructure:** CentOS (version to be determined)
- **Container:** Docker Engine + Docker Compose
- **Monitoring:** Prometheus, Grafana, Node Exporter
- **Alerting:** Alertmanager
- **Notification:** Python Notification Gateway
- **Automation:** Ansible
- **Scripting:** Bash and Python
- **CI/CD:** GitHub Actions
- **Development assistant:** OpenCode

## 6. Repository structure

```text
ioap/
├── .github/
│   └── workflows/
│       └── ci.yml                 # IOAP platform CI (validation/tests)
├── monitoring/
│   ├── prometheus/                # Prometheus config (planned)
│   ├── alertmanager/              # Alertmanager config (planned)
│   └── grafana/                   # Grafana provisioning/dashboards (planned)
├── notification-gateway/
│   ├── app/                       # Gateway application code
│   ├── tests/                     # Gateway tests
│   └── requirements.txt           # Python dependencies
├── automation/
│   ├── ansible/                   # Localhost Ansible scaffold (inventory, playbooks, system_baseline role)
│   └── scripts/                   # Operational helper scripts (planned)
├── backup/
│   ├── scripts/                   # Backup/restore scripts
│   └── config/                    # Backup configuration templates
├── tests/                         # Repository-level tests
├── docs/                          # Documentation
├── docker-compose.yml             # Compose foundation (services added incrementally)
├── .env.example                   # Example environment configuration (no secrets)
├── .gitignore
└── README.md
```

## 7. Development setup

### Prerequisites

- Linux environment (development target: Debian 13 WSL2)
- Git
- Python 3.11+ (for the notification gateway and CI parity)
- Docker Engine + Docker Compose (for running the stack when services are added)

### Local setup (foundation)

1. Clone the repository (when published) and enter the directory.
2. Create a local environment file from the example:
   ```bash
   cp .env.example .env
   ```
3. Fill in local-only values in `.env` (never commit secrets).
4. (Optional) Create a Python virtual environment for the notification gateway:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r notification-gateway/requirements.txt
   ```

### Configuration & secrets

- `.env.example` contains **placeholders only**.
- Real credentials/tokens must be stored locally in `.env` (ignored by Git) or injected via a secret manager/CI secrets when applicable.
- Do not hardcode secrets in source files or workflows.

## 8. Current development status

> **Status summary:** IOAP is a **Functional MVP (not production-ready)**. Core components, validation workflows, and operational runbooks are in place, but end-to-end integration/demo and real deployment verification are still pending.

**Day 1 — Repository foundation (complete):**

- [x] Initial repository structure created
- [x] Base documentation (`README.md`)
- [x] `.gitignore` and `.env.example` (no secrets)
- [x] Minimal valid `docker-compose.yml` (no services yet)
- [x] Minimal notification-gateway Python dependencies baseline
- [x] Basic GitHub Actions CI baseline
- [x] Local Git repository initialized (initial local commit created)

**Day 2 — Monitoring base (implemented, runtime verification pending in this environment):**

- [x] Prometheus config (`monitoring/prometheus/prometheus.yml`)
- [x] Grafana provisioning (Prometheus datasource + dashboard provider)
- [x] Initial Grafana dashboard (CPU, memory, filesystem, network)
- [x] Docker Compose monitoring services (Prometheus, Grafana, Node Exporter) with pinned images, localhost-only binds, named volumes, healthchecks
- [x] `.env.example` updated with monitoring placeholders (no secrets)
- [ ] Container runtime verification (blocked in this session: Docker daemon socket not accessible to current user; no sudo/password; no system config changes made)

**Day 3 — Alertmanager + Telegram (Phase 1 static config implemented, runtime not executed):**

- [x] Prometheus alert rules (`monitoring/prometheus/rules/node-alerts.yml`) for NodeExporterDown, HighCpuUsage, HighMemoryUsage, LowDiskSpace
- [x] Alertmanager template (`monitoring/alertmanager/alertmanager.yml.tmpl`) + safe render script (`monitoring/alertmanager/render_config.py`)
- [x] Docker Compose Alertmanager service (pinned image, localhost bind, named volume, healthcheck)
- [x] Prometheus Alertmanager integration (`alerting` + `rule_files`) with Day 2 scrape jobs unchanged
- [x] Secret handling pattern documented (`monitoring/alertmanager/secrets/README.md`), `.env.example` updated, `.gitignore` updated
- [ ] Runtime deployment/testing (alertmanager up, Prometheus reload/recreate, Telegram delivery test) — pending owner approval

**Day 4 — Notification gateway (implemented, local validation completed):**

- [x] Notification gateway service (FastAPI webhook intake) with Telegram and generic webhook adapters
- [x] Normalization, auth, idempotency, retry/redaction handling, and tests
- [x] Mock integration-test tooling for local validation (`tests/mock-servers/`)
- [x] Local automated tests passed in project validation runs (not a claim of GitHub Actions execution)

**Day 5 — Ansible baseline (localhost MVP, implemented):**

- [x] Ansible scaffold: `automation/ansible/ansible.cfg`, local inventory, and group vars
- [x] `system_baseline` role (manages only `automation/runtime/` with safe checks, mode `0700`)
- [x] `playbooks/site.yml` (entrypoint applying `system_baseline` on localhost)
- [x] `playbooks/baseline-audit.yml` (read-only baseline audit)
- [x] Operational usage documented in `automation/ansible/README.md`

**Day 6 — CI, backup, and deployment prep (implemented/prepared):**

- [x] Backup script available: `backup/scripts/ioap_backup.py` (config-first backup) with integrity and backup verification tests completed
- [x] Backup/restore runbook available (`docs/runbooks/backup-recovery.md`)
- [x] CI workflow includes validation, automated tests, lint, Docker Compose config validation, Ansible syntax check, and Docker image build
- [x] GHCR publishing workflow is prepared in CI (push to `main/master`) but **not yet verified via GitHub Actions**
- [x] Deployment preparation runbook available (`docs/runbooks/deployment-ghcr.md`)
- [ ] Server deployment not performed
- [ ] End-to-end runtime demonstration on deployed environment not performed

**Current limits:** Ansible is limited to localhost MVP (no remote SSH targets, no privilege escalation, no service/package/Docker automation). GHCR publishing and deployment are prepared/documented only, not execution-verified. IOAP remains a Functional MVP and is not production-ready.

**Not implemented yet:** remote/managed-host Ansible automation, server deployment execution, and final end-to-end integration/demo (Day 7).

## 9. 7-day development roadmap

| Day | Focus | Key deliverables | Status |
|-----|-------|------------------|--------|
| 1 | Foundation | Repo structure, docs, env example, CI baseline, minimal compose | Complete |
| 2 | Monitoring base | Prometheus + Node Exporter compose services and base config | Implemented (runtime verification pending) |
| 3 | Visualization & alerting | Grafana provisioning/dashboards; Alertmanager base routing | Implemented (runtime test pending) |
| 4 | Notification gateway | Minimal gateway service (webhook intake), Telegram adapter, logging | Implemented |
| 5 | Second channel & resilience | Add 2nd notification channel, retry policy, basic delivery tests | Implemented (localhost MVP scope) |
| 6 | Automation & backup | Ansible starter baseline; backup script + runbook; CI/build/deploy prep | Implemented/prepared |
| 7 | Integration & hardening | End-to-end validation, docs polish, CI improvements, MVP demo checklist | Pending (final integration and end-to-end demo) |

> The roadmap is a plan; details may be adjusted based on validation results and constraints discovered during implementation.

## License

This project is licensed under the MIT License. See the [LICENSE](./LICENSE) file for details.
