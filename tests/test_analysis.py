"""분석 모드 4단계 테스트: 여러 보고서 시계열, 지표 계산, 예외 표시, 정합성 검사 (docs/07).

기대값의 출처
- 2023~2025 매출·이익·자본 등: 사전 실행에서 DART 원문 화면으로 손으로 옮긴 값(docs/01 4-1, test_ratios_samsung.py의 HAND).
- 2021~2022 값과 차입금·현금흐름 계정: DART 원본 응답의 계정 행을 이 테스트가 직접 이름으로 찾아 읽은 값.
  구현의 계정 찾기(ID 우선)와 다른 길로 찾으므로 "계산 결과와 DART 원본 계정 수치의 일치"를 따로 확인한다.
  원문 화면과의 손 대조는 아직 하지 않았다(docs/07 7단계에서 한다).
- 계산 기대값은 위 숫자를 이 파일 안에서 산식대로 직접 계산한 값이다.
"""

from __future__ import annotations

import json
import re
from decimal import ROUND_HALF_UP, Decimal

import pytest

from ratios.accounts import extract_accounts
from ratios.metrics import (
    METRIC_KEYS,
    METRICS,
    STATUS_LABELS,
    compute_metric,
    compute_metrics,
    year_over_year,
)
from ratios.timeseries import (
    CurrencyError,
    MixedStatementsError,
    PeriodMismatchError,
    ReportInput,
    SeriesError,
    build_series,
    series_display_unit,
)

from conftest import FIXTURES

M = 1_000_000
RCEPT = {2025: "20260310002820", 2023: "20240312000736"}


def _items(year):
    return json.loads((FIXTURES / f"fnlttSinglAcntAll_00126380_{year}_11011_CFS.json").read_text(encoding="utf-8"))["list"]


ITEMS = {2025: _items(2025), 2023: _items(2023)}


def _report(year):
    return ReportInput(year, "11011", "CFS", RCEPT[year], ITEMS[year])


@pytest.fixture(scope="module")
def series():
    return build_series([_report(2025), _report(2023)])


@pytest.fixture(scope="module")
def metrics(series):
    return compute_metrics(series)


def pct(value: Decimal) -> Decimal:
    return (value * 100).quantize(Decimal("0.01"), ROUND_HALF_UP)


# 연도 → (보고서, 칸)
WHERE = {2025: (2025, "thstrm_amount"), 2024: (2025, "frmtrm_amount"), 2023: (2025, "bfefrmtrm_amount"),
         2022: (2023, "frmtrm_amount"), 2021: (2023, "bfefrmtrm_amount")}


def raw(year, sj_div, *names):
    """원본 응답에서 재무제표 구분과 원문 이름(주석 번호·공백 무시)으로 행을 찾아 원 단위 금액을 돌려준다."""
    report, column = WHERE[year]
    clean = lambda s: re.sub(r"\s+|\(주[\d,\s]*\)", "", s)  # noqa: E731
    wanted = {clean(n) for n in names}
    rows = [i for i in ITEMS[report] if i["sj_div"] == sj_div and clean(i["account_nm"]) in wanted]
    assert len(rows) == 1, (year, sj_div, names, len(rows))
    return int(rows[0][column])


RAW_ROWS = {
    "total_assets": ("BS", "자산총계"), "total_equity": ("BS", "자본총계"), "total_liabilities": ("BS", "부채총계"),
    "current_assets": ("BS", "유동자산"), "current_liabilities": ("BS", "유동부채"),
    "revenue": ("IS", "매출액", "영업수익"), "operating_income": ("IS", "영업이익"),
    "net_income": ("IS", "당기순이익", "당기순이익(손실)"),
    "cash_and_equivalents": ("BS", "현금및현금성자산"), "short_term_borrowings": ("BS", "단기차입금"),
    "current_portion_long_term_borrowings": ("BS", "유동성장기부채"), "bonds": ("BS", "사채"),
    "long_term_borrowings": ("BS", "장기차입금"),
    "operating_cash_flow": ("CF", "영업활동현금흐름"), "investing_cash_flow": ("CF", "투자활동현금흐름"),
    "financing_cash_flow": ("CF", "재무활동현금흐름"),
    "capex_ppe": ("CF", "유형자산의 취득"), "capex_intangible": ("CF", "무형자산의 취득"),
}


# --- 시계열 합치기 -------------------------------------------------------------------

