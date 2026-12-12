from __future__ import annotations

# Import script as module by path
import importlib.util
import io
import json
import sys
import tarfile
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "backup" / "scripts" / "ioap_backup.py"
spec = importlib.util.spec_from_file_location("ioap_backup", SCRIPT)
mod = importlib.util.module_from_spec(spec)
assert spec and spec.loader
sys.modules[spec.name] = mod
spec.loader.exec_module(mod)


def write(p: Path, content: str = "x\n") -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")


def make_fixture_repo(tmp_path: Path) -> Path:
    r = tmp_path / "repo"
    # required markers / allowlisted (kept in sync with mod.REQUIRED_FILES)
    write(r / "README.md", "readme\n")
    write(r / ".env.example", "EXAMPLE=1\n")
    write(r / ".gitignore", ".env\n")
    write(r / "docker-compose.yml", "services: {}\n")
    write(r / "docker-compose.stage4b-mock.yml", "services: {}\n")
    write(r / ".github" / "workflows" / "ci.yml", "name: CI\n")
    write(r / "automation" / "ansible" / "ansible.cfg", "[defaults]\n")
    write(r / "automation" / "ansible" / "inventories" / "local" / "hosts.yml", "all: {}\n")
    write(r / "automation" / "ansible" / "playbooks" / "site.yml", "---\n- hosts: localhost\n")
    write(
        r / "automation" / "ansible" / "playbooks" / "baseline-audit.yml",
        "---\n- hosts: localhost\n",
    )
    write(
        r / "automation" / "ansible" / "roles" / "system_baseline" / "defaults" / "main.yml",
        "---\n",
    )
    write(
        r / "automation" / "ansible" / "roles" / "system_baseline" / "tasks" / "main.yml",
        "---\n",
    )
    write(r / "automation" / "ansible" / "README.md", "ansible\n")
    write(r / "automation" / "scripts" / ".keep", "")
    write(r / "docs" / "runbooks" / "backup-recovery.md", "doc\n")
    write(r / "monitoring" / "prometheus" / "prometheus.yml", "global: {}\n")
    write(r / "monitoring" / "prometheus" / "rules" / "node-alerts.yml", "groups: []\n")
    write(
        r / "monitoring" / "grafana" / "provisioning" / "datasources" / "prometheus.yml",
        "apiVersion: 1\n",
    )
    write(
        r / "monitoring" / "grafana" / "provisioning" / "dashboards" / "dashboards.yml",
        "apiVersion: 1\n",
    )
    write(r / "monitoring" / "grafana" / "dashboards" / "ioap-node-overview.json", "{}\n")
    write(r / "monitoring" / "alertmanager" / "alertmanager.yml.tmpl", "route: {}\n")
    write(r / "monitoring" / "alertmanager" / "render_config.py", "print('x')\n")
    write(r / "monitoring" / "alertmanager" / "secrets" / "README.md", "secrets readme\n")
    write(r / "notification-gateway" / "app" / "main.py", "print('hi')\n")
    write(r / "notification-gateway" / "tests" / "test_x.py", "def test_x(): pass\n")
    write(r / "notification-gateway" / "Dockerfile", "FROM python:3.11-slim\n")
    write(r / "notification-gateway" / ".dockerignore", "__pycache__\n")
    write(r / "notification-gateway" / "pyproject.toml", "[tool.pytest.ini_options]\n")
    write(r / "notification-gateway" / "requirements.txt", "pytest==8.4.2\n")
    write(r / "backup" / "scripts" / "ioap_backup.py", "# placeholder backup script\n")
    write(r / "backup" / "config" / "policy.txt", "policy\n")
    write(r / "tests" / "test_placeholder.py", "def test_ok(): pass\n")
    # denied/sensitive/runtime/cache
    write(r / ".env", "SECRET=1\n")
    write(r / ".env.local", "SECRET=2\n")
    write(r / "monitoring" / "alertmanager" / "secrets" / "telegram_bot_token", "TOKEN\n")
    write(
        r / "monitoring" / "alertmanager" / "runtime" / "alertmanager.yml",
        "SECRET_RENDERED: yes\n",
    )
    write(r / "automation" / "runtime" / "state.txt", "runtime\n")
    write(r / "backup" / "artifacts" / "old.tar.gz", "old\n")
    write(r / "notification-gateway" / "app" / "__pycache__" / "x.pyc", "pyc\n")
    write(r / "tests" / "__pycache__" / "y.pyc", "pyc\n")
    write(r / ".pytest_cache" / "CACHEDIR.TAG", "cache\n")
    write(r / ".ruff_cache" / "CACHEDIR.TAG", "cache\n")
    write(r / "notes.log", "log\n")
    write(r / "tmp.tmp", "tmp\n")
    # outside allowlist but harmless
    write(r / "random" / "note.txt", "nope\n")
    return r


