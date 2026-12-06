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

from ratios.accounts import ACCOUNT_SPECS, ANALYSIS_ACCOUNT_SPECS
from ratios.display import UNIT_NOTE, DisplayUnit, format_amount, topic_particle
from ratios.glossary import TERMS, definition
from ratios.metrics import (
    FINANCIAL_NA_REASONS,
    METRICS,
    NO_BASE_YEAR,
    NOT_APPLICABLE,
    OK,
    PERCENT,
    WON,
    MetricValue,
    apply_financial,
    compute_metrics,
    is_financial,
    year_over_year,
)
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
# "처음이라면 이 세 가지부터": 자리마다 값이 있는 첫 후보를 쓴다(PRD 6-1)
CORE_CANDIDATES = (("revenue", "operating_income", "net_income"), ("operating_margin", "roe", "net_margin"),
                   ("operating_cash_flow", "fcf"))
# 금융업 재무제표일 때 바꿔 쓰는 설명 (비유, 회계적 의미). None이면 기본 문구를 쓴다(PRD 6-5)
FINANCIAL_EXPLANATIONS = {
    "operating_income": ("이자·수수료 등으로 번 돈에서 이자비용, 인건비, 대손 비용처럼 영업에 든 비용을 빼고 남은 돈이에요.",
                         "영업수익(이자수익, 수수료수익 등)에서 영업비용을 뺀 금액이다. 이 회사의 손익계산서에는 '매출액' 항목이 없다."),
    "debt_ratio": (None, "부채총계를 자본총계로 나눈 값이다. 금융회사는 고객 예금이나 보험 계약이 부채에 들어 있어 "
                         "제조업과 같은 기준으로 읽지 않는다."),
    "operating_cash_flow": (None, "영업활동으로 유입·유출된 현금의 순액이다. 금융회사는 예금·대출의 증감이 여기에 들어가 "
                                  "해마다 크게 달라질 수 있다."),
    "capex": ("건물이나 전산 설비처럼 오래 쓸 자산을 새로 들이는 데 쓴 돈이에요.", None),
}
# 금융업 재무제표일 때 구역 위에 한 번 보이는 안내. (문구, 이 구역에 해당 없는 지표가 있을 때만 보일지)
FINANCIAL_NOTICES = {
    "A": ("이 회사(금융업)의 손익계산서에는 '매출액' 항목이 없습니다. 이 화면에서는 영업이익과 당기순이익으로 실적을 봅니다.", True),
    "B": ("매출액이 없어 매출액 성장률은 보이지 않습니다. 영업이익과 당기순이익의 성장률을 봅니다.", True),
    "C": ("영업이익률과 순이익률은 매출액으로 나누는 지표라 이 회사에는 맞지 않습니다. ROE와 ROA를 봅니다.", True),
    "D": ("금융회사는 고객 예금이나 보험 계약이 부채에 들어 있습니다. 부채비율을 제조업과 같은 기준으로 읽지 않습니다. "
          "재무상태표가 유동·비유동으로 나뉘지 않아 유동비율은 보이지 않습니다.", False),
    "E": ("금융회사는 예금·대출의 증감이 영업활동현금흐름에 들어갑니다. 제조업의 현금흐름과 같은 기준으로 읽지 않습니다.", False),
}
# 구역 차트: (제목, 단위, ((지표, 막대|선), ...), 볼 것). 값이 한 해도 없는 지표는 그리지 않는다(PRD 6-3, 6-12).
# "볼 것"은 그래프에서 무엇을 찾을지 알려 주는 안내다. 판정하지 않고 볼 자리만 짚는다(조언3 문제 ⑤)
SECTION_CHARTS = {
    "A": (("매출액과 영업이익 추이", "won", (("revenue", "bar"), ("operating_income", "line")),
           "막대(매출액)와 선(영업이익)이 같은 해에 같은 방향으로 움직였는지 봅니다."),),
    "B": (("전년 대비 성장률", "percent", (("revenue_growth", "bar"), ("operating_income_growth", "bar"),
                                      ("net_income_growth", "bar")),
           "0선 아래로 내려간 막대(전년보다 줄어든 해)와, 이익 성장률이 매출 성장률보다 크게 움직인 해를 봅니다."),),
    "C": (("수익성 지표 추이", "percent", (("operating_margin", "line"), ("net_margin", "line"), ("roe", "line"),
                                     ("roa", "line")),
           "선들이 같은 해에 함께 오르내렸는지, 간격이 벌어진 해가 있는지 봅니다."),),
    "D": (("안정성 비율 추이", "percent", (("debt_ratio", "line"), ("current_ratio", "line"), ("equity_ratio", "line")),
           "부채비율이 오른 해에 자기자본비율이 내렸는지 봅니다. 두 비율은 같은 재무상태표에서 나옵니다."),),
    "E": (("세 가지 현금흐름", "won", (("operating_cash_flow", "bar"), ("investing_cash_flow", "bar"),
                                   ("financing_cash_flow", "bar")),
           "0선 위는 들어온 돈, 아래는 나간 돈입니다. 투자·재무활동으로 나간 돈을 영업활동으로 번 돈이 채웠는지 봅니다."),
          ("영업이익과 영업활동현금흐름", "won", (("operating_income", "line"), ("operating_cash_flow", "line")),
           "두 선의 간격이 벌어진 해가 장부상 이익과 실제 현금이 크게 달랐던 해입니다."),
          ("FCF는 어떻게 만들어지나", "won", (("operating_cash_flow", "bar"), ("capex", "bar"), ("fcf", "line")),
           "FCF = 영업활동현금흐름 − 자본적 지출(유형자산의 취득 + 무형자산의 취득). 설비 투자가 번 현금보다 컸던 해에는 선이 0 아래로 내려갑니다.")),
}
NO_REVENUE_CHART = ("영업이익과 당기순이익 추이", "won", (("operating_income", "bar"), ("net_income", "line")),
                    "두 값의 간격은 영업 밖의 손익과 법인세에서 생깁니다. 간격이 크게 달라진 해를 봅니다.")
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


# --- 지표 상세 펼쳐보기 (PRD 6-2, F-23) ------------------------------------------------------

# 해석할 때 확인할 점: 지표별 고정 질문. 판정하지 않고 "무엇을 더 볼지"만 쓴다(초안, 사용자 검토 대상)
CHECKS: dict[str, tuple[str, ...]] = {
    "revenue": ("판매량이 늘었는지, 판매 가격이 올랐는지 사업보고서 \"II. 사업의 내용\"에서 확인",
                "인수·합병으로 연결 범위가 바뀌었는지 확인"),
    "operating_income": ("매출이 늘어서인지, 비용이 줄어서인지 손익계산서에서 확인",
                         "일회성 비용이나 이익이 들어 있는지 확인"),
    "net_income": ("영업이익과 차이가 크면 금융손익·처분손익 같은 영업 밖의 손익을 확인",
                   "법인세 비용이 크게 달라졌는지 확인"),
    "revenue_growth": ("판매량 변화인지 가격 변화인지 사업보고서에서 확인", "인수·합병으로 연결 범위가 바뀌었는지 확인",
                       "환율 변동의 영향이 있는지 확인"),
    "operating_income_growth": ("매출 증가 때문인지 비용 감소 때문인지 확인", "전년 이익이 작으면 증가율이 크게 나온다는 점 확인",
                                "일회성 손익이 있었는지 확인"),
    "net_income_growth": ("영업이익 변화 때문인지 영업 밖의 손익 때문인지 확인", "일회성 이익이 반영되었는지 확인"),
    "operating_margin": ("매출원가와 판매비와관리비 중 어느 쪽이 달라졌는지 확인", "제품 구성이나 판매 가격이 바뀌었는지 확인",
                         "같은 업종 회사와는 같은 연도·같은 기준으로 비교"),
    "net_margin": ("영업이익률과 차이가 크면 영업 밖의 손익을 확인", "법인세와 일회성 손익을 확인"),
    "roe": ("ROE 변화가 순이익 변화 때문인지 확인", "자기자본이 줄어서 ROE가 높아진 것은 아닌지 확인",
            "일회성 이익이 반영되었는지 확인"),
    "roa": ("순이익이 늘어서인지, 자산이 줄어서인지 확인", "금융회사와 제조업은 자산 구성이 달라 같은 기준으로 비교하지 않는다"),
    "debt_ratio": ("부채 가운데 이자를 내는 차입금이 얼마인지 확인(총차입금)", "부채와 자본 가운데 어느 쪽 변화가 컸는지 확인"),
    "current_ratio": ("유동자산 가운데 재고자산 비중을 확인", "유동부채의 만기 구성을 주석에서 확인"),
    "equity_ratio": ("자본이 늘어서인지, 자산이 줄어서인지 확인", "배당·자기주식 취득으로 자본이 줄었는지 확인"),
    "total_borrowings": ("만기가 1년 안인 차입금(단기차입금, 유동성장기부채) 비중을 확인", "리스부채는 여기에 넣지 않았다는 점 확인"),
    "cash_and_equivalents": ("단기금융상품 등 다른 금융자산은 따로 표시된다는 점 확인", "현금흐름표의 기말 현금과 같은지 확인"),
    "operating_cash_flow": ("영업이익과의 차이를 확인(영업활동현금흐름 − 영업이익)",
                            "매출채권·재고자산 증감(운전자본 변동)을 현금흐름표에서 확인"),
    "investing_cash_flow": ("설비 취득과 금융상품 취득·처분 가운데 무엇이 컸는지 현금흐름표에서 확인",),
    "financing_cash_flow": ("차입·상환과 배당금 지급 가운데 무엇이 컸는지 현금흐름표에서 확인",),
    "capex": ("특정 해에 설비 투자가 몰렸는지 확인", "사업보고서의 시설투자 계획과 비교"),
    "fcf": ("설비 투자가 특정 해에 몰렸는지 확인", "FCF 정의(무엇을 뺐는지)는 자료마다 다르다는 점 확인"),
    "cash_gap": ("감가상각비, 운전자본 변동, 법인세 납부 가운데 무엇이 차이를 만들었는지 현금흐름표에서 확인",),
}
assert set(CHECKS) == set(METRICS)
# 상세의 "확인할 사실"에서 쓰는 입력값 이름
INPUT_NAMES = {"net_income": "당기순이익", "operating_income": "영업이익", "revenue": "매출액",
               "total_equity_average": "평균 자본총계", "total_assets_average": "평균 자산총계",
               "total_liabilities": "부채총계", "total_equity": "자본총계", "total_assets": "자산총계",
               "current_assets": "유동자산", "current_liabilities": "유동부채"}
