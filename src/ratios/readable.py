"""읽기 쉬운 금액·비율 표현 (분석 모드, DECISIONS.md D-19).

- 금액은 조·억·만 단위로 쓴다. 1조 이상은 "333조 6,059억원", 1억 이상은 "5,120억원", 1억 미만은 "3,400만원".
  아랫자리는 반올림(ROUND_HALF_UP)한다. 정확한 원문 단위 값은 화면에 함께 보인다.
- 비율은 "100원당 몇 원"으로 바꿔 말한다. 반올림하면 "약"을 붙인다.
- 계산은 하지 않고 표현만 바꾼다. 숫자는 metrics.py가 만든 값이다.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

JO = 10 ** 12
EOK = 10 ** 8
MAN = 10 ** 4


def _round(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), ROUND_HALF_UP))


def readable_won(won: int | Decimal, *, signed: bool = False) -> str:
    """원 단위 금액을 조·억·만 단위로. 예: 333605938000000 → "333조 6,059억원"."""
    amount = Decimal(won)
    sign = "-" if amount < 0 else ("+" if signed and amount > 0 else "")
    amount = abs(amount)
    if amount >= JO or _round(amount / EOK) >= 10_000:
        jo, rest = divmod(amount, JO)
        eok = _round(rest / EOK)
        if eok == 10_000:
            jo, eok = jo + 1, 0
        text = f"{int(jo):,}조원" if eok == 0 else f"{int(jo):,}조 {eok:,}억원"
    elif amount >= EOK or _round(amount / MAN) >= 10_000:
        text = f"{_round(amount / EOK):,}억원"
    elif amount >= MAN:
        text = f"{_round(amount / MAN):,}만원"
    else:
        text = f"{_round(amount):,}원"
    return sign + text


def plot_unit(max_abs_won: int | Decimal) -> tuple[str, int, str]:
    """차트 축 단위: (이름, 나누는 수, 눈금 뒤 글자). 가장 큰 금액이 1조 이상이면 조원."""
    if abs(max_abs_won) >= JO:
        return "조원", JO, "조"
    if abs(max_abs_won) >= EOK:
        return "억원", EOK, "억"
    return "만원", MAN, "만"


def per_hundred(ratio: Decimal) -> str:
    """비율(100을 곱하기 전)을 "100원당 몇 원"의 몇 원으로. 반올림하면 "약"을 붙인다. 부호는 떼고 쓴다."""
    exact = abs(ratio) * 100
    rounded = _round(exact)
    return f"{rounded:,}" if Decimal(rounded) == exact else f"약 {rounded:,}"


# --- 표 단위 자동 선택 (C-49) ---------------------------------------------------------------

def compact_unit(max_abs_won: int | Decimal) -> dict | None:
    """재무 요약표의 큰 단위. 가장 큰 금액이 10조 이상이면 조원(소수 첫째 자리), 100억 이상이면 억원(정수).
    그보다 작으면 None(원문 단위 그대로 쓴다)."""
    biggest = abs(Decimal(max_abs_won))
    if biggest >= 10 * JO:
        return {"name": "조원", "divisor": JO, "decimals": 1}
    if biggest >= 100 * EOK:
        return {"name": "억원", "divisor": EOK, "decimals": 0}
    return None


def compact_value(won: int | Decimal, unit: dict) -> str:
    """표에 넣을 짧은 값. 예: 333605938000000원 → "333.6"(조원). 반올림은 ROUND_HALF_UP."""
    step = Decimal(1).scaleb(-unit["decimals"])
    value = (Decimal(won) / unit["divisor"]).quantize(step, ROUND_HALF_UP)
    if value == 0:
        value = abs(value)  # "-0.0"을 쓰지 않는다
    return f"{value:,.{unit['decimals']}f}"
