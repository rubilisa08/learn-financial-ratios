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

from ratios.hangul import choseong, has_hangul, search_pattern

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
CREATE TABLE IF NOT EXISTS company_profiles (
    corp_code TEXT PRIMARY KEY, data_json TEXT NOT NULL, fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS company_shares (
    corp_code TEXT NOT NULL, bsns_year TEXT NOT NULL, data_json TEXT NOT NULL, fetched_at TEXT NOT NULL,
    PRIMARY KEY (corp_code, bsns_year)
);
CREATE TABLE IF NOT EXISTS macro_series (
    series_key TEXT PRIMARY KEY, data_json TEXT NOT NULL, fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS company_dividends (
    corp_code TEXT NOT NULL, bsns_year TEXT NOT NULL, data_json TEXT NOT NULL, fetched_at TEXT NOT NULL,
    PRIMARY KEY (corp_code, bsns_year)
);
CREATE TABLE IF NOT EXISTS company_disclosures (
    corp_code TEXT PRIMARY KEY, data_json TEXT NOT NULL, fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chat_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_id INTEGER NOT NULL REFERENCES reports(id), snapshot_key TEXT NOT NULL,
    question TEXT NOT NULL, normalized TEXT NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL,
    cited_json TEXT NOT NULL, see_also_json TEXT NOT NULL, source TEXT NOT NULL, checked INTEGER NOT NULL,
    attempts INTEGER NOT NULL, llm_calls INTEGER NOT NULL, problems_json TEXT NOT NULL, model TEXT,
    input_tokens INTEGER, output_tokens INTEGER, cache_read_tokens INTEGER, elapsed_ms INTEGER,
    created_at TEXT NOT NULL, local_date TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS request_log (
    request_id TEXT NOT NULL, scope TEXT NOT NULL, input_hash TEXT NOT NULL,
    response_json TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY (request_id, scope)
);
"""

# 이미 있는 DB에 더할 열(분석 모드, DECISIONS.md D-18·C-39)
MIGRATIONS = {
    "reports": (("mode", "TEXT NOT NULL DEFAULT 'learning'"), ("history_snapshot_id", "INTEGER"),
                ("history_note", "TEXT")),
    "companies": (("choseong", "TEXT"),),  # 초성 검색(C-48)
}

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
            for table, columns in MIGRATIONS.items():
                existing = {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}
                for name, ddl in columns:
                    if name not in existing:
                        db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
            missing = db.execute("SELECT corp_code, corp_name FROM companies WHERE choseong IS NULL").fetchall()
            db.executemany("UPDATE companies SET choseong = ? WHERE corp_code = ?",
                           [(choseong(r["corp_name"]), r["corp_code"]) for r in missing])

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
                "INSERT INTO companies (corp_code, corp_name, stock_code, modify_date, choseong) VALUES (?, ?, ?, ?, ?)",
                [(c["corp_code"], c["corp_name"].strip(), c["stock_code"].strip(), c.get("modify_date"),
                  choseong(c["corp_name"].strip())) for c in listed],
            )
            db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('companies_updated_at', ?)", (updated_at,))

    def companies_updated_at(self) -> str | None:
        with self.connect() as db:
            row = db.execute("SELECT value FROM meta WHERE key = 'companies_updated_at'").fetchone()
        return row["value"] if row else None

    def search_companies(self, query: str, limit: int = 20) -> list[dict]:
        """이름에 검색어가 든 상장사, 또는 종목코드가 같은 상장사(C-46).
        순서: 종목코드 일치 → 이름이 같음 → 검색어로 시작 → 짧은 이름 → 종목코드(C-25)."""
        if has_hangul(query):
            return self._search_hangul(query, limit)
        escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        with self.connect() as db:
            rows = db.execute(
                "SELECT corp_code, corp_name, stock_code FROM companies "
                "WHERE corp_name LIKE ? ESCAPE '\\' OR stock_code = ? "
                "ORDER BY stock_code = ? DESC, corp_name = ? DESC, corp_name LIKE ? ESCAPE '\\' DESC, "
                "length(corp_name), stock_code LIMIT ?",
                (f"%{escaped}%", query, query, query, f"{escaped}%", limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def _search_hangul(self, query: str, limit: int) -> list[dict]:
        """한글이 든 검색어: 초성 열로 좁히고 search_pattern으로 거른다(C-48).
        순서: 종목코드 일치 → 이름이 같음 → 초성이 같음 → 이름 앞부분이 맞음 → 짧은 이름 → 종목코드."""
        cho = choseong(query)
        escaped = cho.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        with self.connect() as db:
            rows = db.execute(
                "SELECT corp_code, corp_name, stock_code, choseong FROM companies "
                "WHERE choseong LIKE ? ESCAPE '\\' OR stock_code = ?", (f"%{escaped}%", query)).fetchall()
        pattern = search_pattern(query)
        found = [r for r in rows if r["stock_code"] == query or pattern.search(r["corp_name"])]
        found.sort(key=lambda r: (r["stock_code"] != query, r["corp_name"] != query, r["choseong"] != cho,
                                  not pattern.match(r["corp_name"]), len(r["corp_name"]), r["stock_code"]))
        return [{"corp_code": r["corp_code"], "corp_name": r["corp_name"], "stock_code": r["stock_code"]}
                for r in found[:limit]]

    def recent_companies(self, limit: int = 5) -> list[dict]:
        """최근에 리포트를 만든 회사(같은 회사는 한 번)."""
        with self.connect() as db:
            rows = db.execute(
                "SELECT corp_code, corp_name, MAX(id) AS last_id FROM reports GROUP BY corp_code "
                "ORDER BY last_id DESC LIMIT ?", (limit,)).fetchall()
        result = []
        for row in rows:
            company = self.get_company(row["corp_code"])
            if company:
                result.append(company)
        return result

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

    def create_report(self, company: dict, bsns_year, reprt_code, fs_div, level, feature_stage,
                      mode: str = "learning") -> int:
        stamp = now()
        with self.connect() as db:
            cursor = db.execute(
                "INSERT INTO reports (corp_code, corp_name, bsns_year, reprt_code, fs_div, level, feature_stage, "
                "mode, status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'preparing', ?, ?)",
                (company["corp_code"], company["corp_name"], bsns_year, reprt_code, fs_div, level, feature_stage, mode,
                 stamp, stamp),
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

    def find_analysis_report(self, corp_code: str, bsns_year: str, fs_div: str) -> dict | None:
        """회사 비교(F-28)에서 다시 쓸 분석 리포트: 같은 회사·연도·기준의 가장 최근 것. 실패한 것도 돌려준다.
        실패한 것을 빼면 비교 화면이 다시 물을 때마다 새 리포트를 만들어 끝없이 실패를 되풀이한다(C-68)."""
        with self.connect() as db:
            row = db.execute(
                "SELECT * FROM reports WHERE corp_code = ? AND bsns_year = ? AND fs_div = ? AND mode = 'analysis' "
                "AND reprt_code = '11011' ORDER BY id DESC LIMIT 1",
                (corp_code, bsns_year, fs_div)).fetchone()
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

    # --- 기업개황 --------------------------------------------------------------------

    def save_profile(self, corp_code: str, data: dict) -> None:
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO company_profiles (corp_code, data_json, fetched_at) VALUES (?, ?, ?)",
                       (corp_code, json.dumps(data, ensure_ascii=False), now()))

    def save_disclosures(self, corp_code: str, data: dict) -> None:
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO company_disclosures (corp_code, data_json, fetched_at) VALUES (?, ?, ?)",
                       (corp_code, json.dumps(data, ensure_ascii=False), now()))

    def get_disclosures(self, corp_code: str) -> dict | None:
        with self.connect() as db:
            row = db.execute("SELECT data_json, fetched_at FROM company_disclosures WHERE corp_code = ?",
                             (corp_code,)).fetchone()
        return None if row is None else {"data": json.loads(row["data_json"]), "fetched_at": row["fetched_at"]}

    def save_dividends(self, corp_code: str, bsns_year: str, rows: list[dict]) -> None:
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO company_dividends (corp_code, bsns_year, data_json, fetched_at) "
                       "VALUES (?, ?, ?, ?)", (corp_code, bsns_year, json.dumps(rows, ensure_ascii=False), now()))

    def get_dividends(self, corp_code: str, bsns_year: str) -> dict | None:
        with self.connect() as db:
            row = db.execute("SELECT data_json, fetched_at FROM company_dividends WHERE corp_code = ? AND bsns_year = ?",
                             (corp_code, bsns_year)).fetchone()
        return None if row is None else {"rows": json.loads(row["data_json"]), "fetched_at": row["fetched_at"]}

    def save_shares(self, corp_code: str, bsns_year: str, rows: list[dict]) -> None:
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO company_shares (corp_code, bsns_year, data_json, fetched_at) VALUES (?, ?, ?, ?)",
                       (corp_code, bsns_year, json.dumps(rows, ensure_ascii=False), now()))

    def get_shares(self, corp_code: str, bsns_year: str) -> dict | None:
        with self.connect() as db:
            row = db.execute("SELECT data_json, fetched_at FROM company_shares WHERE corp_code = ? AND bsns_year = ?",
                             (corp_code, bsns_year)).fetchone()
        return None if row is None else {"rows": json.loads(row["data_json"]), "fetched_at": row["fetched_at"]}

    def save_macro(self, series_key: str, values: dict) -> None:
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO macro_series (series_key, data_json, fetched_at) VALUES (?, ?, ?)",
                       (series_key, json.dumps(values, ensure_ascii=False), now()))

    def get_macro(self) -> dict[str, dict]:
        with self.connect() as db:
            rows = db.execute("SELECT series_key, data_json, fetched_at FROM macro_series").fetchall()
        return {r["series_key"]: {"values": json.loads(r["data_json"]), "fetched_at": r["fetched_at"]} for r in rows}

    def get_profile(self, corp_code: str) -> dict | None:
        with self.connect() as db:
            row = db.execute("SELECT data_json, fetched_at FROM company_profiles WHERE corp_code = ?",
                             (corp_code,)).fetchone()
        return None if row is None else {"data": json.loads(row["data_json"]), "fetched_at": row["fetched_at"]}

    # --- 질문 도우미 (docs/08) --------------------------------------------------------

    def save_chat(self, row: dict) -> int:
        row = {**row, "created_at": now()}
        columns = ", ".join(row)
        with self.connect() as db:
            cursor = db.execute(f"INSERT INTO chat_messages ({columns}) VALUES ({', '.join('?' * len(row))})",
                                tuple(row.values()))
            return cursor.lastrowid

    def find_chat(self, report_id: int, snapshot_key: str, normalized: str) -> dict | None:
        """같은 리포트·같은 수집본·같은 질문에 검사를 통과한 답이 있으면 돌려준다."""
        with self.connect() as db:
            row = db.execute(
                "SELECT * FROM chat_messages WHERE report_id = ? AND snapshot_key = ? AND normalized = ? "
                "AND checked = 1 ORDER BY id DESC LIMIT 1", (report_id, snapshot_key, normalized)).fetchone()
        return dict(row) if row else None

    def list_chats(self, report_id: int, limit: int | None = None) -> list[dict]:
        with self.connect() as db:
            rows = db.execute("SELECT * FROM chat_messages WHERE report_id = ? ORDER BY id DESC LIMIT ?",
                              (report_id, limit or -1)).fetchall()
        return [dict(r) for r in reversed(rows)]

    def count_llm_calls(self, local_date: str) -> int:
        with self.connect() as db:
            row = db.execute("SELECT COALESCE(SUM(llm_calls), 0) AS n FROM chat_messages WHERE local_date = ?",
                             (local_date,)).fetchone()
        return int(row["n"])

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
