"""직접 고른 회사 비교 (PRD 6-7, F-28, C-51).

기대값의 출처: 삼성전자·SK하이닉스 2025·2023, KB금융 2025 사업보고서 연결 응답(tests/fixtures/dart).
평균은 각 리포트 카드의 반올림 전 값(raw)으로 이 파일에서 직접 계산한다.
"""

from __future__ import annotations

import json
from decimal import ROUND_HALF_UP, Decimal

import pytest
from fastapi.testclient import TestClient

from ratios.analysis_view import compare_companies
from ratios.assistant import BANNED
from ratios.dart import FetchResult
from ratios.metrics import apply_financial, compute_metrics
from ratios.service import Settings
from ratios.timeseries import ReportInput, build_series
from ratios.web.app import create_app

from conftest import FIXTURES
from test_web_analysis import NOT_FOUND, FakeDart

SAMSUNG, HYNIX, KB = "00126380", "00164779", "00688996"
GONE = "00130897"  # 옛 하나은행: 2024년 이후 공시가 없어 DART가 013을 준다(2026-12-07 확인)


class MultiDart(FakeDart):
    def fetch_full_statements(self, corp_code, bsns_year, reprt_code="11011", fs_div="CFS"):
        self.calls.append((corp_code, bsns_year))
        path = FIXTURES / f"fnlttSinglAcntAll_{corp_code}_{bsns_year}_11011_{fs_div}.json"
        if not path.exists():
            raise NOT_FOUND
        raw = path.read_bytes()
        data = json.loads(raw)
        return FetchResult(raw=raw, data=data, request={}, fetched_at="2026-11-29T05:00:00+00:00", items=data["list"])

    def fetch_company(self, corp_code):
        return {"status": "000", "corp_code": corp_code, "induty_code": "264"}


@pytest.fixture
def client(tmp_path):
    settings = Settings(data_dir=tmp_path, feature_stage="v1", dart_factory=MultiDart, run_jobs_inline=True,
                        auto_refresh_companies=False)
    app = create_app(settings)
    app.state.service.store.replace_companies(
        [{"corp_code": SAMSUNG, "corp_name": "삼성전자", "stock_code": "005930", "modify_date": "20260101"},
         {"corp_code": HYNIX, "corp_name": "SK하이닉스", "stock_code": "000660", "modify_date": "20260101"},
         {"corp_code": GONE, "corp_name": "하나은행", "stock_code": "002860", "modify_date": "20170101"}],
        updated_at="2026-11-29")
    return TestClient(app)


def _report(client, corp, request_id):
    res = client.post("/api/reports", json={"corp_code": corp, "bsns_year": "2025", "reprt_code": "11011", "fs_div": "CFS",
                                            "level": "basic", "mode": "analysis", "request_id": request_id})
    return client.get(f"/api/reports/{res.json()['report_id']}").json()


def _raw(body, key):
    return Decimal(next(c for s in body["sections"] for c in s["cards"] if c["metric_key"] == key)["value"]["raw"])


