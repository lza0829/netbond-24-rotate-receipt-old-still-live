from __future__ import annotations
import sqlite3
from contextlib import contextmanager
from app.config import DB_PATH


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


@contextmanager
def db():
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _add_column_if_missing(conn: sqlite3.Connection, table: str, column: str, ddl: str) -> None:
    cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS devices (
          id INTEGER PRIMARY KEY,
          name TEXT NOT NULL,
          serial TEXT NOT NULL UNIQUE,
          join_state TEXT NOT NULL DEFAULT '待入网',
          note TEXT
        );
        CREATE TABLE IF NOT EXISTS join_sessions (
          id INTEGER PRIMARY KEY,
          device_id INTEGER NOT NULL,
          status TEXT NOT NULL DEFAULT '开闸中',
          window_sec INTEGER NOT NULL DEFAULT 120,
          opened_at TEXT NOT NULL,
          closed_at TEXT,
          detail TEXT,
          FOREIGN KEY(device_id) REFERENCES devices(id)
        );
        CREATE TABLE IF NOT EXISTS credentials (
          id INTEGER PRIMARY KEY,
          device_id INTEGER NOT NULL,
          session_id INTEGER,
          ssid TEXT NOT NULL,
          token_ver INTEGER NOT NULL DEFAULT 1,
          status TEXT NOT NULL DEFAULT '有效',
          issued_at TEXT NOT NULL,
          revoked_at TEXT,
          grace_until TEXT,
          FOREIGN KEY(device_id) REFERENCES devices(id),
          FOREIGN KEY(session_id) REFERENCES join_sessions(id)
        );
        CREATE TABLE IF NOT EXISTS handshake_steps (
          id INTEGER PRIMARY KEY,
          session_id INTEGER NOT NULL,
          step_no INTEGER NOT NULL,
          result TEXT NOT NULL,
          at TEXT NOT NULL,
          detail TEXT,
          token_ver INTEGER,
          cred_id INTEGER,
          FOREIGN KEY(session_id) REFERENCES join_sessions(id)
        );
        CREATE TABLE IF NOT EXISTS rollback_marks (
          id INTEGER PRIMARY KEY,
          session_id INTEGER,
          device_id INTEGER,
          rotate_job_id INTEGER,
          kind TEXT NOT NULL,
          at TEXT NOT NULL,
          note TEXT,
          FOREIGN KEY(session_id) REFERENCES join_sessions(id),
          FOREIGN KEY(device_id) REFERENCES devices(id),
          FOREIGN KEY(rotate_job_id) REFERENCES rotate_jobs(id)
        );
        CREATE TABLE IF NOT EXISTS online_lamps (
          id INTEGER PRIMARY KEY,
          device_id INTEGER NOT NULL UNIQUE,
          lamp TEXT NOT NULL DEFAULT '熄',
          updated_at TEXT NOT NULL,
          FOREIGN KEY(device_id) REFERENCES devices(id)
        );
        CREATE TABLE IF NOT EXISTS rotate_jobs (
          id INTEGER PRIMARY KEY,
          device_id INTEGER NOT NULL,
          old_cred_id INTEGER,
          new_cred_id INTEGER,
          status TEXT NOT NULL DEFAULT '在途',
          at TEXT NOT NULL,
          detail TEXT,
          grace_minutes INTEGER NOT NULL DEFAULT 60,
          policy TEXT,
          FOREIGN KEY(device_id) REFERENCES devices(id)
        );
        CREATE TABLE IF NOT EXISTS verify_proj (
          id INTEGER PRIMARY KEY,
          kind TEXT NOT NULL,
          ref_id INTEGER NOT NULL,
          projection TEXT NOT NULL,
          at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS join_rules (
          id INTEGER PRIMARY KEY CHECK (id = 1),
          window_sec INTEGER NOT NULL DEFAULT 120,
          contend TEXT NOT NULL DEFAULT '互斥拒开',
          rollback_default TEXT NOT NULL DEFAULT '收回凭证',
          rotate_policy TEXT NOT NULL DEFAULT '旧证即废'
        );
        """
    )
    # 轻量迁移：旧库补列，不毁既有数据
    _add_column_if_missing(conn, "credentials", "grace_until", "grace_until TEXT")
    _add_column_if_missing(conn, "rollback_marks", "device_id", "device_id INTEGER")
    _add_column_if_missing(conn, "rollback_marks", "rotate_job_id", "rotate_job_id INTEGER")
    _add_column_if_missing(conn, "rotate_jobs", "grace_minutes", "grace_minutes INTEGER NOT NULL DEFAULT 60")
    _add_column_if_missing(conn, "rotate_jobs", "policy", "policy TEXT")
    # 握手步版本钉选：回执快照本步命中的版本号与凭证行（历史步不随轮换改写）
    _add_column_if_missing(conn, "handshake_steps", "token_ver", "token_ver INTEGER")
    _add_column_if_missing(conn, "handshake_steps", "cred_id", "cred_id INTEGER")
