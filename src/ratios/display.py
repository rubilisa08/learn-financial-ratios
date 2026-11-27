"""화면 표시 규칙: 표시 단위, 계정 이름, 비율 카드(값, 산식 풀이, 사실 문장).

화면은 숫자를 계산하지 않는다. 표시용 문자열은 모두 여기서 만든다(API_SPEC.md 1절, C-23).
- 표시 단위: 비율용 계정 금액이 모두 나누어떨어지는 가장 큰 단위(D-17). 반올림이 없다.
- 계정 이름: 원문 이름 뒤에 교재 이름을 괄호로(D-10, docs/05 1절).
- 사실 문장: 정해진 틀에 숫자만 넣고, 차이는 표시값끼리 뺀다(PRD 3단계, C-16).
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from ratios.accounts import AccountValue, _NOTE_PATTERN
from ratios.calc import (
    ACCOUNT_MISSING,
    CAPITAL_IMPAIRED,
    NONPOSITIVE_DENOMINATOR,
    PERCENT,
    PRIOR_LOSS,
    RATIO_KEYS,
    RatioResult,
    display_value,
)

UNIT_NOTE = "원문 단위로 추정, 원문과 다를 수 있음"
_UNIT_CANDIDATES = ((1_000_000, "백만원"), (1_000, "천원"), (1, "원"))


@dataclass(frozen=True)
class DisplayUnit:
    name: str
    divisor: int


def infer_display_unit(accounts: dict[str, AccountValue]) -> DisplayUnit:
    """비율용 계정의 금액이 모두 나누어떨어지는 가장 큰 단위. 금액이 하나도 없으면 원."""
    values = [v for a in accounts.values() for v in (a.current, a.prior, a.prior2) if v is not None]
    if not values:
        return DisplayUnit("원", 1)
    for divisor, name in _UNIT_CANDIDATES:
        if all(v % divisor == 0 for v in values):
            return DisplayUnit(name, divisor)
    return DisplayUnit("원", 1)


def format_amount(won: int, unit: DisplayUnit) -> str:
    """원 단위 금액을 표시 단위로 나누어 천 단위 쉼표를 붙인다. 나누어떨어지는 단위만 쓰므로 정확하다."""
    return f"{won // unit.divisor:,}" if won >= 0 else f"-{(-won) // unit.divisor:,}"


# --- 계정 이름 -------------------------------------------------------------------

DISPLAY_ACCOUNTS = (
    "current_assets", "total_assets", "current_liabilities", "total_liabilities",
    "total_equity", "revenue", "operating_income", "net_income",
)
# 계정을 찾지 못했을 때도 쓰는 기본 이름
DEFAULT_NAMES = {
    "current_assets": "유동자산", "total_assets": "자산총계", "current_liabilities": "유동부채",
    "total_liabilities": "부채총계", "total_equity": "자본총계", "revenue": "매출액",
    "operating_income": "영업이익", "net_income": "당기순이익",
    "equity_owners": "지배기업 소유주지분", "net_income_owners": "지배기업 소유주지분 순이익",
}
# docs/05 1절 "화면 표시 이름"의 교재 이름
TEXTBOOK_NAMES = {
    "total_equity": "자기자본", "total_liabilities": "타인자본", "net_income": "순이익",
    "revenue": "매출액", "equity_owners": "지배주주지분",
}


def account_label(account: AccountValue) -> str:
    source = _NOTE_PATTERN.sub("", account.account_nm).strip() or DEFAULT_NAMES.get(account.account_key, "")
    textbook = TEXTBOOK_NAMES.get(account.account_key)
    return f"{source}({textbook})" if textbook and textbook != source else source


# --- 비율 카드 -------------------------------------------------------------------

@dataclass(frozen=True)
class RatioMeta:
    name: str  # 카드 제목
    subject: str  # 사실 문장의 주어
    group: str
    formula_text: str
    sentence: str  # "stock"(기말 잔액 비율), "flow"(기간 비율), "growth"(증가율)
    sources: tuple[str, ...]


RATIO_META: dict[str, RatioMeta] = {
    "current_ratio": RatioMeta("유동비율", "유동비율", "안정성", "유동자산 ÷ 유동부채 × 100", "stock",
                               ("current_assets", "current_liabilities")),
    "debt_ratio": RatioMeta("부채비율", "부채비율", "안정성", "부채총계 ÷ 자본총계 × 100", "stock",
                            ("total_liabilities", "total_equity")),
    "equity_ratio": RatioMeta("자기자본비율", "자기자본비율", "안정성", "자본총계 ÷ 자산총계 × 100", "stock",
                              ("total_equity", "total_assets")),
    "operating_margin": RatioMeta("영업이익률", "영업이익률", "수익성", "영업이익 ÷ 매출액 × 100", "flow",
                                  ("operating_income", "revenue")),
    "net_margin": RatioMeta("순이익률", "순이익률", "수익성", "당기순이익 ÷ 매출액 × 100", "flow",
                            ("net_income", "revenue")),
    "roe": RatioMeta("ROE (자기자본이익률)", "ROE", "수익성", "당기순이익 ÷ 평균 자본총계 × 100", "flow",
                     ("net_income", "total_equity")),
    "roa": RatioMeta("ROA (총자산이익률)", "ROA", "수익성", "당기순이익 ÷ 평균 자산총계 × 100", "flow",
                     ("net_income", "total_assets")),
    "asset_turnover": RatioMeta("총자산회전율", "총자산회전율", "활동성", "매출액 ÷ 평균 자산총계", "flow",
                                ("revenue", "total_assets")),
    "revenue_growth": RatioMeta("매출액 증가율", "매출액", "성장성",
                                "(당기 매출액 − 전기 매출액) ÷ 전기 매출액 × 100", "growth", ("revenue",)),
    "operating_income_growth": RatioMeta("영업이익 증가율", "영업이익", "성장성",
                                         "(당기 영업이익 − 전기 영업이익) ÷ 전기 영업이익 × 100", "growth",
                                         ("operating_income",)),
}
assert tuple(RATIO_META) == RATIO_KEYS

UNAVAILABLE_MESSAGES = {
    CAPITAL_IMPAIRED: "완전자본잠식으로 의미 없음",
    PRIOR_LOSS: "전기 적자로 증가율 계산 안 함",
    NONPOSITIVE_DENOMINATOR: "계산 불가(분모가 0 이하)",
}


def topic_particle(word: str) -> str:
    """주어 뒤 조사 은/는. 받침이 있으면 "은". 영문 약어(ROE, ROA)는 모음으로 끝나 "는"."""
    last = word[-1]
    if "가" <= last <= "힣":
        return "은" if (ord(last) - ord("가")) % 28 else "는"
    return "는"


def _symbol(result: RatioResult) -> str:
    return "%" if result.unit == PERCENT else "회"


def _value_text(result: RatioResult, which: str) -> str | None:
    value = display_value(result, which)
    return None if value is None else f"{value}{_symbol(result)}"


def _substitution(result: RatioResult, unit: DisplayUnit) -> str:
    amount = lambda v: format_amount(int(v), unit)  # noqa: E731 - 짧은 표시 도우미
    numerator, denominator = result.inputs["numerator"], result.inputs["denominator"]
    times100 = " × 100" if result.unit == PERCENT else ""
    if numerator.get("method") == "difference":
        left = f"({amount(numerator['current'])} − {amount(numerator['base'])}) ÷ {amount(denominator['amount'])}"
    elif denominator.get("method") == "average":
        left = f"{amount(numerator['amount'])} ÷ (({amount(denominator['begin'])} + {amount(denominator['end'])}) ÷ 2)"
    else:
        left = f"{amount(numerator['amount'])} ÷ {amount(denominator['amount'])}"
    return f"{left}{times100} = {_value_text(result, 'current')}"


def _fact_sentence(result: RatioResult, meta: RatioMeta, context: dict) -> str:
    year = context["bsns_year"]
    source = f"({context['corp_name']} {year} {context['report_name']}, {context['fs_div_name']})."
    particle = topic_particle(meta.subject)
    current = display_value(result)
    symbol = _symbol(result)

    if meta.sentence == "growth":
        if current == 0:
            return f"{year}년 {meta.subject}{particle} 전기와 같다{source}"
        verb = "늘었다" if current > 0 else "줄었다"
        return f"{year}년 {meta.subject}{particle} 전기보다 {abs(current)}% {verb}{source}"

    end = " 말" if meta.sentence == "stock" else ""
    head = f"{year}년{end} {meta.subject}{particle} {current}{symbol}"
    prior = display_value(result, "prior")
    if prior is None:
        return f"{head}다{source}"
    difference = current - prior  # 표시값끼리 뺀다(C-16)
    if difference == 0:
        return f"{head}로 전기{end} {prior}{symbol}와 같다{source}"
    unit_word = "%p" if result.unit == PERCENT else "회"
    direction = "높다" if difference > 0 else "낮다"
    return f"{head}로 전기{end} {prior}{symbol}보다 {abs(difference)}{unit_word} {direction}{source}"


def _unavailable(result: RatioResult) -> dict:
    if result.reason == ACCOUNT_MISSING:
        names = ", ".join(DEFAULT_NAMES.get(key, key) for key in result.missing)
        message = f"계산 불가({names} 계정 없음)"
    else:
        message = UNAVAILABLE_MESSAGES.get(result.reason, "계산 불가")
    return {"reason": result.reason, "message": message}


def _raw(value: Decimal | None) -> str | None:
    return None if value is None else str(value)


def build_cards(results: dict[str, RatioResult], unit: DisplayUnit, context: dict) -> list[dict]:
    """비율 결과를 API_SPEC.md 2절의 카드 형식으로 바꾼다. 순서는 PRD 2단계 표 순서."""
    cards = []
    for key in RATIO_KEYS:
        result, meta = results[key], RATIO_META[key]
        card = {
            "ratio_key": key, "name": meta.name, "group": meta.group, "unit": result.unit,
            "formula_text": meta.formula_text, "status": result.status, "sources": list(meta.sources),
            "value": None, "prior_value": None, "substitution": None, "fact_sentence": None, "unavailable": None,
        }
        if result.status == "ok":
            card["value"] = {"raw": _raw(result.value), "display": _value_text(result, "current")}
            if result.prior_value is not None:
                card["prior_value"] = {"raw": _raw(result.prior_value), "display": _value_text(result, "prior")}
            card["substitution"] = _substitution(result, unit)
            card["fact_sentence"] = _fact_sentence(result, meta, context)
        else:
            card["unavailable"] = _unavailable(result)
        cards.append(card)
    return cards
