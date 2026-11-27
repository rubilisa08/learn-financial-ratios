"""SQLite 저장소 (DECISIONS.md D-12, docs/04).

v1에서 쓰는 표: companies, meta, snapshots, reports, runs, request_log.
계정 값과 비율 결과는 표로 저장하지 않고, 저장한 원본 응답으로 그때그때 다시 계산한다.
같은 원본이면 항상 같은 결과가 나오기 때문이다(C-24). 풀이 기록이 생기는 v2에서 표로 옮긴다.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS companies (
    corp_code TEXT PRIMARY KEY, corp_name TEXT NOT NULL, stock_code TEXT NOT NULL, modify_date TEXT
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    corp_code TEXT NOT NULL, bsns_year TEXT NOT NULL, reprt_code TEXT NOT NULL, fs_div TEXT NOT NULL,
    rcept_no TEXT, fetched_at TEXT NOT NULL, raw_path TEXT NOT NULL, is_latest INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 1,
    corp_code TEXT NOT NULL, corp_name TEXT NOT NULL, bsns_year TEXT NOT NULL,
    reprt_code TEXT NOT NULL, fs_div TEXT NOT NULL, level TEXT NOT NULL, feature_stage TEXT NOT NULL,
    snapshot_id INTEGER REFERENCES snapshots(id), status TEXT NOT NULL,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_id INTEGER NOT NULL REFERENCES reports(id), kind TEXT NOT NULL, status TEXT NOT NULL,
    step TEXT, error_json TEXT, started_at TEXT, finished_at TEXT
);
CREATE TABLE IF NOT EXISTS request_log (
    request_id TEXT NOT NULL, scope TEXT NOT NULL, input_hash TEXT NOT NULL,
    response_json TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY (request_id, scope)
);
"""