GROUP_TITLES = {"실적": "실적", "성장성": "성장성 지표", "수익성": "수익성 지표", "안정성": "안정성 지표",
                "현금흐름": "현금흐름 지표"}


def formula_parts(formula: str) -> dict | None:
    """\"A ÷ B × 100\"을 분수 꼴로 보이도록 나눈다. 나눗셈이 없는 산식은 None."""
    if " ÷ " not in formula:
        return None
    numerator, denominator = formula.split(" ÷ ", 1)
    multiplier = None
    if denominator.endswith(" × 100"):
        denominator, multiplier = denominator[: -len(" × 100")], "× 100"
    if numerator.startswith("(") and numerator.endswith(")"):
        numerator = numerator[1:-1]
    return {"numerator": numerator, "denominator": denominator, "multiplier": multiplier}


def trend_badge(values: dict[int, MetricValue], year: int) -> dict | None:
    """2년 이상 같은 방향으로 이어진 변화. 예: \"2022~2025 상승\"."""
    direction, length = _streak(values, year)
    if length < 2:
        return None
    is_won = values[year].unit == WON
    word = ("증가" if direction > 0 else "감소") if is_won else ("상승" if direction > 0 else "하락")
    return {"text": f"{year - length}~{year} {word}", "direction": "up" if direction > 0 else "down"}


def _change_word(after, before) -> str | None:
    if before is None or after is None or before <= 0:
        return None
    change = (Decimal(after) - Decimal(before)) / Decimal(before)
    if change == 0:
        return "같았다"
    return f"{_percent(abs(change))} {'늘었다' if change > 0 else '줄었다'}"


def detail_facts(key: str, values: dict[int, MetricValue], year: int, unit: DisplayUnit) -> list[str]:
    """상세의 \"이 수치에서 확인할 사실\". 코드가 숫자로만 만든다."""
    m = values[year]
    if m.status != OK:
        return []
    facts = []
    ok_years = [y for y, v in values.items() if v.status == OK]
    first = min(ok_years)
    if first < year:
        sentence = f"{first}년 {_display(values[first], unit)} → {year}년 {_display(m, unit)}"
        if m.unit != WON:
            points = _q2((Decimal(m.value) - Decimal(values[first].value)) * 100)
            sentence += f"({'+' if points > 0 else ''}{points:,}%p)"
        facts.append(sentence + ".")
    if key.endswith("_growth") and "base" in m.inputs:
        name = _name(key.replace("_growth", ""))
        facts.append(f"{_topic(name)} {m.inputs['base_year']}년 {readable_won(m.inputs['base'])}에서 "
                     f"{year}년 {readable_won(m.inputs['current'])}이 됐다.")
    prev = values.get(year - 1)
    if prev is not None and prev.status == OK and m.unit != WON and not key.endswith("_growth"):
        parts = []
        for input_key, name in INPUT_NAMES.items():
            if input_key in m.inputs and input_key in prev.inputs:
                word = _change_word(m.inputs[input_key], prev.inputs[input_key])
                if word:
                    parts.append(f"{name}{'은' if _has_batchim(name) else '는'} {word}")
        if len(parts) >= 2:
            facts.append(f"전년과 비교하면 {parts[0][:-1]}고, {parts[1]}.")
    return facts


SPECS_BY_KEY = {s.key: s for s in (*ACCOUNT_SPECS, *ANALYSIS_ACCOUNT_SPECS)}


def searched_accounts(missing: list[str]) -> list[dict]:
    """\"공시 미제공\"일 때 찾으려 한 계정: 이름과 표준 계정 ID. 이름이 달라 못 찾은 것인지 사용자가 원문과 대조할 수 있게 한다."""
    out = []
    for key in missing:
        spec = SPECS_BY_KEY.get(key)
        if spec is None:
            continue
        out.append({"key": key, "names": list(spec.names), "account_ids": list(spec.account_ids)})
    return out


def _year_source(series: Series, m: MetricValue, sources: dict[int, dict]) -> dict | None:
    """그 연도 값이 온 보고서. 5개 연도는 사업보고서 두 개에서 오므로 연도마다 다를 수 있다."""
    src = _source(series, m, sources) if m.status == OK else None
    if src is None:
        return None
    return {"report_name": src["report_name"], "period_name": src["period_name"], "rcept_no": src["rcept_no"],
            "source_url": src["source_url"]}


def metric_detail(key: str, values: dict[int, MetricValue], year: int, unit: DisplayUnit) -> dict:
    definition_ = METRICS[key][0]
    return {
        "title": f"{GROUP_TITLES.get(definition_.group, definition_.group)} · {year}년",
        "fraction": formula_parts(definition_.formula),
        "badge": trend_badge(values, year),
        "facts": detail_facts(key, values, year, unit),
        "checks": list(CHECKS[key]),
    }


# --- 카드 ------------------------------------------------------------------------------

def _source(series: Series, m: MetricValue, sources: dict[int, dict]) -> dict | None:
    points = [series.point(m.year, k) for k in _source_keys(m)]
    points = [p for p in points if p is not None]
    if not points:
        return None
    report = sources.get(points[0].report_year, {})
    fetched = report.get("fetched_at")
    return {"report_name": report.get("report_name"), "period_name": report.get("period_names", {}).get(points[0].period),
            "rcept_no": points[0].rcept_no, "source_url": report.get("source_url"),
            "accounts": sorted({p.account_nm for p in points}),
            "bsns_year": m.year, "fs_div_name": FS_DIV_NAMES.get(series.fs_div), "fetched_at": fetched[:10] if fetched else None}


def _source_keys(m: MetricValue) -> list[str]:
    keys = [k for k in m.inputs if not k.endswith(("_begin", "_end", "_average")) and k not in ("current", "base",
                                                                                                 "base_year", "capex")]
    if m.metric_key.endswith("_growth"):
        keys = [m.metric_key.replace("_growth", "")]
    if m.metric_key in ("roe", "roa"):
        keys = ["net_income", "total_equity" if m.metric_key == "roe" else "total_assets"]
    return keys


