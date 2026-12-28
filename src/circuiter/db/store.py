"""SQLite/PostgreSQL persistence layer for users, sessions, API keys, boards, and async jobs."""

from __future__ import annotations

import datetime as _dt
import hashlib
import hmac
import json
import os
import queue
import secrets
import sqlite3
import threading
import uuid
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional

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
        auth_provider TEXT NOT NULL DEFAULT 'password',
        google_sub TEXT,
        avatar_url TEXT,
        is_admin INTEGER NOT NULL DEFAULT 0,
        self_improve_opt_in INTEGER NOT NULL DEFAULT 0,
        credit_balance_cents INTEGER NOT NULL DEFAULT 0,
        trial_builds_used INTEGER NOT NULL DEFAULT 0,
        trial_advisor_used INTEGER NOT NULL DEFAULT 0,
        total_tokens_used INTEGER NOT NULL DEFAULT 0,
        total_spent_cents INTEGER NOT NULL DEFAULT 0,
        last_login_at TEXT,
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
    """
    CREATE TABLE IF NOT EXISTS chat_threads (
        thread_id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        board_id TEXT,
        title TEXT NOT NULL,
        mode TEXT NOT NULL DEFAULT 'advisor',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS chat_messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        thread_id TEXT NOT NULL,
        role TEXT NOT NULL,
        content TEXT NOT NULL,
        meta_json TEXT,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS user_memories (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        category TEXT NOT NULL,
        mem_key TEXT NOT NULL,
        mem_value TEXT NOT NULL,
        source TEXT NOT NULL DEFAULT 'auto',
        confidence REAL NOT NULL DEFAULT 0.8,
        updated_at TEXT NOT NULL,
        UNIQUE(user_id, mem_key)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS prompt_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id TEXT NOT NULL,
        thread_id TEXT,
        board_id TEXT,
        kind TEXT NOT NULL,
        prompt TEXT NOT NULL,
        provider TEXT NOT NULL DEFAULT 'demo',
        model TEXT NOT NULL DEFAULT '',
        succeeded INTEGER NOT NULL DEFAULT 1,
        erc_errors INTEGER NOT NULL DEFAULT 0,
        drc_errors INTEGER NOT NULL DEFAULT 0,
        component_count INTEGER NOT NULL DEFAULT 0,
        tags_json TEXT NOT NULL DEFAULT '[]',
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS usage_ledger (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id TEXT NOT NULL,
        kind TEXT NOT NULL,
        board_id TEXT,
        prompt_preview TEXT NOT NULL DEFAULT '',
        input_tokens INTEGER NOT NULL DEFAULT 0,
        output_tokens INTEGER NOT NULL DEFAULT 0,
        total_tokens INTEGER NOT NULL DEFAULT 0,
        complexity_tier TEXT NOT NULL DEFAULT 'simple',
        cost_cents INTEGER NOT NULL DEFAULT 0,
        used_free_trial INTEGER NOT NULL DEFAULT 0,
        provider TEXT NOT NULL DEFAULT 'demo',
        model TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS payment_requests (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        method TEXT NOT NULL,
        amount_cents INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        reference_code TEXT NOT NULL UNIQUE,
        sender_name TEXT NOT NULL DEFAULT '',
        confirmation_note TEXT NOT NULL DEFAULT '',
        external_ref TEXT UNIQUE,
        reviewed_by TEXT,
        reviewed_at TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS feedback_messages (
        id TEXT PRIMARY KEY,
        user_id TEXT,
        name TEXT NOT NULL DEFAULT '',
        email TEXT NOT NULL DEFAULT '',
        category TEXT NOT NULL DEFAULT 'feedback',
        message TEXT NOT NULL,
        page_url TEXT NOT NULL DEFAULT '',
        email_sent INTEGER NOT NULL DEFAULT 0,
        email_error TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'new',
        created_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_boards_user_updated ON boards (user_id, updated_at)",
    "CREATE INDEX IF NOT EXISTS idx_jobs_user_created ON jobs (user_id, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_job_events_job_id ON job_events (job_id, id)",
    "CREATE INDEX IF NOT EXISTS idx_chat_threads_user_updated ON chat_threads (user_id, updated_at)",
    "CREATE INDEX IF NOT EXISTS idx_chat_messages_thread ON chat_messages (thread_id, id)",
    "CREATE INDEX IF NOT EXISTS idx_user_memories_user ON user_memories (user_id, updated_at)",
    "CREATE INDEX IF NOT EXISTS idx_prompt_events_created ON prompt_events (created_at)",
    "CREATE INDEX IF NOT EXISTS idx_prompt_events_user ON prompt_events (user_id, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_usage_ledger_user ON usage_ledger (user_id, id)",
    "CREATE INDEX IF NOT EXISTS idx_payment_requests_user ON payment_requests (user_id, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_payment_requests_status ON payment_requests (status, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_feedback_created ON feedback_messages (created_at)",
    "CREATE INDEX IF NOT EXISTS idx_feedback_status ON feedback_messages (status, created_at)",
]

_USER_MIGRATION_COLUMNS = [
    ("auth_provider", "TEXT NOT NULL DEFAULT 'password'"),
    ("google_sub", "TEXT"),
    ("avatar_url", "TEXT"),
    ("is_admin", "INTEGER NOT NULL DEFAULT 0"),
    ("self_improve_opt_in", "INTEGER NOT NULL DEFAULT 0"),
    ("credit_balance_cents", "INTEGER NOT NULL DEFAULT 0"),
    ("trial_builds_used", "INTEGER NOT NULL DEFAULT 0"),
    ("trial_advisor_used", "INTEGER NOT NULL DEFAULT 0"),
    ("total_tokens_used", "INTEGER NOT NULL DEFAULT 0"),
    ("total_spent_cents", "INTEGER NOT NULL DEFAULT 0"),
    ("last_login_at", "TEXT"),
]


def _is_admin_email(email: str) -> bool:
    raw = os.environ.get("CIRCUITER_ADMIN_EMAILS", "")
    admins = {e.strip().lower() for e in raw.split(",") if e.strip()}
    return email.strip().lower() in admins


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
            try:
                pool_size = max(2, min(50, int(os.environ.get("CIRCUITER_DB_POOL_SIZE", "10"))))
            except ValueError:
                pool_size = 10
            self._pg_pool: Optional[queue.LifoQueue[Any]] = queue.LifoQueue(maxsize=pool_size)
            self._pg_sem: Optional[threading.BoundedSemaphore] = threading.BoundedSemaphore(pool_size)
        else:
            if raw.startswith("sqlite:///"):
                db_path = Path(raw[len("sqlite:///") :])
            else:
                db_path = Path(raw)
            db_path.parent.mkdir(parents=True, exist_ok=True)
            self._sqlite_path = db_path
            self._pg_mod = None
            self._pg_dict_row = None
            self._pg_pool = None
            self._pg_sem = None

        self._init_schema()

    @property
    def backend(self) -> str:
        return "postgres" if self._is_postgres else "sqlite"

    def _connect(self) -> Any:
        if self._is_postgres:
            return self._pg_mod.connect(self.db_url, row_factory=self._pg_dict_row, connect_timeout=10)
        assert self._sqlite_path is not None
        conn = sqlite3.connect(str(self._sqlite_path), timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=15000")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    @contextmanager
    def _connection(self) -> Iterator[Any]:
        """Acquire a pooled PostgreSQL connection or locked SQLite connection."""
        if not self._is_postgres:
            with self._lock:
                conn = self._connect()
                try:
                    yield conn
                finally:
                    conn.close()
            return

        assert self._pg_pool is not None and self._pg_sem is not None
        self._pg_sem.acquire()
        conn: Any = None
        broken = False
        try:
            try:
                conn = self._pg_pool.get_nowait()
                if getattr(conn, "closed", False) or getattr(conn, "broken", False):
                    try:
                        conn.close()
                    except Exception:
                        pass
                    conn = None
            except queue.Empty:
                conn = None
            if conn is None:
                conn = self._connect()
            try:
                yield conn
            except Exception:
                broken = True
                try:
                    conn.rollback()
                except Exception:
                    pass
                raise
        finally:
            if conn is not None:
                if broken or getattr(conn, "closed", False) or getattr(conn, "broken", False):
                    try:
                        conn.close()
                    except Exception:
                        pass
                else:
                    try:
                        self._pg_pool.put_nowait(conn)
                    except queue.Full:
                        try:
                            conn.close()
                        except Exception:
                            pass
            self._pg_sem.release()

    def close(self) -> None:
        """Close any idle pooled connections during graceful server shutdown."""
        if self._pg_pool is not None:
            while True:
                try:
                    conn = self._pg_pool.get_nowait()
                    try:
                        conn.close()
                    except Exception:
                        pass
                except queue.Empty:
                    break

    def ping(self) -> bool:
        """Fast connectivity check for /api/health and /api/readyz."""
        try:
            with self._connection() as conn:
                cur = conn.cursor()
                cur.execute("SELECT 1")
                cur.fetchone()
            return True
        except Exception:
            return False

    def _sql(self, query: str) -> str:
        if self._is_postgres:
            return query.replace("?", "%s").replace("INTEGER PRIMARY KEY AUTOINCREMENT", "SERIAL PRIMARY KEY")
        return query

    def _execute(self, query: str, params: tuple[Any, ...] = (), *, fetch: str = "none") -> Any:
        sql = self._sql(query)
        with self._connection() as conn:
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

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.cursor()
                for stmt in _SCHEMA_SQL:
                    cur.execute(self._sql(stmt))
                conn.commit()
                # Additive migrations for databases created before Google OAuth / admin columns existed
                if self._is_postgres:
                    cur.execute(
                        "SELECT column_name FROM information_schema.columns WHERE table_name = 'users'"
                    )
                    existing_cols = {str(r["column_name"]) for r in cur.fetchall()}
                else:
                    cur.execute("PRAGMA table_info(users)")
                    existing_cols = {str(r[1]) for r in cur.fetchall()}
                for col, ddl in _USER_MIGRATION_COLUMNS:
                    if col not in existing_cols:
                        cur.execute(f"ALTER TABLE users ADD COLUMN {col} {ddl}")
                conn.commit()
            finally:
                conn.close()

    # ── Users & Sessions ────────────────────────────────────────────────────

    _USER_SELECT = (
        "u.id, u.email, u.display_name, u.created_at, u.auth_provider, u.avatar_url, "
        "u.is_admin, u.self_improve_opt_in, u.last_login_at"
    )

    @staticmethod
    def _public_user(row: dict[str, Any]) -> dict[str, Any]:
        email = str(row.get("email") or "")
        auth_provider = str(row.get("auth_provider") or "password")
        return {
            "id": row["id"],
            "email": email,
            "display_name": row.get("display_name") or "",
            "created_at": row.get("created_at") or "",
            "auth_provider": auth_provider,
            "avatar_url": row.get("avatar_url"),
            "is_admin": auth_provider == "google" and _is_admin_email(email),
            "self_improve_opt_in": bool(row.get("self_improve_opt_in", 0)),
            "last_login_at": row.get("last_login_at"),
        }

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
        # Public password signups have unverified emails and never receive owner/admin privileges.
        self._execute(
            "INSERT INTO users (id, email, password_hash, display_name, auth_provider, is_admin, self_improve_opt_in, last_login_at, created_at) "
            "VALUES (?, ?, ?, ?, 'password', 0, 0, ?, ?)",
            (user_id, norm_email, hash_password(password), name, now, now),
        )
        return self.get_user(user_id) or {"id": user_id, "email": norm_email, "display_name": name, "created_at": now}

    def upsert_google_user(
        self,
        *,
        google_sub: str,
        email: str,
        display_name: Optional[str] = None,
        avatar_url: Optional[str] = None,
    ) -> dict[str, Any]:
        """Create or link a user from a verified Google OpenID Connect identity."""
        norm_email = email.strip().lower()
        if not google_sub or not norm_email or "@" not in norm_email:
            raise ValueError("Google account is missing a verified email address.")
        now = _utc_now()
        name = (display_name or norm_email.split("@", 1)[0]).strip()[:80] or "User"
        row = self._execute(
            "SELECT id, google_sub, auth_provider FROM users WHERE google_sub = ?",
            (google_sub,),
            fetch="one",
        )
        matched_by_email_only = False
        if row is None:
            row = self._execute(
                "SELECT id, google_sub, auth_provider FROM users WHERE email = ?",
                (norm_email,),
                fetch="one",
            )
            if row is not None:
                matched_by_email_only = True
        if row is not None:
            user_id = row["id"]
            if matched_by_email_only and row.get("auth_provider") != "google":
                # Replace any unverified password credential and revoke prior sessions/API keys
                # so an earlier unverified registrant cannot retain access to the Google account.
                self._execute(
                    "UPDATE users SET google_sub = ?, auth_provider = 'google', password_hash = ?, "
                    "avatar_url = ?, display_name = ?, is_admin = ?, self_improve_opt_in = 0, last_login_at = ? WHERE id = ?",
                    (
                        google_sub,
                        hash_password(secrets.token_urlsafe(32)),
                        avatar_url,
                        name,
                        int(_is_admin_email(norm_email)),
                        now,
                        user_id,
                    ),
                )
                self._execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
                self._execute("DELETE FROM api_keys WHERE user_id = ?", (user_id,))
            else:
                self._execute(
                    "UPDATE users SET google_sub = ?, auth_provider = 'google', avatar_url = ?, display_name = ?, "
                    "is_admin = ?, last_login_at = ? WHERE id = ?",
                    (google_sub, avatar_url, name, int(_is_admin_email(norm_email)), now, user_id),
                )
        else:
            user_id = f"usr_{uuid.uuid4().hex[:12]}"
            # Google users never log in with a password; store an unusable random hash.
            self._execute(
                "INSERT INTO users (id, email, password_hash, display_name, auth_provider, google_sub, avatar_url, "
                "is_admin, self_improve_opt_in, last_login_at, created_at) VALUES (?, ?, ?, ?, 'google', ?, ?, ?, 0, ?, ?)",
                (
                    user_id,
                    norm_email,
                    hash_password(secrets.token_urlsafe(32)),
                    name,
                    google_sub,
                    avatar_url,
                    int(_is_admin_email(norm_email)),
                    now,
                    now,
                ),
            )
        user = self.get_user(user_id)
        assert user is not None
        return user

    def touch_login(self, user_id: str) -> None:
        self._execute("UPDATE users SET last_login_at = ? WHERE id = ?", (_utc_now(), user_id))

    def set_self_improve_opt_in(self, user_id: str, opt_in: bool) -> None:
        self._execute("UPDATE users SET self_improve_opt_in = ? WHERE id = ?", (int(bool(opt_in)), user_id))

    def get_user(self, user_id: str) -> Optional[dict[str, Any]]:
        row = self._execute(
            f"SELECT {self._USER_SELECT} FROM users u WHERE u.id = ?",
            (user_id,),
            fetch="one",
        )
        return self._public_user(row) if row else None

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
        self.touch_login(row["id"])
        return self.get_user(row["id"])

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
            SELECT """ + self._USER_SELECT + """, s.expires_at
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
        return self._public_user(row)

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
            f"""
            SELECT {self._USER_SELECT}, k.id AS key_id
            FROM api_keys k JOIN users u ON u.id = k.user_id
            WHERE k.key_hash = ? AND k.revoked_at IS NULL
            """,
            (_sha256(api_key),),
            fetch="one",
        )
        if row is None:
            return None
        self._execute("UPDATE api_keys SET last_used_at = ? WHERE id = ?", (_utc_now(), row["key_id"]))
        return self._public_user(row)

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

    # ── Saved Chat Threads & Messages ───────────────────────────────────────

    def create_chat_thread(
        self,
        user_id: str,
        *,
        title: str = "New PCB Chat",
        mode: str = "advisor",
        board_id: Optional[str] = None,
    ) -> dict[str, Any]:
        thread_id = f"cht_{uuid.uuid4().hex[:12]}"
        clean_title = (title.strip() or "New PCB Chat")[:120]
        clean_mode = mode if mode in {"advisor", "build"} else "advisor"
        now = _utc_now()
        self._execute(
            """
            INSERT INTO chat_threads (thread_id, user_id, board_id, title, mode, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (thread_id, user_id, board_id, clean_title, clean_mode, now, now),
        )
        return {
            "thread_id": thread_id,
            "user_id": user_id,
            "board_id": board_id,
            "title": clean_title,
            "mode": clean_mode,
            "created_at": now,
            "updated_at": now,
            "message_count": 0,
            "messages": [],
        }

    def list_chat_threads(self, user_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
        rows = self._execute(
            """
            SELECT t.thread_id, t.user_id, t.board_id, t.title, t.mode, t.created_at, t.updated_at,
                   (SELECT COUNT(*) FROM chat_messages m WHERE m.thread_id = t.thread_id) AS message_count,
                   (SELECT m.content FROM chat_messages m WHERE m.thread_id = t.thread_id ORDER BY m.id DESC LIMIT 1) AS last_message
            FROM chat_threads t
            WHERE t.user_id = ?
            ORDER BY t.updated_at DESC
            LIMIT ?
            """,
            (user_id, limit),
            fetch="all",
        )
        for r in rows:
            last_msg = r.get("last_message") or ""
            r["preview"] = (last_msg[:110] + "...") if len(last_msg) > 110 else last_msg
            r.pop("last_message", None)
        return rows

    def get_chat_thread(self, user_id: str, thread_id: str) -> Optional[dict[str, Any]]:
        thread = self._execute(
            """
            SELECT thread_id, user_id, board_id, title, mode, created_at, updated_at
            FROM chat_threads
            WHERE thread_id = ? AND user_id = ?
            """,
            (thread_id, user_id),
            fetch="one",
        )
        if thread is None:
            return None
        msgs = self._execute(
            """
            SELECT id, thread_id, role, content, meta_json, created_at
            FROM chat_messages
            WHERE thread_id = ?
            ORDER BY id ASC
            """,
            (thread_id,),
            fetch="all",
        )
        thread["messages"] = [
            {
                "id": m["id"],
                "role": m["role"],
                "content": m["content"],
                "meta": json.loads(m["meta_json"]) if m.get("meta_json") else None,
                "created_at": m["created_at"],
            }
            for m in msgs
        ]
        thread["message_count"] = len(thread["messages"])
        return thread

    def update_chat_thread(
        self,
        user_id: str,
        thread_id: str,
        *,
        title: Optional[str] = None,
        board_id: Optional[str] = None,
        mode: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        cur = self.get_chat_thread(user_id, thread_id)
        if cur is None:
            return None
        new_title = (title.strip()[:120] if title is not None and title.strip() else cur["title"])
        new_bid = board_id if board_id is not None else cur["board_id"]
        new_mode = mode if mode in {"advisor", "build"} else cur["mode"]
        now = _utc_now()
        self._execute(
            "UPDATE chat_threads SET title = ?, board_id = ?, mode = ?, updated_at = ? WHERE thread_id = ? AND user_id = ?",
            (new_title, new_bid, new_mode, now, thread_id, user_id),
        )
        return self.get_chat_thread(user_id, thread_id)

    def delete_chat_thread(self, user_id: str, thread_id: str) -> bool:
        existing = self._execute(
            "SELECT thread_id FROM chat_threads WHERE thread_id = ? AND user_id = ?",
            (thread_id, user_id),
            fetch="one",
        )
        if existing is None:
            return False
        self._execute("DELETE FROM chat_messages WHERE thread_id = ?", (thread_id,))
        self._execute("DELETE FROM chat_threads WHERE thread_id = ? AND user_id = ?", (thread_id, user_id))
        return True

    def add_chat_message(
        self,
        user_id: str,
        thread_id: str,
        role: str,
        content: str,
        *,
        meta: Optional[dict[str, Any]] = None,
        board_id: Optional[str] = None,
        auto_title_from_first_user: bool = True,
    ) -> Optional[dict[str, Any]]:
        thread = self._execute(
            "SELECT thread_id, title, board_id FROM chat_threads WHERE thread_id = ? AND user_id = ?",
            (thread_id, user_id),
            fetch="one",
        )
        if thread is None:
            return None
        now = _utc_now()
        clean_role = role if role in {"user", "assistant", "system"} else "user"
        meta_json = json.dumps(meta) if meta is not None else None
        msg_id = self._execute(
            "INSERT INTO chat_messages (thread_id, role, content, meta_json, created_at) VALUES (?, ?, ?, ?, ?)",
            (thread_id, clean_role, content, meta_json, now),
        )
        new_title = thread["title"]
        if auto_title_from_first_user and clean_role == "user" and thread["title"] in {"New PCB Chat", "Untitled Chat", ""}:
            snippet = " ".join(content.strip().split())
            if snippet:
                new_title = (snippet[:54] + "...") if len(snippet) > 54 else snippet
        new_bid = board_id if board_id is not None else thread["board_id"]
        self._execute(
            "UPDATE chat_threads SET title = ?, board_id = ?, updated_at = ? WHERE thread_id = ?",
            (new_title, new_bid, now, thread_id),
        )
        return {
            "id": msg_id,
            "thread_id": thread_id,
            "role": clean_role,
            "content": content,
            "meta": meta,
            "created_at": now,
        }

    # ── Per-User Hardware Memory ────────────────────────────────────────────

    def upsert_user_memory(
        self,
        user_id: str,
        *,
        category: str,
        key: str,
        value: str,
        source: str = "auto",
        confidence: float = 0.8,
    ) -> dict[str, Any]:
        clean_cat = (category.strip().lower() or "preference")[:32]
        clean_key = (key.strip().lower().replace(" ", "_"))[:64]
        clean_val = value.strip()[:240]
        if not clean_key or not clean_val:
            raise ValueError("Memory key and value are required.")
        now = _utc_now()
        existing = self._execute(
            "SELECT id, source, confidence FROM user_memories WHERE user_id = ? AND mem_key = ?",
            (user_id, clean_key),
            fetch="one",
        )
        if existing is not None:
            # Manual user edits should not be overwritten by weaker auto-extracted guesses
            if existing["source"] == "manual" and source != "manual":
                return self._execute(
                    "SELECT id, user_id, category, mem_key AS key, mem_value AS value, source, confidence, updated_at "
                    "FROM user_memories WHERE id = ?",
                    (existing["id"],),
                    fetch="one",
                )
            new_conf = max(float(existing["confidence"]), float(confidence)) if source == "auto" else 1.0
            self._execute(
                "UPDATE user_memories SET category = ?, mem_value = ?, source = ?, confidence = ?, updated_at = ? WHERE id = ?",
                (clean_cat, clean_val, source, new_conf, now, existing["id"]),
            )
            mem_id = existing["id"]
        else:
            mem_id = f"mem_{uuid.uuid4().hex[:12]}"
            self._execute(
                """
                INSERT INTO user_memories (id, user_id, category, mem_key, mem_value, source, confidence, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (mem_id, user_id, clean_cat, clean_key, clean_val, source, float(confidence), now),
            )
        return {
            "id": mem_id,
            "user_id": user_id,
            "category": clean_cat,
            "key": clean_key,
            "value": clean_val,
            "source": source,
            "confidence": float(confidence),
            "updated_at": now,
        }

    def list_user_memories(self, user_id: str) -> list[dict[str, Any]]:
        return self._execute(
            """
            SELECT id, user_id, category, mem_key AS key, mem_value AS value, source, confidence, updated_at
            FROM user_memories
            WHERE user_id = ?
            ORDER BY CASE WHEN source = 'manual' THEN 0 ELSE 1 END, updated_at DESC
            """,
            (user_id,),
            fetch="all",
        )

    def delete_user_memory(self, user_id: str, memory_id: str) -> bool:
        existing = self._execute(
            "SELECT id FROM user_memories WHERE id = ? AND user_id = ?",
            (memory_id, user_id),
            fetch="one",
        )
        if existing is None:
            return False
        self._execute("DELETE FROM user_memories WHERE id = ? AND user_id = ?", (memory_id, user_id))
        return True

    def clear_user_memories(self, user_id: str) -> int:
        rows = self._execute("SELECT COUNT(*) AS cnt FROM user_memories WHERE user_id = ?", (user_id,), fetch="one")
        self._execute("DELETE FROM user_memories WHERE user_id = ?", (user_id,))
        return int(rows["cnt"]) if rows else 0

    # ── Prompt Telemetry & Owner Analytics ──────────────────────────────────

    def log_prompt_event(
        self,
        *,
        user_id: str,
        kind: str,
        prompt: str,
        provider: str = "demo",
        model: str = "",
        thread_id: Optional[str] = None,
        board_id: Optional[str] = None,
        succeeded: bool = True,
        erc_errors: int = 0,
        drc_errors: int = 0,
        component_count: int = 0,
        tags: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        now = _utc_now()
        clean_tags = [str(t)[:40] for t in (tags or [])][:12]
        eid = self._execute(
            """
            INSERT INTO prompt_events (
                user_id, thread_id, board_id, kind, prompt, provider, model,
                succeeded, erc_errors, drc_errors, component_count, tags_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                thread_id,
                board_id,
                kind[:24],
                prompt[:4000],
                provider[:40],
                model[:80],
                int(bool(succeeded)),
                int(erc_errors),
                int(drc_errors),
                int(component_count),
                json.dumps(clean_tags),
                now,
            ),
        )
        return {"id": eid, "created_at": now}

    def get_admin_analytics(self, *, recent_limit: int = 40) -> dict[str, Any]:
        """Aggregate users, prompts, boards, popular topics, and recent activity for the site owner."""
        users = self._execute(
            """
            SELECT u.id, u.email, u.display_name, u.auth_provider, u.is_admin,
                   u.self_improve_opt_in, u.created_at, u.last_login_at,
                   (SELECT COUNT(*) FROM prompt_events p WHERE p.user_id = u.id) AS prompt_count,
                   (SELECT COUNT(*) FROM boards b WHERE b.user_id = u.id) AS board_count,
                   (SELECT COUNT(*) FROM chat_threads c WHERE c.user_id = u.id) AS chat_count,
                   (SELECT COUNT(*) FROM user_memories m WHERE m.user_id = u.id) AS memory_count
            FROM users u
            ORDER BY u.created_at DESC
            """,
            fetch="all",
        )
        total_boards_row = self._execute("SELECT COUNT(*) AS cnt FROM boards", fetch="one")
        total_chats_row = self._execute("SELECT COUNT(*) AS cnt FROM chat_threads", fetch="one")
        total_memories_row = self._execute("SELECT COUNT(*) AS cnt FROM user_memories", fetch="one")

        events = self._execute(
            """
            SELECT p.id, p.user_id, COALESCE(u.email, p.user_id) AS user_email,
                   COALESCE(u.display_name, 'Local Workspace') AS user_name,
                   p.thread_id, p.board_id, p.kind, p.prompt, p.provider, p.model,
                   p.succeeded, p.erc_errors, p.drc_errors, p.component_count, p.tags_json, p.created_at
            FROM prompt_events p
            LEFT JOIN users u ON u.id = p.user_id
            ORDER BY p.id DESC
            LIMIT 500
            """,
            fetch="all",
        )
        total_prompts_row = self._execute("SELECT COUNT(*) AS cnt FROM prompt_events", fetch="one")
        total_prompts = int(total_prompts_row["cnt"]) if total_prompts_row else 0

        cutoff_7d = (_dt.datetime.now(tz=_dt.timezone.utc) - _dt.timedelta(days=7)).isoformat()
        active_7d = {
            e["user_id"] for e in events if (e.get("created_at") or "") >= cutoff_7d
        }
        kind_counts = Counter(e["kind"] for e in events)
        provider_counts = Counter(e["provider"] for e in events)
        tag_counts: Counter[str] = Counter()
        verified_builds = 0
        total_builds = 0
        for e in events:
            if e["kind"] in {"design", "edit"}:
                total_builds += 1
                if e["succeeded"] and e["erc_errors"] == 0 and e["drc_errors"] == 0:
                    verified_builds += 1
            try:
                for t in json.loads(e.get("tags_json") or "[]"):
                    tag_counts[str(t)] += 1
            except Exception:
                pass

        recent_prompts = [
            {
                "id": e["id"],
                "user_id": e["user_id"],
                "user_email": e["user_email"],
                "user_name": e["user_name"],
                "kind": e["kind"],
                "prompt": e["prompt"],
                "board_id": e["board_id"],
                "provider": e["provider"],
                "succeeded": bool(e["succeeded"]),
                "erc_errors": e["erc_errors"],
                "drc_errors": e["drc_errors"],
                "component_count": e["component_count"],
                "tags": json.loads(e.get("tags_json") or "[]"),
                "created_at": e["created_at"],
            }
            for e in events[:recent_limit]
        ]

        return {
            "summary": {
                "total_users": len(users),
                "active_users_7d": len(active_7d),
                "total_prompts": total_prompts,
                "total_boards": int(total_boards_row["cnt"]) if total_boards_row else 0,
                "total_chats": int(total_chats_row["cnt"]) if total_chats_row else 0,
                "total_memories": int(total_memories_row["cnt"]) if total_memories_row else 0,
                "verified_build_rate_pct": round((verified_builds / total_builds) * 100.0, 1) if total_builds else 0.0,
                "google_users": sum(1 for u in users if u.get("auth_provider") == "google"),
            },
            "prompts_by_kind": dict(kind_counts),
            "prompts_by_provider": dict(provider_counts),
            "top_topics": [{"topic": k, "count": v} for k, v in tag_counts.most_common(12)],
            "users": [
                {
                    "id": u["id"],
                    "email": u["email"],
                    "display_name": u["display_name"],
                    "auth_provider": u.get("auth_provider") or "password",
                    "is_admin": bool(u.get("is_admin")) or _is_admin_email(u["email"]),
                    "self_improve_opt_in": bool(u.get("self_improve_opt_in", 1)),
                    "prompt_count": int(u.get("prompt_count") or 0),
                    "board_count": int(u.get("board_count") or 0),
                    "chat_count": int(u.get("chat_count") or 0),
                    "memory_count": int(u.get("memory_count") or 0),
                    "created_at": u["created_at"],
                    "last_login_at": u.get("last_login_at"),
                }
                for u in users
            ],
            "recent_prompts": recent_prompts,
        }

    # ------------------------------------------------------------------
    # Billing, Free-Trial Quotas, Token Usage Ledger & Payments
    # ------------------------------------------------------------------

    def get_user_billing_state(self, user_id: str) -> dict[str, Any]:
        """Return credit balance, free-trial usage counts, and lifetime token stats."""
        row = self._execute(
            """
            SELECT id, email, display_name, credit_balance_cents,
                   trial_builds_used, trial_advisor_used,
                   total_tokens_used, total_spent_cents
            FROM users WHERE id = ?
            """,
            (user_id,),
            fetch="one",
        )
        if row is None:
            return {
                "user_id": user_id,
                "credit_balance_cents": 0,
                "trial_builds_used": 0,
                "trial_advisor_used": 0,
                "total_tokens_used": 0,
                "total_spent_cents": 0,
                "exists": False,
            }
        return {
            "user_id": row["id"],
            "email": row["email"],
            "display_name": row["display_name"],
            "credit_balance_cents": int(row.get("credit_balance_cents") or 0),
            "trial_builds_used": int(row.get("trial_builds_used") or 0),
            "trial_advisor_used": int(row.get("trial_advisor_used") or 0),
            "total_tokens_used": int(row.get("total_tokens_used") or 0),
            "total_spent_cents": int(row.get("total_spent_cents") or 0),
            "exists": True,
        }

    def record_usage_charge(
        self,
        user_id: str,
        *,
        kind: str,
        board_id: Optional[str],
        prompt_preview: str,
        input_tokens: int,
        output_tokens: int,
        total_tokens: int,
        complexity_tier: str,
        cost_cents: int,
        used_free_trial: bool,
        provider: str,
        model: str,
    ) -> dict[str, Any]:
        """Atomically record a token-usage event and decrement trial or credit balance."""
        now = _utc_now()
        charged_cents = 0 if used_free_trial else max(0, int(cost_cents))
        actual_charged_cents = 0
        is_build = kind in {"design", "edit"}
        is_advisor = kind == "advisor"
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.cursor()
                if used_free_trial:
                    if is_build:
                        cur.execute(
                            self._sql(
                                """
                                UPDATE users
                                SET trial_builds_used = trial_builds_used + 1,
                                    total_tokens_used = total_tokens_used + ?
                                WHERE id = ?
                                """
                            ),
                            (max(0, int(total_tokens)), user_id),
                        )
                    elif is_advisor:
                        cur.execute(
                            self._sql(
                                """
                                UPDATE users
                                SET trial_advisor_used = trial_advisor_used + 1,
                                    total_tokens_used = total_tokens_used + ?
                                WHERE id = ?
                                """
                            ),
                            (max(0, int(total_tokens)), user_id),
                        )
                else:
                    # Acquire cross-process write lock before reading balance (FOR UPDATE on Postgres, BEGIN IMMEDIATE on SQLite)
                    if self.backend == "postgres":
                        cur.execute(self._sql("SELECT credit_balance_cents FROM users WHERE id = ? FOR UPDATE"), (user_id,))
                    else:
                        cur.execute("BEGIN IMMEDIATE")
                        cur.execute(self._sql("SELECT credit_balance_cents FROM users WHERE id = ?"), (user_id,))
                    bal_row = cur.fetchone()
                    current_bal = int(bal_row["credit_balance_cents"]) if bal_row is not None else 0
                    actual_charged_cents = min(max(0, current_bal), charged_cents)
                    cur.execute(
                        self._sql(
                            """
                            UPDATE users
                            SET credit_balance_cents = credit_balance_cents - ?,
                                total_tokens_used = total_tokens_used + ?,
                                total_spent_cents = total_spent_cents + ?
                            WHERE id = ?
                            """
                        ),
                        (actual_charged_cents, max(0, int(total_tokens)), actual_charged_cents, user_id),
                    )
                cur.execute(
                    self._sql(
                        """
                        INSERT INTO usage_ledger
                        (user_id, kind, board_id, prompt_preview, input_tokens, output_tokens,
                         total_tokens, complexity_tier, cost_cents, used_free_trial,
                         provider, model, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """
                    ),
                    (
                        user_id,
                        kind,
                        board_id,
                        (prompt_preview or "")[:240],
                        max(0, int(input_tokens)),
                        max(0, int(output_tokens)),
                        max(0, int(total_tokens)),
                        complexity_tier,
                        actual_charged_cents,
                        1 if used_free_trial else 0,
                        provider,
                        model,
                        now,
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        return {
            "kind": kind,
            "input_tokens": max(0, int(input_tokens)),
            "output_tokens": max(0, int(output_tokens)),
            "total_tokens": max(0, int(total_tokens)),
            "complexity_tier": complexity_tier,
            "cost_cents": actual_charged_cents,
            "used_free_trial": used_free_trial,
            "created_at": now,
        }

    def list_usage_ledger(self, user_id: str, limit: int = 50) -> list[dict[str, Any]]:
        rows = self._execute(
            """
            SELECT id, user_id, kind, board_id, prompt_preview, input_tokens, output_tokens,
                   total_tokens, complexity_tier, cost_cents, used_free_trial,
                   provider, model, created_at
            FROM usage_ledger
            WHERE user_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (user_id, max(1, min(int(limit), 200))),
            fetch="all",
        )
        for r in rows:
            r["used_free_trial"] = bool(r.get("used_free_trial"))
        return rows

    def create_payment_request(
        self,
        user_id: str,
        *,
        method: str,
        amount_cents: int,
        reference_code: str,
        external_ref: Optional[str] = None,
        status: str = "pending",
    ) -> dict[str, Any]:
        pid = uuid.uuid4().hex
        now = _utc_now()
        self._execute(
            """
            INSERT INTO payment_requests
            (id, user_id, method, amount_cents, status, reference_code,
             sender_name, confirmation_note, external_ref, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, '', '', ?, ?, ?)
            """,
            (pid, user_id, method, int(amount_cents), status, reference_code, external_ref, now, now),
        )
        return {
            "id": pid,
            "user_id": user_id,
            "method": method,
            "amount_cents": int(amount_cents),
            "status": status,
            "reference_code": reference_code,
            "sender_name": "",
            "confirmation_note": "",
            "external_ref": external_ref,
            "created_at": now,
            "updated_at": now,
        }

    def submit_zelle_payment(
        self,
        user_id: str,
        payment_id: str,
        *,
        sender_name: str,
        confirmation_note: str = "",
    ) -> Optional[dict[str, Any]]:
        now = _utc_now()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.cursor()
                cur.execute(
                    self._sql(
                        """
                        SELECT * FROM payment_requests
                        WHERE id = ? AND user_id = ? AND method = 'zelle'
                        """
                    ),
                    (payment_id, user_id),
                )
                row = cur.fetchone()
                if row is None:
                    return None
                rec = dict(row)
                if rec["status"] not in {"pending", "submitted"}:
                    return rec
                cur.execute(
                    self._sql(
                        """
                        UPDATE payment_requests
                        SET status = 'submitted',
                            sender_name = ?,
                            confirmation_note = ?,
                            updated_at = ?
                        WHERE id = ? AND user_id = ?
                        """
                    ),
                    (sender_name.strip()[:120], confirmation_note.strip()[:240], now, payment_id, user_id),
                )
                conn.commit()
                rec["status"] = "submitted"
                rec["sender_name"] = sender_name.strip()[:120]
                rec["confirmation_note"] = confirmation_note.strip()[:240]
                rec["updated_at"] = now
                return rec
            finally:
                conn.close()

    def list_user_payments(self, user_id: str, limit: int = 30) -> list[dict[str, Any]]:
        return self._execute(
            """
            SELECT id, user_id, method, amount_cents, status, reference_code,
                   sender_name, confirmation_note, external_ref, reviewed_by, reviewed_at,
                   created_at, updated_at
            FROM payment_requests
            WHERE user_id = ?
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (user_id, max(1, min(int(limit), 100))),
            fetch="all",
        )

    def list_all_payments(self, *, status: Optional[str] = None, limit: int = 100) -> list[dict[str, Any]]:
        if status:
            return self._execute(
                """
                SELECT p.*, u.email AS user_email, u.display_name AS user_name
                FROM payment_requests p
                LEFT JOIN users u ON u.id = p.user_id
                WHERE p.status = ?
                ORDER BY p.created_at DESC
                LIMIT ?
                """,
                (status, max(1, min(int(limit), 200))),
                fetch="all",
            )
        return self._execute(
            """
            SELECT p.*, u.email AS user_email, u.display_name AS user_name
            FROM payment_requests p
            LEFT JOIN users u ON u.id = p.user_id
            ORDER BY p.created_at DESC
            LIMIT ?
            """,
            (max(1, min(int(limit), 200)),),
            fetch="all",
        )

    def approve_payment_request(self, payment_id: str, *, reviewed_by: str) -> Optional[dict[str, Any]]:
        """Atomically approve a pending/submitted payment request and credit the user's wallet once."""
        now = _utc_now()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.cursor()
                cur.execute(
                    self._sql("SELECT * FROM payment_requests WHERE id = ?"),
                    (payment_id,),
                )
                row = cur.fetchone()
                if row is None:
                    return None
                rec = dict(row)
                if rec.get("method") != "zelle":
                    raise ValueError(
                        "Only Zelle payment requests can be manually approved; Stripe payments are verified via webhooks."
                    )
                if rec["status"] == "approved":
                    return rec
                if rec["status"] not in {"pending", "submitted"}:
                    raise ValueError(f"Cannot approve payment in status '{rec['status']}'.")
                cur.execute(
                    self._sql(
                        """
                        UPDATE payment_requests
                        SET status = 'approved', reviewed_by = ?, reviewed_at = ?, updated_at = ?
                        WHERE id = ? AND status IN ('pending', 'submitted')
                        """
                    ),
                    (reviewed_by, now, now, payment_id),
                )
                if cur.rowcount == 1:
                    cur.execute(
                        self._sql(
                            """
                            UPDATE users
                            SET credit_balance_cents = credit_balance_cents + ?
                            WHERE id = ?
                            """
                        ),
                        (int(rec["amount_cents"]), rec["user_id"]),
                    )
                conn.commit()
                rec["status"] = "approved"
                rec["reviewed_by"] = reviewed_by
                rec["reviewed_at"] = now
                rec["updated_at"] = now
                return rec
            finally:
                conn.close()

    def reject_payment_request(self, payment_id: str, *, reviewed_by: str, reason: str = "") -> Optional[dict[str, Any]]:
        now = _utc_now()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.cursor()
                cur.execute(self._sql("SELECT * FROM payment_requests WHERE id = ?"), (payment_id,))
                row = cur.fetchone()
                if row is None:
                    return None
                rec = dict(row)
                if rec.get("method") != "zelle":
                    raise ValueError("Only Zelle payment requests can be manually rejected.")
                if rec["status"] == "approved":
                    raise ValueError("Cannot reject an already-approved payment.")
                note = reason.strip()[:240] or rec.get("confirmation_note") or ""
                cur.execute(
                    self._sql(
                        """
                        UPDATE payment_requests
                        SET status = 'rejected', confirmation_note = ?,
                            reviewed_by = ?, reviewed_at = ?, updated_at = ?
                        WHERE id = ?
                        """
                    ),
                    (note, reviewed_by, now, now, payment_id),
                )
                conn.commit()
                rec["status"] = "rejected"
                rec["confirmation_note"] = note
                rec["reviewed_by"] = reviewed_by
                rec["reviewed_at"] = now
                rec["updated_at"] = now
                return rec
            finally:
                conn.close()

    def credit_stripe_payment(
        self,
        user_id: str,
        *,
        amount_cents: int,
        external_ref: str,
    ) -> tuple[dict[str, Any], bool]:
        """Idempotently credit a user from a verified Stripe Checkout session.

        Returns `(payment_record, newly_credited)`.
        """
        now = _utc_now()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.cursor()
                cur.execute(
                    self._sql("SELECT * FROM payment_requests WHERE external_ref = ?"),
                    (external_ref,),
                )
                existing = cur.fetchone()
                if existing is not None:
                    rec = dict(existing)
                    if rec["status"] == "approved":
                        return rec, False
                    cur.execute(
                        self._sql(
                            """
                            UPDATE payment_requests
                            SET status = 'approved', reviewed_by = 'stripe_webhook',
                                reviewed_at = ?, updated_at = ?
                            WHERE id = ? AND status != 'approved'
                            """
                        ),
                        (now, now, rec["id"]),
                    )
                    if cur.rowcount == 1:
                        cur.execute(
                            self._sql(
                                "UPDATE users SET credit_balance_cents = credit_balance_cents + ? WHERE id = ?"
                            ),
                            (int(rec["amount_cents"]), rec["user_id"]),
                        )
                        conn.commit()
                        rec["status"] = "approved"
                        rec["reviewed_by"] = "stripe_webhook"
                        rec["reviewed_at"] = now
                        return rec, True
                    conn.commit()
                    return rec, False

                pid = uuid.uuid4().hex
                ref_code = f"STRP-{secrets.token_hex(3).upper()}"
                cur.execute(
                    self._sql(
                        """
                        INSERT INTO payment_requests
                        (id, user_id, method, amount_cents, status, reference_code,
                         sender_name, confirmation_note, external_ref,
                         reviewed_by, reviewed_at, created_at, updated_at)
                        VALUES (?, ?, 'stripe', ?, 'approved', ?, 'Stripe Checkout', '', ?, 'stripe_webhook', ?, ?, ?)
                        """
                    ),
                    (pid, user_id, int(amount_cents), ref_code, external_ref, now, now, now),
                )
                cur.execute(
                    self._sql(
                        "UPDATE users SET credit_balance_cents = credit_balance_cents + ? WHERE id = ?"
                    ),
                    (int(amount_cents), user_id),
                )
                conn.commit()
                return (
                    {
                        "id": pid,
                        "user_id": user_id,
                        "method": "stripe",
                        "amount_cents": int(amount_cents),
                        "status": "approved",
                        "reference_code": ref_code,
                        "external_ref": external_ref,
                        "reviewed_by": "stripe_webhook",
                        "reviewed_at": now,
                        "created_at": now,
                        "updated_at": now,
                    },
                    True,
                )
            finally:
                conn.close()

    # ---- Feedback & Contact Messages ----

    def create_feedback_message(
        self,
        *,
        message: str,
        name: str = "",
        email: str = "",
        category: str = "feedback",
        user_id: Optional[str] = None,
        page_url: str = "",
    ) -> dict[str, Any]:
        fid = f"fb_{uuid.uuid4().hex[:12]}"
        now = _utc_now()
        clean_cat = (category or "feedback").strip().lower()[:32] or "feedback"
        self._execute(
            """
            INSERT INTO feedback_messages
            (id, user_id, name, email, category, message, page_url, email_sent, email_error, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 0, '', 'new', ?)
            """,
            (
                fid,
                user_id,
                name.strip()[:120],
                email.strip()[:254],
                clean_cat,
                message.strip()[:5000],
                page_url.strip()[:500],
                now,
            ),
        )
        return {
            "id": fid,
            "user_id": user_id,
            "name": name.strip()[:120],
            "email": email.strip()[:254],
            "category": clean_cat,
            "message": message.strip()[:5000],
            "page_url": page_url.strip()[:500],
            "email_sent": False,
            "email_error": "",
            "status": "new",
            "created_at": now,
        }

    def update_feedback_delivery(self, feedback_id: str, *, email_sent: bool, email_error: str = "") -> None:
        self._execute(
            "UPDATE feedback_messages SET email_sent = ?, email_error = ? WHERE id = ?",
            (1 if email_sent else 0, email_error[:500], feedback_id),
        )

    def list_feedback_messages(self, *, status: Optional[str] = None, limit: int = 100) -> list[dict[str, Any]]:
        lim = max(1, min(int(limit), 500))
        if status and status in ("new", "read", "replied", "archived"):
            rows = self._execute(
                """
                SELECT id, user_id, name, email, category, message, page_url, email_sent, email_error, status, created_at
                FROM feedback_messages
                WHERE status = ?
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (status, lim),
                fetch="all",
            )
        else:
            rows = self._execute(
                """
                SELECT id, user_id, name, email, category, message, page_url, email_sent, email_error, status, created_at
                FROM feedback_messages
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (lim,),
                fetch="all",
            )
        for r in rows:
            r["email_sent"] = bool(r.get("email_sent"))
        return rows

    def update_feedback_status(self, feedback_id: str, status: str) -> Optional[dict[str, Any]]:
        if status not in ("new", "read", "replied", "archived"):
            raise ValueError("Invalid feedback status")
        self._execute("UPDATE feedback_messages SET status = ? WHERE id = ?", (status, feedback_id))
        row = self._execute(
            """
            SELECT id, user_id, name, email, category, message, page_url, email_sent, email_error, status, created_at
            FROM feedback_messages WHERE id = ?
            """,
            (feedback_id,),
            fetch="one",
        )
        if row is not None:
            row["email_sent"] = bool(row.get("email_sent"))
        return row

    def export_table_rows(self, table: str, *, limit: int = 5000) -> list[dict[str, Any]]:
        """Return sanitized rows for admin CSV/JSON data export (never exposes password/secret hashes)."""
        lim = max(1, min(int(limit), 10000))
        queries = {
            "users": (
                "SELECT id, email, display_name, auth_provider, is_admin, self_improve_opt_in, "
                "credit_balance_cents, trial_builds_used, trial_advisor_used, total_tokens_used, "
                "total_spent_cents, last_login_at, created_at FROM users ORDER BY created_at DESC LIMIT ?"
            ),
            "feedback": (
                "SELECT id, user_id, name, email, category, message, page_url, email_sent, email_error, "
                "status, created_at FROM feedback_messages ORDER BY created_at DESC LIMIT ?"
            ),
            "boards": (
                "SELECT board_id, user_id, project_name, version, created_at, updated_at "
                "FROM boards ORDER BY updated_at DESC LIMIT ?"
            ),
            "prompts": (
                "SELECT id, user_id, board_id, kind, provider, prompt_text, tags_json, success, "
                "erc_errors, drc_errors, created_at FROM prompt_events ORDER BY id DESC LIMIT ?"
            ),
            "payments": (
                "SELECT id, user_id, method, amount_cents, status, reference_code, sender_name, "
                "confirmation_note, reviewed_by, reviewed_at, created_at FROM payment_requests "
                "ORDER BY created_at DESC LIMIT ?"
            ),
        }
        q = queries.get(table)
        if not q:
            raise ValueError(f"Unsupported export table: {table}")
        return self._execute(q, (lim,), fetch="all")
