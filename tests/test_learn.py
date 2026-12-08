"""학습 카드 "자세히 알아보기"(C-74) 테스트.

기대값은 아래 가상 계정 숫자로 손으로 계산했다(백만원 단위, 원으로는 × 1,000,000).
- 부채 200 → 250(+25%), 자본 100 → 100(0%): 부채비율 200% → 250%, 50%p 상승
- 유동자산 120 → 150(+25%), 유동부채 100 → 150(+50%): 유동비율 120% → 100%
- 순이익 10, 평균 자본 (100 + 100) ÷ 2 = 100: ROE 10%. 전기 순이익 8, 전기 평균 자본 (80 + 100) ÷ 2 = 90 → 8.89%
- 매출 400 → 500(+25%): 증가율 25%, 전기를 100원으로 보면 당기 125원
"""

from __future__ import annotations

from ratios.accounts import AccountValue
from ratios.calc import compute_ratios
from ratios.display import DisplayUnit
from ratios.learn import NEXT, learn_detail

M = 1_000_000
UNIT = DisplayUnit("백만원", M)


def _acc(key, current, prior, prior2):
    return AccountValue(key, "BS", key, key, "id", current * M, prior * M, prior2 * M)


ACCOUNTS = {
    "current_assets": _acc("current_assets", 150, 120, 100),
    "current_liabilities": _acc("current_liabilities", 150, 100, 90),
    "total_liabilities": _acc("total_liabilities", 250, 200, 150),
    "total_equity": _acc("total_equity", 100, 100, 80),
    "total_assets": _acc("total_assets", 350, 300, 230),
    "revenue": _acc("revenue", 500, 400, 380),
    "operating_income": _acc("operating_income", 50, 30, 30),
    "net_income": _acc("net_income", 10, 8, 6),
}
RESULTS = compute_ratios(ACCOUNTS)
NAMES = {}


def detail(key):
    return learn_detail(key, RESULTS[key], ACCOUNTS, UNIT, NAMES)


def test_debt_ratio_plain_parts_and_bars():
    d = detail("debt_ratio")
    assert d["plain"] == "자본총계 100원당 부채총계가 250원이라는 뜻입니다(250.00%)."
    assert d["parts"]["numerator"]["display"] == "250" and d["parts"]["denominator"]["display"] == "100"
    assert d["parts"]["bars"]["widths"] == ["100.0", "40.0"]
    assert d["meaning"]  # 용어 사전의 입문 정의
    assert d["cautions"] and d["next"][0]["ratio_key"] == "equity_ratio"


def test_change_split_when_amount_and_ratio_move_together():
    c = detail("debt_ratio")["change"]
    assert c["headline"] == "부채비율은 전기 200.00%에서 250.00%로 50.00%p 높아졌습니다."
    assert [s["change"] for s in c["steps"]] == ["+25.00%", "0.00%"]  # 자본은 그대로
    assert c["steps"][1]["direction"] == "flat"
    assert c["point"].startswith("분자인 부채총계의 변화율(+25.00%)이 분모인 자본총계의 변화율(0.00%)보다 커서")


def test_ratio_down_while_amount_up_is_explained():
    c = detail("current_ratio")["change"]
    assert c["headline"] == "유동비율은 전기 120.00%에서 100.00%로 20.00%p 낮아졌습니다."
    assert [s["change"] for s in c["steps"]] == ["+25.00%", "+50.00%"]
    assert c["point"].startswith("분자인 유동자산의 변화율(+25.00%)이 분모인 유동부채의 변화율(+50.00%)보다 작아서")
    assert "유동자산은 늘었지만 비율은 낮아졌습니다" in c["point"]


def test_average_denominator_uses_prior_average():
    d = detail("roe")
    assert d["parts"]["denominator"]["name"] == "평균 자본총계"
    assert d["parts"]["denominator"]["display"] == "100"
    assert d["plain"] == "평균 자본총계 100원당 당기순이익이 10원이라는 뜻입니다(10.00%)."
    steps = d["change"]["steps"]
    assert steps[1]["before"] == "9,000만원" and steps[1]["after"] == "1억원"  # (80+100)/2, (100+100)/2 백만원
    assert steps[0]["change"] == "+25.00%" and steps[1]["change"] == "+11.11%"


def test_growth_plain_and_bars():
    d = detail("revenue_growth")
    assert d["plain"] == "전기 매출액을 100원으로 보면 당기 매출액은 125.00원이라는 뜻입니다(25.00%)."
    assert d["parts"]["bars"]["labels"] == ["당기 매출액", "전기 매출액"]
    assert d["parts"]["bars"]["widths"] == ["100.0", "80.0"]
    assert d["change"]["steps"] == []


def test_small_value_keeps_one_decimal():
    accounts = dict(ACCOUNTS, net_income=_acc("net_income", 3, 8, 6))  # ROE 3 ÷ 100 = 3%
    result = compute_ratios(accounts)["roe"]
    assert learn_detail("roe", result, accounts, UNIT, NAMES)["plain"] == "평균 자본총계 100원당 당기순이익이 3.0원이라는 뜻입니다(3.00%)."


def test_no_judgment_words():
    banned = ("좋", "나쁘", "양호", "위험", "우수", "건전")
    for key in NEXT:
        text = str(detail(key))
        assert not any(word in text for word in banned), key


def test_unavailable_keeps_only_text():
    accounts = {k: v for k, v in ACCOUNTS.items() if k != "current_liabilities"}
    result = compute_ratios(accounts)["current_ratio"]
    d = learn_detail("current_ratio", result, accounts, UNIT, NAMES)
    assert d["plain"] is None and d["parts"] is None and d["change"] is None
    assert d["meaning"] and d["cautions"]
