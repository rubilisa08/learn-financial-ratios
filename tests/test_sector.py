"""금융업 재무제표 예외 처리 (PRD 6-3·6-5, DECISIONS.md C-53).

기대값의 출처: 2026-11-29에 받은 KB금융·LG·삼성전자 2025 사업보고서 응답(tests/fixtures/dart).
KB금융의 금액(영업활동현금흐름 4조 2,264억원, 당기순이익 5조 8,407억원)은 응답의 계정 행 값이고,
72%는 이 둘을 손으로 나눈 값이다(4.2264 ÷ 5.8407 = 0.7236).
"""

from __future__ import annotations

import json

import pytest

from ratios.analysis_view import build_analysis
from ratios.assistant import BANNED
from ratios.metrics import compute_metrics, is_financial
from ratios.timeseries import ReportInput, build_series

from conftest import FIXTURES

KB, LG, SAMSUNG = "00688996", "00120021", "00126380"
NA = "해당 없음(금융업)"


def _series(corp_code):
    data = json.loads((FIXTURES / f"fnlttSinglAcntAll_{corp_code}_2025_11011_CFS.json").read_text(encoding="utf-8"))
    return build_series([ReportInput(2025, "11011", "CFS", data["list"][0]["rcept_no"], data["list"])])


def _body(corp_code, induty_code):
    sources = {2025: {"report_name": "2025 사업보고서", "rcept_no": "R", "source_url": None}}
    profile = None if induty_code is None else {"induty_code": induty_code}
    return build_analysis(_series(corp_code), {"corp_name": "회사", "bsns_year": 2025}, sources, profile)


@pytest.fixture(scope="module")
def kb():
    return _body(KB, "64992")


def _section(body, key):
    return next(s for s in body["sections"] if s["key"] == key)


def _card(body, key):
    return next(c for s in body["sections"] for c in s["cards"] if c["metric_key"] == key)


def test_financial_needs_both_structure_and_industry_code():
    assert is_financial(_series(KB), "64992")
    assert is_financial(_series(KB), None)  # 기업개황이 없으면 재무제표 구조로만 본다
    assert not is_financial(_series(KB), "264")
    # 비금융 지주회사도 같은 업종코드(64992)를 쓴다. 유동자산이 있으므로 금융업으로 보지 않는다
    assert not is_financial(_series(LG), "64992")
    assert not is_financial(_series(SAMSUNG), "264")


def test_general_company_is_unchanged():
    body = _body(LG, "64992")
    assert body["header"]["sector"] == {"key": "general", "name": None}
    assert all(c["applicable"] for s in body["sections"] for c in s["cards"])
    assert all(s["notice"] is None and s["not_applicable"] == [] for s in body["sections"])
    assert body["table"]["omitted"] == []
    assert [c["metric_key"] for c in body["core"]] == ["revenue", "operating_margin", "operating_cash_flow"]


def test_not_applicable_replaces_not_disclosed_only_for_structural_metrics(kb):
    assert kb["header"]["sector"] == {"key": "financial", "name": "금융업"}
    na = {c["metric_key"] for s in kb["sections"] for c in s["cards"] if not c["applicable"]}
    assert na == {"revenue", "revenue_growth", "operating_margin", "net_margin", "current_ratio"}
    card = _card(kb, "current_ratio")
    assert card["status"] == "not_applicable" and card["label"] == NA and card["value"] is None
    assert card["reason"] == "재무상태표가 유동·비유동으로 나뉘지 않는다"
    assert all(p["plot"] is None and p["label"] == NA for p in card["series"])  # 0으로 그리지 않는다
    # 계산 모듈의 결과는 그대로다(학습 예시 설명이 이 값을 쓴다)
    assert compute_metrics(_series(KB))["current_ratio"][2025].status == "not_disclosed"


def test_only_truly_missing_accounts_stay_not_disclosed(kb):
    # 현금및현금성자산은 이름이 다른 계정(현금 및 예치금)이라 찾지 못한 것이다. 구조상 없는 지표와 구분해 그대로 둔다
    left = {c["metric_key"] for s in kb["sections"] for c in s["cards"] if c["status"] == "not_disclosed"}
    assert left == {"cash_and_equivalents"}
    assert "공시 미제공" not in json.dumps([kb["core"], kb["dashboard"], kb["table"]], ensure_ascii=False)


