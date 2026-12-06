"""현금흐름 구역 확장 (PRD 6-6, F-27): 차트 3개와 현금 증감 폭포 차트.

기대값의 출처: 삼성전자 2025 사업보고서 연결 응답의 계정 행(현금및현금성자산 BS, 영업·투자·재무활동현금흐름 CF).
이 파일이 계정 이름으로 직접 찾아 읽으므로 구현의 계정 찾기(ID 우선)와 다른 길로 확인한다.
"""

from __future__ import annotations

import json
from decimal import Decimal

import pytest

from ratios.analysis_view import build_analysis
from ratios.timeseries import ReportInput, build_series

from conftest import FIXTURES


def _items(corp, year):
    return json.loads((FIXTURES / f"fnlttSinglAcntAll_{corp}_{year}_11011_CFS.json").read_text(encoding="utf-8"))["list"]


def _body(corp, years):
    items = {y: _items(corp, y) for y in years}
    series = build_series([ReportInput(y, "11011", "CFS", items[y][0]["rcept_no"], items[y]) for y in years])
    sources = {y: {"report_name": f"{y} 사업보고서", "rcept_no": "R", "source_url": None, "period_names": {}} for y in years}
    return build_analysis(series, {"corp_name": "회사", "bsns_year": 2025}, sources, None), items


def _row(items, sj, name, period="thstrm_amount"):
    row = next(i for i in items if i["sj_div"] == sj and i["account_nm"].replace(" ", "") == name)
    return Decimal(row[period].replace(",", ""))


@pytest.fixture(scope="module")
def samsung():
    return _body("00126380", (2025, 2023))


def _section(body, key):
    return next(s for s in body["sections"] if s["key"] == key)


def test_three_cash_charts_with_guidance(samsung):
    charts = _section(samsung[0], "E")["charts"]
    assert [c["title"] for c in charts] == ["세 가지 현금흐름", "영업이익과 영업활동현금흐름", "FCF는 어떻게 만들어지나"]
    assert [s["metric_key"] for s in charts[0]["series"]] == ["operating_cash_flow", "investing_cash_flow", "financing_cash_flow"]
    assert all(c["see"] for s in samsung[0]["sections"] for c in s["charts"])  # 모든 차트에 "볼 것" 한 줄
    assert "유형자산의 취득 + 무형자산의 취득" in charts[2]["see"]


def test_waterfall_adds_up_to_ending_cash(samsung):
    body, items = samsung
    w = _section(body, "E")["waterfall"]
    i25 = items[2025]
    begin = _row(i25, "BS", "현금및현금성자산", "frmtrm_amount")
    end = _row(i25, "BS", "현금및현금성자산")
    flows = [_row(i25, "CF", n) for n in ("영업활동현금흐름", "투자활동현금흐름", "재무활동현금흐름")]
    divisor = Decimal(body["header"]["display_unit"]["plot_unit"]["divisor"])
    kinds = [s["kind"] for s in w["steps"]]
    assert kinds[:4] == ["total", "operating", "investing", "financing"] and kinds[-1] == "total"
    assert Decimal(w["steps"][0]["end"]) * divisor == begin
    assert Decimal(w["steps"][-1]["end"]) * divisor == end
    # 막대가 이어진다: 앞 막대의 끝이 다음 막대의 시작
    for a, b in zip(w["steps"][1:-2], w["steps"][2:-1]):
        assert a["end"] == b["start"]
    running = begin + sum(flows)
    other = end - running
    if other:
        assert w["steps"][-2]["kind"] == "other"
        assert (Decimal(w["steps"][-2]["end"]) - Decimal(w["steps"][-2]["start"])) * divisor == other
    assert w["steps"][2]["readable"].startswith("−")  # 투자활동은 유출
    assert w["fact"].startswith("2025년 말 현금및현금성자산은")


