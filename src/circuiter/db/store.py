"""SQLite/PostgreSQL persistence layer for users, sessions, API keys, boards, and async jobs."""

from __future__ import annotations

import datetime as _dt
import hashlib
import hmac
import json
import secrets
import sqlite3
import threading
import uuid
from pathlib import Path
from typing import Any, Optional

LOCAL_USER_ID = "local"


def _utc_now() -> str:
    return _dt.datetime.now(tz=_dt.timezone.utc).isoformat()


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def hash_password(password: str) -> str:
    """Hash a password with salted scrypt (stdlib only, no external dependency)."""
    salt = secrets.token_hex(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt.encode("utf-8"), n=16384, r=8, p=1, dklen=32)
    return f"scrypt$16384$8$1${salt}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    """Timing-safe verification of a password against a stored scrypt hash."""
    try:
        scheme, n_s, r_s, p_s, salt, expected_hex = stored.split("$", 5)
        if scheme != "scrypt":
            return False
        dk = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt.encode("utf-8"),
            n=int(n_s),
            r=int(r_s),
            p=int(p_s),
            dklen=32,
        )
        return hmac.compare_digest(dk.hex(), expected_hex)
    except Exception:
        return False


_SCHEMA_SQL = [
    """
    CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY,
        email TEXT NOT NULL UNIQUE,
        password_hash TEXT NOT NULL,
        display_name TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS sessions (
        token_hash TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS api_keys (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        name TEXT NOT NULL,
        key_prefix TEXT NOT NULL,
        key_hash TEXT NOT NULL UNIQUE,
        created_at TEXT NOT NULL,
        last_used_at TEXT,
        revoked_at TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS boards (
        board_id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        project_name TEXT NOT NULL,
        version INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        state_json TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS jobs (
        job_id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        board_id TEXT,
        kind TEXT NOT NULL,
        status TEXT NOT NULL,
        progress_pct INTEGER NOT NULL DEFAULT 0,
        stage TEXT NOT NULL DEFAULT 'queued',
        message TEXT NOT NULL DEFAULT '',
        result_json TEXT,
        error TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS job_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        job_id TEXT NOT NULL,
        event_type TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_boards_user_updated ON boards (user_id, updated_at)",
    "CREATE INDEX IF NOT EXISTS idx_jobs_user_created ON jobs (user_id, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_job_events_job_id ON job_events (job_id, id)",
]


class DatabaseStore:
    """Thread-safe SQLite (default) or PostgreSQL (`DATABASE_URL`) persistence backend."""

    def __init__(self, db_url: str | Path) -> None:
        raw = str(db_url)
        self._lock = threading.RLock()
        self._is_postgres = raw.startswith(("postgresql://", "postgres://"))
        self.db_url = raw

        if self._is_postgres:
            try:
                import psycopg  # type: ignore[import-not-found]
                from psycopg.rows import dict_row  # type: ignore[import-not-found]
            except ImportError as exc:
                raise RuntimeError(
                    "PostgreSQL DATABASE_URL configured, but `psycopg` is not installed. "
                    "Install `psycopg[binary]` or use a `sqlite:///...` database URL."
                ) from exc
            self._pg_mod = psycopg
            self._pg_dict_row = dict_row
            self._sqlite_path: Optional[Path] = None
        else:
            if raw.startswith("sqlite:///"):
                db_path = Path(raw[len("sqlite:///") :])
            else:
                db_path = Path(raw)
            db_path.parent.mkdir(parents=True, exist_ok=True)
            self._sqlite_path = db_path
            self._pg_mod = None
            self._pg_dict_row = None

        self._init_schema()

    @property
    def backend(self) -> str:
        return "postgres" if self._is_postgres else "sqlite"

    def _connect(self) -> Any:
        if self._is_postgres:
            return self._pg_mod.connect(self.db_url, row_factory=self._pg_dict_row)
        assert self._sqlite_path is not None
        conn = sqlite3.connect(str(self._sqlite_path), timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _sql(self, query: str) -> str:
        if self._is_postgres:
            return query.replace("?", "%s").replace("INTEGER PRIMARY KEY AUTOINCREMENT", "SERIAL PRIMARY KEY")
        return query

    def _execute(self, query: str, params: tuple[Any, ...] = (), *, fetch: str = "none") -> Any:
        sql = self._sql(query)
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.cursor()
                cur.execute(sql, params)
                if fetch == "one":
                    row = cur.fetchone()
                    conn.commit()
                    return dict(row) if row is not None else None
                if fetch == "all":
                    rows = cur.fetchall()
                    conn.commit()
                    return [dict(r) for r in rows]
                conn.commit()
                return getattr(cur, "lastrowid", None)
            finally:
                conn.close()

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.cursor()
                for stmt in _SCHEMA_SQL:
                    cur.execute(self._sql(stmt))
                conn.commit()
            finally:
                conn.close()

    # ── Users & Sessions ────────────────────────────────────────────────────

    def create_user(self, email: str, password: str, display_name: Optional[str] = None) -> dict[str, Any]:
        norm_email = email.strip().lower()
        if not norm_email or "@" not in norm_email:
            raise ValueError("A valid email address is required.")
        if len(password) < 8:
            raise ValueError("Password must be at least 8 characters.")
        existing = self.get_user_by_email(norm_email)
        if existing is not None:
            raise ValueError("An account with this email already exists.")
        user_id = f"usr_{uuid.uuid4().hex[:12]}"
        name = (display_name or norm_email.split("@", 1)[0]).strip()[:80] or "User"
        now = _utc_now()
        self._execute(
            "INSERT INTO users (id, email, password_hash, display_name, created_at) VALUES (?, ?, ?, ?, ?)",
            (user_id, norm_email, hash_password(password), name, now),
        )
        return {"id": user_id, "email": norm_email, "display_name": name, "created_at": now}

    def get_user(self, user_id: str) -> Optional[dict[str, Any]]:
        row = self._execute(
            "SELECT id, email, display_name, created_at FROM users WHERE id = ?",
            (user_id,),
            fetch="one",
        )
        return row

    def get_user_by_email(self, email: str) -> Optional[dict[str, Any]]:
        return self._execute(
            "SELECT id, email, password_hash, display_name, created_at FROM users WHERE email = ?",
            (email.strip().lower(),),
            fetch="one",
        )

    def authenticate_user(self, email: str, password: str) -> Optional[dict[str, Any]]:
        row = self.get_user_by_email(email)
        if row is None or not verify_password(password, row["password_hash"]):
            return None
        return {
            "id": row["id"],
            "email": row["email"],
            "display_name": row["display_name"],
            "created_at": row["created_at"],
        }

    def create_session(self, user_id: str, *, ttl_hours: int = 24 * 14) -> tuple[str, str]:
        token = f"ses_{secrets.token_urlsafe(32)}"
        now = _dt.datetime.now(tz=_dt.timezone.utc)
        expires = (now + _dt.timedelta(hours=ttl_hours)).isoformat()
        self._execute(
            "INSERT INTO sessions (token_hash, user_id, expires_at, created_at) VALUES (?, ?, ?, ?)",
            (_sha256(token), user_id, expires, now.isoformat()),
        )
        return token, expires

    def get_user_by_session(self, token: str) -> Optional[dict[str, Any]]:
        row = self._execute(
            """
            SELECT u.id, u.email, u.display_name, u.created_at, s.expires_at
            FROM sessions s JOIN users u ON u.id = s.user_id
            WHERE s.token_hash = ?
            """,
            (_sha256(token),),
            fetch="one",
        )
        if row is None:
            return None
        if row["expires_at"] < _utc_now():
            self.revoke_session(token)
            return None
        return {
            "id": row["id"],
            "email": row["email"],
            "display_name": row["display_name"],
            "created_at": row["created_at"],
        }

    def revoke_session(self, token: str) -> None:
        self._execute("DELETE FROM sessions WHERE token_hash = ?", (_sha256(token),))

    # ── API Keys (Hosted Studio & Hosted /mcp) ──────────────────────────────

    def create_api_key(self, user_id: str, name: str = "default") -> dict[str, Any]:
        key_id = f"key_{uuid.uuid4().hex[:12]}"
        secret = f"circ_{secrets.token_urlsafe(32)}"
        prefix = secret[:12]
        now = _utc_now()
        clean_name = (name.strip() or "default")[:64]
        self._execute(
            """
            INSERT INTO api_keys (id, user_id, name, key_prefix, key_hash, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (key_id, user_id, clean_name, prefix, _sha256(secret), now),
        )
        return {
            "id": key_id,
            "name": clean_name,
            "key_prefix": prefix,
            "api_key": secret,
            "created_at": now,
        }

    def list_api_keys(self, user_id: str) -> list[dict[str, Any]]:
        return self._execute(
            """
            SELECT id, name, key_prefix, created_at, last_used_at, revoked_at
            FROM api_keys
            WHERE user_id = ?
            ORDER BY created_at DESC
            """,
            (user_id,),
            fetch="all",
        )

    def revoke_api_key(self, user_id: str, key_id: str) -> bool:
        existing = self._execute(
            "SELECT id FROM api_keys WHERE id = ? AND user_id = ? AND revoked_at IS NULL",
            (key_id, user_id),
            fetch="one",
        )
        if existing is None:
            return False
        self._execute(
            "UPDATE api_keys SET revoked_at = ? WHERE id = ? AND user_id = ?",
            (_utc_now(), key_id, user_id),
        )
        return True

    def get_user_by_api_key(self, api_key: str) -> Optional[dict[str, Any]]:
        row = self._execute(
            """
            SELECT u.id, u.email, u.display_name, u.created_at, k.id AS key_id
            FROM api_keys k JOIN users u ON u.id = k.user_id
            WHERE k.key_hash = ? AND k.revoked_at IS NULL
            """,
            (_sha256(api_key),),
            fetch="one",
        )
        if row is None:
            return None
        self._execute("UPDATE api_keys SET last_used_at = ? WHERE id = ?", (_utc_now(), row["key_id"]))
        return {
            "id": row["id"],
            "email": row["email"],
            "display_name": row["display_name"],
            "created_at": row["created_at"],
        }

    # ── Boards (Per-User Workspace Index & State Persistence) ───────────────

    def upsert_board(self, board_id: str, user_id: str, state: dict[str, Any]) -> None:
        now = _utc_now()
        ir = state.get("ir") or {}
        project_name = str(ir.get("project_name", board_id))
        version = int(state.get("version", 1))
        created_at = str(state.get("created_at") or now)
        updated_at = str(state.get("updated_at") or now)
        blob = json.dumps(state)
        existing = self._execute("SELECT board_id FROM boards WHERE board_id = ?", (board_id,), fetch="one")
        if existing is None:
            self._execute(
                """
                INSERT INTO boards (board_id, user_id, project_name, version, created_at, updated_at, state_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (board_id, user_id, project_name, version, created_at, updated_at, blob),
            )
        else:
            self._execute(
                """
                UPDATE boards
                SET project_name = ?, version = ?, updated_at = ?, state_json = ?
                WHERE board_id = ? AND user_id = ?
                """,
                (project_name, version, updated_at, blob, board_id, user_id),
            )

    def get_board(self, board_id: str, *, user_id: Optional[str] = None) -> Optional[dict[str, Any]]:
        if user_id is not None:
            row = self._execute(
                "SELECT board_id, user_id, state_json FROM boards WHERE board_id = ? AND user_id = ?",
                (board_id, user_id),
                fetch="one",
            )
        else:
            row = self._execute(
                "SELECT board_id, user_id, state_json FROM boards WHERE board_id = ?",
                (board_id,),
                fetch="one",
            )
        if row is None:
            return None
        return json.loads(row["state_json"])

    def get_board_owner(self, board_id: str) -> Optional[str]:
        row = self._execute("SELECT user_id FROM boards WHERE board_id = ?", (board_id,), fetch="one")
        return str(row["user_id"]) if row is not None else None

    def list_boards(self, user_id: str) -> list[dict[str, Any]]:
        rows = self._execute(
            """
            SELECT board_id, project_name, version, created_at, updated_at, state_json
            FROM boards
            WHERE user_id = ?
            ORDER BY updated_at DESC
            """,
            (user_id,),
            fetch="all",
        )
        out: list[dict[str, Any]] = []
        for r in rows:
            st = json.loads(r["state_json"])
            ir = st.get("ir") or {}
            out.append(
                {
                    "board_id": r["board_id"],
                    "project_name": r["project_name"],
                    "summary_simple": ir.get("summary_simple", ""),
                    "component_count": len(ir.get("components", [])),
                    "components": len(ir.get("components", [])),
                    "nets": len(ir.get("nets", [])),
                    "version": r["version"],
                    "updated_at": r["updated_at"],
                }
            )
        return out

    def fail_stale_jobs(self, reason: str = "Server restarted before job completed.") -> int:
        """Mark any leftover queued/running jobs from a previous process as failed."""
        rows = self._execute(
            "SELECT job_id FROM jobs WHERE status IN ('queued', 'running')",
            (),
            fetch="all",
        )
        now = _utc_now()
        for r in rows:
            jid = str(r["job_id"])
            self.append_job_event(
                jid,
                "failed",
                {"job_id": jid, "status": "failed", "stage": "failed", "error": reason},
            )
            self._execute(
                "UPDATE jobs SET status = 'failed', stage = 'failed', message = ?, error = ?, updated_at = ? WHERE job_id = ?",
                (reason, reason, now, jid),
            )
        return len(rows)

    def finish_job_atomically(
        self,
        job_id: str,
        *,
        status: str,
        progress_pct: Optional[int] = None,
        stage: str,
        message: str,
        event_type: str,
        event_payload: dict[str, Any],
        board_id: Optional[str] = None,
        result: Optional[dict[str, Any]] = None,
        error: Optional[str] = None,
    ) -> None:
        """Commit the terminal job_event and jobs.status update in a single transaction."""
        now = _utc_now()
        p = "%s" if self._is_postgres else "?"
        sets = ["status = ?", "stage = ?", "message = ?", "updated_at = ?"]
        params: list[Any] = [status, stage, message, now]
        if progress_pct is not None:
            sets.append("progress_pct = ?")
            params.append(progress_pct)
        if board_id is not None:
            sets.append("board_id = ?")
            params.append(board_id)
        if result is not None:
            sets.append("result_json = ?")
            params.append(json.dumps(result))
        if error is not None:
            sets.append("error = ?")
            params.append(error)
        params.append(job_id)
        upd_sql = f"UPDATE jobs SET {', '.join(sets)} WHERE job_id = ?"
        ins_sql = "INSERT INTO job_events (job_id, event_type, payload_json, created_at) VALUES (?, ?, ?, ?)"
        if self._is_postgres:
            upd_sql = upd_sql.replace("?", p)
            ins_sql = ins_sql.replace("?", p)
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.cursor()
                cur.execute(ins_sql, (job_id, event_type, json.dumps(event_payload), now))
                cur.execute(upd_sql, tuple(params))
                conn.commit()
            finally:
                conn.close()

    # ── Async Background Jobs & SSE Events ──────────────────────────────────

    def create_job(
        self,
        *,
        user_id: str,
        kind: str,
        board_id: Optional[str] = None,
        message: str = "Queued",
    ) -> dict[str, Any]:
        job_id = f"job_{uuid.uuid4().hex[:12]}"
        now = _utc_now()
        self._execute(
            """
            INSERT INTO jobs (job_id, user_id, board_id, kind, status, progress_pct, stage, message, created_at, updated_at)
            VALUES (?, ?, ?, ?, 'queued', 0, 'queued', ?, ?, ?)
            """,
            (job_id, user_id, board_id, kind, message, now, now),
        )
        self.append_job_event(
            job_id,
            "progress",
            {"job_id": job_id, "status": "queued", "progress_pct": 0, "stage": "queued", "message": message},
        )
        return self.get_job(job_id, user_id=user_id) or {}

    def update_job(
        self,
        job_id: str,
        *,
        status: Optional[str] = None,
        progress_pct: Optional[int] = None,
        stage: Optional[str] = None,
        message: Optional[str] = None,
        board_id: Optional[str] = None,
        result: Optional[dict[str, Any]] = None,
        error: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        cur = self.get_job(job_id)
        if cur is None:
            return None
        new_status = status if status is not None else cur["status"]
        new_pct = int(progress_pct) if progress_pct is not None else int(cur["progress_pct"])
        new_stage = stage if stage is not None else cur["stage"]
        new_msg = message if message is not None else cur["message"]
        new_bid = board_id if board_id is not None else cur["board_id"]
        new_res = json.dumps(result) if result is not None else (json.dumps(cur["result"]) if cur["result"] is not None else None)
        new_err = error if error is not None else cur["error"]
        now = _utc_now()
        self._execute(
            """
            UPDATE jobs
            SET status = ?, progress_pct = ?, stage = ?, message = ?, board_id = ?, result_json = ?, error = ?, updated_at = ?
            WHERE job_id = ?
            """,
            (new_status, new_pct, new_stage, new_msg, new_bid, new_res, new_err, now, job_id),
        )
        return self.get_job(job_id)

    def append_job_event(self, job_id: str, event_type: str, payload: dict[str, Any]) -> dict[str, Any]:
        now = _utc_now()
        eid = self._execute(
            "INSERT INTO job_events (job_id, event_type, payload_json, created_at) VALUES (?, ?, ?, ?)",
            (job_id, event_type, json.dumps(payload), now),
        )
        return {"id": eid, "job_id": job_id, "event_type": event_type, "payload": payload, "created_at": now}

    def get_job(self, job_id: str, *, user_id: Optional[str] = None) -> Optional[dict[str, Any]]:
        if user_id is not None:
            row = self._execute(
                "SELECT * FROM jobs WHERE job_id = ? AND user_id = ?",
                (job_id, user_id),
                fetch="one",
            )
        else:
            row = self._execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,), fetch="one")
        if row is None:
            return None
        row["result"] = json.loads(row["result_json"]) if row.get("result_json") else None
        row.pop("result_json", None)
        return row

    def list_jobs(self, user_id: str, *, limit: int = 30) -> list[dict[str, Any]]:
        rows = self._execute(
            "SELECT * FROM jobs WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
            (user_id, limit),
            fetch="all",
        )
        for r in rows:
            r["result"] = json.loads(r["result_json"]) if r.get("result_json") else None
            r.pop("result_json", None)
        return rows

    def list_job_events(self, job_id: str, *, after_id: int = 0) -> list[dict[str, Any]]:
        rows = self._execute(
            "SELECT id, job_id, event_type, payload_json, created_at FROM job_events WHERE job_id = ? AND id > ? ORDER BY id ASC",
            (job_id, after_id),
            fetch="all",
        )
        return [
            {
                "id": r["id"],
                "job_id": r["job_id"],
                "event_type": r["event_type"],
                "payload": json.loads(r["payload_json"]),
                "created_at": r["created_at"],
            }
            for r in rows
        ]
