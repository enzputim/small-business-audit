"""Backup and restore for the private audit database.

The database (private/audit.db) is the source of truth. Backups are versioned
copies stored in private/backups/. Restore replaces the live DB from a backup
and re-initialises the schema (idempotent).
"""
from __future__ import annotations

import shutil
from datetime import datetime, timezone
from pathlib import Path

from .config import CONFIG
from .db import init_db


def _now_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


def backup() -> Path:
    """Create a timestamped backup of the live database. Returns the backup path."""
    src = CONFIG.db_path
    CONFIG.backup_dir.mkdir(parents=True, exist_ok=True)
    dst = CONFIG.backup_dir / f"audit.db.{_now_stamp()}.bak"
    if src.exists():
        shutil.copy2(src, dst)
    else:
        # Nothing to back up yet; initialise an empty DB so a backup exists
        init_db()
        shutil.copy2(src, dst)
    return dst


def list_backups() -> list[Path]:
    """List available backups, newest first."""
    if not CONFIG.backup_dir.exists():
        return []
    return sorted(
        CONFIG.backup_dir.glob("audit.db.*.bak"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )


def restore(backup_path: Path) -> None:
    """Restore the live database from a backup file and re-initialise schema."""
    if not backup_path.exists():
        raise FileNotFoundError(f"Backup not found: {backup_path}")
    shutil.copy2(backup_path, CONFIG.db_path)
    init_db()  # idempotent; ensures schema is current
