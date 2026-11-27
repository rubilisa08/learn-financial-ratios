"""구현 3단계 기대값 테스트: 삼성전자 2025 사업보고서로 계정 추출과 비율 계산을 확인한다.

기대값의 출처
- 계정 금액: 사전 실행에서 DART 원문 화면(연결재무제표, 단위 백만원)으로 손으로 옮긴 값이다
  (docs/01 4-1, 제55기 값 포함). API 응답은 원 단위이므로 1,000,000을 곱해 비교한다.
- 비율: 위 손 기록 값을 Decimal로 계산해 반올림한 값이다(docs/01 4-2).
  API 응답이나 구현 코드로 만든 값이 아니므로 구현을 독립적으로 검증한다.

이 파일의 기대값은 사람이 검토한 뒤 고정한다. 구현(Ralph 포함)은 기대값을 고치지 않는다.

이 테스트가 정하는 인터페이스 (구현 3단계에서 만든다)
- ratios.accounts.extract_accounts(items) -> dict[str, AccountValue]
    AccountValue: account_key, sj_div, account_id, account_nm, matched_by("id" | "name"),
                  current(int, 원), prior(int | None), prior2(int | None)
- ratios.calc.check_balance(accounts, period) -> None, 맞지 않으면 BalanceCheckError
    period: "current" | "prior" | "prior2"
- ratios.calc.compute_ratios(accounts) -> dict[str, RatioResult]
    합계 검사(당기)에 실패하면 BalanceCheckError를 낸다.
    RatioResult: ratio_key, unit("percent" | "times"), status("ok" | "unavailable"),
                 value(Decimal | None, 반올림하지 않은 원값. percent도 100을 곱하기 전 비율),
                 prior_value(Decimal | None), inputs(dict), reason(str | None),
                 missing(list[str])
- ratios.calc.display_value(result, which="current") -> Decimal | None
    percent는 100을 곱해 소수 둘째 자리, times는 소수 셋째 자리까지 반올림(ROUND_HALF_UP).
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from ratios.accounts import extract_accounts
from ratios.calc import check_balance, compute_ratios, display_value

MILLION = 1_000_000

# 손으로 옮긴 연결재무제표 값(백만원): (제57기 2025, 제56기 2024, 제55기 2023)
HAND = {
    "current_assets": (247684612, 227062266, 195936557),
    "total_assets": (566942110, 514531948, 455905980),
    "current_liabilities": (106411348, 93326299, 75719452),
    "total_liabilities": (130621773, 112339878, 92228115),
    "total_equity": (436320337, 402192070, 363677865),
    "revenue": (333605938, 300870903, 258935494),
    "operating_income": (43601051, 32725961, 6566976),
    "net_income": (45206805, 34451351, 15487100),
}

# 실제 응답에서 확인한 계정 ID와 재무제표 구분(DECISIONS.md C-05)
EXPECTED_SOURCE = {
    "current_assets": ("BS", "ifrs-full_CurrentAssets"),
    "total_assets": ("BS", "ifrs-full_Assets"),
    "current_liabilities": ("BS", "ifrs-full_CurrentLiabilities"),
    "total_liabilities": ("BS", "ifrs-full_Liabilities"),
    "total_equity": ("BS", "ifrs-full_Equity"),
    "revenue": ("IS", "ifrs-full_Revenue"),
    "operating_income": ("IS", "dart_OperatingIncomeLoss"),
    "net_income": ("IS", "ifrs-full_ProfitLoss"),
}

# (2025 표시값, 2024 표시값). percent는 %, times는 회
EXPECTED_RATIOS = {
    "current_ratio": ("percent", "232.76", "243.30"),
    "debt_ratio": ("percent", "29.94", "27.93"),
    "equity_ratio": ("percent", "76.96", "78.17"),
    "operating_margin": ("percent", "13.07", "10.88"),
    "net_margin": ("percent", "13.55", "11.45"),
    "roe": ("percent", "10.78", "9.00"),
    "roa": ("percent", "8.36", "7.10"),
    "asset_turnover": ("times", "0.617", "0.620"),
    "revenue_growth": ("percent", "10.88", "16.20"),
    "operating_income_growth": ("percent", "33.23", "398.34"),
}


@pytest.fixture(scope="module")
def accounts(samsung_cfs_items):
    return extract_accounts(samsung_cfs_items)


@pytest.fixture(scope="module")
def ratios(accounts):
    return compute_ratios(accounts)


# --- 계정 추출 ---------------------------------------------------------------

@pytest.mark.parametrize("key", list(HAND))
def test_extracts_eight_accounts_with_hand_copied_amounts(accounts, key):
    acc = accounts[key]
    current, prior, prior2 = HAND[key]
    assert acc.current == current * MILLION
    assert acc.prior == prior * MILLION
    assert acc.prior2 == prior2 * MILLION


@pytest.mark.parametrize("key", list(EXPECTED_SOURCE))
def test_finds_accounts_by_standard_id_in_the_right_statement(accounts, key):
    sj_div, account_id = EXPECTED_SOURCE[key]
    acc = accounts[key]
    assert acc.sj_div == sj_div
    assert acc.account_id == account_id
    assert acc.matched_by == "id"


def test_net_income_comes_from_income_statement_not_cash_flow_or_equity(accounts):
    # 당기순이익은 IS·CIS·CF·SCE에 모두 나온다(DECISIONS.md C-06). 손익계산서 것을 쓴다.
    assert accounts["net_income"].sj_div == "IS"


def test_extracts_owners_of_parent_amounts_for_basis_difference(accounts):
    # 지배기업 소유주지분: 같은 이름이 BS·IS·CIS에 다른 값으로 있다. 계정 ID로 구분한다.
    assert accounts["net_income_owners"].sj_div == "IS"
    assert accounts["net_income_owners"].current == 44260956 * MILLION
    assert accounts["equity_owners"].sj_div == "BS"
    assert accounts["equity_owners"].current == 424313255 * MILLION
    assert accounts["equity_owners"].prior == 391687603 * MILLION


# --- 합계 검사 ---------------------------------------------------------------

@pytest.mark.parametrize("period", ["current", "prior", "prior2"])
def test_balance_check_passes_for_all_three_years(accounts, period):
    check_balance(accounts, period)  # 예외가 나지 않으면 통과


# --- 비율 계산 ---------------------------------------------------------------

def test_computes_exactly_ten_ratios(ratios):
    assert set(ratios) == set(EXPECTED_RATIOS)


@pytest.mark.parametrize("key", list(EXPECTED_RATIOS))
def test_ratio_values_match_hand_calculation(ratios, key):
    unit, current, prior = EXPECTED_RATIOS[key]
    result = ratios[key]
    assert result.status == "ok"
    assert result.unit == unit
    assert display_value(result) == Decimal(current)
    assert display_value(result, which="prior") == Decimal(prior)


def test_values_are_stored_unrounded(ratios):
    # 반올림은 화면에 그릴 때만 한다(docs/04 RATIO_RESULT). 원값은 정확한 비율이어야 한다.
    expected = Decimal(247684612) / Decimal(106411348)
    assert abs(ratios["current_ratio"].value - expected) < Decimal("1e-20")


def test_inputs_show_the_numbers_used_in_the_formula(ratios):
    inputs = ratios["current_ratio"].inputs
    assert inputs["numerator"]["account_key"] == "current_assets"
    assert inputs["numerator"]["amount"] == 247684612 * MILLION
    assert inputs["denominator"]["account_key"] == "current_liabilities"
    assert inputs["denominator"]["amount"] == 106411348 * MILLION


def test_roe_inputs_show_the_average_equity(ratios):
    denominator = ratios["roe"].inputs["denominator"]
    assert denominator["account_key"] == "total_equity"
    assert denominator["method"] == "average"
    assert denominator["begin"] == 402192070 * MILLION
    assert denominator["end"] == 436320337 * MILLION
    assert denominator["amount"] == Decimal(419256203500000)


# --- 별도재무제표 -------------------------------------------------------------

def test_separate_statements_give_separate_debt_ratio(samsung_ofs_items):
    # 요약재무정보의 별도 부채총계 104,571,968 / 자본총계 254,330,083 (백만원) → 41.12%
    separate = compute_ratios(extract_accounts(samsung_ofs_items))
    assert display_value(separate["debt_ratio"]) == Decimal("41.12")