def artifact_names(out: Path):
    return sorted(p.name for p in out.glob("ioap-config-*.tar.gz"))


def make_valid_archive_missing_required(tmp_path: Path, missing_rel: str) -> tuple[Path, Path]:
    repo = make_fixture_repo(tmp_path / "repo2")
    # remove required file
    (repo / missing_rel).unlink()
    # build archive manually from selected files that are still present (bypassing required check)
    out = tmp_path / "out2"
    out.mkdir()
    # collect without required enforcement by monkeypatching
    original = mod._ensure_required_files
    mod._ensure_required_files = lambda entries: None
    try:
        entries = mod.collect_files(repo)
    finally:
        mod._ensure_required_files = original
    manifest = mod._manifest(
        entries,
        archive_name="ioap-config-20260101T000000Z-miss01.tar.gz",
        repo_root=repo,
        created=mod._utc_now(),
    )
    archive = out / manifest["archive_name"]
    mod._build_archive(archive, entries, manifest, repo)
    sha = mod._sha256_archive(archive)
    checksum = out / (archive.name + ".sha256")
    checksum.write_text(f"{sha}  {archive.name}\n", encoding="utf-8")
    return archive, checksum


def test_backup_success_and_checksum_valid(tmp_path: Path):
    repo = make_fixture_repo(tmp_path)
    out = tmp_path / "artifacts"
    res = mod.create_backup(repo, out, retention=7)
    archive = Path(res["archive"])
    checksum = Path(res["checksum"])
    marker = Path(res["marker"])
    assert archive.exists() and checksum.exists() and marker.exists()
    # verify
    v = mod._verify_archive(archive, checksum, extract=True)
    assert v["checksum"] == "ok"
    assert v["manifest"] == "ok"
    # checksum file format
    digest, name = mod._read_checksum_file(checksum)
    assert name == archive.name
    assert digest == mod._sha256_archive(archive)


def test_manifest_matches_archive_and_deterministic(tmp_path: Path):
    repo = make_fixture_repo(tmp_path)
    out = tmp_path / "artifacts"
    res = mod.create_backup(repo, out)
    archive = Path(res["archive"])
    with tarfile.open(archive, "r:gz") as tf:
        names = sorted(m.name for m in tf.getmembers() if m.isreg())
        manifest = json.loads(tf.extractfile("manifest.json").read().decode("utf-8"))
    manifest_paths = ["manifest.json"] + [f["path"] for f in manifest["files"]]
    assert sorted(names) == sorted(manifest_paths)
    assert [f["path"] for f in manifest["files"]] == sorted(f["path"] for f in manifest["files"])


