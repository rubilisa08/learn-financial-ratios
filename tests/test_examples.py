"""학습 예시의 설명이 실제 공시 데이터와 맞는지 확인한다 (C-46).

설명 속 숫자와 "나오지 않는다" 같은 주장은 2026-11-29에 받은 2025(·2023) 사업보고서 응답으로 계산한다.
데이터가 바뀌면(정정공시 등) 이 테스트가 실패하므로 설명을 고친다.
"""

from __future__ import annotations

import json

import pytest

from ratios.examples import EXAMPLES
from ratios.metrics import compute_metrics
from ratios.readable import readable_won
from ratios.timeseries import ReportInput, build_series

from conftest import FIXTURES


def _metrics(corp_code, fs_div="CFS", years=(2025,)):
    reports = []
    for year in years:
        data = json.loads((FIXTURES / f"fnlttSinglAcntAll_{corp_code}_{year}_11011_{fs_div}.json").read_text(encoding="utf-8"))
        reports.append(ReportInput(year, "11011", fs_div, data["list"][0]["rcept_no"], data["list"]))
    return compute_metrics(build_series(reports))


def _pct(m):
    return f"{m.value * 100:.2f}%"


def _example(name):
    return next(e for e in EXAMPLES if e["corp_name"] == name)


def test_samsung_consolidated_vs_separate():
    cfs, ofs = _metrics("00126380"), _metrics("00126380", "OFS")
    detail = _example("삼성전자")["detail"]
    assert f"연결 {_pct(cfs['debt_ratio'][2025])}, 별도 {_pct(ofs['debt_ratio'][2025])}" in detail


def test_sk_hynix_turned_loss_then_profit():
    m = _metrics("00164779", years=(2025, 2023))
    assert m["operating_income"][2023].value < 0
    assert m["operating_income_growth"][2023].label == "적자전환"
    assert m["operating_income_growth"][2024].label == "흑자전환"
    assert f"({readable_won(m['operating_income'][2023].value)})" in _example("SK하이닉스")["detail"]


def test_kb_financial_has_no_current_ratio_or_revenue():
    m = _metrics("00688996")
    assert m["current_ratio"][2025].status == "not_disclosed"
    assert set(m["current_ratio"][2025].missing) == {"current_assets", "current_liabilities"}
    assert m["operating_margin"][2025].missing == ["revenue"]
    assert f"부채비율이 {m['debt_ratio'][2025].value * 100:,.2f}%" in _example("KB금융")["detail"]


def test_lg_holding_consolidated_vs_separate_revenue():
    cfs, ofs = _metrics("00120021"), _metrics("00120021", "OFS")
    detail = _example("LG")["detail"]
    assert f"연결 {readable_won(cfs['revenue'][2025].value)}, 별도 {readable_won(ofs['revenue'][2025].value)}" in detail
    assert ofs["revenue"][2025].value < cfs["revenue"][2025].value


@pytest.mark.parametrize("example", EXAMPLES, ids=lambda e: e["corp_name"])
def test_examples_never_read_like_recommendations(example):
    banned = ("유망", "추천", "좋은", "우수", "매수", "성장주", "화제", "주목", "기대")
    text = example["lesson"] + example["detail"]
    assert not any(word in text for word in banned)
