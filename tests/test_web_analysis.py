"""분석 모드 5단계 테스트: 리포트 만들기, 5개 연도 응답, 5요소 카드, 사실 문장 (docs/07, D-18).

실제 DART에 접속하지 않는다. 저장해 둔 삼성전자 2025·2023 사업보고서(연결)와 2025(별도) 응답,
2026-11-29 실제로 받은 기업개황 응답 일부를 돌려주는 가짜 DART를 쓴다.
기대값은 손으로 옮긴 값(docs/01)과 원본 응답의 계정 값으로 이 파일에서 계산했다.
"""

from __future__ import annotations

import json
import re

import pytest
from fastapi.testclient import TestClient

from ratios.dart import DartError, DartErrorKind, FetchResult
from ratios.service import Settings
from ratios.web.app import create_app

from conftest import FIXTURES

FAKE_KEY = "k" * 40
NOT_FOUND = DartError(DartErrorKind.FILING_NOT_FOUND, "조회된 데이타가 없습니다.", status="013")
PROFILE = {"status": "000", "corp_code": "00126380", "corp_name": "삼성전자(주)", "stock_name": "삼성전자",
           "stock_code": "005930", "corp_cls": "Y", "induty_code": "264", "est_dt": "19690113", "acc_mt": "12",
           "hm_url": "www.samsung.com/sec"}
BANNED = ("좋은", "나쁜", "우수", "위험", "양호", "긍정", "부정적", "매수", "매도", "추천", "저평가", "고평가",
          "목표 주가", "적정 주가", "유망", "투자 적합")


class FakeDart:
    def __init__(self, missing=(), company_error=None):
        self.calls: list[tuple[str, str]] = []
        self.company_calls = 0
        self.missing = set(missing)
        self.company_error = company_error

    def fetch_full_statements(self, corp_code, bsns_year, reprt_code="11011", fs_div="CFS"):
        self.calls.append((bsns_year, fs_div))
        path = FIXTURES / f"fnlttSinglAcntAll_00126380_{bsns_year}_11011_{fs_div}.json"
        if (bsns_year, fs_div) in self.missing or not path.exists():
            raise NOT_FOUND
        raw = path.read_bytes()
        data = json.loads(raw)
        return FetchResult(raw=raw, data=data, request={"bsns_year": bsns_year, "fs_div": fs_div},
                           fetched_at="2026-11-29T05:00:00+00:00", items=data["list"])

    def fetch_company(self, corp_code):
        self.company_calls += 1
        if self.company_error:
            raise self.company_error
        return dict(PROFILE)

    def leaks_key(self, data: bytes) -> bool:
        return FAKE_KEY.encode() in data

    def close(self):
        pass


def _make(tmp_path, dart=None):
    dart = dart or FakeDart()
    settings = Settings(data_dir=tmp_path, feature_stage="v1", dart_factory=lambda: dart,
                        run_jobs_inline=True, auto_refresh_companies=False)
    app = create_app(settings)
    app.state.service.store.replace_companies(
        [{"corp_code": "00126380", "corp_name": "삼성전자", "stock_code": "005930", "modify_date": "20260101"}],
        updated_at="2026-11-29")
    return TestClient(app), dart


def _create(client, fs_div="CFS", mode="analysis", request_id="req-1", year="2025"):
    return client.post("/api/reports", json={"corp_code": "00126380", "bsns_year": year, "reprt_code": "11011",
                                             "fs_div": fs_div, "level": "basic", "mode": mode,
                                             "request_id": request_id})


@pytest.fixture
def analysis(tmp_path):
    client, dart = _make(tmp_path)
    res = _create(client)
    assert res.status_code == 202
    body = client.get(f"/api/reports/{res.json()['report_id']}").json()
    return body, dart, client


def _card(body, key):
    return next(c for s in body["sections"] for c in s["cards"] if c["metric_key"] == key)


def _section(body, key):
    return next(s for s in body["sections"] if s["key"] == key)


# --- 만들기와 수집 -----------------------------------------------------------------------

def test_analysis_report_fetches_two_annual_reports_and_profile(analysis):
    body, dart, _ = analysis
    assert dart.calls == [("2025", "CFS"), ("2023", "CFS")]
    assert dart.company_calls == 1
    assert body["status"] == "ready" and body["mode"] == "analysis" and body["run"]["status"] == "done"