def test_sensitive_cache_outside_allowlist_and_runtime_excluded(tmp_path: Path):
    repo = make_fixture_repo(tmp_path)
    out = tmp_path / "artifacts"
    res = mod.create_backup(repo, out)
    with tarfile.open(res["archive"], "r:gz") as tf:
        names = {m.name for m in tf.getmembers()}
    # excluded sensitive
    assert ".env" not in names
    assert ".env.local" not in names
    assert "monitoring/alertmanager/secrets/telegram_bot_token" not in names
    assert "monitoring/alertmanager/runtime/alertmanager.yml" not in names
    # secret README allowed
    assert "monitoring/alertmanager/secrets/README.md" in names
    # runtime state excluded
    assert "automation/runtime/state.txt" not in names
    # cache/log/tmp excluded
    assert not any("__pycache__" in n for n in names)
    assert not any(n.endswith(".pyc") for n in names)
    assert not any(n.startswith(".pytest_cache/") or n.startswith(".ruff_cache/") for n in names)
    assert "notes.log" not in names
    assert "tmp.tmp" not in names
    # outside allowlist excluded
    assert "random/note.txt" not in names
    # backup artifacts excluded
    assert "backup/artifacts/old.tar.gz" not in names


def test_symlink_in_scope_causes_failure(tmp_path: Path):
    repo = make_fixture_repo(tmp_path)
    # symlink inside allowlisted scope
    target = repo / "docs" / "runbooks" / "backup-recovery.md"
    link = repo / "docs" / "runbooks" / "link.md"
    link.symlink_to(target)
    out = tmp_path / "artifacts"
    with pytest.raises(mod.BackupError):
        mod.create_backup(repo, out)


def test_backup_failure_does_not_create_valid_partial(tmp_path: Path, monkeypatch):
    repo = make_fixture_repo(tmp_path)
    out = tmp_path / "artifacts"

    real = mod._build_archive

    def boom(*a, **k):
        real(*a, **k)
        raise RuntimeError("boom")

    monkeypatch.setattr(mod, "_build_archive", boom)
    with pytest.raises(RuntimeError):
        mod.create_backup(repo, out)
    # no final set
    assert list(out.glob("ioap-config-*.tar.gz")) == []
    assert list(out.glob("ioap-config-*.tar.gz.sha256")) == []
    assert list(out.glob("ioap-config-*.tar.gz.ok")) == []
    assert list(out.glob("*.tmp")) == []
    assert list(out.glob(".staging-*")) == []


def test_checksum_mismatch_detected(tmp_path: Path):
    repo = make_fixture_repo(tmp_path)
    out = tmp_path / "artifacts"
    res = mod.create_backup(repo, out)
    archive = Path(res["archive"])
    checksum = Path(res["checksum"])
    # tamper archive
    data = bytearray(archive.read_bytes())
    data[-10] ^= 0xFF
    archive.write_bytes(bytes(data))
    with pytest.raises(mod.BackupError, match="checksum mismatch"):
        mod._verify_archive(archive, checksum, extract=True)


def test_restore_verification_to_isolated_tmp(tmp_path: Path):
    repo = make_fixture_repo(tmp_path)
    out = tmp_path / "artifacts"
    res = mod.create_backup(repo, out)
    archive = Path(res["archive"])
    checksum = Path(res["checksum"])
    v = mod._verify_archive(archive, checksum, extract=True, keep_temp=False)
    assert v["files_verified"] > 0
    # no kept temp dir returned
    assert v["extracted_to"] is None
    # ensure no extraction in repo
    assert not (repo / "manifest.json").exists()


def test_path_traversal_rejected(tmp_path: Path):
    # craft malicious archive
    bad = tmp_path / "bad.tar.gz"
    with tarfile.open(bad, "w:gz") as tf:
        info = tarfile.TarInfo(name="../evil.txt")
        data = b"evil"
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
        m = b"{}\n"
        mi = tarfile.TarInfo(name="manifest.json")
        mi.size = len(m)
        tf.addfile(mi, io.BytesIO(m))
    sha = mod._sha256_archive(bad)
    (tmp_path / "bad.tar.gz.sha256").write_text(f"{sha}  bad.tar.gz\n", encoding="utf-8")
    # name must match pattern for our verifier?
    # verify expects IOAP name; so test _inspect/_safe directly
    with tarfile.open(bad, "r:gz") as tf:
        with pytest.raises(mod.BackupError):
            mod._inspect_archive_members(tf)


