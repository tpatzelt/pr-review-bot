"""Persistent memory store using SQLite.

Stores only summaries and metadata - NEVER raw secrets or full file contents.
Memory is opt-in (disabled by default) and can be cleared.

Storage location: .pr-review-bot/memory.db in the repository root.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from pr_review_bot.redaction import redact_secrets_simple


class MemoryStore:
    """SQLite-based persistent memory store.

    Stores summaries and metadata about past reviews to help
    with repository knowledge accumulation.

    NEVER stores:
    - Raw secrets or credentials
    - Full file contents (only summaries)
    - Personal identifiable information
    """

    def __init__(self, repo_path: Path):
        """Initialize the memory store.

        Args:
            repo_path: Path to the repository root
        """
        self.repo_path = repo_path
        self.db_dir = repo_path / ".pr-review-bot"
        self.db_path = self.db_dir / "memory.db"
        self._connection: sqlite3.Connection | None = None

    def _ensure_db(self) -> sqlite3.Connection:
        """Ensure database exists and return connection."""
        if self._connection is not None:
            return self._connection

        # Create directory if needed
        self.db_dir.mkdir(parents=True, exist_ok=True)

        # Add to .gitignore if not already there
        self._ensure_gitignore()

        # Connect and create tables
        self._connection = sqlite3.connect(str(self.db_path))
        self._connection.row_factory = sqlite3.Row
        self._create_tables()

        return self._connection

    def _create_tables(self) -> None:
        """Create database tables if they don't exist."""
        conn = self._connection
        if conn is None:
            return

        conn.execute("""
            CREATE TABLE IF NOT EXISTS memory (
                key TEXT PRIMARY KEY,
                summary TEXT NOT NULL,
                metadata TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS review_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                base_ref TEXT,
                head_ref TEXT,
                pr_number INTEGER,
                findings_count INTEGER,
                risk_level TEXT,
                summary TEXT,
                created_at TEXT NOT NULL
            )
        """)

        conn.commit()

    def _ensure_gitignore(self) -> None:
        """Ensure .pr-review-bot is in .gitignore."""
        gitignore_path = self.repo_path / ".gitignore"

        entry = ".pr-review-bot/"

        if gitignore_path.exists():
            content = gitignore_path.read_text(encoding="utf-8")
            if entry not in content:
                with open(gitignore_path, "a", encoding="utf-8") as f:
                    f.write(f"\n# PR Review Bot memory\n{entry}\n")
        else:
            gitignore_path.write_text(
                f"# PR Review Bot memory\n{entry}\n", encoding="utf-8"
            )

    def store(
        self,
        key: str,
        summary: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Store or update a memory entry.

        Args:
            key: Unique key for this memory
            summary: Summary text (will be redacted for secrets)
            metadata: Optional metadata dict
        """
        conn = self._ensure_db()
        now = datetime.utcnow().isoformat()

        # Redact any secrets from summary
        safe_summary = redact_secrets_simple(summary)

        # Redact metadata values
        safe_metadata = None
        if metadata:
            safe_metadata = json.dumps(_redact_metadata(metadata))

        conn.execute(
            """
            INSERT INTO memory (key, summary, metadata, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                summary = excluded.summary,
                metadata = excluded.metadata,
                updated_at = excluded.updated_at
            """,
            (key, safe_summary, safe_metadata, now, now),
        )
        conn.commit()

    def get(self, key: str) -> dict[str, Any] | None:
        """Get a memory entry by key.

        Args:
            key: Memory key

        Returns:
            Dict with summary and metadata, or None if not found
        """
        conn = self._ensure_db()
        cursor = conn.execute(
            "SELECT * FROM memory WHERE key = ?",
            (key,),
        )
        row = cursor.fetchone()

        if row is None:
            return None

        result = dict(row)
        if result.get("metadata"):
            result["metadata"] = json.loads(result["metadata"])
        return result

    def get_all(self) -> list[dict[str, Any]]:
        """Get all memory entries.

        Returns:
            List of memory entry dicts
        """
        conn = self._ensure_db()
        cursor = conn.execute("SELECT * FROM memory ORDER BY updated_at DESC")

        results = []
        for row in cursor:
            entry = dict(row)
            if entry.get("metadata"):
                entry["metadata"] = json.loads(entry["metadata"])
            results.append(entry)

        return results

    def delete(self, key: str) -> bool:
        """Delete a memory entry.

        Args:
            key: Memory key

        Returns:
            True if deleted, False if not found
        """
        conn = self._ensure_db()
        cursor = conn.execute("DELETE FROM memory WHERE key = ?", (key,))
        conn.commit()
        return cursor.rowcount > 0

    def clear(self) -> None:
        """Clear all memory entries."""
        conn = self._ensure_db()
        conn.execute("DELETE FROM memory")
        conn.execute("DELETE FROM review_history")
        conn.commit()

    def store_review_history(
        self,
        base_ref: str,
        head_ref: str,
        pr_number: int | None,
        findings_count: int,
        risk_level: str,
        summary: str,
    ) -> None:
        """Store a review history entry.

        Args:
            base_ref: Base ref
            head_ref: Head ref
            pr_number: PR number (if GitHub PR)
            findings_count: Number of findings
            risk_level: Risk level assessment
            summary: Brief summary (will be redacted)
        """
        conn = self._ensure_db()
        now = datetime.utcnow().isoformat()

        # Redact secrets
        safe_summary = redact_secrets_simple(summary)

        conn.execute(
            """
            INSERT INTO review_history
            (base_ref, head_ref, pr_number, findings_count, risk_level, summary, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                base_ref,
                head_ref,
                pr_number,
                findings_count,
                risk_level,
                safe_summary,
                now,
            ),
        )
        conn.commit()

    def get_review_history(self, limit: int = 10) -> list[dict[str, Any]]:
        """Get recent review history.

        Args:
            limit: Maximum number of entries to return

        Returns:
            List of review history entries
        """
        conn = self._ensure_db()
        cursor = conn.execute(
            "SELECT * FROM review_history ORDER BY created_at DESC LIMIT ?",
            (limit,),
        )
        return [dict(row) for row in cursor]

    def get_repo_summary(self) -> dict[str, Any]:
        """Get a summary of stored repository knowledge.

        Returns:
            Dict with counts and recent history
        """
        conn = self._ensure_db()

        # Count memories
        cursor = conn.execute("SELECT COUNT(*) FROM memory")
        memory_count = cursor.fetchone()[0]

        # Count reviews
        cursor = conn.execute("SELECT COUNT(*) FROM review_history")
        review_count = cursor.fetchone()[0]

        # Get recent reviews
        cursor = conn.execute(
            """
            SELECT base_ref, head_ref, pr_number, findings_count, risk_level, created_at
            FROM review_history
            ORDER BY created_at DESC
            LIMIT 5
            """
        )
        recent_reviews = [dict(row) for row in cursor]

        return {
            "memory_count": memory_count,
            "review_count": review_count,
            "recent_reviews": recent_reviews,
            "db_path": str(self.db_path),
        }

    def close(self) -> None:
        """Close database connection."""
        if self._connection:
            self._connection.close()
            self._connection = None

    def __enter__(self) -> "MemoryStore":
        return self

    def __exit__(self, *args) -> None:
        self.close()


def _redact_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
    """Recursively redact secrets from metadata dict."""
    result = {}

    sensitive_keys = {
        "password",
        "passwd",
        "secret",
        "token",
        "api_key",
        "apikey",
        "auth",
        "credential",
        "private_key",
        "access_key",
    }

    for key, value in metadata.items():
        key_lower = key.lower()

        if any(s in key_lower for s in sensitive_keys):
            result[key] = "[REDACTED]"
        elif isinstance(value, dict):
            result[key] = _redact_metadata(value)
        elif isinstance(value, str):
            result[key] = redact_secrets_simple(value)
        elif isinstance(value, list):
            result[key] = [
                _redact_metadata(v)
                if isinstance(v, dict)
                else redact_secrets_simple(v)
                if isinstance(v, str)
                else v
                for v in value
            ]
        else:
            result[key] = value

    return result


class InMemoryStore:
    """In-memory store for session-only memory.

    Used when persistent memory is disabled (default).
    """

    def __init__(self):
        self._data: dict[str, dict[str, Any]] = {}

    def store(
        self,
        key: str,
        summary: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Store a memory entry."""
        self._data[key] = {
            "summary": redact_secrets_simple(summary),
            "metadata": _redact_metadata(metadata) if metadata else None,
            "created_at": datetime.utcnow().isoformat(),
        }

    def get(self, key: str) -> dict[str, Any] | None:
        """Get a memory entry."""
        return self._data.get(key)

    def get_all(self) -> list[dict[str, Any]]:
        """Get all entries."""
        return [{"key": k, **v} for k, v in self._data.items()]

    def delete(self, key: str) -> bool:
        """Delete an entry."""
        if key in self._data:
            del self._data[key]
            return True
        return False

    def clear(self) -> None:
        """Clear all entries."""
        self._data.clear()
