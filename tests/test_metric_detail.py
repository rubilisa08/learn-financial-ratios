"""지표 상세 펼쳐보기와 출처 패널 (PRD 6-2·6-4, F-23·F-25).

기대값의 출처: 삼성전자 2025·2023 사업보고서 연결 응답(tests/fixtures/dart).
- ROE 2022년 16.87%, 2025년 10.78%: test_analysis.py가 원문 값으로 따로 확인한 값.
- 당기순이익 +31.22%: test_web_analysis.py의 요약 카드 기대값과 같다.
- 평균 자본총계 +9.48%: 자본총계 2023·2024·2025년 말 원문 값으로 이 파일에서 직접 계산한다.
"""

from __future__ import annotations

import json
from decimal import ROUND_HALF_UP, Decimal

import pytest

from ratios.analysis_view import CHECKS, build_analysis, formula_parts
from ratios.assistant import BANNED
from ratios.metrics import METRICS
from ratios.timeseries import ReportInput, build_series

from conftest import FIXTURES

FETCHED = "2026-11-29T10:00:00"


def _items(year):
    return json.loads((FIXTURES / f"fnlttSinglAcntAll_00126380_{year}_11011_CFS.json").read_text(encoding="utf-8"))["list"]


@pytest.fixture(scope="module")
def body():
    items = {y: _items(y) for y in (2025, 2023)}
    series = build_series([ReportInput(y, "11011", "CFS", items[y][0]["rcept_no"], items[y]) for y in (2025, 2023)])
    sources = {y: {"report_name": f"{y} 사업보고서", "rcept_no": items[y][0]["rcept_no"], "fetched_at": FETCHED,
                   "source_url": f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={items[y][0]['rcept_no']}",
                   "period_names": {}} for y in (2025, 2023)}
    return build_analysis(series, {"corp_name": "삼성전자", "bsns_year": 2025}, sources, None), items


def _card(body, key):
    return next(c for s in body["sections"] for c in s["cards"] if c["metric_key"] == key)


def _equity(items, period):
    row = next(i for i in items if i["sj_div"] == "BS" and i["account_id"] == "ifrs-full_Equity")
    return Decimal(row[period].replace(",", ""))


def test_formula_parts():
    assert formula_parts("당기순이익 ÷ 평균 자본총계 × 100") == {"numerator": "당기순이익", "denominator": "평균 자본총계",
                                                          "multiplier": "× 100"}
    assert formula_parts("(당해 매출액 − 전년 매출액) ÷ 전년 매출액 × 100")["numerator"] == "당해 매출액 − 전년 매출액"
    assert formula_parts("영업활동현금흐름 − 자본적 지출") is None


def test_every_metric_has_checks():
    assert set(CHECKS) == set(METRICS)
    assert all(CHECKS[k] for k in CHECKS)


def test_roe_detail(body):
    b, items = body
    d = _card(b, "roe")["detail"]
    assert d["title"] == "수익성 지표 · 2025년"
    assert d["fraction"]["denominator"] == "평균 자본총계"
    assert d["badge"] == {"text": "2023~2025 상승", "direction": "up"}
    assert d["facts"][0] == "2022년 16.87% → 2025년 10.78%(-6.09%p)."
    avg = lambda a, b: (a + b) / 2  # noqa: E731
    e25, e24 = _equity(items[2025], "thstrm_amount"), _equity(items[2025], "frmtrm_amount")
    e23 = _equity(items[2025], "bfefrmtrm_amount")
    equity_change = ((avg(e24, e25) - avg(e23, e24)) / avg(e23, e24) * 100).quantize(Decimal("0.01"), ROUND_HALF_UP)
    assert d["facts"][1] == f"전년과 비교하면 당기순이익은 31.22% 늘었고, 평균 자본총계는 {equity_change}% 늘었다."
    assert "ROE 변화가 순이익 변화 때문인지 확인" in d["checks"]


def test_growth_detail_states_base_and_current(body):
    d = _card(body[0], "revenue_growth")["detail"]
    assert d["title"] == "성장성 지표 · 2025년"
    assert d["facts"][1] == "매출액은 2024년 300조 8,709억원에서 2025년 333조 6,059억원이 됐다."


def test_source_panel_and_year_sources(body):
    b, items = body
    card = _card(b, "debt_ratio")
    s = card["source"]
    assert s["fs_div_name"] == "연결" and s["bsns_year"] == 2025 and s["fetched_at"] == "2026-11-29"
    assert s["rcept_no"] == items[2025][0]["rcept_no"] and s["accounts"] == ["부채총계", "자본총계"]
    by_year = {p["year"]: p["source"]["rcept_no"] for p in card["series"]}
    # 2021·2022년은 2023 사업보고서, 2023~2025년은 최신 보고서에서 온다
    assert by_year == {2021: items[2023][0]["rcept_no"], 2022: items[2023][0]["rcept_no"],
                       2023: items[2025][0]["rcept_no"], 2024: items[2025][0]["rcept_no"], 2025: items[2025][0]["rcept_no"]}
    roe_series = {p["year"]: p["source"] for p in _card(b, "roe")["series"]}
    assert roe_series[2021] is None  # 산출 불가인 해에는 출처를 달지 않는다


def test_detail_texts_do_not_judge(body):
    texts = json.dumps([c["detail"] for s in body[0]["sections"] for c in s["cards"]], ensure_ascii=False)
    texts += json.dumps(CHECKS, ensure_ascii=False)
    assert not [w for w in BANNED if w in texts]