def test_symlink_and_hardlink_archive_members_rejected(tmp_path: Path):
    bad = tmp_path / "ioap-config-20260101T000000Z-abcd12.tar.gz"
    with tarfile.open(bad, "w:gz") as tf:
        # symlink
        info = tarfile.TarInfo(name="link")
        info.type = tarfile.SYMTYPE
        info.linkname = "target"
        tf.addfile(info)
    sha = mod._sha256_archive(bad)
    (tmp_path / (bad.name + ".sha256")).write_text(f"{sha}  {bad.name}\n", encoding="utf-8")
    with pytest.raises(mod.BackupError):
        mod._verify_archive(bad, tmp_path / (bad.name + ".sha256"), extract=True)

    bad2 = tmp_path / "ioap-config-20260101T000001Z-abcd12.tar.gz"
    with tarfile.open(bad2, "w:gz") as tf:
        info = tarfile.TarInfo(name="hard")
        info.type = tarfile.LNKTYPE
        info.linkname = "target"
        tf.addfile(info)
    sha2 = mod._sha256_archive(bad2)
    (tmp_path / (bad2.name + ".sha256")).write_text(f"{sha2}  {bad2.name}\n", encoding="utf-8")
    with pytest.raises(mod.BackupError):
        mod._verify_archive(bad2, tmp_path / (bad2.name + ".sha256"), extract=True)


def test_retention_keeps_7_valid_and_ignores_non_ioap(tmp_path: Path):
    repo = make_fixture_repo(tmp_path)
    out = tmp_path / "artifacts"
    out.mkdir()
    # non-ioap file must not be touched
    foreign = out / "keep-me.txt"
    foreign.write_text("keep\n", encoding="utf-8")
    names = []
    for _i in range(9):
        # create backups; names are unique by timestamp+random id
        res = mod.create_backup(repo, out, retention=7)
        names.append(Path(res["archive"]).name)
    archives = artifact_names(out)
    assert len(archives) == 7
    # newest 7 kept
    assert archives == sorted(names)[-7:]
    assert foreign.exists()
    assert foreign.read_text(encoding="utf-8") == "keep\n"


def test_retention_does_not_delete_orphans_and_orphans_not_valid(tmp_path: Path):
    repo = make_fixture_repo(tmp_path)
    out = tmp_path / "artifacts"
    out.mkdir()
    # create one valid
    res = mod.create_backup(repo, out, retention=7)
    archive = Path(res["archive"])
    # make orphan checksum/marker-like file
    orphan = out / "ioap-config-20200101T000000Z-orphan.tar.gz.sha256"
    orphan.write_text("deadbeef  ioap-config-20200101T000000Z-orphan.tar.gz\n", encoding="utf-8")
    # list is archive-driven; orphan checksum without archive is not a valid set entry
    sets = mod._list_sets(out)
    orphan_entry = [s for s in sets if "orphan" in s["name"]]
    assert orphan_entry == []
    # run retention via another backup
    mod.create_backup(repo, out, retention=7)
    assert orphan.exists()
    assert archive.exists() or len(artifact_names(out)) >= 1


def test_lock_prevents_parallel(tmp_path: Path):
    repo = make_fixture_repo(tmp_path)
    out = tmp_path / "artifacts"
    out.mkdir()
    lock = mod._Lock(mod._lock_path(out))
    lock.acquire()
    try:
        with pytest.raises(mod.BackupError, match="lock exists"):
            mod.create_backup(repo, out)
    finally:
        lock.release()


