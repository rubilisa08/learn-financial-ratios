"""분석 모드 재무지표: 연도별 시계열 계산과 예외 표시 (브리프 4·7절, docs/07 6절).

표준 산식 (모두 연간, 원 단위 정수로 계산하고 비율은 반올림하지 않은 Decimal로 둔다)
- 성장률: (당해 − 전년) ÷ 전년. 매출액은 전년이 0 이하이면 산출 불가.
  영업이익·당기순이익은 부호가 바뀌면 숫자 대신 적자전환·흑자전환·적자지속으로 표시한다.
- 영업이익률 = 영업이익 ÷ 매출액,  순이익률 = 당기순이익 ÷ 매출액
- ROE = 당기순이익 ÷ 평균 자본총계,  ROA = 당기순이익 ÷ 평균 자산총계
  평균 = (전년 말 + 당해 말) ÷ 2. 기초(전년 말) 자료가 없는 해는 산출하지 않는다.
  ROE는 기초나 기말 자본이 0 이하이면 "산출 불가(자본잠식)".
- 부채비율 = 부채총계 ÷ 자본총계(0 이하면 자본잠식), 유동비율 = 유동자산 ÷ 유동부채,
  자기자본비율 = 자본총계 ÷ 자산총계(자본이 음수여도 계산)
- 총차입금 = 단기차입금 + 유동성장기부채 + 유동성사채 + 사채 + 장기차입금 (찾은 항목만, 리스부채 제외)
- 자본적 지출(CAPEX) = |유형자산의 취득| + |무형자산의 취득| (무형자산 항목이 없으면 유형자산만)
- FCF = 영업활동현금흐름 − CAPEX
- 이익과 현금의 차이 = 영업활동현금흐름 − 영업이익

NaN이나 Infinity는 만들지 않는다. 계산할 수 없으면 value를 None으로 두고 status에 이유를 남긴다.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from ratios.timeseries import Series

WON = "won"
PERCENT = "percent"
TIMES = "times"

OK = "ok"
NOT_DISCLOSED = "not_disclosed"
NO_BASE_YEAR = "no_base_year"
CAPITAL_IMPAIRED = "capital_impaired"
NONPOSITIVE_DENOMINATOR = "nonpositive_denominator"
TURNED_LOSS = "turned_loss"
TURNED_PROFIT = "turned_profit"
LOSS_CONTINUED = "loss_continued"
CHECK_NEEDED = "check_needed"
NOT_APPLICABLE = "not_applicable"  # 이 업종의 재무제표 구조에는 맞지 않는 지표(C-53)

STATUS_LABELS = {
    OK: None,
    NOT_DISCLOSED: "공시 미제공",
    NO_BASE_YEAR: "산출 불가(기초 자료 없음)",
    CAPITAL_IMPAIRED: "산출 불가(자본잠식)",
    NONPOSITIVE_DENOMINATOR: "산출 불가(분모 0 이하)",
    TURNED_LOSS: "적자전환",
    TURNED_PROFIT: "흑자전환",
    LOSS_CONTINUED: "적자지속",
    CHECK_NEEDED: "확인 필요(합계 불일치)",
    NOT_APPLICABLE: "해당 없음(금융업)",
}

BORROWING_KEYS = ("short_term_borrowings", "current_portion_long_term_borrowings", "current_bonds",
                  "bonds", "long_term_borrowings")
CAPEX_KEYS = ("capex_ppe", "capex_intangible")
BALANCE_SHEET_KEYS = {"current_assets", "total_assets", "current_liabilities", "total_liabilities",
                      "total_equity", "cash_and_equivalents", *BORROWING_KEYS}


@dataclass
class MetricValue:
    metric_key: str
    year: int
    unit: str
    status: str
    value: Decimal | int | None = None  # percent·times는 반올림 전 비율(100을 곱하기 전), won은 원
    inputs: dict = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)

    @property
    def label(self) -> str | None:
        return STATUS_LABELS[self.status]


@dataclass(frozen=True)
class MetricDefinition:
    key: str
    name: str
    group: str  # "실적" | "성장성" | "수익성" | "안정성" | "현금흐름"
    unit: str
    formula: str
    basis: str  # 기간 기준


class _Stop(Exception):
    def __init__(self, status: str, missing: list[str] | None = None):
        self.status = status
        self.missing = missing or []


def _need(series: Series, year: int, *keys: str) -> list[int]:
    if any(key in BALANCE_SHEET_KEYS for key in keys) and year in series.balance_failures:
        raise _Stop(CHECK_NEEDED)
    values = [series.amount(year, key) for key in keys]
    missing = [key for key, value in zip(keys, values) if value is None]
    if missing:
        raise _Stop(NOT_DISCLOSED, missing)
    return values


def _base_year(series: Series, year: int) -> int:
    if year - 1 not in series.years:
        raise _Stop(NO_BASE_YEAR)
    return year - 1


# --- 지표 계산 함수 -------------------------------------------------------------------

def _amount(key):
    def compute(series, year):
        (value,) = _need(series, year, key)
        return value, {key: value}
    return compute


def _ratio(numerator, denominator, *, equity_denominator=False):
    def compute(series, year):
        num, den = _need(series, year, numerator, denominator)
        if den <= 0:
            raise _Stop(CAPITAL_IMPAIRED if equity_denominator else NONPOSITIVE_DENOMINATOR)
        return Decimal(num) / Decimal(den), {numerator: num, denominator: den}
    return compute


def _over_average(numerator, denominator, *, equity_denominator=False):
    def compute(series, year):
        num, end = _need(series, year, numerator, denominator)
        (begin,) = _need(series, _base_year(series, year), denominator)
        if equity_denominator and (begin <= 0 or end <= 0):
            raise _Stop(CAPITAL_IMPAIRED)
        average = (Decimal(begin) + Decimal(end)) / 2
        if average <= 0:
            raise _Stop(NONPOSITIVE_DENOMINATOR)
        return Decimal(num) / average, {numerator: num, f"{denominator}_begin": begin,
                                        f"{denominator}_end": end, f"{denominator}_average": average}
    return compute


def _growth(key, *, profit):
    def compute(series, year):
        base_year = _base_year(series, year)
        (current,) = _need(series, year, key)
        (base,) = _need(series, base_year, key)
        inputs = {"current": current, "base": base, "base_year": base_year}
        if profit:
            if base > 0 and current <= 0:
                raise _Stop(TURNED_LOSS)
            if base <= 0 and current > 0:
                raise _Stop(TURNED_PROFIT)
            if base <= 0:
                raise _Stop(LOSS_CONTINUED)
        elif base <= 0:
            raise _Stop(NONPOSITIVE_DENOMINATOR)
        return Decimal(current - base) / Decimal(base), inputs
    return compute


def _sum_found(keys, *, required=()):
    """찾은 항목만 더한다. required가 없으면 지표를 만들지 않는다. 어느 것도 없으면 공시 미제공."""
    def compute(series, year):
        if year in series.balance_failures and any(k in BALANCE_SHEET_KEYS for k in keys):
            raise _Stop(CHECK_NEEDED)
        found = {k: abs(series.amount(year, k)) if k in CAPEX_KEYS else series.amount(year, k) for k in keys
                 if series.amount(year, k) is not None}
        if not found or any(k not in found for k in required):
            raise _Stop(NOT_DISCLOSED, [k for k in (required or keys) if k not in found])
        return sum(found.values()), dict(found)
    return compute


def _capex_total(series, year):
    value, components = _sum_found(CAPEX_KEYS, required=("capex_ppe",))(series, year)
    return value, components


def _fcf(series, year):
    (ocf,) = _need(series, year, "operating_cash_flow")
    capex, components = _capex_total(series, year)
    return ocf - capex, {"operating_cash_flow": ocf, "capex": capex, **components}


def _cash_gap(series, year):
    ocf, oi = _need(series, year, "operating_cash_flow", "operating_income")
    return ocf - oi, {"operating_cash_flow": ocf, "operating_income": oi}


Compute = Callable[[Series, int], tuple[Decimal | int, dict]]

METRICS: dict[str, tuple[MetricDefinition, Compute]] = {}


def _define(key, name, group, unit, formula, basis, compute):
    METRICS[key] = (MetricDefinition(key, name, group, unit, formula, basis), compute)


_define("revenue", "매출액", "실적", WON, "손익계산서 매출액", "연간", _amount("revenue"))
_define("operating_income", "영업이익", "실적", WON, "손익계산서 영업이익", "연간", _amount("operating_income"))
_define("net_income", "당기순이익", "실적", WON, "손익계산서 당기순이익(비지배지분 포함)", "연간", _amount("net_income"))
_define("revenue_growth", "매출액 성장률", "성장성", PERCENT, "(당해 매출액 − 전년 매출액) ÷ 전년 매출액 × 100",
        "연간, 전년 대비", _growth("revenue", profit=False))
_define("operating_income_growth", "영업이익 성장률", "성장성", PERCENT,
        "(당해 영업이익 − 전년 영업이익) ÷ 전년 영업이익 × 100", "연간, 전년 대비. 부호가 바뀌면 적자전환·흑자전환",
        _growth("operating_income", profit=True))
_define("net_income_growth", "당기순이익 성장률", "성장성", PERCENT,
        "(당해 당기순이익 − 전년 당기순이익) ÷ 전년 당기순이익 × 100", "연간, 전년 대비. 부호가 바뀌면 적자전환·흑자전환",
        _growth("net_income", profit=True))
_define("operating_margin", "영업이익률", "수익성", PERCENT, "영업이익 ÷ 매출액 × 100", "연간",
        _ratio("operating_income", "revenue"))
_define("net_margin", "순이익률", "수익성", PERCENT, "당기순이익 ÷ 매출액 × 100", "연간",
        _ratio("net_income", "revenue"))
_define("roe", "ROE (자기자본이익률)", "수익성", PERCENT, "당기순이익 ÷ 평균 자본총계 × 100",
        "평균 자기자본 기준: (전년 말 + 당해 말) ÷ 2", _over_average("net_income", "total_equity", equity_denominator=True))
_define("roa", "ROA (총자산이익률)", "수익성", PERCENT, "당기순이익 ÷ 평균 자산총계 × 100",
        "평균 총자산 기준: (전년 말 + 당해 말) ÷ 2", _over_average("net_income", "total_assets"))
_define("debt_ratio", "부채비율", "안정성", PERCENT, "부채총계 ÷ 자본총계 × 100", "연말 잔액",
        _ratio("total_liabilities", "total_equity", equity_denominator=True))
_define("current_ratio", "유동비율", "안정성", PERCENT, "유동자산 ÷ 유동부채 × 100", "연말 잔액",
        _ratio("current_assets", "current_liabilities"))
_define("equity_ratio", "자기자본비율", "안정성", PERCENT, "자본총계 ÷ 자산총계 × 100", "연말 잔액",
        _ratio("total_equity", "total_assets"))
_define("total_borrowings", "총차입금", "안정성", WON,
        "단기차입금 + 유동성장기부채 + 유동성사채 + 사채 + 장기차입금", "연말 잔액. 리스부채 제외, 공시된 항목만 합산",
        _sum_found(BORROWING_KEYS))
_define("cash_and_equivalents", "현금및현금성자산", "안정성", WON, "재무상태표 현금및현금성자산", "연말 잔액",
        _amount("cash_and_equivalents"))
_define("operating_cash_flow", "영업활동현금흐름", "현금흐름", WON, "현금흐름표 영업활동현금흐름", "연간",
        _amount("operating_cash_flow"))
_define("investing_cash_flow", "투자활동현금흐름", "현금흐름", WON, "현금흐름표 투자활동현금흐름", "연간",
        _amount("investing_cash_flow"))
_define("financing_cash_flow", "재무활동현금흐름", "현금흐름", WON, "현금흐름표 재무활동현금흐름", "연간",
        _amount("financing_cash_flow"))
_define("capex", "자본적 지출(CAPEX)", "현금흐름", WON, "유형자산의 취득 + 무형자산의 취득", "연간, 취득액의 절댓값",
        _capex_total)
_define("fcf", "잉여현금흐름(FCF)", "현금흐름", WON, "영업활동현금흐름 − 자본적 지출", "연간", _fcf)
_define("cash_gap", "영업활동현금흐름 − 영업이익", "현금흐름", WON, "영업활동현금흐름 − 영업이익", "연간", _cash_gap)

METRIC_KEYS = tuple(METRICS)


def compute_metric(series: Series, key: str, year: int) -> MetricValue:
    definition, compute = METRICS[key]
    try:
        value, inputs = compute(series, year)
    except _Stop as stop:
        return MetricValue(key, year, definition.unit, stop.status, missing=stop.missing)
    return MetricValue(key, year, definition.unit, OK, value, inputs)


def compute_metrics(series: Series) -> dict[str, dict[int, MetricValue]]:
    """모든 지표 × 시계열의 모든 연도."""
    return {key: {year: compute_metric(series, key, year) for year in series.years} for key in METRIC_KEYS}


# --- 업종 구분 (PRD 6-5, C-53) -------------------------------------------------------

FINANCIAL_INDUSTRY_PREFIXES = ("64", "65", "66")  # 한국표준산업분류: 금융업, 보험 및 연금업, 금융·보험 관련 서비스업
# 금융업 재무제표에 계정이 없어 계산할 수 없을 때 "공시 미제공" 대신 "해당 없음"으로 쓰는 지표와 이유
FINANCIAL_NA_REASONS = {
    "revenue": "손익계산서에 '매출액' 항목이 없다",
    "revenue_growth": "매출액이 없어 계산하지 않는다",
    "operating_margin": "매출액으로 나누는 지표라 계산하지 않는다",
    "net_margin": "매출액으로 나누는 지표라 계산하지 않는다",
    "current_ratio": "재무상태표가 유동·비유동으로 나뉘지 않는다",
}


def is_financial(series: Series, induty_code: str | None) -> bool:
    """금융업 재무제표인지. 재무상태표에 유동자산·유동부채 구분이 한 해도 없어야 하고,
    업종코드를 알면 금융·보험업(64~66)이어야 한다. 비금융 지주회사도 64로 시작하는 코드를 쓰므로 코드만으로 정하지 않는다."""
    no_current = all(series.amount(y, k) is None for y in series.years for k in ("current_assets", "current_liabilities"))
    if not no_current:
        return False
    return not induty_code or str(induty_code).startswith(FINANCIAL_INDUSTRY_PREFIXES)


def apply_financial(metrics: dict[str, dict[int, MetricValue]]) -> dict[str, dict[int, MetricValue]]:
    """금융업: 계정이 없어 "공시 미제공"이 된 지표 가운데 구조상 맞지 않는 것을 "해당 없음"으로 바꾼다. 값이 있는 지표는 그대로 둔다."""
    for key in FINANCIAL_NA_REASONS:
        for value in metrics[key].values():
            if value.status == NOT_DISCLOSED:
                value.status = NOT_APPLICABLE
    return metrics


# --- 전년 대비 변화 ------------------------------------------------------------------

@dataclass(frozen=True)
class Change:
    base_year: int
    status: str  # "ok" | "unavailable"
    absolute: Decimal | int | None = None  # won: 증감액(원), 비율: 반올림 전 차이
    percent: Decimal | None = None  # won 지표의 증감률(반올림 전 비율). 전년이 0 이하이면 None
    points: Decimal | None = None  # percent 지표: 표시값(소수 둘째 자리)끼리 뺀 %p (C-16)


def _display_percent(value: Decimal) -> Decimal:
    return (value * 100).quantize(Decimal("0.01"), ROUND_HALF_UP)


def year_over_year(values: dict[int, MetricValue], year: int) -> Change:
    """같은 지표의 전년 대비 변화. 어느 한 해라도 값이 없으면 unavailable."""
    current, base = values.get(year), values.get(year - 1)
    if current is None or base is None or current.status != OK or base.status != OK:
        return Change(year - 1, "unavailable")
    if current.unit == WON:
        percent = Decimal(current.value - base.value) / Decimal(base.value) if base.value > 0 else None
        return Change(year - 1, OK, absolute=current.value - base.value, percent=percent)
    points = _display_percent(current.value) - _display_percent(base.value) if current.unit == PERCENT else None
    return Change(year - 1, OK, absolute=current.value - base.value, points=points)
