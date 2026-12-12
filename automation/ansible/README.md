# IOAP Ansible (Day 5) — Operational README

## Purpose and scope

This directory contains the **minimal Ansible baseline** for IOAP (Functional MVP).

Current scope (implemented):
- Localhost-only Ansible scaffold and configuration.
- Local inventory for the control machine (Debian 13 WSL2 development environment).
- `system_baseline` role that manages only the IOAP-owned runtime directory.
- `site.yml` entrypoint to apply the `system_baseline` role.
- `baseline-audit.yml` read-only audit playbook.

Current scope is intentionally limited. This is **not** production-ready remote automation.

## Boundaries (safety)

- **Localhost only.** No remote SSH targets.
- **No privilege escalation** (`become: false`).
- **No secrets in Git.** Do not store tokens/passwords/private keys in inventory, vars, or playbooks. Do not read or print `.env`/secret files.
- **Runtime target only:** `automation/runtime/` (role default: `{{ playbook_dir }}/../../runtime`).
- The `system_baseline` role only ensures the runtime directory exists with mode `0700` (creates if missing; does not create missing parent directories; does not follow symlinks; does not delete or modify directory contents).
- **Out of scope:** Docker/Compose, monitoring services, Notification Gateway, package/service/firewall/network/kernel/user management, and any resource outside the role scope.

## Directory structure

```text
automation/ansible/
├── ansible.cfg
├── README.md
├── inventories/
│   └── local/
│       └── hosts.yml
├── group_vars/
│   └── all.yml
├── playbooks/
│   ├── site.yml
│   └── baseline-audit.yml
└── roles/
    └── system_baseline/
        ├── defaults/main.yml
        └── tasks/main.yml
```

## Configuration

### `ansible.cfg`
- Default inventory: `./inventories/local/hosts.yml`
- Roles path: `./roles`
- Local Python interpreter discovery: `interpreter_python = auto_silent`
- `retry_files_enabled = False`

`ansible.cfg` uses relative paths. Run Ansible commands from `automation/ansible/`.

### Inventory (`inventories/local/hosts.yml`)
- Defines `local` group with `localhost`.
- Uses `ansible_connection: local` (no SSH).
- No remote hosts, no credentials.

## Playbooks

### `playbooks/site.yml` (operational entrypoint)
- Purpose: apply the `system_baseline` role on localhost.
- Target: `localhost` only.
- `become: false`, `gather_facts: false`.
- Current effect (role scope): ensures `automation/runtime/` exists as a directory with mode `0700` (safe/idempotent checks included).

### `playbooks/baseline-audit.yml` (read-only audit)
- Purpose: collect and display non-sensitive local baseline facts.
- Target: `localhost` only.
- `become: false`, `gather_facts: true`.
- Read-only: uses `assert`/`debug` only; does not change system configuration, packages, services, Docker, or repository files.
- Output includes distribution/version, kernel, architecture, vCPU count, total RAM (MB), and Ansible Python interpreter.

## Working directory

Run commands from:

```bash
cd ~/projects/ioap/automation/ansible
```

## Validation commands (safe, non-mutating)

```bash
ansible --version
ansible-inventory --list --yaml
ansible-playbook --syntax-check playbooks/site.yml
ansible-playbook --syntax-check playbooks/baseline-audit.yml
ansible-playbook --list-tasks playbooks/site.yml
ansible-playbook --list-tasks playbooks/baseline-audit.yml
ansible-playbook --check --diff playbooks/site.yml
ansible-playbook --check --diff playbooks/baseline-audit.yml
```

Notes:
- `--check --diff` for `site.yml` is a dry-run preview. The role's final verification assert is skipped in check mode by design (check mode does not create the directory).
- Do not treat check mode as a substitute for a real idempotent run when applying changes.

## Run baseline audit (read-only)

```bash
cd ~/projects/ioap/automation/ansible
ansible-playbook playbooks/baseline-audit.yml
```

Expected: `failed=0`, `unreachable=0`, `changed=0`.

## Run site playbook (applies runtime baseline)

**Warning:** this is a state-changing operation within the approved role scope. It may create `automation/runtime/` (or correct its mode to `0700`) on localhost. It does not manage Docker/services/packages/users and does not delete runtime contents.

Recommended sequence:

```bash
cd ~/projects/ioap/automation/ansible
ansible-playbook --syntax-check playbooks/site.yml
ansible-playbook --check --diff playbooks/site.yml
ansible-playbook playbooks/site.yml
```

## Idempotency expectation

- First real run (when `automation/runtime/` is missing): may report `changed=1` for the directory task.
- Second real run: should report `changed=0` with no failures.
- If the directory already exists with correct settings, the first real run may also report `changed=0`.

## Security boundaries (operational)

- Localhost inventory only; no remote SSH targets.
- No privilege escalation.
- No secrets/credentials in repository files; do not expose `.env` or secret material.
- Manage only the IOAP runtime directory target (`automation/runtime/`).
- Do not use Ansible to modify Docker/Compose, monitoring stack, Notification Gateway, or unrelated system resources.
- Review changes with `--check --diff` before applying.

## Functional MVP limitations

- No remote server automation (no managed CentOS/remote host onboarding).
- No Ansible Vault/secret workflow defined in this MVP scaffold.
- No `ansible-lint` gate configured in this stage.
- No service/package/user/network/firewall automation.
- This baseline supports IOAP Day 5 operational readiness for localhost only; expand scope only with explicit owner review.
