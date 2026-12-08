"""학습 카드의 "자세히 알아보기"(C-74). 지표마다 뜻, 쉬운 해석, 분자·분모, 전기 대비 변화 쪼개기, 주의할 점, 다음에 볼 지표.

원칙(PRD 4절)
- 숫자와 문장은 코드가 정해진 틀로 만든다. 화면은 계산하지 않는다(막대 길이도 여기서 정한다).
- 좋다·나쁘다를 판정하지 않는다. "높다/낮다"는 전기와 비교한 사실로만 쓴다.
- 변화의 이유는 분자와 분모가 각각 얼마나 변했는지(계산)까지만 쓴다. 사업상 이유는 지어내지 않는다.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from ratios import glossary
from ratios.accounts import AccountValue
from ratios.analysis_view import CHECKS
from ratios.calc import PERCENT, RATIO_DEFINITIONS, RatioResult, _Unavailable, display_value
from ratios.display import DEFAULT_NAMES, RATIO_META, DisplayUnit, format_amount, topic_particle
from ratios.readable import readable_won

# 용어 사전에 같은 이름의 지표가 없는 것은 여기서 뜻을 준다(사전 정의와 같은 말투, 검토 전 초안)
MEANINGS = {
    "asset_turnover": "회사가 가진 자산으로 한 해 동안 매출을 얼마나 만들었는지 나타내는 지표. 자산 1원당 매출이 몇 원인지로 읽는다.",
    "revenue_growth": "매출액이 전기보다 몇 % 늘거나 줄었는지 나타내는 지표.",
    "operating_income_growth": "영업이익이 전기보다 몇 % 늘거나 줄었는지 나타내는 지표. 전기 영업이익이 작으면 증가율이 크게 나온다.",
}
GLOSSARY_TERMS = {"current_ratio": "유동비율", "debt_ratio": "부채비율", "equity_ratio": "자기자본비율",
                  "operating_margin": "영업이익률", "net_margin": "순이익률", "roe": "ROE", "roa": "ROA"}
EXTRA_CHECKS = {
    "asset_turnover": ("매출이 늘어서인지, 자산이 줄어서인지 확인", "업종마다 필요한 설비 규모가 달라 같은 업종끼리 비교"),
}
# 분자·분모 계정의 한 줄 설명(용어 사전 입문 정의에서 가져온다)
PART_TERMS = {"current_assets": "유동자산", "current_liabilities": "유동부채", "total_liabilities": "부채총계",
              "total_equity": "자본총계", "total_assets": "자산총계", "revenue": "매출액",
              "operating_income": "영업이익", "net_income": "당기순이익"}
# 다음에 볼 지표: 학습 모드가 계산하는 10개 안에서만 잇는다. 이유는 지표 사이의 관계(산식)로만 쓴다
NEXT = {
    "current_ratio": (("debt_ratio", "1년 안에 갚을 빚만이 아니라 빚 전체를 자본과 비교한다"),
                      ("equity_ratio", "같은 재무상태표를 자산 가운데 자본 몫으로 본다")),
    "debt_ratio": (("equity_ratio", "같은 부채·자본을 자산 기준으로 본다(자산 = 부채 + 자본)"),
                   ("current_ratio", "부채 가운데 1년 안에 갚을 몫을 유동자산과 비교한다"),
                   ("roe", "부채가 많으면 같은 순이익으로도 ROE가 커질 수 있어 함께 본다")),
    "equity_ratio": (("debt_ratio", "같은 자본을 부채와 비교한다"),
                     ("roa", "자산 전체로 순이익을 얼마나 냈는지 본다")),
    "operating_margin": (("net_margin", "영업 밖의 손익과 법인세까지 반영한 뒤 남은 몫을 본다"),
                         ("operating_income_growth", "영업이익 금액 자체가 얼마나 변했는지 본다")),
    "net_margin": (("operating_margin", "본업에서 남긴 몫과 비교해 영업 밖 손익의 크기를 가늠한다"),
                   ("roe", "같은 순이익을 자본과 비교한다")),
    "roe": (("roa", "부채까지 포함한 자산 전체 기준으로 본다"),
            ("debt_ratio", "ROE가 부채를 많이 써서 커진 것인지 함께 본다"),
            ("net_margin", "ROE를 만든 순이익이 매출에서 몇 %인지 본다")),
    "roa": (("asset_turnover", "ROA = 순이익률 × 총자산회전율로 나눠 볼 수 있다"),
            ("net_margin", "ROA = 순이익률 × 총자산회전율로 나눠 볼 수 있다")),
    "asset_turnover": (("roa", "자산으로 만든 매출이 순이익까지 이어졌는지 본다"),
                       ("revenue_growth", "매출 변화가 회전율 변화를 만들었는지 본다")),
    "revenue_growth": (("operating_income_growth", "매출이 는 만큼 본업 이익도 늘었는지 본다"),
                       ("operating_margin", "매출 100원당 본업 이익이 어떻게 변했는지 본다")),
    "operating_income_growth": (("revenue_growth", "영업이익 변화가 매출 변화와 같은 방향인지 본다"),
                                ("operating_margin", "이익 증가가 매출 증가보다 빨랐는지 비율로 본다")),
}
assert set(NEXT) == set(RATIO_META)


def _particle(word: str, pair: tuple[str, str]) -> str:
    """받침 있으면 pair[0], 없으면 pair[1]. 영문 약어는 받침 없음으로 본다."""
    last = word[-1]
    has = "가" <= last <= "힣" and (ord(last) - ord("가")) % 28 != 0
    return pair[0] if has else pair[1]


def _per_hundred(ratio: Decimal) -> str:
    """100원당 몇 원. 10원 이상은 정수, 그 아래는 소수 첫째 자리까지. 반올림했으면 "약"을 붙인다."""
    exact = abs(ratio) * 100
    step = Decimal("1") if exact >= 10 else Decimal("0.1")
    rounded = exact.quantize(step, rounding=ROUND_HALF_UP)
    return f"{rounded:,}" if rounded == exact else f"약 {rounded:,}"


def _pct(after: Decimal, before: Decimal) -> Decimal:
    return ((after - before) / before * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _part_name(part: dict) -> str:
    name = DEFAULT_NAMES.get(part["account_key"], part["account_key"])
    if part.get("method") == "average":
        return f"평균 {name}"
    if part.get("method") == "difference":
        return f"{name} 증가액"
    if part.get("period") == "prior":
        return f"전기 {name}"
    return name


def _amount_view(amount, unit: DisplayUnit) -> dict:
    exact = Decimal(amount)
    whole = exact == exact.to_integral_value()
    text = format_amount(int(exact), unit) if whole else f"{(exact / unit.divisor).quantize(Decimal('0.5')):,}"
    return {"display": text, "unit": unit.name, "readable": readable_won(exact)}


def _parts(result: RatioResult, unit: DisplayUnit) -> dict:
    num, den = result.inputs["numerator"], result.inputs["denominator"]
    term = PART_TERMS.get(num["account_key"])
    parts = {
        "numerator": {"name": _part_name(num), **_amount_view(num["amount"], unit),
                      "about": glossary.definition(term) if term and num.get("method") != "difference" else
                      "당기 금액에서 전기 금액을 뺀 값"},
        "denominator": {"name": _part_name(den), **_amount_view(den["amount"], unit),
                        "about": "기초(전기 말)와 기말(당기 말) 잔액을 더해 2로 나눈 값. 한 해 동안 쌓인 손익과 기간을 맞추려고 쓴다."
                        if den.get("method") == "average" else glossary.definition(PART_TERMS[den["account_key"]])},
    }
    a, b = Decimal(num["amount"]), Decimal(den["amount"])
    if num.get("method") == "difference":
        a, b = Decimal(num["current"]), Decimal(num["base"])  # 성장률은 전기 금액과 당기 금액을 나란히 그린다
        parts["bars"] = {"labels": [f"당기 {DEFAULT_NAMES[num['account_key']]}", f"전기 {DEFAULT_NAMES[num['account_key']]}"]}
    else:
        parts["bars"] = {"labels": [parts["numerator"]["name"], parts["denominator"]["name"]]}
    if a < 0 or b <= 0:
        parts["bars"] = None  # 손실(음수)은 길이로 그리지 않는다
    else:
        top = max(a, b)
        parts["bars"]["widths"] = [str((a / top * 100).quantize(Decimal("0.1"))), str((b / top * 100).quantize(Decimal("0.1")))]
        parts["bars"]["amounts"] = [readable_won(a), readable_won(b)]
    return parts


def _plain(key: str, result: RatioResult) -> str:
    num, den = result.inputs["numerator"], result.inputs["denominator"]
    value = f"{display_value(result)}{'%' if result.unit == PERCENT else '회'}"
    if num.get("method") == "difference":
        name = DEFAULT_NAMES[num["account_key"]]
        after = (Decimal(num["current"]) / Decimal(num["base"]) * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        return f"전기 {name}{_particle(name, ('을', '를'))} 100원으로 보면 당기 {name}{_particle(name, ('은', '는'))} {after:,}원이라는 뜻입니다({value})."
    num_name, den_name = _part_name(num), _part_name(den)
    if result.unit != PERCENT:
        return (f"{den_name} 1원으로 {num_name} {display_value(result)}원을 만들었다는 뜻입니다"
                f"({den_name} 100원이면 {num_name} {_per_hundred(result.value)}원).")
    if result.value < 0:
        return f"{num_name}{_particle(num_name, ('이', '가'))} 손실이라 {den_name} 100원당 {_per_hundred(result.value)}원의 손실이 났다는 뜻입니다({value})."
    return f"{den_name} 100원당 {num_name}{_particle(num_name, ('이', '가'))} {_per_hundred(result.value)}원이라는 뜻입니다({value})."


def _change(key: str, result: RatioResult, accounts: dict[str, AccountValue]) -> dict | None:
    """전기 대비 변화 쪼개기: 분자와 분모가 각각 몇 % 변했는지와, 그 결과 비율이 어느 쪽으로 움직였는지."""
    if result.prior_value is None:
        return None
    meta = RATIO_META[key]
    now, before = display_value(result), display_value(result, "prior")
    symbol = "%" if result.unit == PERCENT else "회"
    unit_word = "%p" if result.unit == PERCENT else "회"
    diff = now - before
    subject = meta.subject
    if diff == 0:
        head = f"{subject}{topic_particle(subject)} 전기 {before}{symbol}와 같은 {now}{symbol}입니다."
    else:
        head = (f"{subject}{topic_particle(subject)} 전기 {before}{symbol}에서 {now}{symbol}로 "
                f"{abs(diff)}{unit_word} {'높아졌' if diff > 0 else '낮아졌'}습니다.")
    if meta.sentence == "growth":
        return {"headline": head, "steps": [], "point": "증가율은 전기 금액이 작을수록 크게 나옵니다. 금액이 얼마에서 얼마로 변했는지 함께 보세요."}
    try:
        _, prior_inputs = RATIO_DEFINITIONS[key][1](accounts, "prior")
    except _Unavailable:
        return {"headline": head, "steps": [], "point": None}
    rows, moves = [], []
    for side in ("numerator", "denominator"):
        cur, old = result.inputs[side], prior_inputs[side]
        name = _part_name(cur)
        a, b = Decimal(cur["amount"]), Decimal(old["amount"])
        row = {"role": "분자" if side == "numerator" else "분모", "name": name,
               "before": readable_won(b), "after": readable_won(a), "change": None, "direction": None}
        if b > 0 and a >= 0:
            change = _pct(a, b)
            row["change"] = f"{'+' if change > 0 else ''}{change}%"
            row["direction"] = "up" if change > 0 else "down" if change < 0 else "flat"
            moves.append(change)
        rows.append(row)
    point = None
    if len(moves) == 2 and diff != 0:
        n, d = rows[0]["name"], rows[1]["name"]
        bigger = moves[0] > moves[1]
        if bigger == (diff > 0):  # 분자 변화율이 분모보다 크면 비율이 오른다
            point = (f"분자인 {n}의 변화율({rows[0]['change']})이 분모인 {d}의 변화율({rows[1]['change']})보다 "
                     f"{'커서' if bigger else '작아서'} {subject}{_particle(subject, ('이', '가'))} "
                     f"{'높아졌' if diff > 0 else '낮아졌'}습니다.")
        if moves[0] > 0 and diff < 0:
            point = (point or "") + f" {n}{_particle(n, ("은", "는"))} 늘었지만 비율은 낮아졌습니다. 비율이 낮아져도 금액은 늘 수 있습니다."
        elif moves[0] < 0 and diff > 0:
            point = (point or "") + f" {n}{_particle(n, ("은", "는"))} 줄었지만 비율은 높아졌습니다. 비율이 높아져도 금액은 줄 수 있습니다."
    return {"headline": head, "steps": rows, "point": point.strip() if point else None}


def learn_detail(key: str, result: RatioResult, accounts: dict[str, AccountValue], unit: DisplayUnit,
                 names: dict[str, str]) -> dict:
    """학습 카드 한 장의 자세히 알아보기. 계산할 수 없는 지표는 뜻·주의할 점·다음 지표만 준다."""
    term = GLOSSARY_TERMS.get(key)
    cautions = list(CHECKS.get(key, EXTRA_CHECKS.get(key, ())))
    meta_caution = glossary.META[term].caution if term and term in glossary.META else None
    if meta_caution:
        cautions.append(meta_caution)
    detail = {
        "meaning": glossary.definition(term) if term else MEANINGS[key],
        "term": term,
        "formula": RATIO_META[key].formula_text,
        "cautions": cautions,
        "next": [{"ratio_key": k, "name": names.get(k, RATIO_META[k].name), "why": why} for k, why in NEXT[key]],
        "plain": None, "parts": None, "change": None,
    }
    if result.status != "ok":
        return detail
    detail["plain"] = _plain(key, result)
    detail["parts"] = _parts(result, unit)
    detail["change"] = _change(key, result, accounts)
    return detail


NUMERIC_FIELDS = ("plain", "parts", "change")  # 학습자가 풀기 전에는 숨기는 값(C-23)
