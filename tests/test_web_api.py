"""구현 4단계 기대값 테스트: 웹 API (API_SPEC.md 2절, 4절).

실제 DART에 접속하지 않는다. 저장해 둔 삼성전자 응답을 돌려주는 가짜 DART 클라이언트를 쓰고,
작업은 요청 안에서 바로 실행한다(run_jobs_inline).
"""

from __future__ import annotations

import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from ratios.dart import DartError, DartErrorKind, FetchResult
from ratios.service import Settings
from ratios.web.app import create_app

from conftest import FIXTURES

FAKE_KEY = "k" * 40
SAMSUNG_RAW = (FIXTURES / "fnlttSinglAcntAll_00126380_2025_11011_CFS.json").read_bytes()


class FakeDart:
    def __init__(self, error: DartError | None = None):
        self.calls = 0
        self.error = error

    def fetch_full_statements(self, corp_code, bsns_year, reprt_code="11011", fs_div="CFS"):
        self.calls += 1
        if self.error:
            raise self.error
        data = json.loads(SAMSUNG_RAW)
        return FetchResult(
            raw=SAMSUNG_RAW, data=data,
            request={"api": "fnlttSinglAcntAll", "corp_code": corp_code, "bsns_year": bsns_year,
                     "reprt_code": reprt_code, "fs_div": fs_div},
            fetched_at="2026-11-27T05:46:00+00:00", items=data["list"],
        )

    def leaks_key(self, data: bytes) -> bool:
        return FAKE_KEY.encode() in data

    def close(self):
        pass


def _make(tmp_path, dart=None, stage="v1"):
    dart = dart or FakeDart()
    settings = Settings(
        data_dir=tmp_path, feature_stage=stage, dart_factory=lambda: dart,
        run_jobs_inline=True, auto_refresh_companies=False,
    )
    app = create_app(settings)
    app.state.service.store.replace_companies(
        [
            {"corp_code": "00126380", "corp_name": "삼성전자", "stock_code": "005930", "modify_date": "20260101"},
            {"corp_code": "00126371", "corp_name": "삼성전기", "stock_code": "009150", "modify_date": "20260101"},
            {"corp_code": "00999999", "corp_name": "삼성전자서비스", "stock_code": "", "modify_date": "20260101"},
        ],
        updated_at="2026-11-27",
    )
    return TestClient(app), dart


def _create(client, request_id="req-1", **overrides):
    body = {"corp_code": "00126380", "bsns_year": "2025", "reprt_code": "11011", "fs_div": "CFS",
            "level": "basic", "request_id": request_id}
    body.update(overrides)
    return client.post("/api/reports", json=body)


# --- 회사 검색 --------------------------------------------------------------------

def test_company_search_returns_only_listed_companies(tmp_path):
    client, _ = _make(tmp_path)
    res = client.get("/api/companies", params={"q": "삼성전"})
    assert res.status_code == 200
    body = res.json()
    assert body["list_updated_at"] == "2026-11-27"
    names = [c["corp_name"] for c in body["candidates"]]
    assert "삼성전자" in names and "삼성전기" in names
    assert "삼성전자서비스" not in names  # 비상장사
    assert body["candidates"][0] == {"corp_code": "00126380", "corp_name": "삼성전자", "stock_code": "005930"}


@pytest.mark.parametrize("q", ["", "   "])
def test_empty_search_is_invalid_input(tmp_path, q):
    client, _ = _make(tmp_path)
    res = client.get("/api/companies", params={"q": q})
    assert res.status_code == 400
    assert res.json()["error"]["kind"] == "invalid_input"


# --- 리포트 만들기 -----------------------------------------------------------------

def test_create_report_becomes_ready_with_fake_dart(tmp_path):
    client, dart = _make(tmp_path)
    res = _create(client)
    assert res.status_code == 202
    report_id = res.json()["report_id"]
    body = client.get(f"/api/reports/{report_id}").json()
    assert body["status"] == "ready"
    assert body["run"]["status"] == "done"
    assert dart.calls == 1


def test_same_request_id_does_not_create_twice(tmp_path):
    client, dart = _make(tmp_path)
    first = _create(client, request_id="same").json()
    second = _create(client, request_id="same").json()
    assert first == second
    assert len(client.get("/api/reports").json()["reports"]) == 1
    assert dart.calls == 1


