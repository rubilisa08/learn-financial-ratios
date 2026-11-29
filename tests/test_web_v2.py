"""구현 5단계 기대값 테스트: v2 웹 API (API_SPEC.md 3절).

실제 DART에 접속하지 않는다. 저장해 둔 삼성전자 2025 연결·별도 응답을 돌려주는 가짜 DART를 쓰고,
작업은 요청 안에서 바로 실행한다. 정답·오답 값은 test_diagnosis.py와 같은 손 기록에서 왔다.

이 파일의 기대값은 사람이 검토한 뒤 고정한다. 구현(Ralph 포함)은 기대값을 고치지 않는다.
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
RAW = {fs: (FIXTURES / f"fnlttSinglAcntAll_00126380_2025_11011_{fs}.json").read_bytes() for fs in ("CFS", "OFS")}
NOT_FOUND = DartError(DartErrorKind.FILING_NOT_FOUND, "조회된 데이타가 없습니다.", status="013")


class FakeDart:
    def __init__(self, errors: dict[str, DartError] | None = None):
        self.calls: list[str] = []
        self.errors = errors or {}

    def fetch_full_statements(self, corp_code, bsns_year, reprt_code="11011", fs_div="CFS"):
        self.calls.append(fs_div)
        if fs_div in self.errors:
            raise self.errors[fs_div]
        data = json.loads(RAW[fs_div])
        return FetchResult(
            raw=RAW[fs_div], data=data,
            request={"api": "fnlttSinglAcntAll", "corp_code": corp_code, "bsns_year": bsns_year,
                     "reprt_code": reprt_code, "fs_div": fs_div},
            fetched_at="2026-11-29T05:00:00+00:00", items=data["list"],
        )

    def leaks_key(self, data: bytes) -> bool:
        return FAKE_KEY.encode() in data

    def close(self):
        pass


def _make(tmp_path, dart=None, stage="v2"):
    dart = dart or FakeDart()
    settings = Settings(data_dir=tmp_path, feature_stage=stage, dart_factory=lambda: dart,
                        run_jobs_inline=True, auto_refresh_companies=False)
    app = create_app(settings)
    app.state.service.store.replace_companies(
        [{"corp_code": "00126380", "corp_name": "삼성전자", "stock_code": "005930", "modify_date": "20260101"}],
        updated_at="2026-11-29",
    )
    return TestClient(app), dart


def _report(client, fs_div="CFS", level="basic", request_id="req-1"):
    res = client.post("/api/reports", json={"corp_code": "00126380", "bsns_year": "2025", "reprt_code": "11011",
                                            "fs_div": fs_div, "level": level, "request_id": request_id})
    assert res.status_code == 202
    return res.json()["report_id"]


_counter = iter(range(1, 10_000))


def _answer(client, report_id, ratio_key, answer, request_id=None):
    return client.post(f"/api/reports/{report_id}/attempts",
                       json={"ratio_key": ratio_key, "answer": answer,
                             "request_id": request_id or f"a-{next(_counter)}"})


def _card(client, report_id, ratio_key):
    body = client.get(f"/api/reports/{report_id}").json()
    return next(c for c in body["cards"] if c["ratio_key"] == ratio_key)


def _count(tmp_path, sql):
    with sqlite3.connect(tmp_path / "app.db") as db:
        return db.execute(sql).fetchone()[0]


# --- 별도재무제표 함께 받기 (C-28) ------------------------------------------------------

def test_cfs_report_also_fetches_ofs_in_v2(tmp_path):
    client, dart = _make(tmp_path)
    report_id = _report(client)
    assert dart.calls == ["CFS", "OFS"]
    assert client.get(f"/api/reports/{report_id}").json()["status"] == "ready"


@pytest.mark.parametrize("stage, fs_div, calls", [("v1", "CFS", ["CFS"]), ("v2", "OFS", ["OFS"])])
def test_ofs_is_not_fetched_otherwise(tmp_path, stage, fs_div, calls):
    client, dart = _make(tmp_path, stage=stage)
    _report(client, fs_div=fs_div)
    assert dart.calls == calls


def test_ofs_failure_does_not_fail_the_report(tmp_path):
    client, _ = _make(tmp_path, dart=FakeDart(errors={"OFS": NOT_FOUND}))
    report_id = _report(client)
    body = client.get(f"/api/reports/{report_id}").json()
    assert body["status"] == "ready" and body["run"]["status"] == "done"
    res = _answer(client, report_id, "debt_ratio", "41.12").json()
    assert (res["result"], res["diagnosis_key"]) == ("wrong", None)  # 별도 수집본이 없으니 진단하지 않는다


# --- 카드 숨기기 ------------------------------------------------------------------------

def test_cards_start_closed(tmp_path):
    client, _ = _make(tmp_path)
    report_id = _report(client)
    body = client.get(f"/api/reports/{report_id}").json()
    card = next(c for c in body["cards"] if c["ratio_key"] == "roe")
    assert card["opened"] is False and card["opened_by"] is None
    assert card["last_attempt"] is None and card["hint_step"] == 0
    for field in ("value", "prior_value", "substitution", "fact_sentence", "check_questions"):
        assert card[field] is None
    assert card["formula_text"] == "당기순이익 ÷ 평균 자본총계 × 100"  # 문제(산식)는 보인다
    text = json.dumps(body, ensure_ascii=False)
    for secret in ("10.78", "10.36", "232.76", "42.96"):
        assert secret not in text


# --- 답 판정 ----------------------------------------------------------------------------

def test_wrong_answer_is_diagnosed_and_card_stays_closed(tmp_path):
    client, _ = _make(tmp_path)
    report_id = _report(client)
    res = _answer(client, report_id, "roe", "10.36%")
    assert res.status_code == 200
    body = res.json()
    assert body["try_no"] == 1 and body["answer"] == "10.36" and body["repeated"] is False
    assert (body["result"], body["is_correct"], body["diagnosis_key"]) == ("wrong", False, "end_balance")
    assert body["diagnosis"] == "평균 대신 기말 잔액을 쓴 것 같아요."
    assert body["card"]["opened"] is False and body["card"]["value"] is None
    assert "10.78" not in json.dumps(body, ensure_ascii=False)  # 틀려도 정답은 열리지 않는다(C-27)
    assert _card(client, report_id, "roe")["last_attempt"]["diagnosis_key"] == "end_balance"


def test_correct_answer_opens_the_card(tmp_path):
    client, _ = _make(tmp_path)
    report_id = _report(client)
    body = _answer(client, report_id, "roe", "10.78").json()
    assert (body["result"], body["is_correct"], body["diagnosis_key"]) == ("correct", True, None)
    assert body["diagnosis"] == "정답이에요."
    card = body["card"]
    assert card["opened"] is True and card["opened_by"] == "correct"
    assert card["value"]["display"] == "10.78%"
    assert card["fact_sentence"] == "2025년 ROE는 10.78%로 전기 9.00%보다 1.78%p 높다(삼성전자 2025 사업보고서, 연결)."
    assert card["check_questions"]  # 스스로 확인할 질문(F-13)은 열린 카드에만
    assert _card(client, report_id, "roe")["opened_by"] == "correct"
    assert _card(client, report_id, "roa")["value"] is None  # 다른 카드는 그대로 닫혀 있다


def test_controlling_basis_is_accepted_and_opens(tmp_path):
    client, _ = _make(tmp_path)
    report_id = _report(client)
    body = _answer(client, report_id, "roe", "10.85").json()
    assert (body["result"], body["is_correct"], body["diagnosis_key"]) == ("accepted", True, "controlling_basis")
    assert body["diagnosis"] == "지배기업 소유주지분 기준으로 계산했네요."
    assert body["card"]["opened_by"] == "accepted"


def test_almost_and_separate_fs(tmp_path):
    client, _ = _make(tmp_path)
    report_id = _report(client)
    almost = _answer(client, report_id, "roe", "10.8").json()
    assert (almost["result"], almost["diagnosis_key"], almost["card"]["opened"]) == ("almost", "rounding", False)
    separate = _answer(client, report_id, "debt_ratio", "41.12").json()
    assert (separate["result"], separate["diagnosis_key"]) == ("wrong", "separate_fs")


@pytest.mark.parametrize("answer", ["", "   ", "약 230", "2.3.4"])
def test_unreadable_answer_is_rejected_without_record(tmp_path, answer):
    client, _ = _make(tmp_path)
    report_id = _report(client)
    res = _answer(client, report_id, "current_ratio", answer)
    assert res.status_code == 400
    assert res.json()["error"]["kind"] == "invalid_input"
    assert res.json()["error"]["message"] == "숫자만 입력해 주세요. 예: 232.76"
    assert _count(tmp_path, "SELECT count(*) FROM attempts") == 0


def test_repeating_the_same_answer_does_not_add_a_record(tmp_path):
    client, _ = _make(tmp_path)
    report_id = _report(client)
    first = _answer(client, report_id, "roe", "10.36").json()
    again = _answer(client, report_id, "roe", "10.36%").json()  # 같은 수
    assert again["attempt_id"] == first["attempt_id"] and again["repeated"] is True
    assert _count(tmp_path, "SELECT count(*) FROM attempts") == 1
    other = _answer(client, report_id, "roe", "11.24").json()
    assert other["try_no"] == 2 and other["diagnosis_key"] == "begin_balance"


def test_attempt_request_id_is_idempotent(tmp_path):
    client, _ = _make(tmp_path)
    report_id = _report(client)
    first = _answer(client, report_id, "roe", "10.36", request_id="same").json()
    assert _answer(client, report_id, "roe", "10.36", request_id="same").json() == first
    conflict = _answer(client, report_id, "roe", "11.24", request_id="same")
    assert conflict.status_code == 409 and conflict.json()["error"]["kind"] == "request_conflict"


def test_attempt_is_stored_with_correct_value(tmp_path):
    client, _ = _make(tmp_path)
    report_id = _report(client)
    _answer(client, report_id, "roe", "10.36")
    with sqlite3.connect(tmp_path / "app.db") as db:
        row = db.execute("SELECT kind, answer, result, is_correct, diagnosis_key, correct_value, try_no "
                         "FROM attempts").fetchone()
    kind, answer, result, is_correct, diagnosis_key, correct_value, try_no = row
    assert (kind, answer, result, is_correct, diagnosis_key, try_no) == ("answer", "10.36", "wrong", 0, "end_balance", 1)
    assert correct_value.startswith("0.10782")  # 판정 당시 정답 원값(반올림 전 비율)


@pytest.mark.parametrize("ratio_key", ["unknown_ratio", ""])
def test_unknown_ratio_is_invalid(tmp_path, ratio_key):
    client, _ = _make(tmp_path)
    report_id = _report(client)
    assert _answer(client, report_id, ratio_key, "10").status_code == 400


def test_v1_report_does_not_take_answers(tmp_path):
    client, _ = _make(tmp_path, stage="v1")
    report_id = _report(client)
    res = _answer(client, report_id, "roe", "10.78")
    assert res.status_code == 400 and res.json()["error"]["kind"] == "invalid_input"


# --- 힌트 (C-29) -----------------------------------------------------------------------

def _hint(client, attempt_id, step):
    return client.post(f"/api/attempts/{attempt_id}/hints", json={"step": step})


def test_hint_ladder_opens_one_step_at_a_time(tmp_path):
    client, _ = _make(tmp_path)
    report_id = _report(client)
    attempt_id = _answer(client, report_id, "roe", "10.36").json()["attempt_id"]

    skipped = _hint(client, attempt_id, 2)
    assert skipped.status_code == 400 and skipped.json()["error"]["message"] == "힌트는 한 단계씩 열 수 있어요."

    step1 = _hint(client, attempt_id, 1).json()
    assert step1["source"] == "fixed"
    assert step1["text"] == "분자는 1년 동안 쌓인 값이고, 분모는 한 시점의 잔액이에요. 분모에 어느 시점의 잔액을 넣었나요?"
    assert "10.78" not in json.dumps(step1, ensure_ascii=False)
    assert _card(client, report_id, "roe")["hint_step"] == 1

    step2 = _hint(client, attempt_id, 2).json()
    assert step2["source"] == "glossary"
    terms = {t["term"]: t["definition"] for t in step2["terms"]}
    assert terms["평균 잔액"] == "기초 잔액과 기말 잔액을 더해 2로 나눈 값."  # 입문 정의(docs/05 1절)
    assert {"당기순이익", "자본총계"} <= set(terms)
    assert "10.78" not in json.dumps(step2, ensure_ascii=False)

    step3 = _hint(client, attempt_id, 3).json()
    assert step3["source"] == "code"
    assert step3["card"]["opened_by"] == "hint" and step3["card"]["value"]["display"] == "10.78%"
    assert _card(client, report_id, "roe")["opened_by"] == "hint"
    assert _count(tmp_path, "SELECT count(*) FROM hint_views") == 3


def test_hint_step_two_uses_report_level(tmp_path):
    client, _ = _make(tmp_path)
    report_id = _report(client, level="intermediate")
    attempt_id = _answer(client, report_id, "roe", "10.36").json()["attempt_id"]
    _hint(client, attempt_id, 1)
    terms = {t["term"]: t["definition"] for t in _hint(client, attempt_id, 2).json()["terms"]}
    assert terms["평균 잔액"] == ("기간 동안 쌓인 손익(분자)과 시점 잔액(분모)의 기간을 맞추려고 쓴다. "
                              "분기별 잔액 평균을 쓰는 교재도 있다.")


def test_hint_progress_is_per_ratio_across_attempts(tmp_path):
    client, _ = _make(tmp_path)
    report_id = _report(client)
    first = _answer(client, report_id, "roe", "10.36").json()["attempt_id"]
    _hint(client, first, 1)
    second = _answer(client, report_id, "roe", "11.24").json()["attempt_id"]
    step1_again = _hint(client, second, 1).json()  # 1단계는 최근 답의 진단으로 다시 볼 수 있다
    assert step1_again["text"] == "산식의 \"평균\"을 다시 볼까요? 기초와 기말 중 하나만 넣지 않았나요?"
    assert _hint(client, second, 2).status_code == 200


def test_reopening_a_hint_does_not_add_a_record(tmp_path):
    client, _ = _make(tmp_path)
    report_id = _report(client)
    attempt_id = _answer(client, report_id, "roe", "10.36").json()["attempt_id"]
    first = _hint(client, attempt_id, 1).json()
    assert _hint(client, attempt_id, 1).json() == first
    assert _count(tmp_path, "SELECT count(*) FROM hint_views") == 1


def test_no_hints_for_a_correct_attempt(tmp_path):
    client, _ = _make(tmp_path)
    report_id = _report(client)
    attempt_id = _answer(client, report_id, "roe", "10.78").json()["attempt_id"]
    assert _hint(client, attempt_id, 1).status_code == 400


def test_hint_for_missing_attempt_is_not_found(tmp_path):
    client, _ = _make(tmp_path)
    _report(client)
    assert _hint(client, 999, 1).status_code == 404


# --- 바로 보기 --------------------------------------------------------------------------

def test_reveal_opens_every_closed_card_and_records_it(tmp_path):
    client, _ = _make(tmp_path)
    report_id = _report(client)
    _answer(client, report_id, "roe", "10.78")  # 이미 맞힌 카드
    res = client.post(f"/api/reports/{report_id}/reveal", json={"request_id": "r-1"})
    assert res.status_code == 200
    revealed = res.json()["revealed"]
    assert len(revealed) == 9 and "roe" not in revealed
    body = client.get(f"/api/reports/{report_id}").json()
    assert all(c["opened"] for c in body["cards"])
    assert _card(client, report_id, "current_ratio")["opened_by"] == "reveal"
    assert _card(client, report_id, "roe")["opened_by"] == "correct"
    assert _count(tmp_path, "SELECT count(*) FROM attempts WHERE kind = 'reveal'") == 9


def test_reveal_selected_ratios_only(tmp_path):
    client, _ = _make(tmp_path)
    report_id = _report(client)
    res = client.post(f"/api/reports/{report_id}/reveal", json={"request_id": "r-1", "ratio_keys": ["roa"]})
    assert res.json()["revealed"] == ["roa"]
    assert _card(client, report_id, "roa")["opened"] is True
    assert _card(client, report_id, "roe")["opened"] is False


# --- v1 회귀 ---------------------------------------------------------------------------

def test_v1_cards_are_open_without_v2_fields_breaking(tmp_path):
    client, _ = _make(tmp_path, stage="v1")
    report_id = _report(client)
    card = _card(client, report_id, "roe")
    assert card["value"]["display"] == "10.78%"