def test_two_annual_reports_make_five_years(series):
    assert series.years == [2021, 2022, 2023, 2024, 2025]
    assert series.fs_div == "CFS"
    assert series.balance_failures == {}
    assert series.restatements == []  # 겹치는 2023 값이 두 보고서에서 같았다


def test_newest_report_wins_and_source_is_kept(series):
    p2023 = series.point(2023, "revenue")
    assert (p2023.report_year, p2023.period, p2023.rcept_no) == (2025, "prior2", RCEPT[2025])
    p2021 = series.point(2021, "revenue")
    assert (p2021.report_year, p2021.period, p2021.rcept_no) == (2023, "prior2", RCEPT[2023])
    assert p2021.account_nm == "영업수익"  # 2023 보고서는 매출액을 "영업수익"으로 적었다
    assert series.point(2025, "short_term_borrowings").matched_by == "name"  # 표준 계정 ID가 없는 계정


@pytest.mark.parametrize("key", list(RAW_ROWS))
@pytest.mark.parametrize("year", [2021, 2022, 2023, 2024, 2025])
def test_values_match_dart_raw_rows(series, key, year):
    assert series.amount(year, key) == raw(year, *RAW_ROWS[key])


HAND = {  # 손으로 옮긴 값(백만원): 2025, 2024, 2023
    "revenue": (333605938, 300870903, 258935494), "operating_income": (43601051, 32725961, 6566976),
    "net_income": (45206805, 34451351, 15487100), "total_equity": (436320337, 402192070, 363677865),
}


@pytest.mark.parametrize("key", list(HAND))
def test_values_match_hand_transcription(series, key):
    for year, value in zip((2025, 2024, 2023), HAND[key]):
        assert series.amount(year, key) == value * M


def test_learning_mode_accounts_are_unchanged(series):
    learning = extract_accounts(ITEMS[2025])
    assert "operating_cash_flow" not in learning and "short_term_borrowings" not in learning
    assert len(learning) == 10


def test_display_unit_is_million_won(series):
    assert series_display_unit(series).name == "백만원"


# --- 지표 ----------------------------------------------------------------------------

def _value(metrics, key, year):
    m = metrics[key][year]
    assert m.status == "ok", (key, year, m.status)
    return m.value


@pytest.mark.parametrize("key, year, expected", [
    # 손 기록으로 계산
    ("revenue_growth", 2025, (Decimal(333605938) - 300870903) / 300870903),
    ("revenue_growth", 2024, (Decimal(300870903) - 258935494) / 258935494),
    ("operating_income_growth", 2025, (Decimal(43601051) - 32725961) / 32725961),
    ("operating_income_growth", 2024, (Decimal(32725961) - 6566976) / 6566976),
    ("roe", 2025, Decimal(45206805) / ((Decimal(402192070) + 436320337) / 2)),
    ("roe", 2024, Decimal(34451351) / ((Decimal(363677865) + 402192070) / 2)),
    # 원본 응답의 2021·2022 값으로 계산
    ("revenue_growth", 2022, (Decimal(302231360) - 279604799) / 279604799),
    ("revenue_growth", 2023, (Decimal(258935494) - 302231360) / 302231360),
    ("operating_income_growth", 2023, (Decimal(6566976) - 43376630) / 43376630),  # 둘 다 흑자라 숫자로 낸다
    ("net_income_growth", 2022, (Decimal(55654077) - 39907450) / 39907450),
    ("roe", 2022, Decimal(55654077) / ((Decimal(304899931) + 354749604) / 2)),
    ("operating_margin", 2021, Decimal(51633856) / 279604799),
])
def test_ratio_metrics(metrics, key, year, expected):
    assert pct(_value(metrics, key, year)) == pct(expected)


def test_known_display_values(metrics):
    assert pct(_value(metrics, "roe", 2025)) == Decimal("10.78")
    assert pct(_value(metrics, "roe", 2024)) == Decimal("9.00")
    assert pct(_value(metrics, "revenue_growth", 2025)) == Decimal("10.88")
    assert pct(_value(metrics, "operating_income_growth", 2024)) == Decimal("398.34")


def test_total_borrowings_sums_found_components(metrics):
    m = metrics["total_borrowings"][2025]
    assert m.value == (17574980 + 1177508 + 7134 + 6479517) * M
    assert set(m.inputs) == {"short_term_borrowings", "current_portion_long_term_borrowings", "bonds",
                             "long_term_borrowings"}  # 유동성사채는 공시되지 않아 더하지 않았다