def test_same_request_id_with_different_input_conflicts(tmp_path):
    client, _ = _make(tmp_path)
    _create(client, request_id="same")
    res = _create(client, request_id="same", fs_div="OFS")
    assert res.status_code == 409
    assert res.json()["error"]["kind"] == "request_conflict"


def test_second_report_reuses_latest_snapshot(tmp_path):
    client, dart = _make(tmp_path)
    _create(client, request_id="a")
    _create(client, request_id="b")
    assert dart.calls == 1  # 같은 조건의 수집본을 다시 쓴다


@pytest.mark.parametrize("field,value", [("reprt_code", "11012"), ("fs_div", "SFS"), ("bsns_year", "2014"), ("corp_code", "00999999")])
def test_invalid_report_input_is_rejected(tmp_path, field, value):
    client, dart = _make(tmp_path)
    res = _create(client, **{field: value})
    assert res.status_code == 400
    assert res.json()["error"]["kind"] == "invalid_input"
    assert dart.calls == 0


# --- 리포트 내용 -------------------------------------------------------------------

def test_report_payload_matches_spec(tmp_path):
    client, _ = _make(tmp_path)
    report_id = _create(client).json()["report_id"]
    body = client.get(f"/api/reports/{report_id}").json()

    header = body["header"]
    assert header["corp_name"] == "삼성전자"
    assert header["rcept_no"] == "20260310002820"
    assert header["source_url"] == "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260310002820"
    assert header["display_unit"]["name"] == "백만원"
    assert header["display_unit"]["estimated"] is True
    assert header["periods"] == {"current": "제57기", "prior": "제56기", "prior2": "제55기"}
    assert header["notice"] == "학습용이며 투자 판단 자료가 아님"

    equity = next(a for a in body["accounts"] if a["key"] == "total_equity")
    assert equity["label"] == "자본총계(자기자본)"
    assert equity["amounts"]["current"] == {"won": "436320337000000", "display": "436,320,337"}

    roe = next(c for c in body["cards"] if c["ratio_key"] == "roe")
    assert roe["value"]["display"] == "10.78%"
    assert roe["prior_value"]["display"] == "9.00%"
    assert roe["fact_sentence"] == "2025년 ROE는 10.78%로 전기 9.00%보다 1.78%p 높다(삼성전자 2025 사업보고서, 연결)."


def test_values_are_hidden_from_v2(tmp_path):
    client, _ = _make(tmp_path, stage="v2")
    report_id = _create(client).json()["report_id"]
    body = client.get(f"/api/reports/{report_id}").json()
    assert body["feature_stage"] == "v2"
    roe = next(c for c in body["cards"] if c["ratio_key"] == "roe")
    for key in ("value", "prior_value", "substitution", "fact_sentence"):
        assert roe[key] is None
    assert "10.78" not in json.dumps(body)  # 정답 값이 응답 어디에도 없다


# --- 오류 ------------------------------------------------------------------------

def test_filing_not_found_is_reported_with_next_action(tmp_path):
    error = DartError(DartErrorKind.FILING_NOT_FOUND, "조회된 데이타가 없습니다.", status="013")
    client, _ = _make(tmp_path, dart=FakeDart(error=error))
    report_id = _create(client).json()["report_id"]
    body = client.get(f"/api/reports/{report_id}").json()
    assert body["status"] == "failed"
    err = body["run"]["error"]
    assert err["kind"] == "filing_not_found"
    assert err["dart_status"] == "013"
    assert err["next_action"]
    assert body["cards"] == []
    assert FAKE_KEY not in json.dumps(body)


def test_missing_report_is_not_found(tmp_path):
    client, _ = _make(tmp_path)
    res = client.get("/api/reports/999")
    assert res.status_code == 404
    assert res.json()["error"]["kind"] == "not_found"


# --- 다시 가져오기, 취소, 재시작 ------------------------------------------------------

def test_refresh_fetches_again_and_keeps_old_snapshot(tmp_path):
    client, dart = _make(tmp_path)
    report_id = _create(client).json()["report_id"]
    res = client.post(f"/api/reports/{report_id}/refresh", json={"request_id": "r1"})
    assert res.status_code == 202
    assert dart.calls == 2
    with sqlite3.connect(tmp_path / "app.db") as db:
        rows = db.execute("SELECT is_latest FROM snapshots ORDER BY id").fetchall()
    assert [r[0] for r in rows] == [0, 1]
    assert client.get(f"/api/reports/{report_id}").json()["status"] == "ready"