def test_waterfall_without_cash_account_is_not_drawn():
    body, _ = _body("00688996", (2025,))  # KB금융: 현금및현금성자산 계정을 찾지 못한다
    w = _section(body, "E")["waterfall"]
    assert w["steps"] == [] and w["note"] == "2025년 현금 증감 폭포 차트는 그리지 않았습니다. 기초·기말 현금및현금성자산 계정을 찾지 못했습니다."


# --- 숫자 사이의 관계 (F-36, 조언3 문제 ⑤). 증감률은 test_web_analysis.py·test_sector.py의 기대값과 같은 원문 값이다

def test_relations_do_not_repeat_tiles(samsung):
    rel = _section(samsung[0], "A")["relations"]
    assert rel[0] == "2025년 매출액은 10.88%, 영업이익은 33.23% 늘었다. 영업이익이 매출액보다 빠르게 늘었다."
    assert rel[1].startswith("영업이익률은 2024년 10.88%에서 2025년 13.07%로 2.19%p 올랐다.")
    assert rel[2].startswith("2025년 당기순이익이 영업이익보다")


def test_relations_with_opposite_directions_and_financial():
    lg, _ = _body("00120021", (2025,))
    rel = _section(lg, "A")["relations"]
    assert rel[0] == "2025년 매출액은 1.07% 늘었지만, 영업이익은 5.65% 줄었다."
    assert rel[1] == "영업이익률은 2024년 13.47%에서 2025년 12.58%로 0.90%p 내렸다."  # 100원당 금액이 같으면 덧붙이지 않는다
    kb, _ = _body("00688996", (2025,))
    assert _section(kb, "A")["relations"][0] == "2025년 영업이익은 5.87%, 당기순이익은 16.15% 늘었다. 당기순이익이 영업이익보다 빠르게 늘었다."


# --- 참고 이미지 반영(C-62): 핵심 타일의 5년 범위 위치, 늘어난 해·줄어든 해, 요약표 칸 진하기 ---------------

def test_summary_range_and_updown(samsung):
    body, items = samsung
    revenue = next(s for s in body["summary"] if s["metric_key"] == "revenue")
    values = {p["year"]: p for p in next(c for s in body["sections"] for c in s["cards"] if c["metric_key"] == "revenue")["series"]}
    # 매출액(원문): 2021 279.6조, 2022 302.2조, 2023 258.9조, 2024 300.9조, 2025 333.6조 → 2025년이 최고, 2023년이 최저
    assert revenue["range"]["position"] == 100 and revenue["range"]["high_year"] == 2025 and revenue["range"]["low_year"] == 2023
    assert revenue["range"]["low"] == values[2023]["readable"] and revenue["range"]["years"] == 5
    assert revenue["updown"] == {"up": 3, "down": 1, "years": [
        {"year": 2022, "direction": "up"}, {"year": 2023, "direction": "down"},
        {"year": 2024, "direction": "up"}, {"year": 2025, "direction": "up"}]}
    from ratios.analysis_view import up_down
    from ratios.metrics import compute_metrics
    from ratios.timeseries import ReportInput, build_series
    series = build_series([ReportInput(y, "11011", "CFS", "R", items[y]) for y in (2025, 2023)])
    roe = up_down(compute_metrics(series)["roe"])
    assert roe["years"][0] == {"year": 2022, "direction": None}  # 2021년 ROE는 산출 불가라 비교하지 않는다


def test_yoy_heat_levels(samsung):
    rows = {r["key"]: r for r in samsung[0]["table"]["rows"]}
    heat = {y["year"]: y.get("heat") for y in rows["revenue"]["yoy"]}
    # 2022 +8.09%(5~20% → 2), 2023 -14.33%(→ 2), 2024 +16.20%(→ 2), 2025 +10.88%(→ 2)
    assert heat == {2021: None, 2022: 2, 2023: 2, 2024: 2, 2025: 2}
    oi = {y["year"]: y.get("heat") for y in rows["operating_income"]["yoy"]}
    assert oi[2025] == 3  # +33.23%