def test_capex_fcf_and_cash_gap(metrics):
    assert _value(metrics, "capex", 2025) == (47522179 + 4630970) * M  # 응답의 양수 취득액
    assert _value(metrics, "fcf", 2025) == (85315148 - 52153149) * M
    assert _value(metrics, "fcf", 2023) == (44137427 - (57611292 + 2922875)) * M  # 음수 FCF도 숫자로
    assert _value(metrics, "cash_gap", 2025) == (85315148 - 43601051) * M


def test_first_year_has_no_base(metrics):
    for key in ("roe", "roa", "revenue_growth", "operating_income_growth", "net_income_growth"):
        m = metrics[key][2021]
        assert (m.status, m.value, m.label) == ("no_base_year", None, "산출 불가(기초 자료 없음)")


def test_year_over_year(metrics):
    revenue = year_over_year(metrics["revenue"], 2025)
    assert revenue.absolute == (333605938 - 300870903) * M
    assert pct(revenue.percent) == Decimal("10.88")
    roe = year_over_year(metrics["roe"], 2025)
    assert roe.points == Decimal("1.78")  # 표시값끼리 뺀다(C-16): 10.78 − 9.00
    assert year_over_year(metrics["roe"], 2022).status == "unavailable"  # 2021 ROE가 없다


def test_every_metric_has_a_definition_with_formula_and_basis():
    for key in METRIC_KEYS:
        definition, _ = METRICS[key]
        assert definition.formula and definition.basis and definition.name


def test_no_nan_or_infinity(metrics):
    for by_year in metrics.values():
        for m in by_year.values():
            if m.value is None:
                assert m.status != "ok" and m.label
            else:
                assert m.status == "ok" and Decimal(m.value).is_finite()


# --- 예외 처리 (만든 응답) ---------------------------------------------------------------

def _row(sj, aid, name, cur, prior=None, prior2=None, currency="KRW"):
    s = lambda v: "" if v is None else str(v)  # noqa: E731
    return {"sj_div": sj, "account_id": aid, "account_nm": name, "thstrm_amount": s(cur),
            "frmtrm_amount": s(prior), "bfefrmtrm_amount": s(prior2), "currency": currency}


def _base_rows(oi=(100, 80, 60), ni=(70, 50, 40), equity=(500, 450, 400), liabilities=(500, 450, 400)):
    assets = tuple(e + li for e, li in zip(equity, liabilities))
    return [
        _row("BS", "ifrs-full_Assets", "자산총계", *assets),
        _row("BS", "ifrs-full_Liabilities", "부채총계", *liabilities),
        _row("BS", "ifrs-full_Equity", "자본총계", *equity),
        _row("BS", "ifrs-full_CurrentAssets", "유동자산", 300, 280, 260),
        _row("BS", "ifrs-full_CurrentLiabilities", "유동부채", 200, 190, 180),
        _row("IS", "ifrs-full_Revenue", "매출액", 1000, 900, 800),
        _row("IS", "dart_OperatingIncomeLoss", "영업이익", *oi),
        _row("IS", "ifrs-full_ProfitLoss", "당기순이익", *ni),
    ]


def _one(rows, year=2025, fs_div="CFS", reprt_code="11011"):
    return compute_metrics(build_series([ReportInput(year, reprt_code, fs_div, "x", rows)]))


@pytest.mark.parametrize("oi, status, label", [
    ((-50, 100, 90), "turned_loss", "적자전환"),
    ((100, -50, 90), "turned_profit", "흑자전환"),
    ((-20, -50, 90), "loss_continued", "적자지속"),
])
def test_profit_growth_sign_changes(oi, status, label):
    m = _one(_base_rows(oi=oi))["operating_income_growth"][2025]
    assert (m.status, m.value, m.label) == (status, None, label)


def test_capital_impairment():
    metrics = _one(_base_rows(equity=(-10, 450, 400), liabilities=(110, 450, 400)))
    for key in ("debt_ratio", "roe"):
        m = metrics[key][2025]
        assert (m.status, m.value, m.label) == ("capital_impaired", None, "산출 불가(자본잠식)")
    assert pct(metrics["equity_ratio"][2025].value) == Decimal("-10.00")  # 자기자본비율은 그대로 계산


