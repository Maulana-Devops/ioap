#!/usr/bin/env python3
"""IOAP config-first backup utility (Day 6).

Creates/verifies/lists config-first backup archives for IOAP.
- No secrets are read for printing. Sensitive paths are excluded by policy.
- No Docker/volume/runtime restore behavior.

Stdlib only.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import fnmatch
import hashlib
import json
import os
import shutil
import stat
import sys
import tarfile
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

SCHEMA = "ioap.backup.manifest.v1"
BACKUP_TYPE = "config-first"
POLICY_VERSION = "2026-12-10-day6-v1"
ARCHIVE_PREFIX = "ioap-config-"
ARCHIVE_SUFFIX = ".tar.gz"
CHECKSUM_SUFFIX = ".tar.gz.sha256"
MARKER_SUFFIX = ".tar.gz.ok"
LOCK_NAME = ".backup.lock"
DEFAULT_RETENTION = 7

# Allowlist is explicit. Only these repo-relative paths may be included.
# Directories are included recursively but denylist always wins.
ALLOWLIST = [
    "README.md",
    ".env.example",
    ".gitignore",
    "docker-compose.yml",
    "docker-compose.stage4b-mock.yml",
    ".github/workflows",
    "automation/ansible",
    "automation/scripts",
    "docs",
    "monitoring/prometheus",
    "monitoring/grafana/provisioning",
    "monitoring/grafana/dashboards",
    "monitoring/alertmanager/alertmanager.yml.tmpl",
    "monitoring/alertmanager/render_config.py",
    "monitoring/alertmanager/secrets/README.md",
    "notification-gateway/app",
    "notification-gateway/tests",
    "notification-gateway/Dockerfile",
    "notification-gateway/.dockerignore",
    "notification-gateway/pyproject.toml",
    "notification-gateway/requirements.txt",
    "backup/config",
    "backup/scripts",
    "backup/README.md",
    "tests",
]

DENY_EXACT_NAMES = {
    ".env",
    ".git",
    ".pytest_cache",
    ".ruff_cache",
    "__pycache__",
}
DENY_EXACT_PATHS = {
    "automation/runtime",
    "backup/artifacts",
    "monitoring/alertmanager/runtime",
}
DENY_GLOB_NAMES = [
    ".env.*",
    "*.pyc",
    "*.log",
    "*.tmp",
    "*.temp",
    "*.swp",
    "*~",
]
SECRETS_DIR = "monitoring/alertmanager/secrets"
SECRETS_ALLOWED = {"monitoring/alertmanager/secrets/README.md"}

# Minimum required files for a valid IOAP config-first backup (must exist and be included).
# Based on actual implemented IOAP components; optional dirs/artifacts are not required.
REQUIRED_FILES = [
    "README.md",
    ".env.example",
    ".gitignore",
    "docker-compose.yml",
    ".github/workflows/ci.yml",
    "monitoring/prometheus/prometheus.yml",
    "monitoring/prometheus/rules/node-alerts.yml",
    "monitoring/alertmanager/alertmanager.yml.tmpl",
    "monitoring/alertmanager/render_config.py",
    "monitoring/alertmanager/secrets/README.md",
    "monitoring/grafana/provisioning/datasources/prometheus.yml",
    "monitoring/grafana/provisioning/dashboards/dashboards.yml",
    "monitoring/grafana/dashboards/ioap-node-overview.json",
    "notification-gateway/app/main.py",
    "notification-gateway/Dockerfile",
    "notification-gateway/pyproject.toml",
    "notification-gateway/requirements.txt",
    "automation/ansible/ansible.cfg",
    "automation/ansible/inventories/local/hosts.yml",
    "automation/ansible/playbooks/site.yml",
    "automation/ansible/playbooks/baseline-audit.yml",
    "automation/ansible/roles/system_baseline/defaults/main.yml",
    "automation/ansible/roles/system_baseline/tasks/main.yml",
    "backup/scripts/ioap_backup.py",
    "docs/runbooks/backup-recovery.md",
]


class BackupError(RuntimeError):
    """Safe operational error for backup tooling."""


@dataclass(frozen=True)
class FileEntry:
    path: str
    size: int
    sha256: str


def _utc_now() -> _dt.datetime:
    return _dt.datetime.now(_dt.UTC)


def _utc_stamp(dt: _dt.datetime) -> str:
    return dt.strftime("%Y%m%dT%H%M%SZ")


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except Exception:
        return False


def _repo_root_from_script() -> Path:
    return Path(__file__).resolve().parents[2]


def resolve_repo_root(arg: str | None) -> Path:
    root = Path(arg).resolve() if arg else _repo_root_from_script().resolve()
    if not root.exists() or not root.is_dir():
        raise BackupError(f"repo root does not exist or is not a directory: {root}")
    if not (root / "docker-compose.yml").exists() or not (root / "backup").exists():
        raise BackupError("repo root does not look like IOAP repository (missing expected markers)")
    return root


def artifacts_dir(repo_root: Path, output_dir: str | None = None) -> Path:
    if output_dir:
        return Path(output_dir).resolve()
    return (repo_root / "backup" / "artifacts").resolve()


def _normalize_rel(path: Path, root: Path) -> str:
    return path.resolve().relative_to(root.resolve()).as_posix()


def _is_denied(rel_posix: str) -> bool:
    p = PurePosixPath(rel_posix)
    parts = p.parts
    for denied in DENY_EXACT_PATHS:
        dp = PurePosixPath(denied)
        if len(parts) >= len(dp.parts) and tuple(parts[: len(dp.parts)]) == dp.parts:
            return True
    for part in parts:
        if part in DENY_EXACT_NAMES:
            return True
        for pat in DENY_GLOB_NAMES:
            if fnmatch.fnmatch(part, pat):
                if part == ".env.example":
                    break
                return True
    if rel_posix == SECRETS_DIR or rel_posix.startswith(SECRETS_DIR + "/"):
        if rel_posix not in SECRETS_ALLOWED:
            return True
    if p.name == ".env":
        return True
    if p.name.startswith(".env.") and rel_posix != ".env.example":
        return True
    return False


def _is_allowlisted(rel_posix: str) -> bool:
    p = PurePosixPath(rel_posix)
    for allowed in ALLOWLIST:
        ap = PurePosixPath(allowed)
        if p == ap:
            return True
        if len(p.parts) >= len(ap.parts) and tuple(p.parts[: len(ap.parts)]) == ap.parts:
            return True
    return False


def _assert_no_symlink(path: Path, rel_posix: str) -> None:
    try:
        st = os.lstat(path)
    except OSError as e:
        raise BackupError(f"cannot stat path in scope: {rel_posix}: {e.__class__.__name__}") from e
    if stat.S_ISLNK(st.st_mode):
        raise BackupError(f"symlink is not allowed in backup scope: {rel_posix}")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def collect_files(repo_root: Path) -> list[FileEntry]:
    """Collect allowlisted, non-denied, non-symlink files deterministically."""
    selected: list[FileEntry] = []
    seen: set[str] = set()

    for allowed in ALLOWLIST:
        abs_path = (repo_root / allowed).resolve()
        rel_allowed = PurePosixPath(allowed).as_posix()
        if not _is_within(abs_path, repo_root):
            raise BackupError(f"allowlist path resolves outside repo: {allowed}")
        if not abs_path.exists():
            continue
        _assert_no_symlink(abs_path, rel_allowed)
        if abs_path.is_file():
            rel = _normalize_rel(abs_path, repo_root)
            if _is_denied(rel) or not _is_allowlisted(rel):
                continue
            if rel in seen:
                continue
            seen.add(rel)
            selected.append(FileEntry(rel, abs_path.stat().st_size, _sha256_file(abs_path)))
            continue
        if not abs_path.is_dir():
            raise BackupError(f"unsupported allowlist path type: {rel_allowed}")

        for root, dirs, files in os.walk(abs_path, topdown=True, followlinks=False):
            root_path = Path(root)
            rel_root = _normalize_rel(root_path, repo_root)
            _assert_no_symlink(root_path, rel_root)
            kept_dirs = []
            for d in sorted(dirs):
                d_path = root_path / d
                rel_d = _normalize_rel(d_path.resolve(), repo_root)
                _assert_no_symlink(d_path, rel_d)
                if _is_denied(rel_d):
                    continue
                # keep only if still under allowlist (it is, since we walked from allowlisted root)
                kept_dirs.append(d)
            dirs[:] = kept_dirs

            for name in sorted(files):
                f_path = root_path / name
                rel = _normalize_rel(f_path.resolve(), repo_root)
                _assert_no_symlink(f_path, rel)
                if _is_denied(rel) or not _is_allowlisted(rel):
                    continue
                if rel in seen:
                    continue
                st = os.lstat(f_path)
                if stat.S_ISLNK(st.st_mode):
                    raise BackupError(f"symlink is not allowed in backup scope: {rel}")
                if not stat.S_ISREG(st.st_mode):
                    raise BackupError(f"unsupported non-regular file in backup scope: {rel}")
                seen.add(rel)
                selected.append(FileEntry(rel, st.st_size, _sha256_file(f_path)))

    selected.sort(key=lambda e: e.path)
    _validate_selection(selected)
    _ensure_required_files(selected)
    return selected


def _validate_selection(entries: list[FileEntry]) -> None:
    paths = [e.path for e in entries]
    if len(paths) != len(set(paths)):
        raise BackupError("duplicate paths detected in manifest selection")
    for rel in paths:
        if not _is_allowlisted(rel):
            raise BackupError(f"internal error: non-allowlisted path selected: {rel}")
        if _is_denied(rel):
            raise BackupError(f"internal error: denied path selected: {rel}")
        p = PurePosixPath(rel)
        if p.is_absolute() or ".." in p.parts:
            raise BackupError(f"unsafe path in selection: {rel}")


def _missing_required_files(entries: list[FileEntry]) -> list[str]:
    present = {e.path for e in entries}
    return [p for p in REQUIRED_FILES if p not in present]


def _ensure_required_files(entries: list[FileEntry]) -> None:
    missing = _missing_required_files(entries)
    if missing:
        raise BackupError(f"required backup files are missing: {', '.join(missing)}")


def _manifest(
    entries: list[FileEntry], *, archive_name: str, repo_root: Path, created: _dt.datetime
) -> dict:
    return {
        "schema": SCHEMA,
        "backup_type": BACKUP_TYPE,
        "created_at_utc": created.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "archive_name": archive_name,
        "repo_root_basename": repo_root.name,
        "policy_version": POLICY_VERSION,
        "file_count": len(entries),
        "total_bytes": sum(e.size for e in entries),
        "files": [{"path": e.path, "size": e.size, "sha256": e.sha256} for e in entries],
    }


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_json_atomic(path: Path, obj: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    data = (json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=False) + "\n").encode("utf-8")
    with tmp.open("wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _write_text_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _safe_archive_basename(name: str) -> str:
    base = Path(name).name
    if base != name:
        raise BackupError("archive name must not contain directories")
    return base


def _parse_archive_name(name: str) -> dict | None:
    if not name.startswith(ARCHIVE_PREFIX) or not name.endswith(ARCHIVE_SUFFIX):
        return None
    core = name[len(ARCHIVE_PREFIX) : -len(ARCHIVE_SUFFIX)]
    parts = core.rsplit("-", 1)
    if len(parts) != 2:
        return None
    ts, shortid = parts
    if len(ts) != 16 or not ts.endswith("Z"):
        return None
    if not shortid or not all(c.isalnum() or c in "-_" for c in shortid):
        return None
    try:
        _dt.datetime.strptime(ts, "%Y%m%dT%H%M%SZ")
    except ValueError:
        return None
    return {"timestamp": ts, "id": shortid, "name": name}


def _set_paths(out: Path, archive_name: str) -> dict[str, Path]:
    base = _safe_archive_basename(archive_name)
    if _parse_archive_name(base) is None:
        raise BackupError(f"invalid IOAP archive name: {base}")
    return {
        "archive": out / base,
        "checksum": out / (base + ".sha256"),
        "marker": out / (base + ".ok"),
    }


def _lock_path(out: Path) -> Path:
    return out / LOCK_NAME


class _Lock:
    def __init__(self, path: Path):
        self.path = path
        self.fd: int | None = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError as e:
            raise BackupError(
                f"backup lock exists (another run may be active): {self.path.name}"
            ) from e
        payload = (
            f"pid={os.getpid()}\ncreated_at_utc={_utc_now().strftime('%Y-%m-%dT%H:%M:%SZ')}\n"
        )
        os.write(self.fd, payload.encode("utf-8"))
        os.fsync(self.fd)

    def release(self) -> None:
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
        try:
            if self.path.exists():
                self.path.unlink()
        except OSError:
            pass

def _sha256_archive(path: Path) -> str:
    return _sha256_file(path)


def _checksum_line(archive_name: str, digest: str) -> str:
    return f"{digest}  {archive_name}\n"


def _read_checksum_file(path: Path) -> tuple[str, str]:
    text = path.read_text(encoding="utf-8")
    line = text.strip()
    if not line:
        raise BackupError("checksum file is empty")
    # format: "<hash>  <name>" or "<hash> <name>"
    parts = line.split()
    if len(parts) != 2:
        raise BackupError("checksum file format is invalid")
    digest, name = parts[0], parts[1]
    if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest.lower()):
        raise BackupError("checksum file hash is invalid")
    return digest.lower(), _safe_archive_basename(name)


def _build_archive(
    archive_tmp: Path, entries: list[FileEntry], manifest: dict, repo_root: Path
) -> None:
    with tarfile.open(archive_tmp, mode="w:gz") as tf:
        # manifest first
        manifest_bytes = (
            json.dumps(manifest, indent=2, ensure_ascii=False, sort_keys=False) + "\n"
        ).encode("utf-8")
        mi = tarfile.TarInfo(name="manifest.json")
        mi.size = len(manifest_bytes)
        mi.mode = 0o644
        mi.mtime = 0
        mi.uid = 0
        mi.gid = 0
        mi.uname = ""
        mi.gname = ""
        import io
        tf.addfile(mi, io.BytesIO(manifest_bytes))

        for entry in entries:
            src = repo_root / entry.path
            st = os.lstat(src)
            if stat.S_ISLNK(st.st_mode):
                raise BackupError(f"symlink is not allowed in backup scope: {entry.path}")
            if not stat.S_ISREG(st.st_mode):
                raise BackupError(f"unsupported non-regular file in backup scope: {entry.path}")
            # collect_files() hashed and checked size; tar reads the current file bytes.
            info = tf.gettarinfo(str(src), arcname=entry.path)
            info.uid = 0
            info.gid = 0
            info.uname = ""
            info.gname = ""
            info.mtime = 0
            info.mode = 0o644
            with src.open("rb") as f:
                tf.addfile(info, f)


def _is_safe_tar_member(member: tarfile.TarInfo) -> tuple[bool, str]:
    name = member.name
    if not name:
        return False, "empty member name"
    if "\\" in name:
        return False, "backslash path"
    if name.startswith("/"):
        return False, "absolute path"
    # reject ambiguous/non-canonical forms before normalization
    if name.startswith("./") or name.endswith("/") or "//" in name:
        return False, "non-canonical path"
    p = PurePosixPath(name)
    if p.is_absolute():
        return False, "absolute path"
    if ".." in p.parts:
        return False, "path traversal"
    norm = p.as_posix()
    if norm in {"", "."}:
        return False, "invalid path"
    if norm != name:
        return False, "non-canonical path"
    # reject links/devices/fifos/dirs; archive should contain regular files + manifest only
    if member.islnk() or member.issym():
        return False, "link member"
    if member.ischr() or member.isblk() or member.isfifo():
        return False, "special device member"
    if member.isdir():
        return False, "directory member not expected"
    if not member.isreg():
        return False, "non-regular member"
    return True, "ok"


def _validate_manifest_schema(obj: dict) -> None:
    required = {
        "schema", "backup_type", "created_at_utc", "archive_name",
        "repo_root_basename", "policy_version", "file_count", "total_bytes", "files",
    }
    if not isinstance(obj, dict):
        raise BackupError("manifest is not a JSON object")
    missing = required - set(obj.keys())
    if missing:
        raise BackupError(f"manifest missing fields: {sorted(missing)}")
    if obj["schema"] != SCHEMA:
        raise BackupError("manifest schema is unsupported")
    if obj["backup_type"] != BACKUP_TYPE:
        raise BackupError("manifest backup_type is unsupported")
    if not isinstance(obj["files"], list):
        raise BackupError("manifest files must be a list")
    if obj["file_count"] != len(obj["files"]):
        raise BackupError("manifest file_count mismatch")
    total = 0
    seen = set()
    for item in obj["files"]:
        if not isinstance(item, dict):
            raise BackupError("manifest file entry is invalid")
        for k in ("path", "size", "sha256"):
            if k not in item:
                raise BackupError("manifest file entry missing field")
        rel = item["path"]
        if not isinstance(rel, str) or not rel:
            raise BackupError("manifest path is invalid")
        p = PurePosixPath(rel)
        if p.is_absolute() or ".." in p.parts:
            raise BackupError("manifest contains unsafe path")
        if rel in seen:
            raise BackupError("manifest contains duplicate path")
        seen.add(rel)
        if not isinstance(item["size"], int) or item["size"] < 0:
            raise BackupError("manifest size is invalid")
        digest = item["sha256"]
        if (
            not isinstance(digest, str)
            or len(digest) != 64
            or any(c not in "0123456789abcdef" for c in digest.lower())
        ):
            raise BackupError("manifest sha256 is invalid")
        total += item["size"]
    if obj["total_bytes"] != total:
        raise BackupError("manifest total_bytes mismatch")
    # deterministic order check
    paths = [f["path"] for f in obj["files"]]
    if paths != sorted(paths):
        raise BackupError("manifest file order is not deterministic")


def _ensure_no_sensitive_entries(paths: list[str]) -> None:
    for rel in paths:
        if rel == ".env" or (rel.startswith(".env.") and rel != ".env.example"):
            raise BackupError("archive contains forbidden env file")
        if rel == SECRETS_DIR or rel.startswith(SECRETS_DIR + "/"):
            if rel not in SECRETS_ALLOWED:
                raise BackupError("archive contains forbidden secrets path")
        if rel == "monitoring/alertmanager/runtime" or rel.startswith(
            "monitoring/alertmanager/runtime/"
        ):
            raise BackupError("archive contains forbidden alertmanager runtime path")
        if rel == "automation/runtime" or rel.startswith("automation/runtime/"):
            raise BackupError("archive contains forbidden automation runtime path")
        if _is_denied(rel):
            # denylist covers cache/log/tmp etc - forbidden in archive
            raise BackupError(f"archive contains denied path: {rel}")
        if not _is_allowlisted(rel) and rel != "manifest.json":
            raise BackupError(f"archive contains non-allowlisted path: {rel}")


def _extract_member_safely(tf: tarfile.TarFile, member: tarfile.TarInfo, dest_root: Path) -> Path:
    ok, reason = _is_safe_tar_member(member)
    if not ok:
        raise BackupError(f"unsafe archive member rejected: {reason}")
    target = (dest_root / member.name).resolve()
    if not _is_within(target, dest_root):
        raise BackupError("archive member escapes extraction root")
    target.parent.mkdir(parents=True, exist_ok=True)
    src = tf.extractfile(member)
    if src is None:
        raise BackupError("cannot extract archive member")
    with src:
        data = src.read()
    # size check
    if len(data) != member.size:
        raise BackupError("archive member size mismatch")
    with target.open("wb") as f:
        f.write(data)
    os.chmod(target, 0o600)
    return target


def _inspect_archive_members(tf: tarfile.TarFile) -> list[str]:
    names: list[str] = []
    seen = set()
    for member in tf.getmembers():
        ok, reason = _is_safe_tar_member(member)
        if not ok:
            raise BackupError(f"unsafe archive member rejected: {reason}")
        norm = PurePosixPath(member.name).as_posix()
        if norm in seen:
            raise BackupError("archive contains duplicate member")
        seen.add(norm)
        names.append(norm)
    return names


def _verify_archive(
    archive_path: Path, checksum_path: Path, *, extract: bool = True, keep_temp: bool = False
) -> dict:
    archive_path = archive_path.resolve()
    checksum_path = checksum_path.resolve()
    if not archive_path.exists() or not archive_path.is_file():
        raise BackupError("archive not found")
    if not checksum_path.exists() or not checksum_path.is_file():
        raise BackupError("checksum file not found")
    archive_name = _safe_archive_basename(archive_path.name)
    parsed = _parse_archive_name(archive_name)
    if parsed is None:
        raise BackupError("archive name does not match IOAP backup pattern")
    expected_digest, checksum_name = _read_checksum_file(checksum_path)
    if checksum_name != archive_name:
        raise BackupError("checksum file does not match archive name")

    actual_digest = _sha256_archive(archive_path)
    if actual_digest != expected_digest:
        raise BackupError("archive checksum mismatch")

    # inspect before extraction
    with tarfile.open(archive_path, mode="r:gz") as tf:
        names = _inspect_archive_members(tf)
        if "manifest.json" not in names:
            raise BackupError("manifest.json missing from archive")
        _ensure_no_sensitive_entries(names)

    if not extract:
        return {"archive": archive_name, "checksum": "ok", "extracted": False}

    temp_dir = Path(tempfile.mkdtemp(prefix="ioap-restore-verify-", dir="/tmp"))
    os.chmod(temp_dir, 0o700)
    try:
        with tarfile.open(archive_path, mode="r:gz") as tf:
            # re-inspect (defensive)
            _inspect_archive_members(tf)
            for member in tf.getmembers():
                _extract_member_safely(tf, member, temp_dir)

        manifest_path = temp_dir / "manifest.json"
        if not manifest_path.exists():
            raise BackupError("manifest.json missing after extraction")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        _validate_manifest_schema(manifest)
        if manifest["archive_name"] != archive_name:
            raise BackupError("manifest archive_name mismatch")

        manifest_paths = [f["path"] for f in manifest["files"]]
        _ensure_no_sensitive_entries(manifest_paths)

        # no extra files (except manifest.json)
        extracted_files = []
        for p in temp_dir.rglob("*"):
            if p.is_file():
                extracted_files.append(p.relative_to(temp_dir).as_posix())
        extracted_set = set(extracted_files)
        expected_set = set(manifest_paths) | {"manifest.json"}
        if extracted_set != expected_set:
            raise BackupError("archive contents do not match manifest")

        # verify hashes/sizes
        total = 0
        for item in manifest["files"]:
            rel = item["path"]
            fp = temp_dir / rel
            if not fp.exists() or not fp.is_file():
                raise BackupError("manifest file missing after extraction")
            st = fp.stat()
            if st.st_size != item["size"]:
                raise BackupError("file size mismatch during verification")
            digest = _sha256_file(fp)
            if digest != item["sha256"].lower():
                raise BackupError("file checksum mismatch during verification")
            total += st.st_size
        if total != manifest["total_bytes"]:
            raise BackupError("total_bytes mismatch during verification")

        # ensure required files are covered by the manifest/archive
        missing_required = [p for p in REQUIRED_FILES if p not in expected_set]
        if missing_required:
            raise BackupError(f"archive missing required files: {', '.join(missing_required)}")
        return {
            "archive": archive_name,
            "checksum": "ok",
            "manifest": "ok",
            "files_verified": len(manifest["files"]),
            "missing_required": [],
            "extracted_to": str(temp_dir) if keep_temp else None,
        }
    finally:
        if keep_temp:
            pass
        else:
            shutil.rmtree(temp_dir, ignore_errors=False)

def _list_sets(out: Path) -> list[dict]:
    if not out.exists():
        return []
    sets = []
    for archive in sorted(out.glob(f"{ARCHIVE_PREFIX}*{ARCHIVE_SUFFIX}")):
        name = archive.name
        parsed = _parse_archive_name(name)
        if parsed is None:
            continue
        paths = _set_paths(out, name)
        has_checksum = paths["checksum"].exists()
        has_marker = paths["marker"].exists()
        status = "complete"
        reason = ""
        if not has_checksum or not has_marker:
            status = "incomplete"
            reason = "missing checksum or marker"
        else:
            try:
                # validate marker points to same archive and checksum matches
                marker = json.loads(paths["marker"].read_text(encoding="utf-8"))
                if marker.get("archive_name") != name:
                    status = "invalid"
                    reason = "marker archive mismatch"
                elif marker.get("checksum_sha256") != _read_checksum_file(paths["checksum"])[0]:
                    status = "invalid"
                    reason = "marker checksum mismatch"
                else:
                    # light validation: checksum format ok; full verify is command
                    pass
            except Exception as e:
                status = "invalid"
                reason = f"marker/checksum invalid: {e.__class__.__name__}"
        sets.append({
            "name": name,
            "timestamp": parsed["timestamp"],
            "status": status,
            "reason": reason,
            "archive": paths["archive"],
            "checksum": paths["checksum"],
            "marker": paths["marker"],
        })
    sets.sort(key=lambda x: (x["timestamp"], x["name"]))
    return sets


def _valid_sets(out: Path) -> list[dict]:
    return [s for s in _list_sets(out) if s["status"] == "complete"]


def _cleanup_staging(staging: Path | None) -> None:
    if staging and staging.exists():
        shutil.rmtree(staging, ignore_errors=False)


def _cleanup_tmp_files(*paths: Path) -> None:
    for p in paths:
        if p and p.exists():
            try:
                if p.is_dir():
                    shutil.rmtree(p, ignore_errors=False)
                else:
                    p.unlink()
            except OSError:
                pass


def create_backup(
    repo_root: Path,
    out_dir: Path,
    *,
    retention: int = DEFAULT_RETENTION,
    dry_run_retention: bool = False,
) -> dict:
    if retention < 1:
        raise BackupError("retention must be >= 1")
    out_dir.mkdir(parents=True, exist_ok=True)
    lock = _Lock(_lock_path(out_dir))
    lock.acquire()
    staging = None
    archive_tmp = checksum_tmp = marker_tmp = None
    try:
        entries = collect_files(repo_root)
        if not entries:
            raise BackupError("no files selected for backup")
        created = _utc_now()
        stamp = _utc_stamp(created)
        shortid = os.urandom(4).hex()
        archive_name = f"{ARCHIVE_PREFIX}{stamp}-{shortid}{ARCHIVE_SUFFIX}"
        paths = _set_paths(out_dir, archive_name)
        # never overwrite existing final set
        if any(p.exists() for p in paths.values()):
            raise BackupError("target archive name already exists")

        staging = out_dir / f".staging-{stamp}-{shortid}-{os.getpid()}"
        staging.mkdir(mode=0o700, exist_ok=False)

        manifest = _manifest(
            entries, archive_name=archive_name, repo_root=repo_root, created=created
        )
        manifest_path = staging / "manifest.json"
        _write_json_atomic(manifest_path, manifest)
        # validate manifest we just wrote
        _validate_manifest_schema(json.loads(manifest_path.read_text(encoding="utf-8")))

        archive_tmp = out_dir / (archive_name + ".tmp")
        checksum_tmp = out_dir / (archive_name + ".sha256.tmp")
        marker_tmp = out_dir / (archive_name + ".ok.tmp")
        for p in (archive_tmp, checksum_tmp, marker_tmp):
            if p.exists():
                raise BackupError("temporary backup file already exists")

        _build_archive(archive_tmp, entries, manifest, repo_root)
        digest = _sha256_archive(archive_tmp)
        _write_text_atomic(checksum_tmp, _checksum_line(archive_name, digest))

        # verify before finalization
        read_digest, read_name = _read_checksum_file(checksum_tmp)
        if read_name != archive_name or read_digest != digest:
            raise BackupError("checksum verification failed before finalization")
        actual = _sha256_archive(archive_tmp)
        if actual != digest:
            raise BackupError("archive checksum re-verification failed")
        # quick inspect
        with tarfile.open(archive_tmp, mode="r:gz") as tf:
            names = _inspect_archive_members(tf)
            if "manifest.json" not in names:
                raise BackupError("archive missing manifest")
            _ensure_no_sensitive_entries(names)
            missing_required = [p for p in REQUIRED_FILES if p not in set(names)]
            if missing_required:
                raise BackupError(f"archive missing required files: {', '.join(missing_required)}")

        marker_obj = {
            "schema": "ioap.backup.marker.v1",
            "archive_name": archive_name,
            "checksum_sha256": digest,
            "created_at_utc": manifest["created_at_utc"],
            "policy_version": POLICY_VERSION,
        }
        _write_json_atomic(marker_tmp, marker_obj)

        # atomic finalization: checksum -> archive -> marker (marker last = completion marker)
        os.replace(checksum_tmp, paths["checksum"])
        checksum_tmp = None
        os.replace(archive_tmp, paths["archive"])
        archive_tmp = None
        os.replace(marker_tmp, paths["marker"])
        marker_tmp = None

        # post-final validation (non-destructive)
        final_digest, final_name = _read_checksum_file(paths["checksum"])
        if final_name != archive_name or final_digest != _sha256_archive(paths["archive"]):
            raise BackupError("finalized backup failed checksum validation")
        marker_final = json.loads(paths["marker"].read_text(encoding="utf-8"))
        if (
            marker_final.get("archive_name") != archive_name
            or marker_final.get("checksum_sha256") != final_digest
        ):
            raise BackupError("finalized backup marker mismatch")

        retention_result = apply_retention(
            out_dir, retention=retention, dry_run=dry_run_retention, keep={archive_name}
        )

        _cleanup_staging(staging)
        staging = None
        return {
            "archive": str(paths["archive"]),
            "checksum": str(paths["checksum"]),
            "marker": str(paths["marker"]),
            "file_count": len(entries),
            "total_bytes": sum(e.size for e in entries),
            "retention": retention_result,
        }
    except Exception:
        # do not delete old valid backups; clean only temp/staging
        _cleanup_tmp_files(*(p for p in [archive_tmp, checksum_tmp, marker_tmp] if p is not None))
        _cleanup_staging(staging)
        # also clean orphan tmp files for this run? only known ones
        raise
    finally:
        lock.release()


def apply_retention(
    out_dir: Path,
    *,
    retention: int = DEFAULT_RETENTION,
    dry_run: bool = False,
    keep: set[str] | None = None,
) -> dict:
    if retention < 1:
        raise BackupError("retention must be >= 1")
    keep = keep or set()
    valid = _valid_sets(out_dir)
    # only consider sets that look fully valid and named correctly
    valid_names = [s["name"] for s in valid]
    # keep newest N by timestamp/name
    to_keep = set(valid_names[-retention:]) | keep
    to_delete = [s for s in valid if s["name"] not in to_keep]
    # never delete kept/new backup
    deleted = []
    for s in to_delete:
        paths = _set_paths(out_dir, s["name"])
        # safety: ensure only inside out_dir and strict names
        for p in paths.values():
            if not _is_within(p, out_dir):
                raise BackupError("refusing to delete outside artifacts dir")
        if not dry_run:
            # delete as a set; marker first? order not critical; only IOAP valid sets
            for p in (paths["marker"], paths["checksum"], paths["archive"]):
                if p.exists():
                    p.unlink()
        deleted.append(s["name"])
    return {"kept": len(to_keep & set(valid_names)), "deleted": deleted, "dry_run": dry_run}


def cmd_create(args: argparse.Namespace) -> int:
    repo = resolve_repo_root(args.repo_root)
    out = artifacts_dir(repo, args.output_dir)
    res = create_backup(
        repo, out, retention=args.retention, dry_run_retention=args.retention_dry_run
    )
    print(json.dumps({"status": "ok", "action": "create", **res}, indent=2))
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    repo = resolve_repo_root(args.repo_root)
    # archive can be absolute or relative to cwd or artifacts
    archive_arg = Path(args.archive)
    if not archive_arg.is_absolute():
        # try cwd then artifacts
        cwd_candidate = (Path.cwd() / archive_arg).resolve()
        art_candidate = (artifacts_dir(repo, args.output_dir) / archive_arg.name).resolve()
        archive_path = cwd_candidate if cwd_candidate.exists() else art_candidate
    else:
        archive_path = archive_arg
    archive_path = archive_path.resolve()
    checksum_path = Path(str(archive_path) + ".sha256")
    res = _verify_archive(archive_path, checksum_path, extract=True, keep_temp=args.keep_temp)
    print(json.dumps({"status": "ok", "action": "verify", **res}, indent=2))
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    repo = resolve_repo_root(args.repo_root)
    out = artifacts_dir(repo, args.output_dir)
    sets = _list_sets(out)
    # do not auto-delete orphans; just show
    print(json.dumps({
        "status": "ok",
        "action": "list",
        "artifacts_dir": str(out),
        "sets": [
            {
                "name": s["name"],
                "timestamp": s["timestamp"],
                "status": s["status"],
                "reason": s["reason"],
                "has_archive": s["archive"].exists(),
                "has_checksum": s["checksum"].exists(),
                "has_marker": s["marker"].exists(),
            } for s in sets
        ],
    }, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="ioap_backup.py", description="IOAP config-first backup utility"
    )
    p.add_argument(
        "--repo-root", help="Repository root (default: inferred from script location)"
    )
    p.add_argument(
        "--output-dir",
        help="Backup artifacts directory (default: <repo>/backup/artifacts)",
    )
    sub = p.add_subparsers(dest="command", required=True)

    c = sub.add_parser("create", help="Create a new config-first backup")
    c.add_argument(
        "--retention",
        type=int,
        default=DEFAULT_RETENTION,
        help="Number of valid backup sets to keep (default: 7)",
    )
    c.add_argument(
        "--retention-dry-run",
        action="store_true",
        help="Show retention deletions without deleting",
    )
    c.set_defaults(func=cmd_create)

    v = sub.add_parser("verify", help="Verify backup checksum/manifest and restore to temp dir")
    v.add_argument("--archive", required=True, help="Archive path or filename")
    v.add_argument(
        "--keep-temp",
        action="store_true",
        help="Keep extracted temp dir (for local debug)",
    )
    v.set_defaults(func=cmd_verify)

    list_cmd = sub.add_parser("list", help="List backup sets (read-only)")
    list_cmd.set_defaults(func=cmd_list)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except BackupError as e:
        print(json.dumps({"status": "error", "error": str(e)}), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print(json.dumps({"status": "error", "error": "interrupted"}), file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
