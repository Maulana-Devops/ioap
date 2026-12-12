#!/usr/bin/env python3
"""Render IOAP Alertmanager config from a template.

Reads ONLY TELEGRAM_CHAT_ID from a local .env file, validates it, replaces the
template placeholder, and writes the rendered config to a runtime path.

Security guarantees:
- Never reads or prints TELEGRAM_BOT_TOKEN.
- Never prints TELEGRAM_CHAT_ID or .env contents.
- Does not execute .env contents (plain text parsing only).
- Writes runtime config with mode 0640 and runtime directory with mode 0750,
  so the Alertmanager supplementary host group can read it while keeping it
  inaccessible to other local users.
- Refuses to overwrite the template or any unexpected target outside the
  intended runtime output when used with default-safe checks.
"""

from __future__ import annotations

import argparse
import os
import re
import stat
import sys
from pathlib import Path

PLACEHOLDER = "__TELEGRAM_CHAT_ID__"
CHAT_ID_KEY = "TELEGRAM_CHAT_ID"
CHAT_ID_PATTERN = re.compile(r"^-?[0-9]+$")
RUNTIME_DIR_MODE = 0o750
RUNTIME_FILE_MODE = 0o640


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Render Alertmanager config from template using TELEGRAM_CHAT_ID from .env."
    )
    parser.add_argument(
        "--env-file",
        default=".env",
        help="Path to local .env file (default: .env). Only TELEGRAM_CHAT_ID is read.",
    )
    parser.add_argument(
        "--template",
        default="monitoring/alertmanager/alertmanager.yml.tmpl",
        help="Path to Alertmanager template file.",
    )
    parser.add_argument(
        "--output",
        default="monitoring/alertmanager/runtime/alertmanager.yml",
        help="Path to rendered runtime config output (git-ignored).",
    )
    return parser.parse_args()


def safe_error(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)


def parse_env_for_chat_id(env_path: Path) -> str:
    """Parse .env as plain text and return TELEGRAM_CHAT_ID value.

    Only TELEGRAM_CHAT_ID is extracted. Other keys are ignored.
    The file is never executed and its contents are never printed.
    """
    if not env_path.exists():
        raise ValueError(f".env file not found: {env_path}")
    if not env_path.is_file():
        raise ValueError(f".env path is not a regular file: {env_path}")

    value: str | None = None
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        key, raw_value = line.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export ") :].strip()
        if key != CHAT_ID_KEY:
            continue
        # Take the last matching assignment to mimic common dotenv behavior.
        value = raw_value.strip()
        # Strip optional surrounding quotes (single/double) if they wrap the whole value.
        if len(value) >= 2 and ((value[0] == value[-1] == '"') or (value[0] == value[-1] == "'")):
            value = value[1:-1].strip()
    if value is None:
        raise ValueError("TELEGRAM_CHAT_ID is missing in the .env file.")
    return value


def validate_chat_id(chat_id: str) -> str:
    """Validate Telegram chat ID syntax (integer, may be negative for groups)."""
    if not chat_id:
        raise ValueError("TELEGRAM_CHAT_ID is empty.")
    if not CHAT_ID_PATTERN.fullmatch(chat_id):
        raise ValueError("TELEGRAM_CHAT_ID must be a valid integer (digits only, optional leading '-').")
    # Reject absurd values while allowing typical Telegram IDs.
    if len(chat_id.lstrip("-")) > 20:
        raise ValueError("TELEGRAM_CHAT_ID length is outside the expected range.")
    # Ensure it is parseable as int (defensive).
    try:
        int(chat_id)
    except ValueError as exc:
        raise ValueError("TELEGRAM_CHAT_ID is not a valid integer.") from exc
    return chat_id


def render_template(template_path: Path, chat_id: str) -> str:
    if not template_path.exists():
        raise ValueError(f"Template file not found: {template_path}")
    if not template_path.is_file():
        raise ValueError(f"Template path is not a regular file: {template_path}")
    content = template_path.read_text(encoding="utf-8")
    if PLACEHOLDER not in content:
        raise ValueError("Template placeholder for TELEGRAM_CHAT_ID was not found.")
    return content.replace(PLACEHOLDER, chat_id)


def ensure_safe_output_path(template_path: Path, output_path: Path) -> None:
    # Prevent accidental overwrite of template or source-like tracked files.
    if output_path.resolve() == template_path.resolve():
        raise ValueError("Output path must not be the same as the template path.")
    # Basic guard: output should live under a runtime directory.
    output_parts = output_path.resolve().parts
    if "runtime" not in output_parts:
        raise ValueError("Output path must be under a 'runtime' directory to avoid overwriting tracked files.")


def write_output(output_path: Path, content: str) -> None:
    output_path.parent.mkdir(mode=RUNTIME_DIR_MODE, parents=True, exist_ok=True)
    # Ensure existing runtime dirs also get the intended group-access mode.
    os.chmod(output_path.parent, RUNTIME_DIR_MODE)
    # Write atomically then enforce 0640 permissions (group-readable).
    tmp_path = output_path.with_suffix(output_path.suffix + ".tmp")
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, RUNTIME_FILE_MODE)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, output_path)
        os.chmod(output_path, RUNTIME_FILE_MODE)
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except Exception:
            pass
        raise

    # Verify permissions (best-effort on POSIX).
    dir_mode = stat.S_IMODE(output_path.parent.stat().st_mode)
    if dir_mode != RUNTIME_DIR_MODE:
        raise ValueError("Runtime directory permissions could not be set to 0750.")
    mode = stat.S_IMODE(output_path.stat().st_mode)
    if mode != RUNTIME_FILE_MODE:
        raise ValueError("Rendered config file permissions could not be set to 0640.")


def main() -> int:
    args = parse_args()
    env_path = Path(args.env_file)
    template_path = Path(args.template)
    output_path = Path(args.output)

    try:
        ensure_safe_output_path(template_path, output_path)
        chat_id = validate_chat_id(parse_env_for_chat_id(env_path))
        rendered = render_template(template_path, chat_id)
        write_output(output_path, rendered)
    except Exception as exc:
        # Do not include secret values in errors.
        safe_error(str(exc))
        return 1

    print("OK: Alertmanager runtime config rendered.")
    print(f"Output: {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
