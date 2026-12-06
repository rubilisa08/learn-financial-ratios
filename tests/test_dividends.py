"""배당 (PRD 6-5, F-31, C-58). 행과 값은 2026-12-05 실제 alotMatter 응답(삼성전자 2025 사업보고서)을 그대로 옮겼다."""

from __future__ import annotations

import httpx

from ratios.analysis_view import dividend_view
from ratios.assistant import BANNED
from ratios.dart import DartClient

RCEPT = "20260310002820"


def _row(se, thstrm, frmtrm, lwfr, stock="-"):
    return {"rcept_no": RCEPT, "se": se, "stock_knd": stock, "thstrm": thstrm, "frmtrm": frmtrm, "lwfr": lwfr,
            "stlm_dt": "2025-12-31"}


ROWS = [
    _row("(연결)당기순이익(백만원)", "44,260,956", "33,621,363", "14,473,401"),
    _row("현금배당금총액(백만원)", "11,107,906", "9,810,767", "9,809,438"),
    _row("주식배당금총액(백만원)", "-", "-", "-"),
    _row("(연결)현금배당성향(%)", "25.10", "29.20", "67.80"),
    _row("현금배당수익률(%)", "1.50", "2.70", "1.90", "보통주"),
    _row("주당 현금배당금(원)", "1,668", "1,446", "1,444", "보통주"),
    _row("주당 현금배당금(원)", "1,669", "1,447", "1,445", "우선주"),
]


def test_dividend_view_uses_disclosed_values():
    d = dividend_view({2025: {"rows": ROWS, "fetched_at": "2026-12-05"}}, [2021, 2022, 2023, 2024, 2025], "CFS")
    assert d["available"]
    rows = {r["key"]: [c["display"] for c in r["cells"]] for r in d["rows"]}
    assert rows["payout"] == ["자료 없음", "자료 없음", "67.80%", "29.20%", "25.10%"]
    assert rows["per_share"] == ["자료 없음", "자료 없음", "1,444원", "1,446원", "1,668원"]  # 보통주 행
    assert rows["total"][-1] == "11조 1,079억원"
    assert d["rows"][2]["label"] == "현금배당성향(연결)"
    assert d["facts"][0] == "2025년 현금배당성향(연결)은 25.10%다. 당기순이익 100원 가운데 약 25원을 현금 배당으로 나눴다는 뜻이다."
    assert d["facts"][1].startswith("전년(2024년 29.20%)보다 4.10%p 낮아졌다.")
    assert d["sources"] == [{"report_name": "2025 사업보고서", "rcept_no": RCEPT,
                             "url": f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={RCEPT}"}]
    text = str(d)
    assert "배당수익률(" not in text.replace("배당수익률은 보이지", "")  # 주가가 필요한 값은 넣지 않는다
    assert not [w for w in BANNED if w in text]


def test_separate_basis_without_separate_payout_row():
    d = dividend_view({2025: {"rows": ROWS, "fetched_at": "x"}}, [2023, 2024, 2025], "OFS")
    labels = [r["label"] for r in d["rows"]]
    assert "현금배당성향(별도)" not in labels  # 별도 배당성향 행이 없으면 지어내지 않는다
    assert labels == ["현금배당금총액", "주당 현금배당금(보통주)"]


def test_no_dividend_data():
    assert dividend_view(None, [2025], "CFS")["available"] is False
    assert dividend_view({2025: {"rows": [], "fetched_at": "x"}}, [2025], "CFS")["available"] is False


def test_fetch_dividends_params_and_no_data():
    seen = {}

    def handler(request):
        seen.update(dict(request.url.params))
        return httpx.Response(200, json={"status": "000", "message": "정상", "list": [{**ROWS[3], "corp_name": "삼성전자"}]})

    rows = DartClient("a" * 40, transport=httpx.MockTransport(handler)).fetch_dividends("00126380", "2025")
    assert seen["reprt_code"] == "11011" and seen["bsns_year"] == "2025"
    assert rows == [ROWS[3]] and "a" * 40 not in str(rows)
    empty = DartClient("a" * 40, transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json={"status": "013", "message": "없음"}))).fetch_dividends("00126380", "2025")
    assert empty == []


def test_payout_gauge_value_is_from_disclosure():
    d = dividend_view({2025: {"rows": ROWS, "fetched_at": "x"}}, [2023, 2024, 2025], "CFS")
    assert d["gauge"] == {"value": "25.10", "label": "2025년 현금배당성향(연결)"}
    assert dividend_view({2025: {"rows": ROWS, "fetched_at": "x"}}, [2023, 2024, 2025], "OFS")["gauge"] is None
