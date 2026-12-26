"""High-concurrency SQLite storage repository for candidate applications and audit telemetry."""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_DB_PATH = "results/automator.db"


class SQLiteRepository:
    """Manages transactional SQLite storage with Write-Ahead Logging (WAL) mode."""

    def __init__(self, db_path: str | Path = DEFAULT_DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _get_connection(self) -> sqlite3.Connection:
        """Returns a thread-safe connection with WAL mode and row factory configured."""
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        return conn

    def _init_db(self) -> None:
        """Initializes tables and indexes if they do not exist."""
        with self._get_connection() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS profiles (
                    profile_id TEXT PRIMARY KEY,
                    name TEXT,
                    created_at TEXT,
                    updated_at TEXT,
                    is_active INTEGER DEFAULT 0,
                    config_json TEXT
                );

                CREATE TABLE IF NOT EXISTS applications (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    profile_id TEXT DEFAULT 'default',
                    job_id TEXT,
                    job_title TEXT,
                    company TEXT,
                    location TEXT,
                    result INTEGER,
                    reason TEXT,
                    timestamp TEXT,
                    source TEXT DEFAULT 'easy_apply',
                    details_json TEXT,
                    UNIQUE(profile_id, job_id)
                );

                CREATE INDEX IF NOT EXISTS idx_apps_profile_job ON applications(profile_id, job_id);
                CREATE INDEX IF NOT EXISTS idx_apps_timestamp ON applications(timestamp);

                CREATE TABLE IF NOT EXISTS qa_audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    profile_id TEXT DEFAULT 'default',
                    job_id TEXT,
                    question_text TEXT,
                    answer_text TEXT,
                    tier TEXT,
                    rule_id TEXT,
                    timestamp TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_qa_profile_job ON qa_audit_log(profile_id, job_id);

                CREATE TABLE IF NOT EXISTS session_metrics (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    profile_id TEXT DEFAULT 'default',
                    session_start TEXT,
                    session_end TEXT,
                    jobs_processed INTEGER,
                    jobs_submitted INTEGER,
                    jobs_failed INTEGER,
                    duration_seconds REAL,
                    metrics_json TEXT
                );
            """)

    def upsert_profile(
        self,
        profile_id: str,
        name: str = "",
        is_active: bool = False,
        config_data: dict[str, Any] | None = None,
    ) -> None:
        """Registers or updates a profile record in SQLite."""
        pid = (profile_id or "default").strip()
        now = datetime.now().isoformat()
        cfg_str = json.dumps(config_data or {}, ensure_ascii=False)

        with self._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO profiles (profile_id, name, created_at, updated_at, is_active, config_json)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(profile_id) DO UPDATE SET
                    name = CASE WHEN excluded.name != '' THEN excluded.name ELSE profiles.name END,
                    updated_at = excluded.updated_at,
                    is_active = excluded.is_active,
                    config_json = CASE WHEN excluded.config_json != '{}' THEN excluded.config_json ELSE profiles.config_json END;
                """,
                (pid, name, now, now, 1 if is_active else 0, cfg_str),
            )

    def record_application(
        self, record: dict[str, Any], profile_id: str = "default"
    ) -> None:
        """Inserts or updates an application result record."""
        pid = (profile_id or record.get("profile_id") or "default").strip()
        job_id = str(record.get("job_id") or "").strip()
        job_title = str(record.get("job_title") or record.get("title") or "")
        company = str(record.get("company") or "")
        location = str(record.get("location") or "")
        result_int = 1 if bool(record.get("result")) else 0
        reason = str(record.get("reason") or "")
        timestamp = str(record.get("timestamp") or datetime.now().isoformat())
        source = str(record.get("source") or "easy_apply")
        details_json = json.dumps(record, ensure_ascii=False)

        with self._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO applications (profile_id, job_id, job_title, company, location, result, reason, timestamp, source, details_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(profile_id, job_id) DO UPDATE SET
                    result = excluded.result,
                    reason = excluded.reason,
                    timestamp = excluded.timestamp,
                    details_json = excluded.details_json;
                """,
                (
                    pid,
                    job_id,
                    job_title,
                    company,
                    location,
                    result_int,
                    reason,
                    timestamp,
                    source,
                    details_json,
                ),
            )

    def record_qa_resolution(
        self, qa_record: dict[str, Any], profile_id: str = "default"
    ) -> None:
        """Logs a question-answering resolution entry."""
        pid = (profile_id or qa_record.get("profile_id") or "default").strip()
        job_id = str(qa_record.get("job_id") or "")
        question = str(qa_record.get("question") or qa_record.get("question_text") or "")
        answer = str(qa_record.get("answer") or qa_record.get("answer_text") or "")
        tier = str(qa_record.get("tier") or "deterministic")
        rule_id = str(qa_record.get("rule_id") or "")
        timestamp = str(qa_record.get("timestamp") or datetime.now().isoformat())

        with self._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO qa_audit_log (profile_id, job_id, question_text, answer_text, tier, rule_id, timestamp)
                VALUES (?, ?, ?, ?, ?, ?, ?);
                """,
                (pid, job_id, question, answer, tier, rule_id, timestamp),
            )

    def record_session_metrics(
        self, metrics: dict[str, Any], profile_id: str = "default"
    ) -> None:
        """Persists end-of-session metrics."""
        pid = (profile_id or metrics.get("profile_id") or "default").strip()
        start = str(metrics.get("session_start") or "")
        end = str(metrics.get("session_end") or datetime.now().isoformat())
        processed = int(metrics.get("jobs_processed", 0))
        submitted = int(metrics.get("jobs_submitted", 0))
        failed = int(metrics.get("jobs_failed", 0))
        duration = float(metrics.get("duration_seconds", 0.0))
        meta_json = json.dumps(metrics, ensure_ascii=False)

        with self._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO session_metrics (profile_id, session_start, session_end, jobs_processed, jobs_submitted, jobs_failed, duration_seconds, metrics_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (pid, start, end, processed, submitted, failed, duration, meta_json),
            )

    def get_applications(
        self,
        profile_id: str | None = None,
        limit: int = 100,
        result: bool | None = None,
    ) -> list[dict[str, Any]]:
        """Retrieves historical application records with optional profile and result filtering."""
        query = "SELECT * FROM applications WHERE 1=1"
        params: list[Any] = []

        if profile_id:
            query += " AND profile_id = ?"
            params.append(profile_id)

        if result is not None:
            query += " AND result = ?"
            params.append(1 if result else 0)

        query += " ORDER BY id DESC LIMIT ?"
        params.append(limit)

        with self._get_connection() as conn:
            rows = conn.execute(query, params).fetchall()
            return [dict(row) for row in rows]

    def get_profile_analytics(self, profile_id: str | None = None) -> dict[str, Any]:
        """Calculates conversion metrics and aggregates for a profile or across all profiles."""
        where_clause = ""
        params: list[Any] = []
        if profile_id:
            where_clause = " WHERE profile_id = ?"
            params.append(profile_id)

        with self._get_connection() as conn:
            summary_row = conn.execute(
                f"""
                SELECT
                    COUNT(*) as total_processed,
                    SUM(CASE WHEN result = 1 THEN 1 ELSE 0 END) as total_submitted,
                    SUM(CASE WHEN result = 0 THEN 1 ELSE 0 END) as total_failed
                FROM applications{where_clause};
                """,
                params,
            ).fetchone()

            total_processed = summary_row["total_processed"] or 0
            total_submitted = summary_row["total_submitted"] or 0
            total_failed = summary_row["total_failed"] or 0
            success_rate = (
                round((total_submitted / total_processed) * 100.0, 1)
                if total_processed > 0
                else 0.0
            )

            # Top Companies
            top_companies_rows = conn.execute(
                f"""
                SELECT company, COUNT(*) as count
                FROM applications
                {where_clause}
                GROUP BY company
                ORDER BY count DESC
                LIMIT 5;
                """,
                params,
            ).fetchall()

            top_companies = [dict(r) for r in top_companies_rows]

            # Top Titles
            top_titles_rows = conn.execute(
                f"""
                SELECT job_title, COUNT(*) as count
                FROM applications
                {where_clause}
                GROUP BY job_title
                ORDER BY count DESC
                LIMIT 5;
                """,
                params,
            ).fetchall()

            top_titles = [dict(r) for r in top_titles_rows]

            return {
                "profile_id": profile_id or "all",
                "total_processed": total_processed,
                "total_submitted": total_submitted,
                "total_failed": total_failed,
                "success_rate_pct": success_rate,
                "top_companies": top_companies,
                "top_titles": top_titles,
            }

    def load_recent_applied_ids(
        self, profile_id: str | None = None, days: int = 2
    ) -> list[str]:
        """Loads job IDs applied within the specified day window for deduplication."""
        threshold = (datetime.now() - timedelta(days=days)).isoformat()
        query = "SELECT DISTINCT job_id FROM applications WHERE timestamp >= ? AND job_id != ''"
        params: list[Any] = [threshold]

        if profile_id:
            query += " AND profile_id = ?"
            params.append(profile_id)

        with self._get_connection() as conn:
            rows = conn.execute(query, params).fetchall()
            return [str(row["job_id"]) for row in rows if row["job_id"]]