def test_header(analysis):
    body, _, _ = analysis
    h = body["header"]
    assert h["years"] == [2021, 2022, 2023, 2024, 2025] and h["latest_year"] == 2025
    assert (h["corp_name"], h["stock_code"], h["fs_div"], h["fs_div_name"]) == ("삼성전자", "005930", "CFS", "연결")
    assert h["display_unit"]["name"] == "백만원" and h["display_unit"]["estimated"] is True
    assert [s["rcept_no"] for s in h["sources"]] == ["20260310002820", "20240312000736"]
    assert h["sources"][0]["source_url"] == "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260310002820"
    assert h["sources"][1]["period_names"]["prior2"] == "제53기"
    assert h["profile"] == {"corp_name": "삼성전자(주)", "stock_code": "005930", "market": "유가증권시장",
                            "induty_code": "264", "est_dt": "19690113", "acc_mt": "12", "hm_url": "www.samsung.com/sec"}
    assert h["history_note"] is None and h["notice"] == "학습용이며 투자 판단 자료가 아님"
    assert h["collection"] is None


def test_learning_mode_is_the_default_and_unchanged(tmp_path):
    client, dart = _make(tmp_path)
    res = client.post("/api/reports", json={"corp_code": "00126380", "bsns_year": "2025", "reprt_code": "11011",
                                            "fs_div": "CFS", "level": "basic", "request_id": "r"})
    body = client.get(f"/api/reports/{res.json()['report_id']}").json()
    assert body["mode"] == "learning" and dart.calls == [("2025", "CFS")]
    assert len(body["cards"]) == 10 and "sections" not in body


def test_invalid_mode_is_rejected(tmp_path):
    client, _ = _make(tmp_path)
    res = _create(client, mode="dashboard")
    assert res.status_code == 400 and res.json()["error"]["kind"] == "invalid_input"


def test_separate_statements_report(tmp_path):
    client, dart = _make(tmp_path)  # 2023 별도 응답은 없으므로 3개 연도
    body = client.get(f"/api/reports/{_create(client, fs_div='OFS').json()['report_id']}").json()
    assert dart.calls == [("2025", "OFS"), ("2023", "OFS")]
    assert body["status"] == "ready" and body["header"]["fs_div_name"] == "별도"
    assert body["header"]["years"] == [2023, 2024, 2025]
    assert "2023 사업보고서를 받지 못해 3개 연도만 보여 줍니다" in body["header"]["history_note"]
    collection = body["header"]["collection"]  # 수집 오류 상태(PRD 6-3): 빠진 두 해와 받지 못한 보고서
    assert collection["status"] == "error" and collection["label"] == "수집 오류"
    assert collection["missing_years"] == [2021, 2022] and collection["report_name"] == "2023 사업보고서"
    debt = _card(body, "debt_ratio")
    assert debt["value"]["display"] == "41.12%"  # 별도 부채총계 104,571,968 ÷ 자본총계 254,330,083


def test_profile_failure_does_not_fail_the_report(tmp_path):
    client, _ = _make(tmp_path, FakeDart(company_error=NOT_FOUND))
    body = client.get(f"/api/reports/{_create(client).json()['report_id']}").json()
    assert body["status"] == "ready" and body["header"]["profile"] is None


def test_refresh_fetches_both_reports_again(tmp_path):
    client, dart = _make(tmp_path)
    report_id = _create(client).json()["report_id"]
    client.post(f"/api/reports/{report_id}/refresh", json={"request_id": "f"})
    assert dart.calls == [("2025", "CFS"), ("2023", "CFS"), ("2025", "CFS"), ("2023", "CFS")]


def test_report_list_shows_mode(analysis):
    _, _, client = analysis
    assert client.get("/api/reports").json()["reports"][0]["mode"] == "analysis"


# --- 요약 카드와 5요소 지표 카드 ------------------------------------------------------------

