import os
import sqlite3
from pathlib import Path

DATA_DIR = Path(os.getenv("DATA_DIR", "./data"))
IMAGES_DIR = DATA_DIR / "images"
DB_PATH = DATA_DIR / "wildlife.db"


def get_conn() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    IMAGES_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS cameras (
                camera_id TEXT PRIMARY KEY,
                last_captured_at TEXT,
                last_received_at TEXT,
                last_battery_pct INTEGER,
                last_sd_free_pct INTEGER,
                last_sd_free_gb REAL,
                last_sd_total_gb REAL,
                last_signal TEXT,
                last_image_id INTEGER
            );

            CREATE TABLE IF NOT EXISTS images (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                camera_id TEXT NOT NULL,
                message_id TEXT UNIQUE NOT NULL,
                captured_at TEXT NOT NULL,
                received_at TEXT,
                battery_pct INTEGER,
                sd_free_pct INTEGER,
                sd_free_gb REAL,
                sd_total_gb REAL,
                temperature_c INTEGER,
                signal TEXT,
                trigger_mode TEXT,
                file_path TEXT NOT NULL,
                FOREIGN KEY (camera_id) REFERENCES cameras (camera_id)
            );

            CREATE TABLE IF NOT EXISTS processed_emails (
                message_id TEXT PRIMARY KEY,
                status TEXT NOT NULL,          -- 'ingested', 'failed_404', 'failed_other', 'skipped'
                processed_at TEXT NOT NULL,
                note TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_images_camera_captured
                ON images (camera_id, captured_at DESC);
            """
        )