def test_missing_statements_are_marked_not_disclosed():
    metrics = _one(_base_rows())  # 현금흐름표가 없다
    for key in ("operating_cash_flow", "fcf", "capex", "total_borrowings", "cash_and_equivalents"):
        m = metrics[key][2025]
        assert (m.status, m.value, m.label) == ("not_disclosed", None, "공시 미제공"), key
    assert metrics["fcf"][2025].missing == ["operating_cash_flow"]


def test_capex_without_intangibles_uses_ppe_only():
    rows = _base_rows() + [
        _row("CF", "ifrs-full_CashFlowsFromUsedInOperatingActivities", "영업활동현금흐름", 300, 250, 200),
        _row("CF", "x", "유형자산의 취득", 120, 100, 90),
    ]
    metrics = _one(rows)
    assert metrics["capex"][2025].value == 120
    assert metrics["fcf"][2025].value == 180


def test_zero_revenue_base_is_not_computed():
    rows = [r for r in _base_rows() if r["account_nm"] != "매출액"] + [_row("IS", "ifrs-full_Revenue", "매출액", 100, 0, 0)]
    m = _one(rows)["revenue_growth"][2025]
    assert (m.status, m.label) == ("nonpositive_denominator", "산출 불가(분모 0 이하)")


def test_balance_failure_marks_balance_sheet_metrics_of_that_year():
    rows = _base_rows()
    rows[0] = _row("BS", "ifrs-full_Assets", "자산총계", 1000, 999, 800)  # 2024: 999 ≠ 450 + 450
    series = build_series([ReportInput(2025, "11011", "CFS", "x", rows)])
    assert list(series.balance_failures) == [2024]
    metrics = compute_metrics(series)
    assert metrics["debt_ratio"][2024].label == "확인 필요(합계 불일치)"
    assert metrics["roe"][2025].status == "check_needed"  # 평균에 2024 말 자본을 쓴다
    assert metrics["debt_ratio"][2025].status == "ok"
    assert metrics["operating_margin"][2024].status == "ok"  # 손익 지표는 영향 없음


# --- 정합성 검사 ----------------------------------------------------------------------

def test_mixing_consolidated_and_separate_is_rejected():
    with pytest.raises(MixedStatementsError):
        build_series([ReportInput(2025, "11011", "CFS", "a", _base_rows()),
                      ReportInput(2023, "11011", "OFS", "b", _base_rows())])


def test_non_annual_reports_are_rejected():
    with pytest.raises(PeriodMismatchError):
        build_series([ReportInput(2025, "11013", "CFS", "a", _base_rows())])  # 1분기보고서


def test_non_krw_amounts_are_rejected():
    rows = _base_rows() + [_row("BS", "x", "기타", 1, 1, 1, currency="USD")]
    with pytest.raises(CurrencyError):
        build_series([ReportInput(2025, "11011", "CFS", "a", rows)])


def test_duplicate_years_are_rejected():
    with pytest.raises(SeriesError):
        build_series([ReportInput(2025, "11011", "CFS", "a", _base_rows()),
                      ReportInput(2025, "11011", "CFS", "b", _base_rows())])


def test_restatement_keeps_newest_and_records_older():
    newer = _base_rows()
    older = [_row("IS", "ifrs-full_Revenue", "매출액", 777, 700, 600)] + _base_rows()[:5]  # 2023 매출 777 ≠ 800
    series = build_series([ReportInput(2023, "11011", "CFS", "old", older),
                           ReportInput(2025, "11011", "CFS", "new", newer)])
    assert series.amount(2023, "revenue") == 800
    restated = [(r.year, r.account_key, r.kept.amount, r.older.amount) for r in series.restatements]
    assert (2023, "revenue", 800, 777) in restated
    assert series.amount(2021, "revenue") == 600  # 겹치지 않는 해는 예전 보고서에서 채운다


def test_status_labels_never_read_like_judgments():
    banned = ("좋", "나쁘", "우수", "위험", "양호", "매수", "매도", "추천", "저평가", "고평가", "긍정", "부정")
    for label in STATUS_LABELS.values():
        if label:
            assert not any(word in label for word in banned)
    for key in METRIC_KEYS:
        definition, _ = METRICS[key]
        assert not any(word in definition.name + definition.formula + definition.basis for word in banned)


def test_compute_metric_single(series):
    m = compute_metric(series, "debt_ratio", 2025)
    assert pct(m.value) == Decimal("29.94")
    assert m.inputs == {"total_liabilities": 130621773 * M, "total_equity": 436320337 * M}
