import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Optional

import pandas as pd

DB_PATH = Path(__file__).resolve().parent / "qualification_dashboard.db"

QUALIFICATION_COLUMNS = [
    "qualification_id",
    "qualification_title",
    "qualification_type",
    "size",
    "level",
    "credits",
    "number_of_units",
    "project_manager",
    "qualification_developer",
]

DATE_COLUMNS = [
    "planned_start_date",
    "planned_end_date",
    "actual_start_date",
    "actual_end_date",
]


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def init_db() -> None:
    with closing(get_connection()) as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS qualifications (
                qualification_id TEXT PRIMARY KEY,
                qualification_title TEXT NOT NULL,
                qualification_type TEXT,
                size TEXT,
                level TEXT,
                credits REAL,
                number_of_units INTEGER,
                project_manager TEXT,
                qualification_developer TEXT
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS qualification_stages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                qualification_id TEXT NOT NULL,
                stage_name TEXT NOT NULL,
                planned_duration_days INTEGER,
                planned_start_date TEXT,
                planned_end_date TEXT,
                actual_start_date TEXT,
                actual_end_date TEXT,
                UNIQUE (qualification_id, stage_name),
                FOREIGN KEY (qualification_id) REFERENCES qualifications (qualification_id)
                    ON DELETE CASCADE
            )
            """
        )
        _ensure_column(cursor, "qualifications", "qualification_developer", "TEXT")
        _ensure_column(cursor, "qualification_stages", "planned_duration_days", "INTEGER")
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_qualifications_title ON qualifications (qualification_title)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_stages_qualification_id ON qualification_stages (qualification_id)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_stages_qualification_stage ON qualification_stages (qualification_id, stage_name)"
        )
        conn.commit()


def read_qualifications() -> pd.DataFrame:
    with closing(get_connection()) as conn:
        return pd.read_sql_query(
            "SELECT * FROM qualifications ORDER BY qualification_title, qualification_id",
            conn,
        )


def read_stages() -> pd.DataFrame:
    with closing(get_connection()) as conn:
        df = pd.read_sql_query(
            "SELECT * FROM qualification_stages ORDER BY qualification_id, id",
            conn,
        )
    return _convert_stage_columns(df)


def read_stages_for_qualification(qualification_id: str) -> pd.DataFrame:
    with closing(get_connection()) as conn:
        df = pd.read_sql_query(
            "SELECT * FROM qualification_stages WHERE qualification_id = ? ORDER BY id",
            conn,
            params=(qualification_id,),
        )
    return _convert_stage_columns(df)


def add_qualification(record: dict) -> None:
    payload = {column: _normalize_scalar(record.get(column)) for column in QUALIFICATION_COLUMNS}
    with closing(get_connection()) as conn:
        conn.execute(
            """
            INSERT INTO qualifications (
                qualification_id,
                qualification_title,
                qualification_type,
                size,
                level,
                credits,
                number_of_units,
                project_manager,
                qualification_developer
            ) VALUES (
                :qualification_id,
                :qualification_title,
                :qualification_type,
                :size,
                :level,
                :credits,
                :number_of_units,
                :project_manager,
                :qualification_developer
            )
            """,
            payload,
        )
        conn.commit()


def update_qualification(qualification_id: str, record: dict) -> None:
    payload = {column: _normalize_scalar(record.get(column)) for column in QUALIFICATION_COLUMNS}
    payload["original_qualification_id"] = qualification_id
    with closing(get_connection()) as conn:
        conn.execute(
            """
            UPDATE qualifications
            SET qualification_id = :qualification_id,
                qualification_title = :qualification_title,
                qualification_type = :qualification_type,
                size = :size,
                level = :level,
                credits = :credits,
                number_of_units = :number_of_units,
                project_manager = :project_manager,
                qualification_developer = :qualification_developer
            WHERE qualification_id = :original_qualification_id
            """,
            payload,
        )
        if qualification_id != payload.get("qualification_id"):
            conn.execute(
                """
                UPDATE qualification_stages
                SET qualification_id = :new_qualification_id
                WHERE qualification_id = :old_qualification_id
                """,
                {
                    "new_qualification_id": payload.get("qualification_id"),
                    "old_qualification_id": qualification_id,
                },
            )
        conn.commit()


def delete_qualification(qualification_id: str) -> None:
    with closing(get_connection()) as conn:
        conn.execute("DELETE FROM qualifications WHERE qualification_id = ?", (qualification_id,))
        conn.commit()


def bulk_upsert_stage_dates(records: list[dict]) -> None:
    if not records:
        return

    normalized_records = []
    for record in records:
        normalized_records.append(
            (
                record["qualification_id"],
                record["stage_name"],
                _normalize_int(record.get("planned_duration_days")),
                _normalize_date(record.get("planned_start_date")),
                _normalize_date(record.get("planned_end_date")),
                _normalize_date(record.get("actual_start_date")),
                _normalize_date(record.get("actual_end_date")),
            )
        )

    with closing(get_connection()) as conn:
        conn.executemany(
            """
            INSERT INTO qualification_stages (
                qualification_id,
                stage_name,
                planned_duration_days,
                planned_start_date,
                planned_end_date,
                actual_start_date,
                actual_end_date
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(qualification_id, stage_name)
            DO UPDATE SET
                planned_duration_days = excluded.planned_duration_days,
                planned_start_date = excluded.planned_start_date,
                planned_end_date = excluded.planned_end_date,
                actual_start_date = excluded.actual_start_date,
                actual_end_date = excluded.actual_end_date
            """,
            normalized_records,
        )
        conn.commit()


def seed_missing_stages(qualification_ids: list[str], stage_names: list[str]) -> None:
    if not qualification_ids or not stage_names:
        return

    rows = [(qualification_id, stage_name) for qualification_id in qualification_ids for stage_name in stage_names]
    with closing(get_connection()) as conn:
        conn.executemany(
            """
            INSERT OR IGNORE INTO qualification_stages (
                qualification_id,
                stage_name,
                planned_duration_days,
                planned_start_date,
                planned_end_date,
                actual_start_date,
                actual_end_date
            ) VALUES (?, ?, NULL, NULL, NULL, NULL, NULL)
            """,
            rows,
        )
        conn.commit()


def _convert_stage_columns(df: pd.DataFrame) -> pd.DataFrame:
    for column in DATE_COLUMNS:
        if column in df.columns:
            df[column] = pd.to_datetime(df[column], errors="coerce")
    if "planned_duration_days" in df.columns:
        df["planned_duration_days"] = pd.to_numeric(df["planned_duration_days"], errors="coerce")
    return df


def _ensure_column(cursor: sqlite3.Cursor, table_name: str, column_name: str, column_type: str) -> None:
    columns = [row[1] for row in cursor.execute(f"PRAGMA table_info({table_name})").fetchall()]
    if column_name not in columns:
        cursor.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_type}")


def _normalize_scalar(value):
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return value


def _normalize_int(value):
    if value is None or value == "":
        return None
    if pd.isna(value):
        return None
    return int(value)


def _normalize_date(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    parsed = pd.to_datetime(value, errors="coerce")
    if pd.isna(parsed):
        return None
    return parsed.date().isoformat()