def test_manifest_detects_content_change(tmp_path: Path):
    repo = make_fixture_repo(tmp_path)
    out = tmp_path / "artifacts"
    res = mod.create_backup(repo, out)
    archive = Path(res["archive"])
    # extract and tamper file but keep manifest same by rebuilding archive
    work = tmp_path / "work"
    work.mkdir()
    with tarfile.open(archive, "r:gz") as tf:
        for m in tf.getmembers():
            mod._extract_member_safely(tf, m, work)
    # change file content without updating manifest
    (work / "README.md").write_text("tampered\n", encoding="utf-8")
    tampered = tmp_path / "ioap-config-20260101T000000Z-tamp01.tar.gz"
    with tarfile.open(tampered, "w:gz") as tf:
        for p in sorted(work.rglob("*")):
            if p.is_file():
                tf.add(p, arcname=p.relative_to(work).as_posix())
    sha = mod._sha256_archive(tampered)
    (tmp_path / (tampered.name + ".sha256")).write_text(
        f"{sha}  {tampered.name}\n", encoding="utf-8"
    )
    with pytest.raises(
        mod.BackupError,
        match=(
            "checksum mismatch during verification|file size mismatch|"
            "manifest archive_name mismatch"
        ),
    ):
        mod._verify_archive(tampered, tmp_path / (tampered.name + ".sha256"), extract=True)


def test_required_file_missing_fails_before_finalization(tmp_path: Path):
    repo = make_fixture_repo(tmp_path)
    (repo / "monitoring" / "prometheus" / "prometheus.yml").unlink()
    out = tmp_path / "artifacts"
    with pytest.raises(mod.BackupError, match="required backup files are missing"):
        mod.create_backup(repo, out)
    assert list(out.glob("ioap-config-*.tar.gz")) == []
    assert list(out.glob("ioap-config-*.tar.gz.sha256")) == []
    assert list(out.glob("ioap-config-*.tar.gz.ok")) == []
    assert list(out.glob("*.tmp")) == []
    assert list(out.glob(".staging-*")) == []


def test_verify_rejects_archive_missing_required_file(tmp_path: Path):
    archive, checksum = make_valid_archive_missing_required(
        tmp_path, "automation/ansible/playbooks/site.yml"
    )
    with pytest.raises(mod.BackupError, match="archive missing required files"):
        mod._verify_archive(archive, checksum, extract=True)


def test_noncanonical_tar_member_dot_prefix_rejected(tmp_path: Path):
    bad = tmp_path / "ioap-config-20260101T000000Z-dot001.tar.gz"
    with tarfile.open(bad, "w:gz") as tf:
        data = b"x\n"
        info = tarfile.TarInfo(name="./foo")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
        m = b"{}\n"
        mi = tarfile.TarInfo(name="manifest.json")
        mi.size = len(m)
        tf.addfile(mi, io.BytesIO(m))
    with tarfile.open(bad, "r:gz") as tf:
        with pytest.raises(
            mod.BackupError, match="unsafe archive member rejected: non-canonical path"
        ):
            mod._inspect_archive_members(tf)


def test_noncanonical_tar_member_ambiguous_paths_rejected(tmp_path: Path):
    names = ["foo//bar.txt", "foo/./bar.txt", "foo/../bar.txt", "/abs.txt", "dir/", ""]
    for i, name in enumerate(names):
        bad = tmp_path / f"ioap-config-20260101T00000{i}Z-amb{i:02d}.tar.gz"
        with tarfile.open(bad, "w:gz") as tf:
            info = tarfile.TarInfo(name=name or "x")
            # empty name can't be set directly in TarInfo in some cases; handle separately
            if name == "":
                info.name = ""
            data = b"x\n"
            info.size = len(data)
            try:
                tf.addfile(info, io.BytesIO(data))
            except Exception:
                # Some malformed names fail at tar creation; treat as not acceptable input
                continue
        with tarfile.open(bad, "r:gz") as tf:
            with pytest.raises(mod.BackupError):
                mod._inspect_archive_members(tf)
