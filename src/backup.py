"""Consistent backup and validated restore for the private audit database.

The database (private/audit.db) is the source of truth. Backups use SQLite's
online backup API (consistent snapshot including WAL), write to a temporary
file, verify integrity, and atomically publish a versioned file under
private/backups/.

Restore validates the backup file (SQLite integrity + expected schema) before
replacing the live database; the pre-restore live database is snapshotted
first, stale WAL/SHM sidecars are removed, the replacement is atomic, and the
schema is migrated with init_db().
"""
from __future__ import annotations

import os
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .config import CONFIG
from .db import SCHEMA_VERSION, init_db
from .repositories import record_event

REQUIRED_TABLES = {
    "meta", "businesses", "business_sources", "business_identity", "contacts",
    "do_not_contact", "pages", "page_content", "evidence", "candidate_issues",
    "fix_recommendations", "fix_reviews", "fix_rechecks", "research_runs",
    "ai_usage", "outreach_drafts", "outbound_messages", "inbound_messages",
    "conversations", "follow_ups", "attachments", "generated_audits",
    "approvals", "daily_summaries", "automation_runs", "events",
}


def _now_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")


def _unique_backup_path() -> Path:
    CONFIG.backup_dir.mkdir(parents=True, exist_ok=True)
    base = CONFIG.backup_dir / f"audit.db.{_now_stamp()}.bak"
    candidate = base
    counter = 1
    while candidate.exists():
        candidate = base.with_name(f"{base.name[:-4]}-{counter}.bak")
        counter += 1
    return candidate


def _sqlite_integrity_check(path: Path) -> tuple[bool, str]:
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=15)
        try:
            row = conn.execute("PRAGMA integrity_check").fetchone()
            result = str(row[0] if row else "")
            return result.lower() == "ok", result
        finally:
            conn.close()
    except Exception as exc:
        return False, str(exc)


def _remove_sidecars(path: Path) -> None:
    for suffix in ("-wal", "-shm"):
        sidecar = Path(str(path) + suffix)
        if sidecar.exists():
            try:
                sidecar.unlink()
            except OSError:
                pass


def _backup_sqlite(src_path: Path, dst_path: Path) -> None:
    src = sqlite3.connect(str(src_path), timeout=15)
    try:
        dst = sqlite3.connect(str(dst_path))
        try:
            src.backup(dst)
            # Keep the copied image self-contained: checkpoint out of WAL mode
            # so renaming only the main file never loses data or leaves
            # stale -wal/-shm sidecars behind.
            try:
                dst.execute("PRAGMA journal_mode=DELETE")
            except sqlite3.DatabaseError:
                pass
            dst.commit()
        finally:
            dst.close()
        _remove_sidecars(dst_path)
    finally:
        src.close()


def backup() -> Path:
    """Create a consistent, verified, timestamped backup of the live DB."""
    src = CONFIG.db_path
    if not src.exists():
        init_db()

    dst = _unique_backup_path()
    tmp = dst.with_name(dst.name + ".tmp")
    try:
        if tmp.exists():
            tmp.unlink()
        _backup_sqlite(src, tmp)
        ok, detail = _sqlite_integrity_check(tmp)
        if not ok:
            raise RuntimeError(f"Backup failed integrity check: {detail}")
        try:
            tmp.chmod(0o600)
        except Exception:
            pass
        os.replace(tmp, dst)
    finally:
        for stray in (tmp, Path(str(tmp) + "-wal"), Path(str(tmp) + "-shm")):
            if stray.exists():
                try:
                    stray.unlink()
                except Exception:
                    pass
    record_event(
        "backup.created",
        f"Created verified database backup {dst.name}",
        entity_type="backup", entity_id=dst.name,
    )
    return dst


def list_backups() -> list[Path]:
    """List available backups, newest first."""
    if not CONFIG.backup_dir.exists():
        return []
    backups = [
        p for p in CONFIG.backup_dir.glob("audit.db*.bak")
        if p.is_file() and not p.name.endswith(".tmp")
    ]
    return sorted(backups, key=lambda p: p.stat().st_mtime, reverse=True)


def _validate_backup(backup_path: Path) -> int:
    if not backup_path.exists() or not backup_path.is_file():
        raise FileNotFoundError(f"Backup not found: {backup_path}")
    ok, detail = _sqlite_integrity_check(backup_path)
    if not ok:
        raise ValueError(f"Backup failed SQLite integrity check: {detail}")
    conn = sqlite3.connect(f"file:{backup_path}?mode=ro", uri=True, timeout=15)
    try:
        tables = {
            row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        missing = REQUIRED_TABLES - tables
        if missing:
            raise ValueError(
                "Backup is not a compatible audit database; missing tables: "
                + ", ".join(sorted(missing))
            )
        row = conn.execute(
            "SELECT value FROM meta WHERE key='schema_version'"
        ).fetchone()
        if not row:
            raise ValueError("Backup is missing schema_version metadata")
        version = int(row[0])
        if version > SCHEMA_VERSION:
            raise ValueError(
                f"Backup schema v{version} is newer than supported v{SCHEMA_VERSION}"
            )
        return version
    finally:
        conn.close()


def _snapshot_live_db() -> Optional[Path]:
    live = CONFIG.db_path
    if not live.exists():
        return None
    try:
        return backup()
    except Exception:
        # Fallback raw snapshot (never overwrite an existing file)
        CONFIG.backup_dir.mkdir(parents=True, exist_ok=True)
        fallback = CONFIG.backup_dir / f"audit.db.pre-restore.{_now_stamp()}.bak"
        shutil.copy2(live, fallback)
        return fallback


def restore(backup_path: Path) -> None:
    """Validate and restore the live database from a backup file."""
    backup_path = Path(backup_path)
    version = _validate_backup(backup_path)

    # Preserve the current live database before replacing it (if valid).
    pre_restore_snapshot = _snapshot_live_db()

    CONFIG.db_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG.db_path.with_name(CONFIG.db_path.name + ".restore.tmp")
    try:
        for stray in (tmp, Path(str(tmp) + "-wal"), Path(str(tmp) + "-shm")):
            if stray.exists():
                stray.unlink()
        # Use the SQLite backup API to build a clean replacement image.
        _backup_sqlite(backup_path, tmp)
        ok, detail = _sqlite_integrity_check(tmp)
        if not ok:
            raise RuntimeError(f"Restore image failed integrity check: {detail}")
        # Remove stale WAL/SHM sidecars of the live DB before replacing it.
        _remove_sidecars(CONFIG.db_path)
        os.replace(tmp, CONFIG.db_path)
    finally:
        for stray in (tmp, Path(str(tmp) + "-wal"), Path(str(tmp) + "-shm")):
            if stray.exists():
                try:
                    stray.unlink()
                except Exception:
                    pass

    init_db()  # idempotent; migrates older backup schema to current
    record_event(
        "backup.restored",
        f"Restored database from {backup_path.name} (schema v{version})",
        entity_type="backup", entity_id=backup_path.name,
    )