def metric_card(key: str, metrics: dict, series: Series, unit: DisplayUnit, year: int, sources: dict,
                level: str, plot_divisor: int, financial: bool = False) -> dict:
    definition_, _ = METRICS[key]
    values = metrics[key]
    m = values[year]
    explanation = EXPLANATIONS[key]
    analogy, meaning = FINANCIAL_EXPLANATIONS.get(key, (None, None)) if financial else (None, None)
    return {
        "applicable": m.status != NOT_APPLICABLE,
        "reason": FINANCIAL_NA_REASONS.get(key) if m.status == NOT_APPLICABLE else None,
        "metric_key": key, "name": definition_.name, "group": definition_.group, "unit": definition_.unit,
        "year": year, "status": m.status, "label": m.label,
        "value": None if m.status != OK else {"raw": str(m.value), "display": value_display(m, unit),
                                               "readable": readable_display(m)},
        "plain": plain_line(key, m), "rank": rank_line(key, values, year), "primary": key in PRIMARY_KEYS,
        "change": change_view(values, year, unit),
        "formula": definition_.formula, "basis": definition_.basis,
        "substitution": substitution(m, unit),
        "source": _source(series, m, sources) if m.status == OK else None,
        "detail": metric_detail(key, values, year, unit),
        "missing": m.missing,
        "searched": searched_accounts(m.missing),
        "explanation": {"analogy": analogy or explanation.analogy, "meaning": meaning or explanation.meaning},
        "terms": [{"term": t, "definition": definition(t, level)} for t in explanation.terms],
        "series": [{"year": y, "status": v.status, "label": v.label, "display": value_display(v, unit),
                    "readable": readable_display(v), "plot": plot_value(v, plot_divisor),
                    "source": _year_source(series, v, sources)} for y, v in values.items()],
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
        if m.status == NOT_APPLICABLE:
            continue  # 구역 안내에서 한 번만 말한다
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


def _has_values(values: dict[int, MetricValue]) -> bool:
    return any(v.status == OK for v in values.values())


def section_charts(key: str, metrics: dict) -> list[dict]:
    specs = SECTION_CHARTS.get(key, ())
    if key == "A" and not _has_values(metrics["revenue"]):
        specs = (NO_REVENUE_CHART,)
    charts = [section_chart(spec, metrics) for spec in specs]
    return [c for c in charts if c["series"]]


def section_chart(spec: tuple, metrics: dict) -> dict:
    """구역 차트에 그릴 지표. 값이 한 해도 없는 지표는 빼고 이유를 한 줄로 남긴다. 0으로 그리지 않는다."""
    title, unit, items, see = spec
    kept = [{"metric_key": k, "kind": kind} for k, kind in items if _has_values(metrics[k])]
    # 해당 없음은 구역 안내가 이미 말하므로 여기서 되풀이하지 않는다
    dropped = [k for k, _ in items if not _has_values(metrics[k])
               and metrics[k][max(metrics[k])].status != NOT_APPLICABLE]
    note = None
    if dropped:
        year = max(metrics[dropped[0]])
        parts = [f"{_name(k)}({metrics[k][year].label})" for k in dropped]
        note = f"값이 없어 그리지 않은 지표: {', '.join(parts)}."
    return {"title": title, "unit": unit, "series": kept, "note": note, "see": see}


FLOW_STEPS = (("operating_cash_flow", "영업", "operating"), ("investing_cash_flow", "투자", "investing"),
              ("financing_cash_flow", "재무", "financing"))


def cash_waterfall(series: Series, metrics: dict, year: int, plot_divisor: int) -> dict:
    """최근 연도 현금의 증감: 기초 → 영업 → 투자 → 재무 → 그 밖 → 기말 (조언1 ③의 폭포 차트).
    "그 밖"은 기말 − 기초 − 세 현금흐름의 합이다. 환율 변동 효과 등이 들어가 합이 맞는다."""
    begin = series.amount(year - 1, "cash_and_equivalents") if year - 1 in series.years else None
    end = series.amount(year, "cash_and_equivalents")
    flows = [(metrics[k][year], label, kind) for k, label, kind in FLOW_STEPS]
    if begin is None or end is None or any(m.status != OK for m, _, _ in flows):
        reason = ("기초·기말 현금및현금성자산 계정을 찾지 못했습니다" if begin is None or end is None
                  else "영업·투자·재무활동현금흐름 가운데 값이 없는 것이 있습니다")
        return {"year": year, "steps": [], "note": f"{year}년 현금 증감 폭포 차트는 그리지 않았습니다. {reason}."}
    plot = lambda won: str(Decimal(won) / plot_divisor)  # noqa: E731
    steps = [{"label": f"기초 현금\n({year - 1}년 말)", "kind": "total", "start": "0", "end": plot(begin),
              "readable": readable_won(begin)}]
    running = Decimal(begin)
    for m, label, kind in flows:
        after = running + Decimal(m.value)
        steps.append({"label": label, "kind": kind, "start": plot(running), "end": plot(after),
                      "readable": ("+" if m.value >= 0 else "−") + readable_won(abs(m.value))})
        running = after
    other = Decimal(end) - running
    if other != 0:
        steps.append({"label": "그 밖\n(환율 변동 등)", "kind": "other", "start": plot(running), "end": plot(end),
                      "readable": ("+" if other >= 0 else "−") + readable_won(abs(other))})
    steps.append({"label": f"기말 현금\n({year}년 말)", "kind": "total", "start": "0", "end": plot(end),
                  "readable": readable_won(end)})
    word = "늘었다" if end > begin else "줄었다" if end < begin else "같았다"
    change = "" if end == begin else f" {readable_won(abs(Decimal(end) - Decimal(begin)))}"
    return {"year": year, "steps": steps, "note": None,
            "fact": f"{year}년 말 현금및현금성자산은 {readable_won(begin)}에서 {readable_won(end)}으로{change} {word}.",
            "see": "막대 하나가 현금을 늘리거나(위로) 줄인(아래로) 크기입니다. 어느 활동이 현금을 가장 크게 움직였는지 봅니다."}


def core_items(metrics: dict, year: int) -> list[dict]:
    """처음 볼 지표 세 개. 자리마다 최근 연도에 값이 있는 첫 후보를 쓰고, 후보가 모두 없으면 그 자리를 뺀다."""
    items = []
    for candidates in CORE_CANDIDATES:
        key = next((k for k in candidates if metrics[k][year].status == OK), None)
        if key is None:
            continue
        m = metrics[key][year]
        items.append({"metric_key": key, "name": METRICS[key][0].name, "readable": readable_display(m),
                      "label": m.label, "plain": plain_line(key, m), "relation": _relation(key, metrics, year)})
    return items


def _relation(key: str, metrics: dict, year: int) -> str | None:
    """숫자 하나의 뜻에 관계 한 가지를 덧붙인다. 판정하지 않고 두 숫자의 비만 쓴다."""
    if key != "operating_cash_flow":
        return None
    ocf, net = metrics[key][year], metrics["net_income"][year]
    if ocf.status != OK or net.status != OK or ocf.value <= 0 or net.value <= 0:
        return None
    share = (Decimal(ocf.value) / Decimal(net.value) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return f"영업활동현금흐름 {_display(ocf)}은 당기순이익 {_display(net)}의 {share:,}%다."


def summary_keys(metrics: dict, year: int) -> list[str]:
    """맨 위 핵심 타일 4개. 해당 없는 지표(금융업의 매출액)는 빼고 ROE로 채운다."""
    keys = [k for k in SUMMARY_KEYS if metrics[k][year].status != NOT_APPLICABLE]
    if len(keys) < len(SUMMARY_KEYS):
        keys.insert(len(keys) - 1, "roe")
    return keys


# 분석 순서 안내(PRD 6-1): (제목, 이동할 구역, 함께 보일 지표 후보)
STEPS = (
    ("무슨 사업을 하나", None, ()),
    ("얼마나 팔고 남겼나", "A", ("revenue", "operating_income")),
    ("얼마나 효율적으로 벌었나", "C", ("operating_margin", "roe")),
    ("빚과 자본은 어떤가", "D", ("debt_ratio", "current_ratio")),
    ("실제 현금이 들어왔나", "E", ("operating_cash_flow", "fcf")),
)
BUSINESS_NOTE = "사업보고서 \"II. 사업의 내용\"에서 확인"


def analysis_steps(metrics: dict, year: int) -> list[dict]:
    """처음 보는 사람이 따라갈 다섯 단계. 단계마다 그 구역의 지표 값 한두 개를 붙인다. 해당 없는 지표는 뺀다."""
    steps = []
    for title, target, keys in STEPS:
        items = [{"name": _name(k), "value": _value_or_label(metrics[k][year])} for k in keys
                 if metrics[k][year].status != NOT_APPLICABLE]
        steps.append({"title": title, "target": target, "items": items, "note": None if target else BUSINESS_NOTE})
    return steps


def _signed_percent(m: MetricValue) -> str:
    return _signed(_percent(m.value), m.value < 0)


def relation_facts(metrics: dict, year: int) -> list[str]:
    """A 구역의 \"숫자 사이의 관계\". 타일·표에 이미 있는 숫자를 되읽지 않고, 두 숫자의 관계와 변화만 쓴다(조언3 문제 ⑤).
    판정하지 않는다: \"더 빠르게 늘었다\"처럼 두 숫자의 크기만 비교한다."""
    facts = []
    g = {k: metrics[f"{k}_growth"][year] for k in ("revenue", "operating_income", "net_income")}
    pairs = (("revenue", "operating_income"),) if g["revenue"].status == OK else (("operating_income", "net_income"),)
    for a, b in pairs:
        if g[a].status != OK or g[b].status != OK:
            continue
        va, vb = Decimal(g[a].value), Decimal(g[b].value)
        na, nb = _name(a), _name(b)
        verb = lambda v: "늘었" if v > 0 else "줄었"  # noqa: E731
        if va == 0 or vb == 0:
            continue
        if (va > 0) != (vb > 0):
            facts.append(f"{year}년 {_topic(na)} {_percent(abs(va))} {verb(va)}지만, {_topic(nb)} {_percent(abs(vb))} {verb(vb)}다.")
        elif abs(va) != abs(vb):
            fast, slow = (nb, na) if abs(vb) > abs(va) else (na, nb)
            facts.append(f"{year}년 {_topic(na)} {_percent(abs(va))}, {_topic(nb)} {_percent(abs(vb))} {verb(va)}다. "
                         f"{fast}{'이' if _has_batchim(fast) else '가'} {slow}보다 빠르게 {verb(va)}다.")
    margin = metrics["operating_margin"]
    if margin[year].status == OK and margin.get(year - 1) and margin[year - 1].status == OK:
        before, after = Decimal(margin[year - 1].value), Decimal(margin[year].value)
        points = _q2((after - before) * 100)
        if points:
            sentence = (f"영업이익률은 {year - 1}년 {_display(margin[year - 1])}에서 {year}년 {_display(margin[year])}로 "
                        f"{abs(points):,}%p {'올랐다' if points > 0 else '내렸다'}.")
            if per_hundred(before) != per_hundred(after):
                sentence += f" 매출 100원당 본업 이익이 {per_hundred(before)}원에서 {per_hundred(after)}원이 됐다."
            facts.append(sentence)
    oi, ni = metrics["operating_income"][year], metrics["net_income"][year]
    if oi.status == OK and ni.status == OK and oi.value != ni.value:
        word = "많았다" if ni.value > oi.value else "적었다"
        facts.append(f"{year}년 당기순이익이 영업이익보다 {readable_won(abs(ni.value - oi.value))} {word}. "
                     f"이 차이는 영업 밖의 손익(금융손익, 지분법 손익 등)과 법인세에서 생긴다.")
    return facts


def _value_or_label(m: MetricValue) -> str:
    return _display(m) if m.status == OK else m.label


def section_answer(key: str, metrics: dict, year: int, headline: list[str], trends: list[str],
                   watch: list[str]) -> str:
    if key == "A":
        return re.sub(r"\([^()]*사업보고서[^()]*\)\.$", ".", headline[0]) if headline else ""
    if key == "B":
        return _trajectory(metrics, "revenue" if _has_values(metrics["revenue"]) else "operating_income", year)
    if key == "C":
        margin, roe = metrics["operating_margin"][year], metrics["roe"][year]
        if margin.status == NOT_APPLICABLE:
            roa = metrics["roa"][year]
            return f"{year}년 ROE는 {_value_or_label(roe)}, ROA는 {_value_or_label(roa)}{'다' if roa.status == OK else '이다'}."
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
        if current.status == NOT_APPLICABLE:
            return f"{year}년 말 부채비율은 {_value_or_label(debt)}{'다' if debt.status == OK else '이다'}{note}."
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


def range_position(values: dict[int, MetricValue], year: int) -> dict | None:
    """최근 연도 값이 5년 최저~최고 사이 어디쯤인지(0~100). 핵심 타일의 가로 막대에 쓴다. 평가가 아니라 자기 기록 안의 위치다."""
    ok = {y: v for y, v in values.items() if v.status == OK}
    if year not in ok or len(ok) < 2:
        return None
    low_year = min(ok, key=lambda y: ok[y].value)
    high_year = max(ok, key=lambda y: ok[y].value)
    low, high = Decimal(ok[low_year].value), Decimal(ok[high_year].value)
    position = 100 if high == low else int(((Decimal(ok[year].value) - low) / (high - low) * 100).quantize(Decimal("1"), ROUND_HALF_UP))
    return {"position": position, "low": readable_display(ok[low_year]), "low_year": low_year,
            "high": readable_display(ok[high_year]), "high_year": high_year, "years": len(ok)}


def up_down(values: dict[int, MetricValue]) -> dict:
    """전년보다 늘어난 해와 줄어든 해의 수, 그리고 연도마다의 방향(C-64).
    가장 오래된 해는 전년이 없어 빼고, 두 해 중 하나라도 값이 없으면 방향을 None으로 둔다."""
    up = down = 0
    years = []
    for y, v in values.items():
        prev = values.get(y - 1)
        if prev is None:
            continue
        direction = None
        if v.status == OK and prev.status == OK:
            direction = "up" if v.value > prev.value else "down" if v.value < prev.value else "flat"
            up += direction == "up"
            down += direction == "down"
        years.append({"year": y, "direction": direction})
    return {"up": up, "down": down, "years": years}


def _yoy_cell(current, base) -> dict | None:
    """전년 대비 증감률. 금액의 전년 값이 0 이하이면 증감률을 내지 않는다."""
    if current is None or base is None:
        return None
    if base <= 0:
        return {"display": "전년 0 이하", "direction": None}
    change = Decimal(current - base) / Decimal(base)
    direction = "up" if change > 0 else "down" if change < 0 else "flat"
    size = abs(change)
    heat = 0 if size == 0 else 1 if size < Decimal("0.05") else 2 if size < Decimal("0.2") else 3  # 칸 색의 진하기
    return {"display": _signed(_percent(change), change < 0), "direction": direction, "heat": heat}


def statement_table(series: Series, metrics: dict, unit: DisplayUnit) -> dict:
    """연도가 열, 항목이 행인 요약표. 금액은 원문 단위(정확한 값), 금액 행 아래에 전년 대비 증감률."""
    rows, omitted = [], []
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
        if kind != "account" and all(v.status == NOT_APPLICABLE for v in metrics[key].values()):
            omitted.append(label)  # 이 업종에 맞지 않는 행은 "해당 없음"을 되풀이하지 않고 뺀다
            continue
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
            "rows": rows, "omitted": omitted}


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
    # 매출액이 없으면 가운데 칸의 큰 숫자를 영업이익으로 바꾸고, 해당 없는 비율은 다음 후보로 채운다
    main = "revenue" if metrics["revenue"][year].status != NOT_APPLICABLE else "operating_income"
    others = [k for k in ("operating_income", "operating_cash_flow", "fcf") if k != main]
    ratios = [k for k in (*DASHBOARD_RATIOS, "roa", "equity_ratio") if metrics[k][year].status != NOT_APPLICABLE][:4]
    return {
        "net_income": {**latest("net_income"), "max": high, "min": low},
        "revenue": {**latest(main), "others": [latest(k) for k in others]},
        "lines": [k for k in ("revenue", "operating_income", "net_income") if _has_values(metrics[k])],
        "ratios": [latest(k) for k in ratios],
    }


# --- 전체 응답 --------------------------------------------------------------------------

def build_analysis(series: Series, context: dict, sources: dict[int, dict], profile: dict | None,
                   level: str = "basic") -> dict:
    """context: corp_name, fs_div, bsns_year, history_note. sources: 보고서 사업연도 → 출처 정보."""
    metrics = compute_metrics(series)
    financial = is_financial(series, (profile or {}).get("induty_code"))
    if financial:
        apply_financial(metrics)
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
                   "cards": [metric_card(k, metrics, series, unit, year, sources, level, plot_divisor, financial)
                             for k in metric_keys]}
        section["charts"] = section_charts(key, metrics)
        if key == "E":
            section["waterfall"] = cash_waterfall(series, metrics, year, plot_divisor)
            section["dividends"] = dividend_view(context.get("dividends"), series.years, series.fs_div)
        section["not_applicable"] = [{"name": c["name"], "reason": c["reason"]} for c in section["cards"]
                                     if not c["applicable"]]
        notice, only_with_na = FINANCIAL_NOTICES.get(key, (None, False)) if financial else (None, False)
        section["notice"] = notice if notice and (section["not_applicable"] or not only_with_na) else None
        if key == "A":
            section["facts"] = headline
            section["relations"] = relation_facts(metrics, year)
        if key == "F":
            section["trends"], section["watch"], section["checklist"] = trends, watch, list(CHECKLIST)
        sections.append(section)
    summary = []
    for key in summary_keys(metrics, year):
        m = metrics[key][year]
        summary.append({"metric_key": key, "name": METRICS[key][0].name, "year": year, "status": m.status,
                        "label": m.label, "display": value_display(m, unit), "readable": readable_display(m),
                        "change": change_view(metrics[key], year, unit),
                        "range": range_position(metrics[key], year), "updown": up_down(metrics[key])})
    core = core_items(metrics, year)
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
            "sector": {"key": "financial" if financial else "general", "name": "금융업" if financial else None},
            "collection": context.get("collection"),
            "restatements": [{"year": r.year, "account_key": r.account_key} for r in series.restatements],
            "balance_failures": sorted(series.balance_failures), "notice": NOTICE,
        },
        "summary": summary,
        "core": core,
        "steps": analysis_steps(metrics, year),
        "dashboard": dashboard(metrics, year),
        "table": statement_table(series, metrics, unit),
        "timeline": disclosure_timeline(metrics, series.years, context.get("disclosures")),
        "valuation": valuation_base(series, context.get("shares"), sources),
        "macro": macro_view(context.get("macro"), bool(context.get("macro_enabled")), series.years, metrics, financial),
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


