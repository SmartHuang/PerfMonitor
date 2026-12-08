import sqlite3
import time
from pathlib import Path

_DB_PATH = Path.home() / ".perfmonitor" / "data.db"

_EXTRA_METRICS_COLUMNS: list[tuple[str, str]] = [
    ("cpu_top_thread_pct", "REAL"),
    ("cpu_top_thread_name", "TEXT"),
    ("cpu_main_pct", "REAL"),
    ("cpu_render_pct", "REAL"),
    ("cpu_big_freq_pct", "REAL"),
    ("gpu_freq_mhz", "REAL"),
    ("gpu_freq_pct", "REAL"),
    ("bottleneck", "TEXT"),
]


def _connect() -> sqlite3.Connection:
    _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(_DB_PATH))
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS sessions (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            device      TEXT,
            package     TEXT,
            start_time  REAL,
            end_time    REAL
        );

        CREATE TABLE IF NOT EXISTS metrics (
            id                  INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id          INTEGER REFERENCES sessions(id),
            ts                  REAL,
            fps                 REAL,
            jank_count          INTEGER,
            avg_frame_ms        REAL,
            cpu_app             REAL,
            cpu_system          REAL,
            mem_pss_kb          INTEGER,
            mem_java_kb         INTEGER,
            mem_native_kb       INTEGER,
            mem_graphics_kb     INTEGER,
            gpu_usage           REAL,
            battery_level       INTEGER,
            battery_temp        REAL,
            battery_current_ma  REAL
        );
    """)

    existing_cols = {
        row[1] for row in conn.execute("PRAGMA table_info(metrics)").fetchall()
    }
    for col_name, col_type in _EXTRA_METRICS_COLUMNS:
        if col_name not in existing_cols:
            conn.execute(f"ALTER TABLE metrics ADD COLUMN {col_name} {col_type}")

    conn.commit()
    return conn


class RecordingSession:
    def __init__(self, device: str, package: str):
        self._conn = _connect()
        cur = self._conn.execute(
            "INSERT INTO sessions (device, package, start_time) VALUES (?,?,?)",
            (device, package, time.time()),
        )
        self._conn.commit()
        self._id = cur.lastrowid

    def record(self, snap: dict):
        self._conn.execute("""
            INSERT INTO metrics (
                session_id, ts, fps, jank_count, avg_frame_ms,
                cpu_app, cpu_system,
                mem_pss_kb, mem_java_kb, mem_native_kb, mem_graphics_kb,
                gpu_usage, battery_level, battery_temp, battery_current_ma,
                cpu_top_thread_pct, cpu_top_thread_name,
                cpu_main_pct, cpu_render_pct, cpu_big_freq_pct,
                gpu_freq_mhz, gpu_freq_pct, bottleneck
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (
            self._id,
            snap.get("ts", 0),
            snap.get("fps", 0),
            snap.get("jank_count", 0),
            snap.get("avg_frame_ms", 0),
            snap.get("cpu_app", 0),
            snap.get("cpu_system", 0),
            snap.get("mem_pss_kb", 0),
            snap.get("mem_java_kb", 0),
            snap.get("mem_native_kb", 0),
            snap.get("mem_graphics_kb", 0),
            snap.get("gpu_usage", -1),
            snap.get("battery_level", 0),
            snap.get("battery_temp", 0),
            snap.get("battery_current_ma"),
            snap.get("cpu_top_thread_pct", -1),
            snap.get("cpu_top_thread_name", ""),
            snap.get("cpu_main_pct", -1),
            snap.get("cpu_render_pct", -1),
            snap.get("cpu_big_freq_pct", -1),
            snap.get("gpu_freq_mhz", -1),
            snap.get("gpu_freq_pct", -1),
            snap.get("bottleneck_code", ""),
        ))
        self._conn.commit()

    def close(self):
        self._conn.execute(
            "UPDATE sessions SET end_time=? WHERE id=?",
            (time.time(), self._id),
        )
        self._conn.commit()
        self._conn.close()
