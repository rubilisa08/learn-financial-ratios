"""구현 3단계 기대값 테스트: 계산 불가, 합계 검사 실패, 계정 찾기 규칙.

작은 가짜 재무제표로 PRD 2단계의 수용 조건과 원칙 4("모르는 것은 모른다고 표시한다")를 확인한다.
숫자는 손으로 검산하기 쉽게 골랐다. 기대값은 사람이 검토한 뒤 고정하며, 구현은 고치지 않는다.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from ratios.accounts import extract_accounts
from ratios.calc import BalanceCheckError, check_balance, compute_ratios, display_value

NOT_STANDARD = "-표준계정코드 미사용-"

# (sj_div, account_id, account_nm, 당기, 전기, 전전기) — 자산 = 부채 + 자본이 세 해 모두 맞는다.
BASE_ROWS = [
    ("BS", "ifrs-full_CurrentAssets", "유동자산", 300, 250, 200),
    ("BS", "ifrs-full_Assets", "자산총계", 1000, 900, 800),
    ("BS", "ifrs-full_CurrentLiabilities", "유동부채", 150, 125, 100),
    ("BS", "ifrs-full_Liabilities", "부채총계", 400, 400, 400),
    ("BS", "ifrs-full_Equity", "자본총계", 600, 500, 400),
    ("IS", "ifrs-full_Revenue", "매출액", 2000, 1600, 1000),
    ("IS", "dart_OperatingIncomeLoss", "영업이익", 300, 200, 100),
    ("IS", "ifrs-full_ProfitLoss", "당기순이익", 220, 150, 80),
]


def amount(value) -> str:
    return "" if value is None else str(value)


def make_items(rows=BASE_ROWS, *, drop=(), replace=None) -> list[dict]:
    """DART 응답 형식의 항목 목록을 만든다. drop: 뺄 계정 이름, replace: {계정 이름: 새 행}."""
    replace = replace or {}
    items = []
    for row in rows:
        name = row[2]
        if name in drop:
            continue
        sj_div, account_id, account_nm, cur, prior, prior2 = replace.get(name, row)
        items.append({
            "sj_div": sj_div, "account_id": account_id, "account_nm": account_nm,
            "thstrm_amount": amount(cur), "frmtrm_amount": amount(prior), "bfefrmtrm_amount": amount(prior2),
            "currency": "KRW",
        })
    return items


def ratios_for(items):
    return compute_ratios(extract_accounts(items))


# --- 기준 데이터가 손 계산과 맞는지 ------------------------------------------------

def test_base_fixture_ratios_are_hand_checkable():
    r = ratios_for(make_items())
    assert display_value(r["current_ratio"]) == Decimal("200.00")      # 300 / 150
    assert display_value(r["debt_ratio"]) == Decimal("66.67")          # 400 / 600
    assert display_value(r["roe"]) == Decimal("40.00")                 # 220 / ((600 + 500) / 2)
    assert display_value(r["asset_turnover"]) == Decimal("2.105")      # 2000 / ((1000 + 900) / 2)
    assert display_value(r["operating_income_growth"]) == Decimal("50.00")  # (300 - 200) / 200
    assert display_value(r["roe"], which="prior") == Decimal("33.33")  # 150 / ((500 + 400) / 2)


# --- 계산 불가 ----------------------------------------------------------------

def test_missing_account_makes_only_dependent_ratios_unavailable():
    r = ratios_for(make_items(drop={"유동부채"}))
    assert r["current_ratio"].status == "unavailable"
    assert r["current_ratio"].reason == "account_missing"
    assert r["current_ratio"].missing == ["current_liabilities"]
    assert r["current_ratio"].value is None
    assert r["debt_ratio"].status == "ok"  # 나머지는 계속 계산한다


def test_nonpositive_equity_makes_debt_ratio_and_roe_unavailable():
    # 자본총계 0 이하는 완전자본잠식. 자산 = 부채 + 자본이 맞도록 부채도 조정한다.
    items = make_items(replace={
        "자본총계": ("BS", "ifrs-full_Equity", "자본총계", -100, 500, 400),
        "부채총계": ("BS", "ifrs-full_Liabilities", "부채총계", 1100, 400, 400),
    })
    r = ratios_for(items)
    for key in ("debt_ratio", "roe"):
        assert r[key].status == "unavailable"
        assert r[key].reason == "capital_impaired"
        assert r[key].value is None
    assert r["equity_ratio"].status == "ok"  # -100 / 1000 은 그대로 보여 준다
    assert display_value(r["equity_ratio"]) == Decimal("-10.00")


def test_nonpositive_beginning_equity_makes_roe_unavailable():
    items = make_items(replace={
        "자본총계": ("BS", "ifrs-full_Equity", "자본총계", 600, 0, 400),
        "부채총계": ("BS", "ifrs-full_Liabilities", "부채총계", 400, 900, 400),
    })
    r = ratios_for(items)
    assert r["roe"].status == "unavailable"
    assert r["roe"].reason == "capital_impaired"


def test_prior_operating_loss_makes_growth_unavailable():
    items = make_items(replace={
        "영업이익": ("IS", "dart_OperatingIncomeLoss", "영업이익", 300, -50, 100),
    })
    r = ratios_for(items)
    assert r["operating_income_growth"].status == "unavailable"
    assert r["operating_income_growth"].reason == "prior_loss"
    assert r["revenue_growth"].status == "ok"


def test_nonpositive_denominator_is_unavailable_not_infinite():
    items = make_items(replace={"매출액": ("IS", "ifrs-full_Revenue", "매출액", 0, 1600, 1000)})
    r = ratios_for(items)
    for key in ("operating_margin", "net_margin"):
        assert r[key].status == "unavailable"
        assert r[key].reason == "nonpositive_denominator"


def test_missing_prior2_leaves_average_based_prior_values_empty():
    rows = [(*row[:5], None) for row in BASE_ROWS]  # 전전기 값이 없는 응답
    r = ratios_for(make_items(rows))
    assert r["roe"].status == "ok"
    assert r["roe"].prior_value is None
    assert display_value(r["roe"], which="prior") is None
    assert r["current_ratio"].prior_value is not None  # 평균이 필요 없는 비율의 전기 값은 있다


# --- 합계 검사 ----------------------------------------------------------------

def test_balance_mismatch_stops_calculation():
    items = make_items(replace={"자산총계": ("BS", "ifrs-full_Assets", "자산총계", 1001, 900, 800)})
    accounts = extract_accounts(items)
    with pytest.raises(BalanceCheckError):
        check_balance(accounts, "current")
    with pytest.raises(BalanceCheckError):
        compute_ratios(accounts)


# --- 계정 찾기 규칙 -------------------------------------------------------------

def test_falls_back_to_name_after_removing_note_numbers_and_spaces():
    items = make_items(replace={"매출액": ("IS", NOT_STANDARD, "매출액 (주30)", 2000, 1600, 1000)})
    acc = extract_accounts(items)["revenue"]
    assert acc.matched_by == "name"
    assert acc.account_nm == "매출액 (주30)"  # 원문 이름은 고치지 않고 보관한다
    assert acc.current == 2000


def test_uses_comprehensive_income_statement_when_no_income_statement():
    rows = [("CIS" if row[0] == "IS" else row[0], *row[1:]) for row in BASE_ROWS]
    accounts = extract_accounts(make_items(rows))
    for key in ("revenue", "operating_income", "net_income"):
        assert accounts[key].sj_div == "CIS"


def test_ignores_same_name_in_cash_flow_and_equity_statements():
    decoys = [
        ("CF", "ifrs-full_ProfitLoss", "당기순이익", 999, 999, 999),
        ("SCE", "ifrs-full_ProfitLoss", "당기순이익", 888, 888, 888),
    ]
    accounts = extract_accounts(make_items(decoys + BASE_ROWS))
    assert accounts["net_income"].sj_div == "IS"
    assert accounts["net_income"].current == 220


def test_parses_negative_amounts_and_treats_empty_as_missing():
    items = make_items(replace={
        "영업이익": ("IS", "dart_OperatingIncomeLoss", "영업이익", -300, None, 100),
    })
    acc = extract_accounts(items)["operating_income"]
    assert acc.current == -300
    assert acc.prior is None