def test_summary_cards(analysis):
    body, _, _ = analysis
    summary = {c["metric_key"]: c for c in body["summary"]}
    assert list(summary) == ["revenue", "operating_income", "net_income", "operating_cash_flow"]
    revenue = summary["revenue"]
    assert revenue["display"] == "333,605,938" and revenue["year"] == 2025
    assert revenue["change"]["absolute"] == "+32,735,035"  # 333,605,938 − 300,870,903
    assert revenue["change"]["percent"] == "+10.88%"
    assert summary["operating_cash_flow"]["display"] == "85,315,148"


def test_metric_card_has_five_elements(analysis):
    body, _, _ = analysis
    roe = _card(body, "roe")
    # 1. 실제 수치와 기간
    assert (roe["value"]["display"], roe["year"]) == ("10.78%", 2025)
    # 2. 전년 대비 변화 (표시값끼리 뺀 %p, C-16)
    assert roe["change"]["points"] == "+1.78%p" and roe["change"]["base_year"] == 2024
    # 3. 산식과 기간 기준, 실제 대입 수치
    assert roe["formula"] == "당기순이익 ÷ 평균 자본총계 × 100"
    assert "평균 자기자본" in roe["basis"]
    assert roe["substitution"] == "45,206,805 ÷ ((402,192,070 + 436,320,337) ÷ 2) × 100 = 10.78%"
    # 4. 출처
    assert roe["source"]["rcept_no"] == "20260310002820" and roe["source"]["report_name"] == "2025 사업보고서"
    assert "당기순이익" in roe["source"]["accounts"]
    # 5. 쉬운 설명(비유 + 회계적 의미)과 용어 툴팁
    assert roe["explanation"]["analogy"] and roe["explanation"]["meaning"]
    terms = {t["term"]: t["definition"] for t in roe["terms"]}
    assert terms["평균 잔액"] == "기초 잔액과 기말 잔액을 더해 2로 나눈 값."


def test_card_series_for_charts(analysis):
    body, _, _ = analysis
    series = {p["year"]: p for p in _card(body, "revenue")["series"]}
    assert list(series) == [2021, 2022, 2023, 2024, 2025]
    assert series[2021]["display"] == "279,604,799" and series[2021]["readable"] == "279조 6,048억원"
    assert series[2021]["plot"] == "279.604799"  # 차트 단위 조원(D-19)
    roe = {p["year"]: p for p in _card(body, "roe")["series"]}
    assert roe[2021]["plot"] is None and roe[2021]["label"] == "산출 불가(기초 자료 없음)"
    assert roe[2022]["plot"] == "16.87"  # 55,654,077 ÷ ((304,899,931 + 354,749,604) ÷ 2)


@pytest.mark.parametrize("key, display, substitution", [
    ("total_borrowings", "25,239,139", "17,574,980 + 1,177,508 + 7,134 + 6,479,517 = 25,239,139"),
    ("capex", "52,153,149", "47,522,179 + 4,630,970 = 52,153,149"),
    ("fcf", "33,161,999", "85,315,148 − 52,153,149 = 33,161,999"),
    ("cash_gap", "41,714,097", "85,315,148 − 43,601,051 = 41,714,097"),
    ("revenue_growth", "10.88%", "(333,605,938 − 300,870,903) ÷ 300,870,903 × 100 = 10.88%"),
    ("operating_margin", "13.07%", "43,601,051 ÷ 333,605,938 × 100 = 13.07%"),
    ("debt_ratio", "29.94%", "130,621,773 ÷ 436,320,337 × 100 = 29.94%"),
    ("investing_cash_flow", "-68,512,206", "-68,512,206 (원문 계정 금액)"),
])
def test_card_values_and_substitutions(analysis, key, display, substitution):
    body, _, _ = analysis
    card = _card(body, key)
    assert card["value"]["display"] == display
    assert card["substitution"] == substitution


def test_sections_layout(analysis):
    body, _, _ = analysis
    layout = {s["key"]: [c["metric_key"] for c in s["cards"]] for s in body["sections"]}
    assert layout == {
        "A": ["revenue", "operating_income", "net_income"],
        "B": ["revenue_growth", "operating_income_growth", "net_income_growth"],
        "C": ["operating_margin", "net_margin", "roe", "roa"],
        "D": ["debt_ratio", "current_ratio", "equity_ratio", "total_borrowings", "cash_and_equivalents"],
        "E": ["operating_cash_flow", "investing_cash_flow", "financing_cash_flow", "capex", "fcf", "cash_gap"],
        "F": [],
    }


