"""분석 모드 화면 응답: 요약 카드, A~F 구역, 5요소 지표 카드, 사실 문장 (브리프 4·5절, docs/07).

원칙
- 숫자는 metrics.py가 계산하고, 여기서는 표시용 문자열과 사실 문장만 만든다. 화면은 계산하지 않는다(API_SPEC 1절).
- 사실만 쓴다. 좋다·나쁘다·우수·위험·매수 같은 평가와 투자 표현을 쓰지 않는다(브리프 2절, PRD 원칙 3).
- 값이 없거나 계산할 수 없으면 숫자 대신 이유를 쓴다("공시 미제공", "산출 불가(자본잠식)" 등).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from ratios.display import UNIT_NOTE, DisplayUnit, format_amount, topic_particle
from ratios.glossary import TERMS, definition
from ratios.metrics import METRICS, OK, PERCENT, WON, MetricValue, compute_metrics, year_over_year
from ratios.readable import compact_unit, compact_value, per_hundred, plot_unit, readable_won
from ratios.timeseries import Series, series_display_unit

NOTICE = "학습용이며 투자 판단 자료가 아님"
FS_DIV_NAMES = {"CFS": "연결", "OFS": "별도"}
MARKETS = {"Y": "유가증권시장", "K": "코스닥", "N": "코넥스", "E": "기타"}


@dataclass(frozen=True)
class Explanation:
    analogy: str  # 1줄 일상 비유
    meaning: str  # 회계적 의미
    terms: tuple[str, ...]  # 툴팁으로 보여 줄 용어


EXPLANATIONS: dict[str, Explanation] = {
    "revenue": Explanation("가게가 1년 동안 손님에게 받은 돈을 모두 더한 것과 비슷해요.",
                           "주된 영업활동에서 생긴 수익으로, 비용을 빼기 전 금액이다.", ("매출액",)),
    "operating_income": Explanation("매출에서 재료비·월세·월급처럼 본업에 든 비용을 빼고 남은 돈이에요.",
                                    "매출액에서 매출원가와 판매비와관리비를 뺀 금액이다. 금융손익과 법인세는 반영하기 전이다.",
                                    ("영업이익",)),
    "net_income": Explanation("이자·투자 손익과 세금까지 모두 정리하고 마지막에 남은 돈이에요.",
                              "모든 수익에서 모든 비용과 법인세를 뺀 최종 이익이다. 연결에서는 비지배지분 몫이 포함된다.",
                              ("당기순이익", "비지배지분")),
    "revenue_growth": Explanation("작년보다 손님에게 받은 돈이 몇 % 늘거나 줄었는지예요.",
                                  "전년 매출액 대비 당해 매출액의 변화율이다.", ("성장률", "매출액")),
    "operating_income_growth": Explanation("본업으로 남긴 돈이 작년보다 몇 % 변했는지예요.",
                                           "전년 영업이익 대비 변화율이다. 어느 한 해가 0 이하이면 비율 대신 적자전환·흑자전환·적자지속으로 쓴다.",
                                           ("성장률", "영업이익")),
    "net_income_growth": Explanation("마지막에 남은 돈이 작년보다 몇 % 변했는지예요.",
                                     "전년 당기순이익 대비 변화율이다. 어느 한 해가 0 이하이면 비율 대신 적자전환·흑자전환·적자지속으로 쓴다.",
                                     ("성장률", "당기순이익")),
    "operating_margin": Explanation("본업으로 100원어치를 팔아 남긴 이익이 몇 원인지예요.",
                                    "영업이익을 매출액으로 나눈 값으로, 매출 중 본업 이익이 차지하는 비중이다.",
                                    ("영업이익", "매출액")),
    "net_margin": Explanation("100원어치를 팔고 모든 비용과 세금을 정리한 뒤 남은 돈이 몇 원인지예요.",
                              "당기순이익을 매출액으로 나눈 값이다.", ("당기순이익", "매출액")),
    "roe": Explanation("주주가 맡긴 몫 100원으로 1년 동안 순이익을 몇 원 냈는지예요.",
                       "당기순이익을 평균 자본총계로 나눈 값이다. 1년 동안 쌓인 이익과 한 시점의 자본을 맞추려고 기초·기말 평균을 쓴다.",
                       ("당기순이익", "자본총계", "평균 잔액")),
    "roa": Explanation("회사가 가진 것 100원으로 1년 동안 순이익을 몇 원 냈는지예요.",
                       "당기순이익을 평균 자산총계로 나눈 값이다.", ("당기순이익", "자산총계", "평균 잔액")),
    "debt_ratio": Explanation("주주의 몫 100원마다 갚아야 할 돈이 몇 원 있는지예요.",
                              "부채총계를 자본총계로 나눈 값이다. 자본총계가 0 이하이면 산출하지 않는다.",
                              ("부채총계", "자본총계", "완전자본잠식")),
    "current_ratio": Explanation("1년 안에 갚을 빚 100원마다 1년 안에 현금이 될 자산이 몇 원 있는지예요.",
                                 "유동자산을 유동부채로 나눈 값이다. 유동자산에는 재고처럼 바로 현금이 되지 않는 항목도 들어 있다.",
                                 ("유동자산", "유동부채")),
    "equity_ratio": Explanation("회사가 가진 것 100원 중 주주의 몫이 몇 원인지예요.",
                                "자본총계를 자산총계로 나눈 값이다. 자본총계가 음수이면 음수로 나온다.", ("자본총계", "자산총계")),
    "total_borrowings": Explanation("은행이나 채권 투자자에게 빌려 이자를 내는 돈의 합계예요.",
                                    "차입금과 사채의 연말 잔액을 더한 값이다. 리스부채와 매입채무는 넣지 않았다.", ("차입금",)),
    "cash_and_equivalents": Explanation("바로 꺼내 쓸 수 있는 통장 잔액과 비슷해요.",
                                        "현금과 현금으로 바로 바꿀 수 있는 단기 투자자산의 연말 잔액이다. 단기금융상품 등 다른 금융자산은 따로 표시된다.",
                                        ("현금및현금성자산",)),
    "operating_cash_flow": Explanation("본업을 하면서 실제로 통장에 들어오고 나간 돈의 차이예요.",
                                       "영업활동으로 유입·유출된 현금의 순액이다. 외상 거래나 감가상각처럼 현금이 오가지 않는 항목은 이익과 다르게 반영된다.",
                                       ("영업활동현금흐름",)),
    "investing_cash_flow": Explanation("설비나 금융상품을 사고팔면서 오간 돈의 차이예요.",
                                       "유형·무형자산과 금융자산의 취득·처분으로 오간 현금의 순액이다. 취득이 많으면 음수로 나온다.",
                                       ("투자활동현금흐름",)),
    "financing_cash_flow": Explanation("돈을 빌리거나 갚고, 배당을 주면서 오간 돈의 차이예요.",
                                       "차입·상환, 사채 발행·상환, 배당금 지급 등으로 오간 현금의 순액이다.", ("재무활동현금흐름",)),
    "capex": Explanation("가게에 오래 쓸 설비를 새로 들이는 데 쓴 돈이에요.",
                         "유형자산과 무형자산을 취득하는 데 쓴 현금이다. 응답의 취득액(양수)을 그대로 더한다.",
                         ("자본적 지출(CAPEX)",)),
    "fcf": Explanation("번 현금에서 설비에 쓴 돈을 빼고 남은 돈이에요.",
                       "영업활동현금흐름에서 자본적 지출을 뺀 값이다. 정의가 자료마다 달라 산식을 함께 보인다.",
                       ("잉여현금흐름(FCF)", "영업활동현금흐름", "자본적 지출(CAPEX)")),
    "cash_gap": Explanation("장부상 본업 이익과 실제로 들어온 현금이 얼마나 다른지예요.",
                            "영업활동현금흐름에서 영업이익을 뺀 값이다. 감가상각비, 운전자본 변동, 법인세 납부 등이 차이를 만든다.",
                            ("영업활동현금흐름", "영업이익")),
}
assert set(EXPLANATIONS) == set(METRICS)
assert all(t in TERMS for e in EXPLANATIONS.values() for t in e.terms)

SECTIONS = (
    ("A", "기업 개요·핵심 실적", "최근 실적은 전년보다 어떻게 변했나?", ("revenue", "operating_income", "net_income")),
    ("B", "성장성", "매출과 이익은 몇 년 동안 어떻게 변했나?",
     ("revenue_growth", "operating_income_growth", "net_income_growth")),
    ("C", "수익성", "본업 수익성과 자본 효율성은 오르고 있나, 내리고 있나?", ("operating_margin", "net_margin", "roe", "roa")),
    ("D", "재무 안정성", "부채와 유동성 구조는 어떤 상태인가?",
     ("debt_ratio", "current_ratio", "equity_ratio", "total_borrowings", "cash_and_equivalents")),
    ("E", "현금흐름", "이익만큼 실제 현금이 들어왔나?",
     ("operating_cash_flow", "investing_cash_flow", "financing_cash_flow", "capex", "fcf", "cash_gap")),
    ("F", "종합 사실 정리", "최근 실적에서 눈여겨볼 객관적인 변화는?", ()),
)
# 처음 보는 사람에게 먼저 보여 줄 카드(입문 난이도는 나머지를 접어 둔다, C-41)
PRIMARY_KEYS = {"revenue", "revenue_growth", "operating_margin", "roe", "debt_ratio", "current_ratio",
                "operating_cash_flow", "fcf"}
CORE_KEYS = ("revenue", "operating_margin", "operating_cash_flow")
# 5년 중 위치를 말하지 않는 지표: 음수가 흔한 현금흐름은 "가장 낮다"가 헷갈린다
NO_RANK_KEYS = {"investing_cash_flow", "financing_cash_flow", "cash_gap", "capex"}
READABLE_NOTE = "조·억 단위는 아랫자리를 반올림한 값입니다. 정확한 값은 카드 아래에 원문 단위로 보입니다."
SUMMARY_KEYS = ("revenue", "operating_income", "net_income", "operating_cash_flow")
TREND_KEYS = ("revenue", "operating_income", "net_income", "operating_margin", "net_margin", "roe", "roa",
              "debt_ratio", "current_ratio", "equity_ratio", "total_borrowings", "operating_cash_flow", "fcf")
CHECKLIST = (
    "같은 사업연도에 정정공시(기재정정)가 있었는지 공시 목록에서 확인한다. 정정이 있으면 \"다시 가져오기\"로 숫자를 새로 받는다.",
    "사업보고서 \"II. 사업의 내용\"에서 사업 부문별 매출 구성을 확인한다.",
    "사업보고서 \"III. 재무에 관한 사항\"의 주석에서 차입금 만기와 이자율을 확인한다.",
    "감사보고서의 감사의견과 강조사항을 확인한다.",
    "주요사항보고서(유상증자, 자기주식, 합병·분할 등)가 있었는지 확인한다.",
)


# --- 표시 문자열 -----------------------------------------------------------------------

def _q2(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), ROUND_HALF_UP)


def _percent(value: Decimal) -> str:
    return f"{_q2(value * 100):,}%"


def _signed(text: str, negative: bool) -> str:
    return text if negative or text.startswith("-") else f"+{text}"


def _won(won: int | Decimal, unit: DisplayUnit) -> str:
    if isinstance(won, Decimal) and won != won.to_integral_value():
        return f"{won / unit.divisor:,}"  # 평균 잔액처럼 .5가 생길 수 있다
    return format_amount(int(won), unit)


def _operand(won: int | Decimal, unit: DisplayUnit) -> str:
    text = _won(won, unit)
    return f"({text})" if text.startswith("-") else text


def value_display(m: MetricValue, unit: DisplayUnit) -> str | None:
    if m.status != OK:
        return None
    return _won(m.value, unit) if m.unit == WON else _percent(m.value)


def readable_display(m: MetricValue) -> str | None:
    """읽기 쉬운 표현(D-19). 금액은 조·억 단위, 비율은 원문 표시와 같다."""
    if m.status != OK:
        return None
    return readable_won(m.value) if m.unit == WON else _percent(m.value)


def plot_value(m: MetricValue, plot_divisor: int) -> str | None:
    """차트 좌표용 수. 금액은 차트 단위(조원 등), 비율은 %. 화면은 그리기만 한다."""
    if m.status != OK:
        return None
    return str(Decimal(m.value) / plot_divisor) if m.unit == WON else str(_q2(m.value * 100))


def change_view(values: dict[int, MetricValue], year: int, unit: DisplayUnit) -> dict:
    change = year_over_year(values, year)
    current = values.get(year)
    view = {"base_year": year - 1, "absolute": None, "absolute_readable": None, "percent": None, "points": None,
            "label": None, "direction": None}
    if change.status != OK:
        view["label"] = "전년 비교 불가"
        return view
    view["direction"] = "up" if change.absolute > 0 else "down" if change.absolute < 0 else "flat"
    if current.unit == WON:
        view["absolute"] = _signed(_won(change.absolute, unit), change.absolute < 0)
        view["absolute_readable"] = readable_won(change.absolute, signed=True)
        if change.percent is None:
            view["label"] = "증감률 산출 불가(전년 값 0 이하)"
        else:
            view["percent"] = _signed(_percent(change.percent), change.percent < 0)
    else:
        view["points"] = _signed(f"{change.points:,}%p", change.points < 0)
    return view


def substitution(m: MetricValue, unit: DisplayUnit) -> str | None:
    """산식에 실제 수치(표시 단위)를 넣은 풀이. 학습자가 계산기로 같은 값을 얻을 수 있어야 한다."""
    if m.status != OK:
        return None
    i, op, result = m.inputs, (lambda v: _operand(v, unit)), value_display(m, unit)
    key = m.metric_key
    if key in ("revenue", "operating_income", "net_income", "cash_and_equivalents", "operating_cash_flow",
               "investing_cash_flow", "financing_cash_flow"):
        return f"{result} (원문 계정 금액)"
    if key.endswith("_growth"):
        return f"({op(i['current'])} − {op(i['base'])}) ÷ {op(i['base'])} × 100 = {result}"
    if key in ("roe", "roa"):
        base = "total_equity" if key == "roe" else "total_assets"
        return (f"{op(i['net_income'])} ÷ (({op(i[base + '_begin'])} + {op(i[base + '_end'])}) ÷ 2) × 100 = {result}")
    if key in ("total_borrowings", "capex"):
        return " + ".join(op(v) for v in i.values()) + f" = {result}"
    if key == "fcf":
        return f"{op(i['operating_cash_flow'])} − {op(i['capex'])} = {result}"
    if key == "cash_gap":
        return f"{op(i['operating_cash_flow'])} − {op(i['operating_income'])} = {result}"
    numerator, denominator = list(i.values())
    return f"{op(numerator)} ÷ {op(denominator)} × 100 = {result}"


# --- 쉬운 문장 (C-41) ---------------------------------------------------------------------

PER100 = {  # (양수일 때, 음수일 때)
    "operating_margin": ("매출 100원마다 본업 이익 {x}원을 남겼다.", "매출 100원마다 본업 손실 {x}원이 났다."),
    "net_margin": ("매출 100원마다 최종 이익 {x}원을 남겼다.", "매출 100원마다 최종 손실 {x}원이 났다."),
    "roe": ("주주의 몫 100원으로 순이익 {x}원을 냈다.", "주주의 몫 100원당 순손실 {x}원이 났다."),
    "roa": ("자산 100원으로 순이익 {x}원을 냈다.", "자산 100원당 순손실 {x}원이 났다."),
    "debt_ratio": ("주주의 몫 100원마다 갚을 돈이 {x}원 있다.", None),
    "current_ratio": ("1년 안에 갚을 빚 100원마다 1년 안에 현금이 될 자산이 {x}원 있다.", None),
    "equity_ratio": ("자산 100원 중 주주의 몫이 {x}원이다.", "부채가 자산보다 많아 주주의 몫이 자산 100원당 {x}원 모자란다."),
}
FLOW_HINTS = {"operating_cash_flow": "(본업)", "investing_cash_flow": "(설비·금융상품 취득과 처분 등)",
              "financing_cash_flow": "(차입·상환, 배당 등)"}


def plain_line(key: str, m: MetricValue) -> str | None:
    """그 회사의 실제 숫자를 넣은 쉬운 문장. 판정하지 않고 숫자를 바꿔 말하기만 한다."""
    if m.status != OK:
        return None
    v = Decimal(m.value)
    if key in PER100:
        positive, negative = PER100[key]
        template = positive if v >= 0 or negative is None else negative
        return template.format(x=per_hundred(v))
    if key.endswith("_growth"):
        name = _name(key.replace("_growth", ""))
        return f"전년에 100원이던 {name}{'이' if _has_batchim(name) else '가'} {per_hundred(1 + v)}원이 됐다."
    r = readable_won(abs(v))
    if key == "revenue":
        return f"하루 평균 약 {readable_won(v / 365)}어치를 팔았다(1년을 365일로 나눈 값)."
    if key in FLOW_HINTS:
        more = "들어온 돈이 나간 돈보다" if v >= 0 else "나간 돈이 들어온 돈보다"
        return f"{more} {r} 많았다{FLOW_HINTS[key]}."
    if key == "fcf":
        return f"본업으로 번 현금에서 설비 투자를 빼고 {r}이 남았다." if v >= 0 else \
            f"설비 투자가 본업으로 번 현금보다 {r} 많았다."
    if key == "cash_gap":
        return f"실제 들어온 현금이 장부상 본업 이익보다 {r} {'많았다' if v >= 0 else '적었다'}."
    if key == "capex":
        return f"설비·무형자산을 사는 데 {r}을 썼다."
    if key == "total_borrowings":
        return f"이자를 내는 빌린 돈이 연말에 {r} 남아 있다."
    if key == "cash_and_equivalents":
        return f"연말에 바로 쓸 수 있는 현금성 자산이 {r} 있다."
    return None


def _has_batchim(word: str) -> bool:
    last = word[-1]
    return "가" <= last <= "힣" and (ord(last) - ord("가")) % 28 != 0


def rank_line(key: str, values: dict[int, MetricValue], year: int) -> str | None:
    """그 회사 자신의 기록 안에서의 위치. 다른 회사·업종과 비교하지 않는다(PRD 첫 범위에서 하지 않는 것)."""
    if key in NO_RANK_KEYS:
        return None
    ok = {y: Decimal(v.value) for y, v in values.items() if v.status == OK}
    if year not in ok or len(ok) < 3:
        return None
    current, n = ok[year], len(ok)
    high, low = ("많다", "적다") if values[year].unit == WON else ("높다", "낮다")
    higher = sum(1 for v in ok.values() if v > current)
    if higher == 0:
        return f"최근 {n}년 중 가장 {high}."
    if not any(v < current for v in ok.values()):
        return f"최근 {n}년 중 가장 {low}."
    top = max(ok, key=ok.get)
    return f"최근 {n}년 중 {higher + 1}번째로 {high}(가장 {high[:-1]}은 해: {top}년 {_display(values[top], None)})."


# --- 카드 ------------------------------------------------------------------------------

def _source(series: Series, m: MetricValue, sources: dict[int, dict]) -> dict | None:
    points = [series.point(m.year, k) for k in _source_keys(m)]
    points = [p for p in points if p is not None]
    if not points:
        return None
    report = sources.get(points[0].report_year, {})
    return {"report_name": report.get("report_name"), "period_name": report.get("period_names", {}).get(points[0].period),
            "rcept_no": points[0].rcept_no, "source_url": report.get("source_url"),
            "accounts": sorted({p.account_nm for p in points})}


def _source_keys(m: MetricValue) -> list[str]:
    keys = [k for k in m.inputs if not k.endswith(("_begin", "_end", "_average")) and k not in ("current", "base",
                                                                                                 "base_year", "capex")]
    if m.metric_key.endswith("_growth"):
        keys = [m.metric_key.replace("_growth", "")]
    if m.metric_key in ("roe", "roa"):
        keys = ["net_income", "total_equity" if m.metric_key == "roe" else "total_assets"]
    return keys


def metric_card(key: str, metrics: dict, series: Series, unit: DisplayUnit, year: int, sources: dict,
                level: str, plot_divisor: int) -> dict:
    definition_, _ = METRICS[key]
    values = metrics[key]
    m = values[year]
    explanation = EXPLANATIONS[key]
    return {
        "metric_key": key, "name": definition_.name, "group": definition_.group, "unit": definition_.unit,
        "year": year, "status": m.status, "label": m.label,
        "value": None if m.status != OK else {"raw": str(m.value), "display": value_display(m, unit),
                                               "readable": readable_display(m)},
        "plain": plain_line(key, m), "rank": rank_line(key, values, year), "primary": key in PRIMARY_KEYS,
        "change": change_view(values, year, unit),
        "formula": definition_.formula, "basis": definition_.basis,
        "substitution": substitution(m, unit),
        "source": _source(series, m, sources) if m.status == OK else None,
        "missing": m.missing,
        "explanation": {"analogy": explanation.analogy, "meaning": explanation.meaning},
        "terms": [{"term": t, "definition": definition(t, level)} for t in explanation.terms],
        "series": [{"year": y, "status": v.status, "label": v.label, "display": value_display(v, unit),
                    "readable": readable_display(v), "plot": plot_value(v, plot_divisor)} for y, v in values.items()],
    }


# --- 사실 문장 --------------------------------------------------------------------------

def _name(key: str) -> str:
    return METRICS[key][0].name.split(" (")[0]


def _topic(name: str) -> str:
    """이름 뒤에 은/는. "잉여현금흐름(FCF)"처럼 괄호가 붙으면 괄호 앞 글자로 고른다."""
    return name + topic_particle(re.sub(r"\([^)]*\)$", "", name))


def _display(m: MetricValue, unit: DisplayUnit | None = None) -> str:
    """사실 문장 속 값: 금액은 조·억 단위(D-19), 비율은 표시값."""
    return readable_display(m)


def headline_facts(metrics: dict, year: int, unit: DisplayUnit, context: dict) -> list[str]:
    """A: 최근 연도 매출·이익의 전년 대비 사실."""
    facts, cite = [], f"({context['corp_name']} {year} 사업보고서, {context['fs_div_name']})"
    for key in ("revenue", "operating_income", "net_income"):
        m = metrics[key][year]
        if m.status != OK:
            facts.append(f"{year}년 {_topic(_name(key))} {m.label}이다{cite}.")
            continue
        change = year_over_year(metrics[key], year)
        sentence = f"{year}년 {_topic(_name(key))} {_display(m, unit)}으로"
        if change.status == OK and change.percent is not None:
            verb = "늘었다" if change.percent > 0 else "줄었다" if change.percent < 0 else "같았다"
            amount = "" if verb == "같았다" else f" {_percent(abs(change.percent))}"
            sentence += f" 전년보다{amount} {verb}"
        else:
            sentence += " 집계됐다"
        facts.append(sentence + cite + ".")
    for key in ("operating_income_growth", "net_income_growth"):
        m = metrics[key][year]
        if m.status in ("turned_loss", "turned_profit", "loss_continued"):
            facts.append(f"{year}년 {_name(key.replace('_growth', ''))}은 전년 대비 {m.label}이다{cite}.")
    return facts


def _streak(values: dict[int, MetricValue], year: int) -> tuple[int, int]:
    """year에서 끝나는 연속 증가(+1)·감소(-1)의 방향과 길이."""
    direction, length, y = 0, 0, year
    while values.get(y) and values.get(y - 1) and values[y].status == OK and values[y - 1].status == OK:
        step = (values[y].value > values[y - 1].value) - (values[y].value < values[y - 1].value)
        if step == 0 or (direction and step != direction):
            break
        direction, length, y = step, length + 1, y - 1
    return direction, length


def trend_facts(metrics: dict, year: int, unit: DisplayUnit) -> list[str]:
    """F: 2년 이상 이어진 증가·감소."""
    facts = []
    for key in TREND_KEYS:
        direction, length = _streak(metrics[key], year)
        if length < 2:
            continue
        values = metrics[key]
        is_won = values[year].unit == WON
        verb = ("증가" if direction > 0 else "감소") if is_won else ("상승" if direction > 0 else "하락")
        start = year - length
        facts.append(f"{_topic(_name(key))} {length}년 연속 {verb}했다"
                     f"({start}년 {_display(values[start], unit)} → {year}년 {_display(values[year], unit)}).")
    return facts


def watch_facts(metrics: dict, year: int, unit: DisplayUnit) -> list[str]:
    """F: 최근 연도에 눈여겨 확인할 지표 변화. 평가하지 않고 변화만 쓴다."""
    facts = []

    def pair(key):
        a, b = metrics[key].get(year - 1), metrics[key].get(year)
        ok = a and b and a.status == OK and b.status == OK
        return (a, b) if ok else (None, None)

    for key, up in (("debt_ratio", True), ("current_ratio", False), ("equity_ratio", False)):
        a, b = pair(key)
        if a and ((b.value > a.value) if up else (b.value < a.value)):
            change = year_over_year(metrics[key], year)
            word = "높아졌다" if b.value > a.value else "낮아졌다"
            facts.append(f"{_topic(_name(key))} 전년보다 {abs(change.points):,}%p {word}"
                         f"({_display(a, unit)} → {_display(b, unit)}).")
    for key, up in (("total_borrowings", True), ("operating_cash_flow", False), ("cash_and_equivalents", False)):
        a, b = pair(key)
        if a and ((b.value > a.value) if up else (b.value < a.value)):
            word = "늘었다" if b.value > a.value else "줄었다"
            facts.append(f"{_topic(_name(key))} 전년보다 {readable_won(abs(b.value - a.value))} "
                         f"{word}({_display(a, unit)} → {_display(b, unit)}).")
    fcf = metrics["fcf"].get(year)
    if fcf and fcf.status == OK and fcf.value < 0:
        facts.append(f"{year}년 잉여현금흐름은 {_display(fcf, unit)}으로 음수다. 자본적 지출이 영업활동현금흐름보다 컸다.")
    gap = metrics["cash_gap"].get(year)
    if gap and gap.status == OK and gap.value < 0:
        facts.append(f"{year}년 영업활동현금흐름이 영업이익보다 {readable_won(-gap.value)} 적었다.")
    for key in ("operating_income_growth", "net_income_growth"):
        m = metrics[key].get(year)
        if m and m.status in ("turned_loss", "loss_continued"):
            facts.append(f"{year}년 {_name(key.replace('_growth', ''))}은 전년 대비 {m.label}이다.")
    return facts


# --- 구역 질문의 한 줄 답 (C-41) ------------------------------------------------------------

def _trajectory(metrics: dict, key: str, year: int) -> str:
    name, values = _name(key), metrics[key]
    direction, length = _streak(values, year)
    growth = metrics[f"{key}_growth"]
    if length == 0:
        return f"{year}년 {_topic(name)} 전년과 비교할 수 없다({values[year].label or '공시 미제공'})."
    verb = "늘었다" if direction > 0 else "줄었다"
    if length == 1:
        g = growth[year]
        amount = f" {_percent(abs(g.value))}" if g.status == OK else ""
        return f"{_topic(name)} {year}년에 전년보다{amount} {verb}."
    before = year - length
    g = growth.get(before)
    if g and g.status == OK and ((g.value < 0) if direction > 0 else (g.value > 0)):
        return f"{_topic(name)} {before}년에 {_percent(abs(g.value))} {'줄었다가' if direction > 0 else '늘었다가'} " \
               f"{length}년 연속 {verb}."
    return f"{_topic(name)} {length}년 연속 {verb}."


def _value_or_label(m: MetricValue) -> str:
    return _display(m) if m.status == OK else m.label


def section_answer(key: str, metrics: dict, year: int, headline: list[str], trends: list[str],
                   watch: list[str]) -> str:
    if key == "A":
        return re.sub(r"\([^()]*사업보고서[^()]*\)\.$", ".", headline[0]) if headline else ""
    if key == "B":
        return _trajectory(metrics, "revenue", year)
    if key == "C":
        margin, roe = metrics["operating_margin"][year], metrics["roe"][year]
        direction, length = _streak(metrics["operating_margin"], year)
        if margin.status == OK and length >= 2:
            first = f"영업이익률은 {length}년 연속 {'상승' if direction > 0 else '하락'}해 {year}년 {_display(margin)}이고"
        else:
            first = f"{year}년 영업이익률은 {_value_or_label(margin)}이고"
        return f"{first}, ROE는 {_value_or_label(roe)}{'다' if roe.status == OK else '이다'}."
    if key == "D":
        debt, current = metrics["debt_ratio"][year], metrics["current_ratio"][year]
        note = ""
        if debt.status == OK:
            note = f"(주주의 몫 100원마다 갚을 돈 {per_hundred(Decimal(debt.value))}원)"
        return (f"{year}년 말 부채비율은 {_value_or_label(debt)}{note}, "
                f"유동비율은 {_value_or_label(current)}{'다' if current.status == OK else '이다'}.")
    if key == "E":
        ocf, oi, gap = (metrics[k][year] for k in ("operating_cash_flow", "operating_income", "cash_gap"))
        if gap.status != OK:
            return "영업활동현금흐름과 영업이익을 비교할 수 없다(공시 미제공)."
        word = "많았다" if gap.value >= 0 else "적었다"
        return (f"{year}년 영업활동현금흐름({_display(ocf)})이 영업이익({_display(oi)})보다 "
                f"{readable_won(abs(gap.value))} {word}.")
    return f"이어서 나타난 변화 {len(trends)}개와 전년 대비 확인할 변화 {len(watch)}개를 아래에 정리했다."


# --- 재무 요약표와 대시보드 (C-47) -----------------------------------------------------------

# (키, 이름, 종류). 종류: "metric"(지표 값), "account"(계정 금액), "ratio"(비율, 작고 흐리게)
TABLE_ROWS = (
    ("revenue", "매출액", "metric"),
    ("operating_income", "영업이익", "metric"),
    ("operating_margin", "영업이익률", "ratio"),
    ("net_income", "당기순이익", "metric"),
    ("net_margin", "순이익률", "ratio"),
    ("roe", "ROE", "ratio"),
    ("total_assets", "자산총계", "account"),
    ("total_liabilities", "부채총계", "account"),
    ("total_equity", "자본총계", "account"),
    ("debt_ratio", "부채비율", "ratio"),
    ("current_ratio", "유동비율", "ratio"),
    ("operating_cash_flow", "영업활동현금흐름", "metric"),
    ("investing_cash_flow", "투자활동현금흐름", "metric"),
    ("financing_cash_flow", "재무활동현금흐름", "metric"),
    ("fcf", "잉여현금흐름(FCF)", "metric"),
)
NO_YOY_KEYS = {"investing_cash_flow", "financing_cash_flow"}  # 음수가 흔해 증감률이 헷갈린다
DASHBOARD_RATIOS = ("operating_margin", "net_margin", "roe", "debt_ratio")


def _yoy_cell(current, base) -> dict | None:
    """전년 대비 증감률. 금액의 전년 값이 0 이하이면 증감률을 내지 않는다."""
    if current is None or base is None:
        return None
    if base <= 0:
        return {"display": "전년 0 이하", "direction": None}
    change = Decimal(current - base) / Decimal(base)
    direction = "up" if change > 0 else "down" if change < 0 else "flat"
    return {"display": _signed(_percent(change), change < 0), "direction": direction}


def statement_table(series: Series, metrics: dict, unit: DisplayUnit) -> dict:
    """연도가 열, 항목이 행인 요약표. 금액은 원문 단위(정확한 값), 금액 행 아래에 전년 대비 증감률."""
    rows = []
    for key, label, kind in TABLE_ROWS:
        cells, yoy = [], []
        for year in series.years:
            if kind == "account":
                amount = series.amount(year, key)
                cells.append({"year": year, "display": None if amount is None else format_amount(amount, unit),
                              "readable": None if amount is None else readable_won(amount),
                              "label": None if amount is not None else "공시 미제공", "won": amount})
                base = series.amount(year - 1, key)
            else:
                m = metrics[key][year]
                cells.append({"year": year, "display": value_display(m, unit), "readable": readable_display(m),
                              "label": m.label, "won": m.value if m.status == OK and m.unit == WON else None})
                amount = m.value if m.status == OK and m.unit == WON else None
                prev = metrics[key].get(year - 1)
                base = prev.value if prev is not None and prev.status == OK and prev.unit == WON else None
            if kind != "ratio" and key not in NO_YOY_KEYS:
                yoy.append({"year": year, **(_yoy_cell(amount, base) or {"display": None, "direction": None})})
        rows.append({"key": key, "label": label, "kind": kind, "cells": cells,
                     "yoy": yoy if kind != "ratio" and key not in NO_YOY_KEYS else None})
    # 표 단위 자동 선택(C-49): 금액 칸의 가장 큰 값으로 조원·억원을 고르고, 칸마다 짧은 값을 더한다
    amounts = [Decimal(c["won"]) for r in rows for c in r["cells"] if c.get("won") is not None]
    compact = compact_unit(max((abs(a) for a in amounts), default=0))
    for row in rows:
        for cell in row["cells"]:
            won = cell.pop("won", None)
            cell["compact"] = compact_value(won, compact) if compact and won is not None else None
    compact_view = None if compact is None else {
        "name": compact["name"], "decimals": compact["decimals"],
        "note": (f"{compact['name']} 단위로" + (" 소수 첫째 자리까지" if compact["decimals"] else "") +
                 " 반올림한 값입니다. 칸을 누르면 원문 단위 값이 보입니다."),
    }
    return {"years": series.years, "latest_year": series.years[-1], "unit": unit.name, "compact_unit": compact_view,
            "rows": rows}


def dashboard(metrics: dict, year: int) -> dict:
    """맨 위 세 칸: 당기순이익(최댓값·최솟값), 매출액과 주요 금액, 핵심 비율 4개."""
    def extremes(key):
        ok = {y: v for y, v in metrics[key].items() if v.status == OK}
        if not ok:
            return None, None
        high, low = max(ok, key=lambda y: ok[y].value), min(ok, key=lambda y: ok[y].value)
        return ({"year": high, "readable": readable_display(ok[high])}, {"year": low, "readable": readable_display(ok[low])})

    high, low = extremes("net_income")
    latest = lambda key: {"metric_key": key, "name": _name(key), "readable": readable_display(metrics[key][year]),  # noqa: E731
                          "label": metrics[key][year].label}
    return {
        "net_income": {**latest("net_income"), "max": high, "min": low},
        "revenue": {**latest("revenue"), "others": [latest(k) for k in ("operating_income", "operating_cash_flow", "fcf")]},
        "ratios": [latest(k) for k in DASHBOARD_RATIOS],
    }


# --- 전체 응답 --------------------------------------------------------------------------

def build_analysis(series: Series, context: dict, sources: dict[int, dict], profile: dict | None,
                   level: str = "basic") -> dict:
    """context: corp_name, fs_div, bsns_year, history_note. sources: 보고서 사업연도 → 출처 정보."""
    metrics = compute_metrics(series)
    unit = series_display_unit(series)
    year = series.years[-1]
    fs_div_name = FS_DIV_NAMES[series.fs_div]
    ctx = {"corp_name": context["corp_name"], "fs_div_name": fs_div_name}
    won_values = [abs(v.value) for k in METRICS if METRICS[k][0].unit == WON for v in metrics[k].values()
                  if v.status == OK]
    plot_name, plot_divisor, plot_suffix = plot_unit(max(won_values, default=0))
    headline = headline_facts(metrics, year, unit, ctx)
    trends, watch = trend_facts(metrics, year, unit), watch_facts(metrics, year, unit)
    sections = []
    for key, title, question, metric_keys in SECTIONS:
        section = {"key": key, "title": title, "question": question,
                   "answer": section_answer(key, metrics, year, headline, trends, watch),
                   "cards": [metric_card(k, metrics, series, unit, year, sources, level, plot_divisor)
                             for k in metric_keys]}
        if key == "A":
            section["facts"] = headline
        if key == "F":
            section["trends"], section["watch"], section["checklist"] = trends, watch, list(CHECKLIST)
        sections.append(section)
    summary = []
    for key in SUMMARY_KEYS:
        m = metrics[key][year]
        summary.append({"metric_key": key, "name": METRICS[key][0].name, "year": year, "status": m.status,
                        "label": m.label, "display": value_display(m, unit), "readable": readable_display(m),
                        "change": change_view(metrics[key], year, unit)})
    core = [{"metric_key": k, "name": METRICS[k][0].name, "readable": readable_display(metrics[k][year]),
             "label": metrics[k][year].label, "plain": plain_line(k, metrics[k][year])} for k in CORE_KEYS]
    return {
        "header": {
            "corp_name": context["corp_name"], "stock_code": context.get("stock_code"),
            "fs_div": series.fs_div, "fs_div_name": fs_div_name, "bsns_year": context["bsns_year"],
            "years": series.years, "latest_year": year,
            "display_unit": {"name": unit.name, "divisor": str(unit.divisor), "estimated": True, "note": UNIT_NOTE,
                             "readable_note": READABLE_NOTE,
                             "plot_unit": {"name": plot_name, "divisor": str(plot_divisor), "suffix": plot_suffix}},
            "sources": [sources[y] for y in sorted(sources, reverse=True)],
            "profile": _profile(profile), "history_note": context.get("history_note"),
            "restatements": [{"year": r.year, "account_key": r.account_key} for r in series.restatements],
            "balance_failures": sorted(series.balance_failures), "notice": NOTICE,
        },
        "summary": summary,
        "core": core,
        "dashboard": dashboard(metrics, year),
        "table": statement_table(series, metrics, unit),
        "sections": sections,
    }


def _profile(profile: dict | None) -> dict | None:
    if not profile:
        return None
    return {
        "corp_name": profile.get("corp_name"), "stock_code": profile.get("stock_code"),
        "market": MARKETS.get(profile.get("corp_cls", ""), None),
        "induty_code": profile.get("induty_code") or None,
        "est_dt": profile.get("est_dt") or None, "acc_mt": profile.get("acc_mt") or None,
        "hm_url": profile.get("hm_url") or None,
    }
