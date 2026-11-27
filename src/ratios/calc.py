"""합계 검사와 비율 계산.

규칙(PRD 2·3단계, DECISIONS.md C-03, C-14~C-16)
- 금액은 원 단위 정수, 비율은 반올림하지 않은 Decimal로 저장한다. 반올림은 display_value에서만 한다.
- 당기 합계 검사(자산 = 부채 + 자본)가 맞지 않으면 계산을 멈춘다.
- 계산할 수 없으면 숫자를 지어내지 않고 이유를 남긴다:
  account_missing(계정 없음), capital_impaired(완전자본잠식), prior_loss(전기 적자),
  nonpositive_denominator(분모가 0 이하).
- 전전기 값이 있으면 전기 비율도 계산한다.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from ratios.accounts import AccountValue

PERIODS = ("current", "prior", "prior2")
_PREVIOUS = {"current": "prior", "prior": "prior2"}
BALANCE_KEYS = ("total_assets", "total_liabilities", "total_equity")

PERCENT = "percent"
TIMES = "times"

ACCOUNT_MISSING = "account_missing"
CAPITAL_IMPAIRED = "capital_impaired"
PRIOR_LOSS = "prior_loss"
NONPOSITIVE_DENOMINATOR = "nonpositive_denominator"


class BalanceCheckError(ValueError):
    """자산총계 ≠ 부채총계 + 자본총계. 계정을 잘못 집었다는 신호다."""

    def __init__(self, period: str, message: str):
        self.period = period
        super().__init__(f"합계 검사 실패({period}): {message}")


@dataclass
class RatioResult:
    ratio_key: str
    unit: str  # "percent" | "times"
    status: str  # "ok" | "unavailable"
    value: Decimal | None = None  # percent도 100을 곱하기 전 비율
    prior_value: Decimal | None = None
    inputs: dict = field(default_factory=dict)
    reason: str | None = None
    missing: list[str] = field(default_factory=list)


class _Unavailable(Exception):
    def __init__(self, reason: str, missing: list[str] | None = None):
        self.reason = reason
        self.missing = missing or []


def _amount(accounts: dict[str, AccountValue], key: str, period: str) -> int | None:
    account = accounts.get(key)
    return None if account is None else getattr(account, period)


def check_balance(accounts: dict[str, AccountValue], period: str = "current") -> None:
    """자산총계가 부채총계와 자본총계의 합과 같은지 확인한다. 다르거나 확인할 수 없으면 BalanceCheckError."""
    if period not in PERIODS:
        raise ValueError(f"period는 {', '.join(PERIODS)} 중 하나여야 합니다.")
    assets, liabilities, equity = (_amount(accounts, key, period) for key in BALANCE_KEYS)
    if None in (assets, liabilities, equity):
        missing = [key for key, value in zip(BALANCE_KEYS, (assets, liabilities, equity)) if value is None]
        raise BalanceCheckError(period, f"검사할 계정이 없습니다({', '.join(missing)})")
    if assets != liabilities + equity:
        raise BalanceCheckError(period, f"자산총계 {assets} ≠ 부채총계 {liabilities} + 자본총계 {equity}")


# --- 비율 정의 -----------------------------------------------------------------

def _need(accounts, period, *keys) -> list[int]:
    values = [_amount(accounts, key, period) for key in keys]
    missing = [key for key, value in zip(keys, values) if value is None]
    if missing:
        raise _Unavailable(ACCOUNT_MISSING, missing)
    return values


def _simple(numerator_key, denominator_key, *, equity_denominator=False):
    """분자 ÷ 분모 (같은 시점)."""

    def compute(accounts, period):
        numerator, denominator = _need(accounts, period, numerator_key, denominator_key)
        if denominator <= 0:
            raise _Unavailable(CAPITAL_IMPAIRED if equity_denominator else NONPOSITIVE_DENOMINATOR)
        inputs = {
            "numerator": {"account_key": numerator_key, "amount": numerator},
            "denominator": {"account_key": denominator_key, "amount": denominator},
        }
        return Decimal(numerator) / Decimal(denominator), inputs

    return compute


def _over_average(numerator_key, denominator_key, *, equity_denominator=False):
    """분자 ÷ 평균 잔액((기초 + 기말) ÷ 2). 기초는 앞 기간의 기말 잔액이다."""

    def compute(accounts, period):
        numerator, end = _need(accounts, period, numerator_key, denominator_key)
        (begin,) = _need(accounts, _PREVIOUS[period], denominator_key)
        if equity_denominator and (begin <= 0 or end <= 0):
            raise _Unavailable(CAPITAL_IMPAIRED)
        average = (Decimal(begin) + Decimal(end)) / 2
        if average <= 0:
            raise _Unavailable(NONPOSITIVE_DENOMINATOR)
        inputs = {
            "numerator": {"account_key": numerator_key, "amount": numerator},
            "denominator": {
                "account_key": denominator_key, "method": "average",
                "begin": begin, "end": end, "amount": average,
            },
        }
        return Decimal(numerator) / average, inputs

    return compute


def _growth(key):
    """(당기 − 전기) ÷ 전기. 전기 값이 0 이하이면 증가율을 내지 않는다."""

    def compute(accounts, period):
        base_period = _PREVIOUS[period]
        (current,) = _need(accounts, period, key)
        (base,) = _need(accounts, base_period, key)
        if base <= 0:
            raise _Unavailable(PRIOR_LOSS)
        inputs = {
            "numerator": {"account_key": key, "method": "difference",
                          "current": current, "base": base, "amount": current - base},
            "denominator": {"account_key": key, "period": base_period, "amount": base},
        }
        return Decimal(current - base) / Decimal(base), inputs

    return compute


Compute = Callable[[dict[str, AccountValue], str], tuple[Decimal, dict]]

RATIO_DEFINITIONS: dict[str, tuple[str, Compute]] = {
    "current_ratio": (PERCENT, _simple("current_assets", "current_liabilities")),
    "debt_ratio": (PERCENT, _simple("total_liabilities", "total_equity", equity_denominator=True)),
    # 자기자본비율은 자본이 음수여도 그대로 보여 준다(C-15). 분모는 자산총계.
    "equity_ratio": (PERCENT, _simple("total_equity", "total_assets")),
    "operating_margin": (PERCENT, _simple("operating_income", "revenue")),
    "net_margin": (PERCENT, _simple("net_income", "revenue")),
    "roe": (PERCENT, _over_average("net_income", "total_equity", equity_denominator=True)),
    "roa": (PERCENT, _over_average("net_income", "total_assets")),
    "asset_turnover": (TIMES, _over_average("revenue", "total_assets")),
    "revenue_growth": (PERCENT, _growth("revenue")),
    "operating_income_growth": (PERCENT, _growth("operating_income")),
}
RATIO_KEYS = tuple(RATIO_DEFINITIONS)


def _compute_one(key: str, accounts: dict[str, AccountValue]) -> RatioResult:
    unit, compute = RATIO_DEFINITIONS[key]
    try:
        value, inputs = compute(accounts, "current")
    except _Unavailable as unavailable:
        return RatioResult(key, unit, "unavailable", reason=unavailable.reason, missing=unavailable.missing)
    try:
        prior_value, _ = compute(accounts, "prior")
    except _Unavailable:
        prior_value = None
    return RatioResult(key, unit, "ok", value=value, prior_value=prior_value, inputs=inputs)


def compute_ratios(accounts: dict[str, AccountValue]) -> dict[str, RatioResult]:
    """비율 10개를 계산한다. 당기 합계 검사가 맞지 않으면 BalanceCheckError로 멈춘다.

    합계 검사에 필요한 계정 중 하나라도 없으면 검사를 건너뛰고, 그 계정을 쓰는 비율만 계산 불가가 된다.
    """
    if all(_amount(accounts, key, "current") is not None for key in BALANCE_KEYS):
        check_balance(accounts, "current")
    return {key: _compute_one(key, accounts) for key in RATIO_KEYS}


def display_value(result: RatioResult, which: str = "current") -> Decimal | None:
    """화면 표시용 값. percent는 100을 곱해 소수 둘째 자리, times는 소수 셋째 자리(ROUND_HALF_UP)."""
    if which not in ("current", "prior"):
        raise ValueError('which는 "current" 또는 "prior"여야 합니다.')
    value = result.value if which == "current" else result.prior_value
    if value is None:
        return None
    if result.unit == PERCENT:
        return (value * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return value.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