def test_compare_two_companies(client):
    samsung = _report(client, SAMSUNG, "r1")
    res = client.post(f"/api/reports/{samsung['report_id']}/comparison", json={"corp_codes": [HYNIX]})
    assert res.status_code == 200
    out = res.json()
    assert out["pending"] == [] and out["failed"] == [] and out["fs_div_name"] == "연결" and out["bsns_year"] == 2025
    cmp = out["comparison"]
    assert [c["name"] for c in cmp["companies"]] == ["삼성전자", "SK하이닉스"]
    hynix = client.get(f"/api/reports/{cmp['companies'][1]['report_id']}").json()  # 비교하면서 새로 만든 리포트
    roe_row = next(r for g in cmp["groups"] for r in g["rows"] if r["metric_key"] == "roe")
    mean = ((_raw(samsung, "roe") + _raw(hynix, "roe")) / 2 * 100).quantize(Decimal("0.01"), ROUND_HALF_UP)
    assert roe_row["average"] == f"{mean:,}%"
    assert "단순 평균" in cmp["average_note"] and "업종 전체의 평균이 아닙니다" in cmp["average_note"]
    revenue_row = next(r for g in cmp["groups"] for r in g["rows"] if r["metric_key"] == "revenue")
    assert revenue_row["average"] is None  # 규모가 다른 회사의 금액은 평균 내지 않는다
    fact = next(f for f in cmp["facts"] if "ROE" in f)
    s, h = _raw(samsung, "roe"), _raw(hynix, "roe")
    assert f"삼성전자 {(s * 100).quantize(Decimal('0.01'), ROUND_HALF_UP)}%, SK하이닉스 {(h * 100).quantize(Decimal('0.01'), ROUND_HALF_UP)}%" in fact
    assert [c["title"] for c in cmp["charts"]][:2] == ["ROE", "영업이익률"]
    assert len(cmp["charts"][0]["series"]) == 2 and cmp["charts"][0]["years"] == [2021, 2022, 2023, 2024, 2025]
    text = json.dumps(cmp, ensure_ascii=False)
    assert not [w for w in BANNED if w in text] and "순위" not in text


def test_compare_reuses_existing_report(client):
    samsung = _report(client, SAMSUNG, "r1")
    hynix = _report(client, HYNIX, "r2")
    out = client.post(f"/api/reports/{samsung['report_id']}/comparison", json={"corp_codes": [HYNIX]}).json()
    assert out["comparison"]["companies"][1]["report_id"] == hynix["report_id"]


@pytest.mark.parametrize("codes", [[], [HYNIX, "1", "2", "3"], "00164779", [1]])
def test_compare_validates_input(client, codes):
    samsung = _report(client, SAMSUNG, "r1")
    res = client.post(f"/api/reports/{samsung['report_id']}/comparison", json={"corp_codes": codes})
    assert res.status_code == 400 and res.json()["error"]["kind"] == "invalid_input"


def _entry(corp, financial):
    data = json.loads((FIXTURES / f"fnlttSinglAcntAll_{corp}_2025_11011_CFS.json").read_text(encoding="utf-8"))
    metrics = compute_metrics(build_series([ReportInput(2025, "11011", "CFS", "R", data["list"])]))
    if financial:
        apply_financial(metrics)
    return {"name": {KB: "KB금융", SAMSUNG: "삼성전자"}[corp], "metrics": metrics, "financial": financial, "report_id": 1}


def test_mixed_sectors_are_flagged():
    cmp = compare_companies([_entry(KB, True), _entry(SAMSUNG, False)], 2025)
    assert "금융업과 비금융업" in cmp["mixed_note"]
    margin = next(r for g in cmp["groups"] for r in g["rows"] if r["metric_key"] == "operating_margin")
    assert margin["cells"][0]["display"] == "해당 없음(금융업)" and margin["average"] is None
    assert [c["metric_key"] for c in cmp["charts"]][1] == "roa"  # 금융업이 있으면 영업이익률 대신 ROA



def test_failed_company_is_not_recreated_on_every_poll(client):
    """비교 화면은 받는 중인 회사가 있으면 1.5초마다 다시 묻는다. 실패한 리포트를 새로 만들면 끝없이 되풀이된다(C-68)."""
    samsung = _report(client, SAMSUNG, "r1")
    store = client.app.state.service.store
    for _ in range(3):
        out = client.post(f"/api/reports/{samsung['report_id']}/comparison", json={"corp_codes": [GONE, HYNIX]}).json()
        assert out["failed"] == ["하나은행"] and out["pending"] == []
    gone = [r for r in store.list_reports() if r["corp_code"] == GONE]
    assert len(gone) == 1 and gone[0]["status"] == "failed"
    assert [c["name"] for c in out["comparison"]["companies"]] == ["삼성전자", "SK하이닉스"]
