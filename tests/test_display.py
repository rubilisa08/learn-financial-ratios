"""구현 4단계 기대값 테스트: 화면 표시 규칙.

- 표시 단위 추정(DECISIONS.md D-17): 비율용 계정 금액이 모두 나누어떨어지는 가장 큰 단위
- 계정 이름: 원문 이름 뒤에 교재 이름(D-10, docs/05 1절)
- 산식 풀이와 사실 문장(PRD 3단계, C-16, API_SPEC 2절)

기대 문장은 docs/05와 API_SPEC.md의 예를 그대로 옮겼다.
"""

from __future__ import annotations

import pytest

from ratios.accounts import extract_accounts
from ratios.calc import compute_ratios
from ratios.display import (
    account_label,
    build_cards,
    format_amount,
    infer_display_unit,
)

CONTEXT = {"corp_name": "삼성전자", "bsns_year": "2025", "report_name": "사업보고서", "fs_div_name": "연결"}


@pytest.fixture(scope="module")
def samsung(samsung_cfs_items):
    accounts = extract_accounts(samsung_cfs_items)
    unit = infer_display_unit(accounts)
    cards = {c["ratio_key"]: c for c in build_cards(compute_ratios(accounts), unit, CONTEXT)}
    return accounts, unit, cards


def _item(sj_div, account_id, name, cur, prior, prior2):
    return {"sj_div": sj_div, "account_id": account_id, "account_nm": name,
            "thstrm_amount": str(cur), "frmtrm_amount": str(prior), "bfefrmtrm_amount": str(prior2)}


def _accounts_with(scale_amount):
    base = [
        ("BS", "ifrs-full_CurrentAssets", "유동자산", 300, 250, 200),
        ("BS", "ifrs-full_Assets", "자산총계", 1000, 900, 800),
        ("BS", "ifrs-full_CurrentLiabilities", "유동부채", 150, 125, 100),
        ("BS", "ifrs-full_Liabilities", "부채총계", 400, 400, 400),
        ("BS", "ifrs-full_Equity", "자본총계", 600, 500, 400),
        ("IS", "ifrs-full_Revenue", "매출액", 2000, 1600, 1000),
        ("IS", "dart_OperatingIncomeLoss", "영업이익", 300, 200, 100),
        ("IS", "ifrs-full_ProfitLoss", "당기순이익", 220, 150, 80),
    ]
    items = [_item(s, a, n, *(scale_amount(v) for v in values)) for s, a, n, *values in base]
    return extract_accounts(items)


# --- 표시 단위 -----------------------------------------------------------------

def test_samsung_display_unit_is_million_won(samsung):
    _, unit, _ = samsung
    assert unit.name == "백만원"
    assert unit.divisor == 1_000_000


def test_display_unit_falls_back_to_thousand_won():
    accounts = _accounts_with(lambda v: v * 1_000_000 + 1_000)  # 천원까지만 나누어떨어진다
    assert infer_display_unit(accounts).name == "천원"


def test_display_unit_falls_back_to_won():
    accounts = _accounts_with(lambda v: v * 1_000_000 + 7)  # 원 단위 끝자리가 있다
    assert infer_display_unit(accounts).name == "원"


def test_display_unit_without_amounts_is_won():
    assert infer_display_unit({}).name == "원"


def test_format_amount_is_exact_with_thousands_separator(samsung):
    _, unit, _ = samsung
    assert format_amount(566942110000000, unit) == "566,942,110"
    assert format_amount(-13478040000000, unit) == "-13,478,040"


# --- 계정 이름 -----------------------------------------------------------------

def test_account_labels_show_source_name_then_textbook_name(samsung):
    accounts, _, _ = samsung
    assert account_label(accounts["total_equity"]) == "자본총계(자기자본)"
    assert account_label(accounts["total_liabilities"]) == "부채총계(타인자본)"
    assert account_label(accounts["net_income"]) == "당기순이익(순이익)"
    assert account_label(accounts["revenue"]) == "매출액"  # 원문과 교재 이름이 같으면 괄호 없음
    assert account_label(accounts["current_assets"]) == "유동자산"


# --- 카드 -----------------------------------------------------------------------

def test_roe_card_matches_api_spec_example(samsung):
    _, _, cards = samsung
    roe = cards["roe"]
    assert roe["name"] == "ROE (자기자본이익률)"
    assert roe["group"] == "수익성"
    assert roe["formula_text"] == "당기순이익 ÷ 평균 자본총계 × 100"
    assert roe["value"]["display"] == "10.78%"
    assert roe["prior_value"]["display"] == "9.00%"
    assert roe["substitution"] == "45,206,805 ÷ ((402,192,070 + 436,320,337) ÷ 2) × 100 = 10.78%"
    assert roe["fact_sentence"] == "2025년 ROE는 10.78%로 전기 9.00%보다 1.78%p 높다(삼성전자 2025 사업보고서, 연결)."
    assert roe["unavailable"] is None


def test_balance_sheet_ratio_sentence_uses_year_end(samsung):
    _, _, cards = samsung
    assert cards["current_ratio"]["fact_sentence"] == (
        "2025년 말 유동비율은 232.76%로 전기 말 243.30%보다 10.54%p 낮다(삼성전자 2025 사업보고서, 연결)."
    )
    assert cards["current_ratio"]["substitution"] == "247,684,612 ÷ 106,411,348 × 100 = 232.76%"


def test_growth_sentence_says_increase(samsung):
    _, _, cards = samsung
    card = cards["operating_income_growth"]
    assert card["fact_sentence"] == "2025년 영업이익은 전기보다 33.23% 늘었다(삼성전자 2025 사업보고서, 연결)."
    assert card["substitution"] == "(43,601,051 − 32,725,961) ÷ 32,725,961 × 100 = 33.23%"


def test_times_unit_card(samsung):
    _, _, cards = samsung
    card = cards["asset_turnover"]
    assert card["value"]["display"] == "0.617회"
    assert card["substitution"] == "333,605,938 ÷ ((514,531,948 + 566,942,110) ÷ 2) = 0.617회"
    assert card["fact_sentence"] == "2025년 총자산회전율은 0.617회로 전기 0.620회보다 0.003회 낮다(삼성전자 2025 사업보고서, 연결)."


def test_raw_values_are_strings_not_rounded(samsung):
    _, _, cards = samsung
    raw = cards["current_ratio"]["value"]["raw"]
    assert isinstance(raw, str)
    assert raw.startswith("2.32761")


def test_ten_cards_in_prd_order(samsung):
    _, _, cards = samsung
    assert list(cards) == [
        "current_ratio", "debt_ratio", "equity_ratio", "operating_margin", "net_margin",
        "roe", "roa", "asset_turnover", "revenue_growth", "operating_income_growth",
    ]


def test_unavailable_card_has_message_and_no_values():
    items = [
        _item("BS", "ifrs-full_CurrentAssets", "유동자산", 300, 250, 200),
        _item("BS", "ifrs-full_Assets", "자산총계", 1000, 900, 800),
        _item("BS", "ifrs-full_Liabilities", "부채총계", 400, 400, 400),
        _item("BS", "ifrs-full_Equity", "자본총계", 600, 500, 400),
    ]
    accounts = extract_accounts(items)
    cards = {c["ratio_key"]: c for c in build_cards(compute_ratios(accounts), infer_display_unit(accounts), CONTEXT)}
    card = cards["current_ratio"]
    assert card["status"] == "unavailable"
    assert card["unavailable"] == {"reason": "account_missing", "message": "계산 불가(유동부채 계정 없음)"}
    for key in ("value", "prior_value", "substitution", "fact_sentence"):
        assert card[key] is None