def test_charts_drop_metrics_without_values(kb):
    charts = {s["key"]: (s["charts"][0] if s["charts"] else None) for s in kb["sections"]}
    assert charts["A"]["title"] == "영업이익과 당기순이익 추이"
    assert [x["metric_key"] for x in charts["A"]["series"]] == ["operating_income", "net_income"]
    assert [x["metric_key"] for x in charts["B"]["series"]] == ["operating_income_growth", "net_income_growth"]
    assert [x["metric_key"] for x in charts["C"]["series"]] == ["roe", "roa"]
    assert [x["metric_key"] for x in charts["D"]["series"]] == ["debt_ratio", "equity_ratio"]
    assert charts["F"] is None
    assert all(c["note"] is None for c in charts.values() if c)  # 해당 없음은 구역 안내가 말한다
    plotted = {x["metric_key"] for c in charts.values() if c for x in c["series"]}
    assert all(any(p["plot"] is not None for p in _card(kb, k)["series"]) for k in plotted)


def test_section_notices_and_answers(kb):
    assert "매출액" in _section(kb, "A")["notice"]
    assert "제조업과 같은 기준으로 읽지 않습니다" in _section(kb, "D")["notice"]
    assert "예금·대출" in _section(kb, "E")["notice"]
    assert _section(kb, "F")["notice"] is None
    assert _section(kb, "B")["answer"] == "영업이익은 2년 연속 늘었다."
    assert _section(kb, "C")["answer"] == "2025년 ROE는 9.68%, ROA는 0.75%다."
    assert _section(kb, "D")["answer"] == "2025년 말 부채비율은 1,211.73%다(주주의 몫 100원마다 갚을 돈 약 1,212원)."
    assert [n["name"] for n in _section(kb, "C")["not_applicable"]] == ["영업이익률", "순이익률"]
    assert all("매출액" not in f for f in _section(kb, "A")["facts"])


def test_financial_explanations(kb):
    assert "가게" not in json.dumps([c["explanation"] for s in kb["sections"] for c in s["cards"] if c["applicable"]],
                                   ensure_ascii=False)
    assert "이자·수수료" in _card(kb, "operating_income")["explanation"]["analogy"]
    assert "가게" in _card(_body(SAMSUNG, "264"), "capex")["explanation"]["analogy"]


def test_core_uses_metrics_that_have_values(kb):
    assert [c["metric_key"] for c in kb["core"]] == ["operating_income", "roe", "operating_cash_flow"]
    assert all(c["readable"] for c in kb["core"])
    assert kb["core"][2]["relation"] == "영업활동현금흐름 4조 2,264억원은 당기순이익 5조 8,407억원의 72%다."


def test_dashboard_and_table_skip_not_applicable(kb):
    d = kb["dashboard"]
    assert d["revenue"]["metric_key"] == "operating_income"
    assert [o["metric_key"] for o in d["revenue"]["others"]] == ["operating_cash_flow", "fcf"]
    assert d["lines"] == ["operating_income", "net_income"]
    assert [r["metric_key"] for r in d["ratios"]] == ["roe", "debt_ratio", "roa", "equity_ratio"]
    assert kb["table"]["omitted"] == ["매출액", "영업이익률", "순이익률", "유동비율"]
    assert not {"revenue", "operating_margin", "net_margin", "current_ratio"} & {r["key"] for r in kb["table"]["rows"]}


def test_sector_texts_do_not_judge(kb):
    texts = json.dumps([[s["notice"], s["answer"], s["not_applicable"]] for s in kb["sections"]] + kb["core"],
                       ensure_ascii=False)
    assert not [w for w in BANNED if w in texts]


def test_summary_tiles_and_steps(kb):
    assert [s["metric_key"] for s in kb["summary"]] == ["operating_income", "net_income", "roe", "operating_cash_flow"]
    steps = kb["steps"]
    assert [s["target"] for s in steps] == [None, "A", "C", "D", "E"]
    assert steps[0]["items"] == [] and "사업의 내용" in steps[0]["note"]
    assert steps[1]["items"] == [{"name": "영업이익", "value": "8조 5,177억원"}]  # 매출액은 해당 없어 빠진다
    assert steps[2]["items"] == [{"name": "ROE", "value": "9.68%"}]
    assert steps[3]["items"] == [{"name": "부채비율", "value": "1,211.73%"}]
    general = _body(SAMSUNG, "264")
    assert [s["metric_key"] for s in general["summary"]] == ["revenue", "operating_income", "net_income",
                                                             "operating_cash_flow"]
    assert [i["name"] for i in general["steps"][1]["items"]] == ["매출액", "영업이익"]


def test_not_disclosed_card_lists_searched_accounts(kb):
    card = _card(kb, "cash_and_equivalents")
    assert card["status"] == "not_disclosed"
    assert card["searched"] == [{"key": "cash_and_equivalents", "names": ["현금및현금성자산"],
                                 "account_ids": ["ifrs-full_CashAndCashEquivalents"]}]