FINISHED_RUN_STATUSES = ("done", "partial", "failed", "canceled", "interrupted")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.RLock()
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def connect(self):
        with self._lock:
            db = sqlite3.connect(self.path, timeout=10)
            db.row_factory = sqlite3.Row
            try:
                yield db
                db.commit()
            finally:
                db.close()

    # --- 회사 목록 ---------------------------------------------------------------

    def replace_companies(self, companies: list[dict], updated_at: str) -> None:
        """회사 목록을 통째로 바꾼다. 종목코드가 없는 회사(비상장)는 넣지 않는다."""
        listed = [c for c in companies if (c.get("stock_code") or "").strip()]
        with self.connect() as db:
            db.execute("DELETE FROM companies")
            db.executemany(
                "INSERT INTO companies (corp_code, corp_name, stock_code, modify_date) VALUES (?, ?, ?, ?)",
                [(c["corp_code"], c["corp_name"].strip(), c["stock_code"].strip(), c.get("modify_date")) for c in listed],
            )
            db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('companies_updated_at', ?)", (updated_at,))

    def companies_updated_at(self) -> str | None:
        with self.connect() as db:
            row = db.execute("SELECT value FROM meta WHERE key = 'companies_updated_at'").fetchone()
        return row["value"] if row else None

    def search_companies(self, query: str, limit: int = 20) -> list[dict]:
        """이름에 검색어가 든 상장사. 정확히 같은 이름 → 검색어로 시작 → 짧은 이름 → 종목코드 순(C-25)."""
        escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        with self.connect() as db:
            rows = db.execute(
                "SELECT corp_code, corp_name, stock_code FROM companies WHERE corp_name LIKE ? ESCAPE '\\' "
                "ORDER BY corp_name = ? DESC, corp_name LIKE ? ESCAPE '\\' DESC, length(corp_name), stock_code LIMIT ?",
                (f"%{escaped}%", query, f"{escaped}%", limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_company(self, corp_code: str) -> dict | None:
        with self.connect() as db:
            row = db.execute("SELECT corp_code, corp_name, stock_code FROM companies WHERE corp_code = ?",
                             (corp_code,)).fetchone()
        return dict(row) if row else None

    # --- 수집본 --------------------------------------------------------------------

    def latest_snapshot(self, corp_code, bsns_year, reprt_code, fs_div) -> dict | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT * FROM snapshots WHERE corp_code = ? AND bsns_year = ? AND reprt_code = ? AND fs_div = ? "
                "AND is_latest = 1 ORDER BY id DESC LIMIT 1",
                (corp_code, bsns_year, reprt_code, fs_div),
            ).fetchone()
        return dict(row) if row else None

    def add_snapshot(self, corp_code, bsns_year, reprt_code, fs_div, rcept_no, fetched_at, raw_path) -> int:
        with self.connect() as db:
            db.execute(
                "UPDATE snapshots SET is_latest = 0 WHERE corp_code = ? AND bsns_year = ? AND reprt_code = ? AND fs_div = ?",
                (corp_code, bsns_year, reprt_code, fs_div),
            )
            cursor = db.execute(
                "INSERT INTO snapshots (corp_code, bsns_year, reprt_code, fs_div, rcept_no, fetched_at, raw_path, is_latest) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 1)",
                (corp_code, bsns_year, reprt_code, fs_div, rcept_no, fetched_at, str(raw_path)),
            )
            return cursor.lastrowid

    def get_snapshot(self, snapshot_id: int) -> dict | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM snapshots WHERE id = ?", (snapshot_id,)).fetchone()
        return dict(row) if row else None

    # --- 리포트와 작업 --------------------------------------------------------------

    def create_report(self, company: dict, bsns_year, reprt_code, fs_div, level, feature_stage) -> int:
        stamp = now()
        with self.connect() as db:
            cursor = db.execute(
                "INSERT INTO reports (corp_code, corp_name, bsns_year, reprt_code, fs_div, level, feature_stage, "
                "status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'preparing', ?, ?)",
                (company["corp_code"], company["corp_name"], bsns_year, reprt_code, fs_div, level, feature_stage, stamp, stamp),
            )
            return cursor.lastrowid

    def update_report(self, report_id: int, **fields) -> None:
        fields["updated_at"] = now()
        columns = ", ".join(f"{name} = ?" for name in fields)
        with self.connect() as db:
            db.execute(f"UPDATE reports SET {columns} WHERE id = ?", (*fields.values(), report_id))

    def get_report(self, report_id: int) -> dict | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM reports WHERE id = ?", (report_id,)).fetchone()
        return dict(row) if row else None

    def list_reports(self) -> list[dict]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT r.*, (SELECT status FROM runs WHERE report_id = r.id ORDER BY id DESC LIMIT 1) AS run_status "
                "FROM reports r ORDER BY r.id DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def create_run(self, report_id: int, kind: str) -> int:
        with self.connect() as db:
            cursor = db.execute("INSERT INTO runs (report_id, kind, status) VALUES (?, ?, 'queued')", (report_id, kind))
            return cursor.lastrowid

    def update_run(self, run_id: int, **fields) -> None:
        if "error" in fields:
            error = fields.pop("error")
            fields["error_json"] = None if error is None else json.dumps(error, ensure_ascii=False)
        columns = ", ".join(f"{name} = ?" for name in fields)
        with self.connect() as db:
            db.execute(f"UPDATE runs SET {columns} WHERE id = ?", (*fields.values(), run_id))

    def get_run(self, run_id: int) -> dict | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        return self._run_dict(row)

    def latest_run(self, report_id: int) -> dict | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM runs WHERE report_id = ? ORDER BY id DESC LIMIT 1", (report_id,)).fetchone()
        return self._run_dict(row)

    @staticmethod
    def _run_dict(row) -> dict | None:
        if row is None:
            return None
        run = dict(row)
        run["error"] = json.loads(run.pop("error_json")) if run.get("error_json") else None
        return run

    def interrupt_unfinished_runs(self) -> int:
        """서버를 다시 켰을 때 끝나지 않은 작업을 '중단됨'으로 바꾼다."""
        with self.connect() as db:
            cursor = db.execute(
                "UPDATE runs SET status = 'interrupted', finished_at = ? WHERE status IN ('queued', 'running')", (now(),)
            )
            db.execute("UPDATE reports SET status = 'failed' WHERE status = 'preparing'")
            return cursor.rowcount

    # --- 중복 요청 -------------------------------------------------------------------

    def find_request(self, request_id: str, scope: str) -> dict | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM request_log WHERE request_id = ? AND scope = ?", (request_id, scope)).fetchone()
        return dict(row) if row else None

    def save_request(self, request_id: str, scope: str, input_hash: str, response: dict) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO request_log (request_id, scope, input_hash, response_json, created_at) VALUES (?, ?, ?, ?, ?)",
                (request_id, scope, input_hash, json.dumps(response, ensure_ascii=False), now()),
            )