# --- 사실 문장 ------------------------------------------------------------------------------

def test_headline_facts(analysis):
    body, _, _ = analysis
    facts = _section(body, "A")["facts"]
    # 333,605,938백만원 = 333조 6,059억 3,800만원 → 억 미만 반올림(D-19)
    assert facts[0] == "2025년 매출액은 333조 6,059억원으로 전년보다 10.88% 늘었다(삼성전자 2025 사업보고서, 연결)."
    # 43,601,051백만원 = 43조 6,010억 5,100만원
    assert facts[1] == "2025년 영업이익은 43조 6,011억원으로 전년보다 33.23% 늘었다(삼성전자 2025 사업보고서, 연결)."


def test_trend_facts(analysis):
    body, _, _ = analysis
    trends = _section(body, "F")["trends"]
    # 유동비율 278.86%(2022) → 258.77% → 243.30% → 232.76%(2025)
    assert "유동비율은 3년 연속 하락했다(2022년 278.86% → 2025년 232.76%)." in trends
    # 매출액 258,935,494(2023) → 300,870,903 → 333,605,938 (백만원)
    assert "매출액은 2년 연속 증가했다(2023년 258조 9,355억원 → 2025년 333조 6,059억원)." in trends


def test_watch_facts(analysis):
    body, _, _ = analysis
    watch = _section(body, "F")["watch"]
    assert "부채비율은 전년보다 2.01%p 높아졌다(27.93% → 29.94%)." in watch  # 29.94 − 27.93
    # 총차입금 19,330,184 → 25,239,139 (백만원), 차이 5,908,955
    assert "총차입금은 전년보다 5조 9,090억원 늘었다(19조 3,302억원 → 25조 2,391억원)." in watch
    assert _section(body, "F")["checklist"]


def test_negative_fcf_is_stated_as_fact(tmp_path):
    client, _ = _make(tmp_path)
    body = client.get(f"/api/reports/{_create(client, year='2023').json()['report_id']}").json()
    # 2023: 영업활동현금흐름 44,137,427 − (57,611,292 + 2,922,875) = −16,396,740
    assert "2023년 잉여현금흐름은 -16조 3,967억원으로 음수다. 자본적 지출이 영업활동현금흐름보다 컸다." in \
        _section(body, "F")["watch"]
    assert body["header"]["years"] == [2021, 2022, 2023]  # 2021 사업보고서 응답은 없다


def test_no_investment_language_anywhere(analysis):
    body, _, _ = analysis
    text = json.dumps(body, ensure_ascii=False)
    for word in BANNED:
        assert word not in text, word


def test_no_nan_or_infinity_in_response(analysis):
    body, _, _ = analysis
    text = json.dumps(body, ensure_ascii=False)
    assert not re.search(r"NaN|Infinity", text)


def test_particle_ignores_parenthesis(analysis):
    body, _, _ = analysis
    trends = _section(body, "F")["trends"]
    assert any(t.startswith("잉여현금흐름(FCF)은 2년 연속 증가했다") for t in trends)



# --- 읽기 쉬운 표시와 쉬운 설명 (D-19, C-41) -------------------------------------------------

from decimal import Decimal  # noqa: E402

from ratios.readable import per_hundred, plot_unit, readable_won  # noqa: E402


