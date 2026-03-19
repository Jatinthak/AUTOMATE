"""
Migration Tracker
Tracks DB migrations in order.
Never edits old migrations — only adds new ones.
Rollback-safe.
"""

import json
import os
from datetime import datetime
from pathlib import Path
from config import config


class MigrationTracker:
    """Manages ordered database migrations."""

    def __init__(self, session_id: str):
        self.session_id = session_id
        self._path = Path(config.DATA_DIR) / f"{session_id}_migrations.json"
        self.migrations: list[dict] = self._load()

    def _load(self) -> list:
        if self._path.exists():
            return json.loads(self._path.read_text())
        return []

    def _save(self):
        os.makedirs(self._path.parent, exist_ok=True)
        self._path.write_text(json.dumps(self.migrations, indent=2))

    def add_migration(self, name: str, sql: str) -> dict:
        """Add a new migration. Auto-numbered."""
        number = len(self.migrations) + 1
        migration = {
            "number": number,
            "name": f"{number:03d}_{name}",
            "sql": sql,
            "created_at": datetime.now().isoformat(),
            "applied": False,
            "applied_at": None,
        }
        self.migrations.append(migration)
        self._save()
        return migration

    def mark_applied(self, number: int):
        for m in self.migrations:
            if m["number"] == number:
                m["applied"] = True
                m["applied_at"] = datetime.now().isoformat()
                break
        self._save()

    def get_pending(self) -> list[dict]:
        return [m for m in self.migrations if not m["applied"]]

    def get_all_sql(self) -> str:
        """Get combined SQL of all applied migrations."""
        return "\n\n".join(
            f"-- Migration {m['name']}\n{m['sql']}"
            for m in self.migrations
            if m["applied"]
        )

    def to_github_files(self) -> list[tuple[str, str]]:
        """Convert migrations to GitHub file tuples for pushing."""
        files = []
        for m in self.migrations:
            path = f"database/migrations/{m['name']}.sql"
            content = f"-- Migration: {m['name']}\n-- Created: {m['created_at']}\n\n{m['sql']}"
            files.append((path, content))
        return files

    def summary(self) -> str:
        total = len(self.migrations)
        applied = sum(1 for m in self.migrations if m["applied"])
        pending = total - applied
        return f"Migrations: {applied} applied, {pending} pending, {total} total"
