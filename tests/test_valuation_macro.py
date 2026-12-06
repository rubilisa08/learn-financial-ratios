"""가치평가 계산 연습과 같은 해의 거시 환경 (C-67).

기대값의 출처
- 주식 수: 2026-12-06 DART 주식의 총수 현황(삼성전자 2025 사업보고서) 실제 응답. 유통주식 합계 6,630,180,138주.
- EPS·지배기업 소유주지분: 삼성전자 2025 사업보고서 연결 응답(tests/fixtures/dart)의 계정 행. 이 파일이 ID로 직접 찾는다.
- 금리·물가: 2026-12-06 한국은행 ECOS 실제 응답(722Y001, 901Y009, 721Y001).
"""

from __future__ import annotations

import json
from decimal import ROUND_HALF_UP, Decimal

import httpx
import pytest

from ratios.analysis_view import macro_view, valuation_base, valuation_result
from ratios.assistant import BANNED
from ratios.dart import DartClient
from ratios.ecos import EcosClient, EcosError
from ratios.metrics import compute_metrics
from ratios.timeseries import ReportInput, build_series, series_display_unit

from conftest import FIXTURES

SHARES = {"rows": [
    {"se": "보통주", "istc_totqy": "5,919,637,922", "tesstk_co": "91,828,987", "distb_stock_co": "5,827,808,935", "rcept_no": "20260310002820"},
    {"se": "우선주", "istc_totqy": "815,974,664", "tesstk_co": "13,603,461", "distb_stock_co": "802,371,203", "rcept_no": "20260310002820"},
    {"se": "합계", "istc_totqy": "6,735,612,586", "tesstk_co": "105,432,448", "distb_stock_co": "6,630,180,138", "rcept_no": "20260310002820"},
]}
MACRO = {
    "base_rate": {"values": {"2020": "0.5", "2021": "1", "2022": "3.25", "2023": "3.5", "2024": "3", "2025": "2.5"}, "fetched_at": "2026-12-06T08:00:00"},
    "cpi_index": {"values": {"2020": "100", "2021": "102.5", "2022": "107.72", "2023": "111.59", "2024": "114.18", "2025": "116.61"}, "fetched_at": "2026-12-06T08:00:00"},
    "ktb3": {"values": {"2021": "1.392", "2022": "3.199", "2023": "3.573", "2024": "3.107", "2025": "2.567"}, "fetched_at": "2026-12-06T08:00:00"},
    "ktb10": {"values": {"2021": "2.067", "2022": "3.367", "2023": "3.641", "2024": "3.218", "2025": "2.894"}, "fetched_at": "2026-12-06T08:00:00"},
}


def _items(year):
    return json.loads((FIXTURES / f"fnlttSinglAcntAll_00126380_{year}_11011_CFS.json").read_text(encoding="utf-8"))["list"]


@pytest.fixture(scope="module")
def series():
    items = {y: _items(y) for y in (2025, 2023)}
    return build_series([ReportInput(y, "11011", "CFS", items[y][0]["rcept_no"], items[y]) for y in (2025, 2023)])


def _raw(account_id, sj="BS"):
    row = next(i for i in _items(2025) if i["account_id"] == account_id and i["sj_div"] in (sj, "CIS" if sj == "IS" else sj))
    return Decimal(row["thstrm_amount"].replace(",", ""))


def test_per_share_values_do_not_change_display_unit(series):
    assert series_display_unit(series).name == "백만원"


def test_valuation_base(series):
    base = valuation_base(series, SHARES, {2025: {"report_name": "2025 사업보고서", "rcept_no": "R", "source_url": "u"}})
    assert base["available"] and base["year"] == 2025
    assert base["eps"]["value"] == "6605" and base["eps"]["display"] == "6,605원"
    equity = _raw("ifrs-full_EquityAttributableToOwnersOfParent")
    bps = (equity / Decimal("6630180138")).quantize(Decimal("1"), ROUND_HALF_UP)
    assert base["bps"]["value"] == str(bps) and base["bps"]["formula"] == "지배기업 소유주지분 ÷ 유통주식 수"
    assert base["shares"]["display"] == "6,630,180,138주"