@pytest.mark.parametrize("won, expected", [
    (333605938 * 10**6, "333조 6,059억원"),     # 아래 3,800만원은 반올림으로 버린다
    (43601051 * 10**6, "43조 6,011억원"),       # 6,010억 5,100만 → 6,011억
    (-16396740 * 10**6, "-16조 3,967억원"),
    (10**12, "1조원"),
    (999_995_000_000_000 // 1000, "1조원"),     # 9,999억 9,500만 → 반올림하면 1조
    (512_000_000_000, "5,120억원"),
    (34_000_000, "3,400만원"),
    (5_000, "5,000원"),
    (0, "0원"),
])
def test_readable_won(won, expected):
    assert readable_won(won) == expected


def test_readable_won_signed_and_units():
    assert readable_won(32735035 * 10**6, signed=True) == "+32조 7,350억원"
    assert plot_unit(333605938 * 10**6) == ("조원", 10**12, "조")
    assert plot_unit(51_200_000_000) == ("억원", 10**8, "억")
    assert per_hundred(Decimal("0.1307")) == "약 13" and per_hundred(Decimal("0.25")) == "25"


def test_card_shows_readable_value_and_exact_value(analysis):
    body, _, _ = analysis
    revenue = _card(body, "revenue")
    assert revenue["value"]["readable"] == "333조 6,059억원"
    assert revenue["value"]["display"] == "333,605,938"  # 정확한 원문 단위 값도 함께
    assert revenue["change"]["absolute_readable"] == "+32조 7,350억원"
    assert revenue["change"]["direction"] == "up"
    assert revenue["substitution"] == "333,605,938 (원문 계정 금액)"  # 대입 수치는 원문 단위 그대로
    unit = body["header"]["display_unit"]
    assert unit["plot_unit"] == {"name": "조원", "divisor": "1000000000000", "suffix": "조"}
    assert "반올림" in unit["readable_note"]
    summary = {c["metric_key"]: c for c in body["summary"]}
    assert summary["revenue"]["readable"] == "333조 6,059억원"


def test_section_questions_and_answers(analysis):
    body, _, _ = analysis
    qa = {s["key"]: (s["question"], s["answer"]) for s in body["sections"]}
    assert qa["A"][1] == "2025년 매출액은 333조 6,059억원으로 전년보다 10.88% 늘었다."
    # 매출액 성장률 2023년 −14.33%, 2024·2025년 증가
    assert qa["B"] == ("매출과 이익은 몇 년 동안 어떻게 변했나?", "매출액은 2023년에 14.33% 줄었다가 2년 연속 늘었다.")
    assert qa["C"][1] == "영업이익률은 2년 연속 상승해 2025년 13.07%이고, ROE는 10.78%다."
    assert qa["D"][1] == "2025년 말 부채비율은 29.94%(주주의 몫 100원마다 갚을 돈 약 30원), 유동비율은 232.76%다."
    # 85,315,148 − 43,601,051 = 41,714,097 (백만원)
    assert qa["E"] == ("이익만큼 실제 현금이 들어왔나?",
                       "2025년 영업활동현금흐름(85조 3,151억원)이 영업이익(43조 6,011억원)보다 41조 7,141억원 많았다.")


@pytest.mark.parametrize("key, plain", [
    ("operating_margin", "매출 100원마다 본업 이익 약 13원을 남겼다."),
    ("debt_ratio", "주주의 몫 100원마다 갚을 돈이 약 30원 있다."),
    ("revenue_growth", "전년에 100원이던 매출액이 약 111원이 됐다."),
    # 333,605,938백만원 ÷ 365 = 약 9,139.9억원
    ("revenue", "하루 평균 약 9,140억원어치를 팔았다(1년을 365일로 나눈 값)."),
    ("investing_cash_flow", "나간 돈이 들어온 돈보다 68조 5,122억원 많았다(설비·금융상품 취득과 처분 등)."),
    ("fcf", "본업으로 번 현금에서 설비 투자를 빼고 33조 1,620억원이 남았다."),
])
def test_plain_sentences_use_the_companys_numbers(analysis, key, plain):
    body, _, _ = analysis
    assert _card(body, key)["plain"] == plain


@pytest.mark.parametrize("key, rank", [
    ("revenue", "최근 5년 중 가장 많다."),
    ("current_ratio", "최근 5년 중 가장 낮다."),
    # 영업이익률 18.47, 14.35, 2.54, 10.88, 13.07 → 13.07은 세 번째
    ("operating_margin", "최근 5년 중 3번째로 높다(가장 높은 해: 2021년 18.47%)."),
    ("roe", "최근 4년 중 2번째로 높다(가장 높은 해: 2022년 16.87%)."),  # 2021 ROE는 기초 자료가 없다
    ("investing_cash_flow", None),  # 음수가 흔한 현금흐름은 위치를 말하지 않는다
])
def test_rank_within_own_history(analysis, key, rank):
    body, _, _ = analysis
    assert _card(body, key)["rank"] == rank


def test_core_cards_and_primary_flags(analysis):
    body, _, _ = analysis
    assert [c["metric_key"] for c in body["core"]] == ["revenue", "operating_margin", "operating_cash_flow"]
    assert body["core"][1]["plain"] == "매출 100원마다 본업 이익 약 13원을 남겼다."
    primary = {c["metric_key"] for s in body["sections"] for c in s["cards"] if c["primary"]}
    assert primary == {"revenue", "revenue_growth", "operating_margin", "roe", "debt_ratio", "current_ratio",
                       "operating_cash_flow", "fcf"}


# --- 재무 요약표와 대시보드 (C-47) ----------------------------------------------------------

def _row(body, key):
    return next(r for r in body["table"]["rows"] if r["key"] == key)


def test_statement_table_rows_and_yoy(analysis):
    body, _, _ = analysis
    table = body["table"]
    assert table["years"] == [2021, 2022, 2023, 2024, 2025] and table["latest_year"] == 2025 and table["unit"] == "백만원"
    revenue = _row(body, "revenue")
    assert [c["display"] for c in revenue["cells"]] == ["279,604,799", "302,231,360", "258,935,494", "300,870,903",
                                                         "333,605,938"]
    yoy = {y["year"]: (y["display"], y["direction"]) for y in revenue["yoy"]}
    assert yoy[2023] == ("-14.33%", "down")   # (258,935,494 − 302,231,360) ÷ 302,231,360
    assert yoy[2025] == ("+10.88%", "up")
    assert yoy[2021] == (None, None)          # 2020 자료가 없다
    assets = _row(body, "total_assets")      # 계정 금액 행(손 기록: 566,942,110 / 514,531,948)
    assert assets["kind"] == "account" and assets["cells"][-1]["display"] == "566,942,110"
    assert dict((y["year"], y["display"]) for y in assets["yoy"])[2025] == "+10.19%"


def test_statement_table_ratio_rows_have_no_yoy(analysis):
    body, _, _ = analysis
    margin = _row(body, "operating_margin")
    assert margin["kind"] == "ratio" and margin["yoy"] is None
    assert [c["display"] for c in margin["cells"]] == ["18.47%", "14.35%", "2.54%", "10.88%", "13.07%"]
    assert _row(body, "roe")["cells"][0]["label"] == "산출 불가(기초 자료 없음)"
    assert _row(body, "investing_cash_flow")["yoy"] is None  # 음수가 흔한 현금흐름은 증감률을 쓰지 않는다


def test_dashboard(analysis):
    body, _, _ = analysis
    d = body["dashboard"]
    # 당기순이익(백만원): 39,907,450 / 55,654,077 / 15,487,100 / 34,451,351 / 45,206,805
    assert d["net_income"]["readable"] == "45조 2,068억원"
    assert d["net_income"]["max"] == {"year": 2022, "readable": "55조 6,541억원"}
    assert d["net_income"]["min"] == {"year": 2023, "readable": "15조 4,871억원"}
    assert [o["metric_key"] for o in d["revenue"]["others"]] == ["operating_income", "operating_cash_flow", "fcf"]
    assert [(r["name"], r["readable"]) for r in d["ratios"]] == [
        ("영업이익률", "13.07%"), ("순이익률", "13.55%"), ("ROE", "10.78%"), ("부채비율", "29.94%")]


# --- 표 단위 자동 선택 (C-49) ---------------------------------------------------------------

from ratios.readable import compact_unit, compact_value  # noqa: E402


@pytest.mark.parametrize("max_won, name, decimals", [
    (566_942_110 * 10**6, "조원", 1),   # 삼성전자 자산총계(약 567조)
    (10 * 10**12, "조원", 1),
    (9_999 * 10**8, "억원", 0),         # 9,999억원
    (100 * 10**8, "억원", 0),
    (99 * 10**8, None, None),           # 100억 미만은 원문 단위 그대로
])
def test_compact_unit_choice(max_won, name, decimals):
    unit = compact_unit(max_won)
    assert (unit and unit["name"], unit and unit["decimals"]) == (name, decimals) if name else unit is None


@pytest.mark.parametrize("won, unit_max, expected", [
    (333_605_938 * 10**6, 10**14, "333.6"),     # 333.605938조
    (-68_512_206 * 10**6, 10**14, "-68.5"),
    (7_134 * 10**6, 10**14, "0.0"),            # 71억원은 조원 소수 첫째 자리에서 0.0
    (51_200 * 10**6, 10**12, "512"),           # 512억원(억원 단위)
    (1_234_560 * 10**6, 10**12, "12,346"),     # 1조 2,345.6억 → 12,346억
])
def test_compact_value(won, unit_max, expected):
    assert compact_value(won, compact_unit(unit_max)) == expected


def test_statement_table_compact_values(analysis):
    body, _, _ = analysis
    table = body["table"]
    assert table["compact_unit"]["name"] == "조원" and table["compact_unit"]["decimals"] == 1
    assert "반올림" in table["compact_unit"]["note"]
    revenue = _row(body, "revenue")
    # 279,604,799 / 302,231,360 / 258,935,494 / 300,870,903 / 333,605,938 (백만원)
    assert [c["compact"] for c in revenue["cells"]] == ["279.6", "302.2", "258.9", "300.9", "333.6"]
    assert revenue["cells"][-1]["display"] == "333,605,938"  # 정확한 원문 값도 그대로 보낸다
    assert _row(body, "investing_cash_flow")["cells"][-1]["compact"] == "-68.5"
    assert all(c["compact"] is None for c in _row(body, "operating_margin")["cells"])  # 비율 행은 그대로


# --- 복사·내보내기 (PRD 6-11, F-33) -------------------------------------------------------------

def test_export_table_csv_uses_exact_values(analysis):
    body, _, client = analysis
    res = client.get(f"/api/reports/{body['report_id']}/export?part=table&format=csv")
    assert res.status_code == 200 and res.headers["content-type"].startswith("text/csv")
    lines = res.text.splitlines()
    assert lines[0].startswith('"삼성전자 · 연결 · 금액 단위 백만원')
    assert lines[1] == "항목,2021,2022,2023,2024,2025"
    revenue = next(line for line in lines if line.startswith("매출액,"))
    assert revenue.endswith('"333,605,938"')  # 반올림한 조원이 아니라 원문 단위의 정확한 값
    assert lines[-1] == "학습용이며 투자 판단 자료가 아님"


def test_export_table_markdown_and_facts(analysis):
    body, _, client = analysis
    md = client.get(f"/api/reports/{body['report_id']}/export?part=table&format=md").text
    assert "| 항목 | 2021 | 2022 | 2023 | 2024 | 2025 |" in md and "| 매출액 |" in md
    facts = client.get(f"/api/reports/{body['report_id']}/export?part=facts&format=md").text
    assert facts.startswith("## 삼성전자 2021~2025년 재무 분석 (연결)")
    assert "### 숫자 사이의 관계" in facts and "접수번호" in facts and facts.rstrip().endswith("학습용이며 투자 판단 자료가 아님")


def test_export_rejects_unknown_format(analysis):
    body, _, client = analysis
    res = client.get(f"/api/reports/{body['report_id']}/export?part=facts&format=csv")
    assert res.status_code == 400 and res.json()["error"]["kind"] == "invalid_input"


def test_export_report_file(analysis):
    body, _, client = analysis
    res = client.get(f"/api/reports/{body['report_id']}/export?part=report&format=md")
    assert res.status_code == 200
    assert res.headers["content-disposition"] == f'attachment; filename="analysis-report-{body["report_id"]}.md"'
    md = res.text
    assert md.startswith("# 삼성전자 기업 분석 리포트 (2021~2025년, 연결)")
    for heading in ("## 1. 기업 개요", "## 2. 성장성 분석", "## 3. 수익성 분석", "## 4. 안정성 분석", "## 5. 현금흐름 분석",
                    "## 6. 분석 요약", "## 출처"):
        assert heading in md
    assert "| ROE (자기자본이익률) |" in md and "10.78%" in md
    for section in body["sections"]:
        if section.get("answer") and section["key"] in "BCDE":
            assert section["answer"] in md  # 화면의 문장을 그대로 쓴다
    assert not [w for w in BANNED if w in md]
    assert md.rstrip().endswith("투자 권유가 아닙니다.")