# --- 복사·내보내기 (PRD 6-11, F-33) ------------------------------------------------------------

def _cell_text(cell: dict) -> str:
    return cell["display"] if cell.get("display") is not None else (cell.get("label") or "")


def export_table(body: dict, fmt: str) -> str:
    """재무 요약표를 CSV나 Markdown으로. 금액은 원문 단위의 정확한 값을 쓴다(반올림한 조·억이 아님).
    첫머리에 기준(회사, 연결/별도, 단위, 출처)을, 끝에 고지를 둔다."""
    h, t = body["header"], body["table"]
    head = ["항목", *[str(y) for y in t["years"]]]
    rows = [[r["label"], *[_cell_text(c) for c in r["cells"]]] for r in t["rows"]]
    sources = ", ".join(f"{s['report_name']}(접수번호 {s['rcept_no']})" for s in h["sources"])
    basis = f"{h['corp_name']} · {h['fs_div_name']} · 금액 단위 {t['unit']} · 비율 % · 출처 DART {sources}"
    omitted = f"이 회사의 재무제표 구조에 맞지 않아 뺀 행: {', '.join(t['omitted'])}" if t.get("omitted") else None
    if fmt == "csv":
        import csv
        import io
        out = io.StringIO()
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow([basis])
        writer.writerow(head)
        writer.writerows(rows)
        if omitted:
            writer.writerow([omitted])
        writer.writerow([NOTICE])
        return out.getvalue()
    lines = [f"**{basis}**", "", "| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    lines += ["| " + " | ".join(c.replace("|", "\\|") for c in row) + " |" for row in rows]
    if omitted:
        lines += ["", omitted]
    return "\n".join(lines + ["", NOTICE]) + "\n"


def export_facts(body: dict) -> str:
    """사실 문장을 출처와 함께 Markdown으로. 화면에 보이는 문장을 그대로 쓰고 새 평가 문장을 만들지 않는다."""
    h = body["header"]
    sections = {s["key"]: s for s in body["sections"]}
    lines = [f"## {h['corp_name']} {h['years'][0]}~{h['latest_year']}년 재무 분석 ({h['fs_div_name']})", ""]
    for s in body["sections"]:
        if s.get("answer"):
            lines.append(f"- **{s['question']}** {s['answer']}")
    groups = (("숫자 사이의 관계", sections["A"].get("relations", [])), ("이어서 나타난 변화", sections["F"].get("trends", [])),
              ("전년 대비 눈여겨 확인할 변화", sections["F"].get("watch", [])))
    for title, items in groups:
        if items:
            lines += ["", f"### {title}", *[f"- {i}" for i in items]]
    lines += ["", "출처: DART " + ", ".join(f"{s['report_name']}(접수번호 {s['rcept_no']}, {s['source_url']})"
                                          for s in h["sources"]), NOTICE]
    return "\n".join(lines) + "\n"


# --- 공시 타임라인과 변동 포인트 (PRD 6-9, F-30) --------------------------------------------------

KIND_NAMES = {"A": "정기공시", "B": "주요사항보고"}
_PERIOD = re.compile(r"\((\d{4})\.(\d{2})\)")
DART_VIEW = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo={}"


def _related_year(item: dict) -> int:
    """정기보고서는 보고서 이름의 기간(예: \"사업보고서 (2025.12)\")으로, 나머지는 접수일로 연도를 정한다."""
    match = _PERIOD.search(item.get("report_nm") or "")
    return int(match.group(1)) if match else int(str(item["rcept_dt"])[:4])


def change_points(metrics: dict, year: int) -> list[dict]:
    """그 해의 변동 포인트: 매출액·영업이익·당기순이익의 전년 대비. 코드가 숫자로만 만든다."""
    points = []
    for key in ("revenue", "operating_income", "net_income"):
        m = metrics[f"{key}_growth"].get(year)
        if m is None or m.status in (NOT_APPLICABLE, NO_BASE_YEAR):
            continue
        if m.status == OK:
            value = Decimal(m.value)
            points.append({"name": _name(key), "text": _signed(_percent(value), value < 0),
                           "direction": "up" if value > 0 else "down" if value < 0 else "flat"})
        else:
            points.append({"name": _name(key), "text": m.label, "direction": None})
    return points


def disclosure_timeline(metrics: dict, years: list[int], disclosures: dict | None) -> dict:
    """연도별: 변동 포인트 + 그 해의 공시(정기공시·주요사항보고). 공시 제목과 분류는 DART가 준 그대로 쓰고, 요약하지 않는다."""
    if not disclosures:
        return {"available": False, "groups": [],
                "note": "공시 목록을 아직 받지 못했습니다. \"다시 가져오기\"를 누르면 함께 받습니다."}
    items = disclosures["data"].get("items", [])
    by_year: dict[int, list[dict]] = {}
    for item in sorted(items, key=lambda i: (i["rcept_dt"], i["rcept_no"]), reverse=True):
        by_year.setdefault(_related_year(item), []).append({
            "date": f"{item['rcept_dt'][:4]}.{item['rcept_dt'][4:6]}.{item['rcept_dt'][6:]}",
            "title": (item.get("report_nm") or "").strip(), "kind": item.get("kind"),
            "kind_name": KIND_NAMES.get(item.get("kind"), "공시"),
            "corrected": "정정" in (item.get("report_nm") or "") or "정" in (item.get("rm") or ""),
            "rcept_no": item["rcept_no"], "url": DART_VIEW.format(item["rcept_no"]),
        })
    groups = []
    latest = years[-1]
    after = sorted(y for y in by_year if y > latest)
    if after:
        groups.append({"year": None, "title": f"{latest}년 이후 공시", "points": [], "annual": None,
                       "items": [i for y in reversed(after) for i in by_year[y]]})
    for year in reversed(years):
        annual = next((i for i in by_year.get(year, []) if i["kind"] == "A" and i["title"].replace("[기재정정]", "").startswith("사업보고서")), None)
        groups.append({"year": year, "title": f"{year}년", "points": change_points(metrics, year),
                       "annual": annual, "items": by_year.get(year, [])})
    fetched = disclosures.get("fetched_at")
    return {"available": True, "groups": groups, "fetched_at": fetched[:10] if fetched else None,
            "count": sum(len(g["items"]) for g in groups),
            "guide": "실적이 변한 이유는 서비스가 쓰지 않습니다. 해당 연도 사업보고서의 \"이사의 경영진단 및 분석의견\"과 "
                     "주요사항보고서 원문에서 직접 확인하세요."}


# --- 직접 고른 회사 비교 (PRD 6-7, F-28, C-51) ---------------------------------------------------
# 서비스가 업종 평균이나 순위를 만들지 않는다. 사용자가 고른 회사만, 같은 연도·같은 기준으로 나란히 둔다.
# "평균"은 고른 회사들의 단순 평균이라고 밝히고, 차이는 숫자로만 쓴다(강점·우수 같은 말을 쓰지 않는다).

COMPARE_GROUPS = (
    ("성장성", "어느 회사의 매출·이익이 더 빠르게 변했나?", ("revenue_growth", "operating_income_growth", "net_income_growth")),
    ("수익성", "수익성 지표는 회사마다 어떻게 다른가?", ("operating_margin", "net_margin", "roe", "roa")),
    ("안정성", "재무 구조는 어떻게 다른가?", ("debt_ratio", "current_ratio", "equity_ratio")),
    ("현금흐름", "현금 창출은 어떻게 다른가?", ("operating_cash_flow", "fcf")),
    ("규모", "회사 크기는 어느 정도인가?", ("revenue", "operating_income", "net_income")),
)
COMPARE_FACT_KEYS = ("operating_income_growth", "roe", "roa", "operating_margin", "debt_ratio", "operating_cash_flow")
COMPARE_AVERAGE_NOTE = "평균은 고른 {n}개사의 단순 평균입니다. 업종 전체의 평균이 아닙니다. 값이 없는 회사는 평균에서 뺐습니다."


def _compare_value(m: MetricValue | None) -> dict:
    if m is None:
        return {"status": "no_data", "display": "자료 없음", "value": None}
    if m.status != OK:
        return {"status": m.status, "display": m.label, "value": None}
    return {"status": OK, "display": readable_display(m), "value": Decimal(m.value)}


def _diff_text(key: str, a: Decimal, b: Decimal) -> str:
    if METRICS[key][0].unit == WON:
        return readable_won(abs(a - b))
    return f"{_q2(abs(a - b) * 100):,}%p"


def compare_companies(entries: list[dict], year: int) -> dict:
    """entries: [{"name", "metrics", "financial", "report_id", "years"}]. 첫 회사가 지금 보고 있는 회사다."""
    names = [e["name"] for e in entries]
    groups = []
    for title, question, keys in COMPARE_GROUPS:
        rows = []
        for key in keys:
            cells = [_compare_value(e["metrics"][key].get(year)) for e in entries]
            ok = [c["value"] for c in cells if c["value"] is not None]
            if all(c["status"] == NOT_APPLICABLE for c in cells):
                continue
            average = None
            if METRICS[key][0].unit != WON and len(ok) >= 2:
                mean = sum(ok) / len(ok)
                average = _percent(mean)
            rows.append({"metric_key": key, "name": _name(key),
                         "cells": [{"display": c["display"], "status": c["status"]} for c in cells],
                         "average": average})
        if rows:
            groups.append({"title": title, "question": question, "rows": rows})
    facts = []
    for key in COMPARE_FACT_KEYS:
        values = [(e["name"], e["metrics"][key].get(year)) for e in entries]
        ok = [(n, m) for n, m in values if m is not None and m.status == OK]
        if len(ok) < 2:
            continue
        listed = ", ".join(f"{n} {readable_display(m)}" for n, m in ok)
        nums = [Decimal(m.value) for _, m in ok]
        if len(ok) == 2:
            (n1, m1), (n2, m2) = ok
            if m1.value == m2.value:
                facts.append(f"{year}년 {_name(key)}: {listed}로 같다.")
                continue
            bigger = n1 if m1.value > m2.value else n2
            word = "많다" if METRICS[key][0].unit == WON else "높다"
            facts.append(f"{year}년 {_name(key)}: {listed}. {bigger}{'이' if _has_batchim(bigger) else '가'} "
                         f"{_diff_text(key, Decimal(m1.value), Decimal(m2.value))} {word}.")
        else:
            diff = _diff_text(key, max(nums), min(nums))
            facts.append(f"{year}년 {_name(key)}: {listed}. 가장 큰 값과 가장 작은 값의 차이는 "
                         f"{diff}{'이다' if diff.endswith('원') else '다'}.")
    mixed = len({e["financial"] for e in entries}) > 1
    # 5년 묶음 막대: 회사마다 색을 고정한다. 금액은 고른 회사 전체에 맞춘 한 차트 단위로 그린다
    years = list(range(year - 4, year + 1))
    won = [abs(m.value) for e in entries for m in e["metrics"]["operating_cash_flow"].values() if m.status == OK]
    plot_name, plot_divisor, plot_suffix = plot_unit(max(won, default=0))
    margin_key = "roa" if any(e["financial"] for e in entries) else "operating_margin"
    charts = []
    for key in ("roe", margin_key, "operating_income_growth", "operating_cash_flow"):
        series = []
        for e in entries:
            points = []
            for y in years:
                m = e["metrics"][key].get(y)
                points.append({"year": y, "plot": plot_value(m, plot_divisor) if m else None,
                               "readable": readable_display(m) if m else None, "label": m.label if m else "자료 없음"})
            series.append({"name": e["name"], "points": points})
        if any(p["plot"] is not None for s in series for p in s["points"]):
            is_won = METRICS[key][0].unit == WON
            charts.append({"metric_key": key, "title": _name(key), "years": years, "series": series,
                           "unit": {"name": plot_name, "suffix": plot_suffix} if is_won else {"name": "%", "suffix": "%"}})
    return {
        "year": year, "companies": [{"name": e["name"], "report_id": e["report_id"], "financial": e["financial"]} for e in entries],
        "groups": groups, "facts": facts, "charts": charts,
        "average_note": COMPARE_AVERAGE_NOTE.format(n=len(entries)),
        "mixed_note": "금융업과 비금융업 회사를 함께 골랐습니다. 매출액으로 나누는 지표와 유동비율은 금융업 회사에 해당하지 않아 "
                      "비교하지 않습니다. 부채비율도 업종에 따라 읽는 기준이 다릅니다." if mixed else None,
        "notice": NOTICE,
    }


# --- 배당 (PRD 6-5, F-31, C-58) ----------------------------------------------------------------
# DART가 공시한 값을 그대로 보인다. 이 서비스가 계산하지 않는다. 주가가 필요한 배당수익률은 넣지 않는다(C-51 ③).

_PERIOD_YEARS = (("thstrm", 0), ("frmtrm", 1), ("lwfr", 2))


def _dividend_number(text) -> Decimal | None:
    text = (text or "").replace(",", "").strip()
    if text in ("", "-"):
        return None
    try:
        return Decimal(text)
    except ArithmeticError:
        return None


def _dividend_row(rows: list[dict], *names: str, stock: str | None = None) -> dict | None:
    for name in names:
        for row in rows:
            if (row.get("se") or "").replace(" ", "") == name.replace(" ", "") and (stock is None or row.get("stock_knd") == stock):
                return row
    return None


def dividend_view(dividends: dict | None, years: list[int], fs_div: str) -> dict:
    """dividends: {보고서 사업연도: {"rows": [...], "fetched_at"}}. 최신 보고서 값을 먼저 쓴다(재무제표와 같은 규칙)."""
    basis = "연결" if fs_div == "CFS" else "별도"
    if not dividends or not any(d["rows"] for d in dividends.values()):
        return {"available": False, "note": "배당 자료를 받지 못했거나 DART에 공시된 배당 정보가 없습니다."}
    specs = (
        ("total", "현금배당금총액", ("현금배당금총액(백만원)",), None, "won_million"),
        ("per_share", "주당 현금배당금(보통주)", ("주당현금배당금(원)",), "보통주", "won"),
        ("payout", f"현금배당성향({basis})", (f"({basis})현금배당성향(%)", "현금배당성향(%)"), None, "percent"),
    )
    rows, sources = [], []
    for key, label, names, stock, kind in specs:
        cells = {}
        for report_year in sorted(dividends, reverse=True):
            row = _dividend_row(dividends[report_year]["rows"], *names, stock=stock)
            if row is None:
                continue
            if row.get("rcept_no") and row["rcept_no"] not in [s["rcept_no"] for s in sources]:
                sources.append({"report_name": f"{report_year} 사업보고서", "rcept_no": row["rcept_no"],
                                "url": f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={row['rcept_no']}"})
            for field_name, back in _PERIOD_YEARS:
                year = report_year - back
                if year in cells or year not in years:
                    continue
                raw = row.get(field_name)
                value = _dividend_number(raw)
                if value is None:
                    cells[year] = {"display": "-" if (raw or "").strip() == "-" else "자료 없음", "value": None}
                elif kind == "won_million":
                    cells[year] = {"display": readable_won(value * 1_000_000), "value": value}
                elif kind == "won":
                    cells[year] = {"display": f"{value:,.0f}원", "value": value}
                else:
                    cells[year] = {"display": f"{value:,.2f}%", "value": value}
        if cells:
            rows.append({"key": key, "label": label,
                         "cells": [{"year": y, "display": cells[y]["display"] if y in cells else "자료 없음"} for y in years],
                         "_values": {y: c["value"] for y, c in cells.items()}})
    if not rows:
        return {"available": False, "note": "DART 배당 자료에 현금배당금·배당성향 항목이 없습니다."}
    facts = []
    latest = years[-1]
    payout = next((r for r in rows if r["key"] == "payout"), None)
    if payout and payout["_values"].get(latest) is not None:
        v = payout["_values"][latest]
        facts.append(f"{latest}년 현금배당성향({basis})은 {v:,.2f}%다. 당기순이익 100원 가운데 약 {v.quantize(Decimal('1'), ROUND_HALF_UP)}원을 "
                     "현금 배당으로 나눴다는 뜻이다.")
        before = payout["_values"].get(latest - 1)
        if before is not None and before != v:
            facts.append(f"전년({latest - 1}년 {before:,.2f}%)보다 {abs(v - before):,.2f}%p {'높아졌다' if v > before else '낮아졌다'}. "
                         "배당금이 달라졌는지, 순이익이 달라졌는지 함께 본다.")
    total = next((r for r in rows if r["key"] == "total"), None)
    if total:
        paid = [y for y in years if total["_values"].get(y) not in (None, 0)]
        if paid:
            facts.append(f"최근 {len(years)}년 가운데 {len(paid)}개 연도에 현금 배당을 했다.")
    gauge = None
    if payout and payout["_values"].get(latest) is not None:
        gauge = {"value": str(payout["_values"][latest]), "label": f"{latest}년 {payout['label']}"}
    for r in rows:
        r.pop("_values")
    return {"available": True, "rows": rows, "facts": facts, "sources": sources, "years": years, "gauge": gauge,
            "note": "DART \"배당에 관한 사항\"에 공시된 값을 그대로 보입니다(이 서비스가 계산하지 않음). 배당성향은 "
                    "현금배당금총액을 지배기업 소유주 몫 당기순이익으로 나눈 값이라, 카드의 당기순이익(비지배지분 포함)과 다를 수 있습니다. "
                    "주가가 필요한 배당수익률은 보이지 않습니다."}


# --- 분석 리포트 파일 (PRD 6-11, F-34, C-60) -----------------------------------------------------
# 조언1 ⑦의 구성. 문장은 화면의 사실 문장을 그대로 쓰고 새 평가 문장을 만들지 않는다.

def _md_cell(text) -> str:
    return str(text if text is not None else "").replace("|", "\\|").replace("\n", " ")


def _card_table(cards: list[dict], years: list[int]) -> list[str]:
    head = ["지표", *[str(y) for y in years], "전년 대비"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for c in cards:
        if not c.get("applicable", True):
            continue
        by_year = {p["year"]: (p.get("readable") or p.get("label") or "") for p in c["series"]}
        change = c.get("change") or {}
        delta = change.get("percent") or change.get("points") or change.get("absolute_readable") or change.get("label") or ""
        lines.append("| " + " | ".join(_md_cell(x) for x in [c["name"], *[by_year.get(y, "") for y in years], delta]) + " |")
    return lines


def export_report(body: dict) -> str:
    h = body["header"]
    years = h["years"]
    sections = {s["key"]: s for s in body["sections"]}
    profile = h.get("profile") or {}
    out = [f"# {h['corp_name']} 기업 분석 리포트 ({years[0]}~{h['latest_year']}년, {h['fs_div_name']})", "",
           f"> {NOTICE}. 숫자는 DART 사업보고서에서 가져와 코드로 계산했고, 문장은 숫자의 변화만 적었습니다.", ""]
    out += ["## 1. 기업 개요", ""]
    facts = [f"회사: {h['corp_name']}" + (f" ({h['stock_code']})" if h.get("stock_code") else ""),
             f"기준: {h['latest_year']}년 사업보고서, {h['fs_div_name']} 재무제표, 금액은 조·억 단위로 반올림(원문 단위 {h['display_unit']['name']})"]
    if profile.get("market"):
        facts.append(f"시장: {profile['market']}")
    if (h.get("sector") or {}).get("name"):
        facts.append(f"업종 구분: {h['sector']['name']} (일부 지표는 이 업종에 해당하지 않아 뺐습니다)")
    if profile.get("induty_code"):
        facts.append(f"업종코드: {profile['induty_code']} (한국표준산업분류)")
    out += [f"- {f}" for f in facts] + [""]
    out += ["### 핵심 숫자", "", "| 항목 | 값 | 전년 대비 |", "|---|---|---|"]
    for s in body["summary"]:
        change = s.get("change") or {}
        delta = change.get("percent") or change.get("points") or change.get("label") or ""
        out.append(f"| {_md_cell(s['name'])} | {_md_cell(s.get('readable') or s.get('label'))} | {_md_cell(delta)} |")
    out.append("")
    number = 2
    for key, title in (("B", "성장성"), ("C", "수익성"), ("D", "안정성"), ("E", "현금흐름")):
        s = sections[key]
        out += [f"## {number}. {title} 분석", "", f"**{s['question']}** {s['answer']}", ""]
        out += _card_table(s["cards"], years) + [""]
        if s.get("notice"):
            out += [f"> {s['notice']}", ""]
        if s.get("not_applicable"):
            out += ["이 회사에 맞지 않아 뺀 지표: " + ", ".join(f"{n['name']}({n['reason']})" for n in s["not_applicable"]), ""]
        if key == "E":
            w = s.get("waterfall") or {}
            if w.get("fact"):
                out += [f"- {w['fact']}", ""]
            d = s.get("dividends") or {}
            if d.get("available"):
                out += ["### 배당", "", "| 항목 | " + " | ".join(str(y) for y in d["years"]) + " |", "|---|" + "---|" * len(d["years"])]
                out += ["| " + " | ".join(_md_cell(x) for x in [r["label"], *[c["display"] for c in r["cells"]]]) + " |" for r in d["rows"]]
                out += [""] + [f"- {f}" for f in d["facts"]] + ["", f"> {d['note']}", ""]
        number += 1
    out += [f"## {number}. 분석 요약 (데이터에 근거한 주요 사실)", ""]
    for title, items in (("숫자 사이의 관계", sections["A"].get("relations", [])),
                         ("이어서 나타난 변화", sections["F"].get("trends", [])),
                         ("전년 대비 눈여겨 확인할 변화", sections["F"].get("watch", []))):
        if items:
            out += [f"### {title}", ""] + [f"- {i}" for i in items] + [""]
    timeline = body.get("timeline") or {}
    if timeline.get("available"):
        out += [f"## {number + 1}. 연도별 변동과 확인할 공시", "", timeline["guide"], ""]
        for g in timeline["groups"]:
            if g.get("year") is None:
                continue
            changes = ", ".join(f"{p['name']} {p['text']}" for p in g["points"]) or "전년 비교 없음"
            annual = g.get("annual")
            title = annual["title"].replace("[", "\\[").replace("]", "\\]") if annual else ""  # 링크 글자 안의 대괄호
            link = f" · [{title}]({annual['url']})" if annual else ""
            out.append(f"- **{g['year']}년**: {changes}{link}")
        out.append("")
        number += 1
    out += [f"## {number + 1}. 함께 확인할 공시 항목", ""] + [f"- {c}" for c in sections["F"].get("checklist", [])] + [""]
    out += ["## 출처", ""]
    out += [f"- DART {s['report_name']} (접수번호 {s['rcept_no']}): {s['source_url']}" for s in h["sources"]]
    out += ["", f"> {NOTICE}. 이 리포트는 숫자의 변화만 적은 것이며, 기업이나 주식에 대한 평가나 투자 권유가 아닙니다."]
    return "\n".join(out) + "\n"


# --- 가치평가 계산 연습 (C-67) ----------------------------------------------------------------
# 이 서비스는 주가를 가져오지 않는다. 사용자가 넣은 주가로 PER·PBR을 계산해 보이고, 높다·낮다를 판정하지 않는다.

VALUATION_READING = {
    "per": "주가가 1년 동안의 주당이익(EPS)의 몇 배인지. 이익이 지금과 같다면 주가만큼 버는 데 몇 년이 걸리는지로 읽기도 한다.",
    "pbr": "주가가 장부상 주당순자산(BPS)의 몇 배인지. 1배이면 주가와 장부상 주당순자산이 같다.",
    "earnings_yield": "EPS ÷ 주가. PER을 뒤집은 값으로, 주가 100원당 1년 이익이 몇 원인지다. 금리와 나란히 놓고 보는 경우가 있다.",
}
VALUATION_NOTICE = ("주가는 사용자가 넣은 값이며 이 서비스는 주가를 가져오지 않는다. EPS·BPS는 사업보고서 기준(연말)이라 "
                    "지금 주가와 시점이 다르다. 이 계산으로 주가가 높다·낮다를 판단하지 않는다.")


def _share_total(shares: dict | None) -> tuple[Decimal | None, str | None]:
    rows = (shares or {}).get("rows") or []
    total = next((r for r in rows if (r.get("se") or "").strip() == "합계"), None)
    if total is None:
        return None, None
    return _dividend_number(total.get("distb_stock_co")), total.get("rcept_no")


def valuation_base(series: Series, shares: dict | None, sources: dict[int, dict]) -> dict:
    """가치평가 연습의 재료: 최근 연도 EPS(기본주당이익, 공시 값), BPS(자본 ÷ 유통주식 수, 계산 값)."""
    year = series.years[-1]
    eps = series.amount(year, "eps_basic")
    equity_key = "equity_owners" if series.amount(year, "equity_owners") is not None else "total_equity"
    equity = series.amount(year, equity_key)
    count, shares_rcept = _share_total(shares)
    report = sources.get(year, {})
    out = {"year": year, "fs_div_name": FS_DIV_NAMES[series.fs_div], "notice": VALUATION_NOTICE, "reading": VALUATION_READING,
           "eps": None, "bps": None, "shares": None,
           "source": {"report_name": report.get("report_name"), "rcept_no": report.get("rcept_no"), "url": report.get("source_url")}}
    if eps is not None:
        point = series.point(year, "eps_basic")
        out["eps"] = {"value": str(eps), "display": f"{eps:,}원", "account": point.account_nm if point else "기본주당이익"}
    if count:
        out["shares"] = {"value": str(count), "display": f"{count:,.0f}주", "basis": "보통주·우선주 유통주식 수 합계(자기주식 제외)",
                         "rcept_no": shares_rcept}
    if equity is not None and count:
        bps = (Decimal(equity) / count).quantize(Decimal("1"), ROUND_HALF_UP)
        name = "지배기업 소유주지분" if equity_key == "equity_owners" else "자본총계"
        out["bps"] = {"value": str(bps), "display": f"{bps:,}원", "formula": f"{name} ÷ 유통주식 수",
                      "substitution": f"{readable_won(equity)} ÷ {count:,.0f}주"}
    out["available"] = out["eps"] is not None or out["bps"] is not None
    if not out["available"]:
        out["note"] = "기본주당이익과 주식 수를 공시에서 찾지 못해 계산 연습을 할 수 없습니다."
    return out


def _times(value: Decimal) -> str:
    return f"{_q2(value):,}배"


def valuation_result(base: dict, price: int, macro: dict | None) -> dict:
    """사용자가 넣은 주가로 PER·PBR·이익수익률. 문장은 숫자를 바꿔 말할 뿐 판정하지 않는다."""
    p = Decimal(price)
    out = {"price": f"{price:,}원", "year": base["year"], "items": [], "notice": base["notice"]}
    eps = Decimal(base["eps"]["value"]) if base.get("eps") else None
    bps = Decimal(base["bps"]["value"]) if base.get("bps") else None
    if eps is None:
        out["items"].append({"key": "per", "name": "PER", "display": "계산할 수 없음", "label": "주당이익(EPS)을 공시에서 찾지 못함"})
    elif eps <= 0:
        out["items"].append({"key": "per", "name": "PER", "display": "산출 불가", "label": "주당이익이 0 이하(손실)라 PER을 계산하지 않는다"})
    else:
        per = p / eps
        out["items"].append({"key": "per", "name": "PER", "display": _times(per), "formula": "주가 ÷ 주당이익(EPS)",
                             "substitution": f"{price:,}원 ÷ {eps:,}원", "reading": base["reading"]["per"]})
        ey = eps / p
        out["items"].append({"key": "earnings_yield", "name": "이익수익률", "display": _percent(ey), "formula": "주당이익 ÷ 주가 × 100",
                             "substitution": f"{eps:,}원 ÷ {price:,}원 × 100", "reading": base["reading"]["earnings_yield"]})
    if bps is None:
        out["items"].append({"key": "pbr", "name": "PBR", "display": "계산할 수 없음", "label": "주당순자산(BPS)을 계산할 자료가 없음"})
    elif bps <= 0:
        out["items"].append({"key": "pbr", "name": "PBR", "display": "산출 불가", "label": "주당순자산이 0 이하라 PBR을 계산하지 않는다"})
    else:
        out["items"].append({"key": "pbr", "name": "PBR", "display": _times(p / bps), "formula": "주가 ÷ 주당순자산(BPS)",
                             "substitution": f"{price:,}원 ÷ {bps:,}원", "reading": base["reading"]["pbr"]})
    ktb10 = next((r for r in (macro or {}).get("rows", []) if r["key"] == "ktb10"), None)
    cell = next((c for c in (ktb10 or {}).get("cells", []) if c["year"] == base["year"] and c.get("value")), None)
    if cell and eps is not None and eps > 0:
        out["macro_fact"] = (f"{base['year']}년 국고채 10년 금리(연평균)는 {cell['display']}이고, 이 주가로 계산한 이익수익률은 "
                             f"{_percent(eps / p)}다. 두 숫자를 나란히 볼 수 있을 뿐, 어느 쪽이 낫다는 뜻은 아니다.")
    return out


# --- 같은 해의 거시 환경 (C-67) ---------------------------------------------------------------

MACRO_LINKS = (
    ("기준금리·국고채 금리가 오를 때", "빌린 돈의 이자비용이 늘어 순이익과 이자보상배율이 줄어들 수 있다(총차입금 카드)",
     "미래 이익을 할인하는 금리가 올라, 같은 이익이어도 PER이 낮게 매겨지는 경향이 있다는 설명이 있다"),
    ("물가가 오를 때", "판매 가격이 오르면 매출이 커지고, 원가도 함께 오르면 영업이익률이 달라진다",
     "물가가 금리에 영향을 주는 경로로 간접적으로 이어진다"),
    ("은행(금융업)에서", "금리 변화가 이자수익과 이자비용에 함께 영향을 주어 순이자마진(NIM)이 달라진다",
     "주당순자산(BPS)에 견준 PBR로 보는 경우가 많다"),
)
MACRO_GUIDE = ("거시 지표를 회사 숫자와 같은 해에 나란히 놓은 것은 시기를 맞춰 보라는 뜻일 뿐, 거시 지표가 이 회사 숫자의 원인이라는 뜻이 아니다. "
               "원인은 사업보고서의 \"이사의 경영진단 및 분석의견\"에서 확인한다.")


def macro_view(macro: dict | None, enabled: bool, years: list[int], metrics: dict, financial: bool) -> dict:
    """연도별: 기준금리(연말), 소비자물가 상승률(전년 대비, 지수로 계산), 국고채 3년·10년(연평균) + 같은 해의 회사 지표."""
    links = [{"change": a, "company": b, "valuation": c} for a, b, c in MACRO_LINKS]
    if not macro or not any(macro.get(k) for k in ("base_rate", "cpi_index", "ktb3", "ktb10")):
        note = ("한국은행 ECOS 인증키(.env의 ECOS_API_KEY)가 없어 거시 지표를 받지 않았습니다. 키를 넣고 \"다시 가져오기\"를 누르면 채워집니다."
                if not enabled else "거시 지표를 아직 받지 못했습니다. \"다시 가져오기\"를 누르면 다시 받습니다.")
        return {"available": False, "note": note, "links": links, "guide": MACRO_GUIDE}

    def value(key, year):
        raw = ((macro.get(key) or {}).get("values") or {}).get(str(year))
        return Decimal(raw) if raw not in (None, "") else None

    rows = []
    for key, label, basis in (("base_rate", "한국은행 기준금리", "연말"), ("ktb3", "국고채 3년 금리", "연평균"),
                              ("ktb10", "국고채 10년 금리", "연평균")):
        cells = []
        for y in years:
            v = value(key, y)
            cells.append({"year": y, "value": None if v is None else str(v), "display": "자료 없음" if v is None else f"{v:,.2f}%"})
        rows.append({"key": key, "label": label, "basis": basis, "cells": cells})
    cpi_cells = []
    for y in years:
        cur, prev = value("cpi_index", y), value("cpi_index", y - 1)
        rate = None if cur is None or prev is None or prev == 0 else (cur / prev - 1) * 100
        cpi_cells.append({"year": y, "value": None if rate is None else str(_q2(rate)),
                          "display": "자료 없음" if rate is None else f"{_q2(rate):,}%"})
    rows.insert(1, {"key": "cpi", "label": "소비자물가 상승률", "basis": "전년 대비, 소비자물가지수(2020=100)로 계산", "cells": cpi_cells})
    company_keys = ("operating_income_growth", "roa" if financial else "operating_margin", "roe", "debt_ratio")
    company = [{"key": k, "label": _name(k), "cells": [{"year": y, "display": _value_or_label(metrics[k][y])} for y in years]}
               for k in company_keys]
    facts = []
    base = rows[0]["cells"]
    known = [c for c in base if c["value"] is not None]
    if len(known) >= 2:
        facts.append(f"한국은행 기준금리(연말)는 {known[0]['year']}년 {known[0]['display']}에서 {known[-1]['year']}년 {known[-1]['display']}로 변했다.")
    ktb = [c for c in rows[3]["cells"] if c["value"] is not None]
    if ktb:
        top = max(ktb, key=lambda c: Decimal(c["value"]))
        facts.append(f"국고채 10년 금리(연평균)가 이 기간에 가장 높았던 해는 {top['year']}년({top['display']})이다.")
    fetched = max((m.get("fetched_at") or "" for m in macro.values()), default="")
    return {"available": True, "rows": rows, "company": company, "facts": facts, "links": links, "guide": MACRO_GUIDE,
            "source": {"name": "한국은행 경제통계시스템(ECOS)", "url": "https://ecos.bok.or.kr",
                       "tables": "722Y001 기준금리, 901Y009 소비자물가지수, 721Y001 시장금리(국고채)", "fetched_at": fetched[:10]}}