def test_cancel_finished_run_keeps_status(tmp_path):
    client, _ = _make(tmp_path)
    run_id = _create(client).json()["run_id"]
    res = client.post(f"/api/runs/{run_id}/cancel")
    assert res.status_code == 200
    assert res.json() == {"run_id": run_id, "status": "done"}


def test_restart_marks_unfinished_runs_interrupted(tmp_path):
    client, _ = _make(tmp_path)
    run_id = _create(client).json()["run_id"]
    with sqlite3.connect(tmp_path / "app.db") as db:
        db.execute("UPDATE runs SET status = 'running' WHERE id = ?", (run_id,))
    client2, _ = _make(tmp_path)  # 서버를 다시 켠 것과 같다
    body = client2.get("/api/reports").json()
    assert body["reports"][0]["run_status"] == "interrupted"


# --- 화면 -------------------------------------------------------------------------

def test_index_page_is_served(tmp_path):
    client, _ = _make(tmp_path)
    res = client.get("/")
    assert res.status_code == 200
    assert "공시로 배우는 재무제표" in res.text


# --- 학습 예시와 종목코드 검색 (C-46) -----------------------------------------------------

def test_stock_code_search_finds_the_company(tmp_path):
    client, _ = _make(tmp_path)
    body = client.get("/api/companies", params={"q": "005930"}).json()
    assert body["candidates"][0] == {"corp_code": "00126380", "corp_name": "삼성전자", "stock_code": "005930"}


def test_examples_show_only_listed_companies_with_note(tmp_path):
    client, _ = _make(tmp_path)  # 테스트 회사 목록에는 삼성전자·삼성전기만 있다
    body = client.get("/api/examples").json()
    assert "투자 추천이 아니라" in body["note"]
    assert [e["corp_name"] for e in body["examples"]] == ["삼성전자"]
    example = body["examples"][0]
    assert example["stock_code"] == "005930" and example["lesson"] == "연결과 별도의 차이"
    assert example["suggest"] == {"mode": "analysis", "fs_div": "CFS", "bsns_year": "2025"}
    assert body["recent"] == []


def test_recent_companies_after_a_report(tmp_path):
    client, _ = _make(tmp_path)
    _create(client)
    recent = client.get("/api/examples").json()["recent"]
    assert recent == [{"corp_code": "00126380", "corp_name": "삼성전자", "stock_code": "005930"}]


# --- 초성 검색과 자동완성 (C-48) ------------------------------------------------------------

def test_choseong_search_api(tmp_path):
    client, _ = _make(tmp_path)
    names = [c["corp_name"] for c in client.get("/api/companies", params={"q": "ㅅㅅㅈ"}).json()["candidates"]]
    assert names == ["삼성전자", "삼성전기"]  # 비상장 삼성전자서비스는 없다


def test_autocomplete_limit(tmp_path):
    client, _ = _make(tmp_path)
    assert len(client.get("/api/companies", params={"q": "ㅅ", "limit": 1}).json()["candidates"]) == 1
    assert len(client.get("/api/companies", params={"q": "ㅅ", "limit": 999}).json()["candidates"]) == 2  # 최대 20


def test_screen_files_are_revalidated(tmp_path):
    """고친 화면이 브라우저 캐시 때문에 안 보이지 않도록 화면 파일은 no-cache로 보낸다."""
    client, _ = _make(tmp_path)
    for path in ("/", "/static/app.js", "/static/style.css", "/static/analysis.js"):
        assert client.get(path).headers["cache-control"] == "no-cache", path
    assert "cache-control" not in client.get("/api/reports").headers


def test_index_versions_screen_files(tmp_path):
    """화면 파일 주소에 수정 시각이 붙어, 파일이 바뀌면 브라우저가 새로 받는다."""
    from ratios.web.app import STATIC_DIR
    html = _make(tmp_path)[0].get("/").text
    for name in ("app.js", "analysis.js", "style.css"):
        version = int((STATIC_DIR / name).stat().st_mtime)
        assert f'/static/{name}?v={version}"' in html