def test_valuation_result_with_user_price(series):
    base = valuation_base(series, SHARES, {})
    r = valuation_result(base, 70000, macro_view(MACRO, True, series.years, compute_metrics(series), False))
    items = {i["key"]: i for i in r["items"]}
    assert items["per"]["display"] == "10.60배"  # 70,000 ÷ 6,605 = 10.598…
    assert items["per"]["substitution"] == "70,000원 ÷ 6,605원"
    assert items["earnings_yield"]["display"] == "9.44%"  # 6,605 ÷ 70,000 = 9.4357…%
    bps = Decimal(base["bps"]["value"])
    assert items["pbr"]["display"] == f"{(Decimal(70000) / bps).quantize(Decimal('0.01'), ROUND_HALF_UP):,}배"
    assert "국고채 10년 금리(연평균)는 2.89%" in r["macro_fact"] and "어느 쪽이 낫다는 뜻은 아니다" in r["macro_fact"]
    text = json.dumps(r, ensure_ascii=False)
    assert not [w for w in BANNED if w in text] and "주가를 가져오지 않는다" in r["notice"]


def test_valuation_with_loss_or_missing():
    base = {"year": 2025, "eps": {"value": "-120"}, "bps": None, "notice": "n", "reading": {"per": "", "pbr": "", "earnings_yield": ""}}
    items = {i["key"]: i for i in valuation_result(base, 10000, None)["items"]}
    assert items["per"]["display"] == "산출 불가" and "0 이하" in items["per"]["label"]
    assert "earnings_yield" not in items and items["pbr"]["display"] == "계산할 수 없음"


def test_macro_view(series):
    m = macro_view(MACRO, True, series.years, compute_metrics(series), False)
    rows = {r["key"]: {c["year"]: c["display"] for c in r["cells"]} for r in m["rows"]}
    assert [r["key"] for r in m["rows"]] == ["base_rate", "cpi", "ktb3", "ktb10"]
    assert rows["base_rate"][2022] == "3.25%" and rows["ktb10"][2025] == "2.89%"
    assert rows["cpi"][2025] == "2.13%"  # 116.61 ÷ 114.18 − 1 = 2.128…%
    assert rows["cpi"][2021] == "2.50%" and rows["ktb3"].get(2021) == "1.39%"
    assert m["facts"][0] == "한국은행 기준금리(연말)는 2021년 1.00%에서 2025년 2.50%로 변했다."
    assert m["facts"][1] == "국고채 10년 금리(연평균)가 이 기간에 가장 높았던 해는 2023년(3.64%)이다."
    assert [c["label"] for c in m["company"]] == ["영업이익 성장률", "영업이익률", "ROE", "부채비율"]
    assert "원인이라는 뜻이 아니다" in m["guide"] and len(m["links"]) == 3


def test_macro_view_without_key(series):
    m = macro_view({}, False, series.years, compute_metrics(series), False)
    assert m["available"] is False and "ECOS_API_KEY" in m["note"] and m["links"]


def test_ecos_client_parses_and_hides_key():
    key = "A" * 20
    seen = {}

    def handler(request):
        seen["path"] = request.url.path
        return httpx.Response(200, json={"StatisticSearch": {"row": [{"TIME": "2025", "DATA_VALUE": "2.5"}, {"TIME": "2024", "DATA_VALUE": "3"}]}})

    client = EcosClient(key, transport=httpx.MockTransport(handler))
    assert client.fetch_annual("base_rate", 2024, 2025) == {2025: "2.5", 2024: "3"}
    assert seen["path"].endswith("/722Y001/A/2024/2025/0101000") and key not in repr(client)
    empty = EcosClient(key, transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"RESULT": {"CODE": "INFO-200", "MESSAGE": "없음"}})))
    assert empty.fetch_annual("ktb3", 2024, 2025) == {}
    bad = EcosClient(key, transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"RESULT": {"CODE": "INFO-100", "MESSAGE": "인증키"}})))
    with pytest.raises(EcosError) as exc:
        bad.fetch_annual("ktb3", 2024, 2025)
    assert key not in str(exc.value)


def test_dart_share_counts():
    def handler(request):
        return httpx.Response(200, json={"status": "000", "message": "정상", "list": [{**SHARES["rows"][2], "corp_name": "삼성전자"}]})

    rows = DartClient("a" * 40, transport=httpx.MockTransport(handler)).fetch_share_counts("00126380", "2025")
    assert rows[0]["se"] == "합계" and rows[0]["distb_stock_co"] == "6,630,180,138" and set(rows[0]) == {"rcept_no", "se", "istc_totqy", "tesstk_co", "distb_stock_co", "stlm_dt"}


def test_valuation_endpoint_validation(tmp_path):
    from test_web_analysis import _create, _make
    client, _ = _make(tmp_path)
    report_id = _create(client).json()["report_id"]
    for bad in ("abc", "0", "", "1234567890"):
        res = client.get(f"/api/reports/{report_id}/valuation?price={bad}")
        assert res.status_code == 400, bad
    res = client.get(f"/api/reports/{report_id}/valuation?price=70,000")
    assert res.status_code == 200 and res.json()["price"] == "70,000원"
