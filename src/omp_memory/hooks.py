"""Install and run agent hooks that push memory in and capture lessons out.

Claude Code documents two things this relies on: hooks are configured in
settings.json, and a hook receives JSON on stdin including `transcript_path`
and `session_id`. Its transcript FORMAT is explicitly internal and changes
between releases, so parsing is best-effort and only ever runs on a file the
host itself pointed at. Nothing here guesses a path.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

from . import db

HOOK_EVENTS = (("SessionStart", "session-start"), ("SessionEnd", "session-end"))
_BACKUP_SUFFIX = ".omp-backup"


def settings_path() -> Path:
    """`~/.claude/settings.json`, relocated when CLAUDE_CONFIG_DIR is set."""
    root = os.environ.get("CLAUDE_CONFIG_DIR")
    base = Path(root) if root else Path.home() / ".claude"
    return base / "settings.json"


def _command(action: str) -> str:
    # The CLI subcommand, not a generated shell script: one code path, no
    # quoting to get wrong, and it works on every platform Python runs on.
    exe = sys.executable
    if " " in exe:
        exe = f'"{exe}"'
    return f"{exe} -m omp_memory hook {action}"


def _is_our_command(cmd: object, action: str) -> bool:
    if not isinstance(cmd, str):
        return False
    return cmd == _command(action) or cmd.rstrip().endswith(f"-m omp_memory hook {action}")


def _groups(settings: dict, event: str) -> list:
    hooks = settings.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        hooks = settings["hooks"] = {}
    groups = hooks.setdefault(event, [])
    if not isinstance(groups, list):
        groups = hooks[event] = []
    return groups


def _has_command(settings: dict, event: str, action: str) -> bool:
    for group in _groups(settings, event):
        if not isinstance(group, dict):
            continue
        for handler in group.get("hooks") or []:
            if isinstance(handler, dict) and _is_our_command(handler.get("command"), action):
                return True
    return False


def _remove_command(settings: dict, event: str, action: str) -> bool:
    removed = False
    groups = _groups(settings, event)
    for group in list(groups):
        if not isinstance(group, dict):
            continue
        existing = group.get("hooks") or []
        handlers = [h for h in existing
                    if not (isinstance(h, dict) and _is_our_command(h.get("command"), action))]
        if len(handlers) != len(existing):
            removed = True
        if handlers:
            group["hooks"] = handlers
        else:
            groups.remove(group)
    if not groups:
        settings.get("hooks", {}).pop(event, None)
    if settings.get("hooks") == {}:
        settings.pop("hooks", None)
    return removed


def _apply_install_dict(settings: dict) -> bool:
    changed = False
    for event, action in HOOK_EVENTS:
        if not _has_command(settings, event, action):
            _groups(settings, event).append(
                {"hooks": [{"type": "command", "command": _command(action)}]})
            changed = True
    return changed


def install_claude_code(dry_run: bool = False, uninstall: bool = False) -> dict:
    """Merge or remove our two hooks, touching nothing else in the file."""
    path = settings_path()
    backup = path.with_name(path.name + _BACKUP_SUFFIX)
    original_text = path.read_text(encoding="utf-8") if path.is_file() else ""
    try:
        settings = json.loads(original_text) if original_text.strip() else {}
    except json.JSONDecodeError as exc:
        return {"error": f"{path} is not valid JSON: {exc}", "path": str(path)}
    if not isinstance(settings, dict):
        return {"error": f"{path} must contain a JSON object", "path": str(path)}

    changed = False
    if uninstall:
        for event, action in HOOK_EVENTS:
            if _remove_command(settings, event, action):
                changed = True
        plan = "remove the two memory hooks"
    else:
        changed = _apply_install_dict(settings)
        plan = "add SessionStart (push digest) and SessionEnd (capture)"

    new_text = json.dumps(settings, indent=2) + "\n"
    # Check whether the backup still matches the exact file we produced at
    # install time. If the operator edited settings.json since installing,
    # never clobber their edits with the stale backup; edit cleanly instead.
    can_restore_backup = False
    if uninstall and backup.is_file():
        try:
            bak_obj = json.loads(backup.read_text(encoding="utf-8"))
            if isinstance(bak_obj, dict):
                _apply_install_dict(bak_obj)
                expected = json.dumps(bak_obj, indent=2) + "\n"
                can_restore_backup = (original_text == expected)
        except (OSError, json.JSONDecodeError):
            can_restore_backup = False

    result = {"path": str(path), "changed": changed, "plan": plan,
              "dry_run": dry_run}
    if dry_run:
        result["before"] = original_text
        result["after"] = backup.read_text(encoding="utf-8") if can_restore_backup else new_text
        return result
    if not changed:
        return result

    path.parent.mkdir(parents=True, exist_ok=True)
    if uninstall:
        if can_restore_backup:
            shutil.copyfile(backup, path)
            backup.unlink()
            return result
        if backup.is_file():
            backup.unlink()
    elif not backup.is_file() and original_text:
        backup.write_text(original_text, encoding="utf-8")
    path.write_text(new_text, encoding="utf-8")
    return result


def read_payload(stream=None) -> dict:
    """Hook stdin as a dict; an empty or invalid payload is not fatal."""
    stream = stream or sys.stdin
    try:
        text = stream.read()
    except (OSError, ValueError):
        return {}
    if not text.strip():
        return {}
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def session_start(payload: dict) -> str:
    """The digest, printed to stdout: SessionStart output enters the context."""
    try:
        conn = db.connect()
        db.init_db(conn)
        try:
            block = db.digest(conn)
        finally:
            conn.close()
    except Exception as exc:  # a hook must never break the host session
        return f"[honcho] memory unavailable: {exc}"
    return block.get("text") or ""


def session_end(payload: dict) -> dict:
    """Capture lessons from the transcript the host named, if it named one."""
    raw = str(payload.get("transcript_path") or "")
    if not raw:
        return {"skipped": "no transcript_path in hook payload"}
    path = Path(raw)
    if not path.is_file():
        return {"skipped": f"transcript not found: {raw}"}
    from . import capture
    try:
        conn = db.connect()
        try:
            db.init_db(conn)
            return capture.capture_session(
                db, conn, session_path=path, apply=True,
                session_id=str(payload.get("session_id") or ""))
        finally:
            conn.close()
    except Exception as exc:  # a hook must never break the host session
        return {"skipped": f"memory unavailable: {exc}"}
