"""질문 도우미: 리포트 문맥 만들기, 지시문, 코드 검사 (docs/08, DECISIONS.md D-20).

원칙
- 언어 모델에는 이미 계산된 표시값과 출처, 용어 정의만 넘긴다. 재무제표 원본은 넘기지 않는다(PRD 원칙 1).
- 학습 모드에서 아직 열리지 않은 카드의 값은 넘기지 않는다(C-27). 리포트 응답에서 이미 빠져 있다.
- 답은 정해진 JSON 형식으로 받고, 화면에 보내기 전에 코드가 검사한다:
  숫자 대조, 인용 확인, 금지 표현, 학습 모드 정답 노출.
"""

from __future__ import annotations

import json
import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from ratios.glossary import TERMS

KINDS = ("answer", "not_in_data", "out_of_scope", "investment", "hidden_answer")
NOTICE_TEMPLATE = "질문과 이 리포트의 공시 숫자가 {provider}로 보내집니다. 개인정보를 적지 마세요. 학습용이며 투자 판단 자료가 아님."
NOTICE = NOTICE_TEMPLATE.format(provider="외부 AI 서비스")
ALLOWED_REFERENCE_NUMBERS = ("유동비율 200%(교과서 통념, 업종마다 다름)",)  # docs/05 검토 기록

FIXED = {
    "investment": "이 서비스는 투자 판단이나 회사 평가를 하지 않습니다. 대신 이 리포트에서 확인할 수 있는 사실을 물어봐 주세요. "
                  "예: \"매출과 이익은 몇 년 동안 어떻게 변했나?\", \"이익만큼 실제 현금이 들어왔나?\", \"부채비율은 어떻게 변했나?\"",
    "check_failed": "숫자를 확인하지 못해 답을 보여 주지 않습니다. 카드의 산식과 근거를 확인해 주세요.",
    "timeout": "답을 만들지 못했습니다(시간 초과). 카드의 설명을 확인해 주세요.",
    "refusal": "이 질문에는 답을 만들지 않았습니다. 리포트의 숫자나 용어에 대해 물어봐 주세요.",
    "unavailable": "질문 도우미에 연결하지 못했습니다. 잠시 뒤 다시 시도해 주세요.",
    "unavailable_quota": "AI 서비스 계정의 사용 한도(크레딧)가 부족해 답을 만들지 못했습니다. "
                         "OpenAI는 platform.openai.com의 Billing과 프로젝트 사용 한도를 확인해 주세요.",
    "unavailable_auth": "AI 서비스 키가 맞지 않아 답을 만들지 못했습니다. .env의 키를 확인하고 서버를 다시 켜 주세요.",
}

BANNED = ("매수", "매도", "추천", "저평가", "고평가", "유망", "목표 주가", "목표주가", "적정 주가", "적정주가", "우수",
          "양호", "좋은 회사", "나쁜 회사", "좋은 기업", "나쁜 기업", "투자 적합", "투자할 만", "투자 가치", "긍정적", "부정적",
          "안전한 회사", "위험한 회사")
_INVESTMENT = re.compile(r"사도|살까|살 만|사야|팔까|팔아야|매수|매도|투자해|투자할|주가|목표가|오를까|떨어질까|"
                         r"좋은 (회사|기업)|나쁜 (회사|기업)|유망|저평가|고평가|추천해")


class AssistantTimeout(Exception):
    pass


class AssistantRefusal(Exception):
    pass


class AssistantUnavailable(Exception):
    """reason: "quota"(사용 한도·크레딧 부족), "auth"(키가 맞지 않음), "other"."""

    def __init__(self, detail: str = "", reason: str = "other"):
        super().__init__(detail)
        self.reason = reason


def is_investment_question(question: str) -> bool:
    """투자 판단을 묻는 질문은 언어 모델을 부르지 않고 고정 문구로 답한다(PRD 원칙 3)."""
    return bool(_INVESTMENT.search(question or ""))


# --- 문맥 ------------------------------------------------------------------------------

def build_context(body: dict) -> dict:
    """GET /api/reports/{id} 응답으로 언어 모델에 넘길 문맥을 만든다. 응답에서 숨긴 값은 여기에도 없다."""
    header = body.get("header") or {}
    context = {
        "mode": body.get("mode", "learning"),
        "company": {"corp_name": header.get("corp_name"), "stock_code": header.get("stock_code"),
                    "fs_div": header.get("fs_div_name"), "report": header.get("report_name")},
        "glossary": [{"term": term, "definition": entry.basic} for term, entry in TERMS.items()],
        "reference_numbers": list(ALLOWED_REFERENCE_NUMBERS),
    }
    if body.get("sections") is not None:
        context["years"] = header.get("years")
        context["unit"] = {"exact": header.get("display_unit", {}).get("name"),
                           "readable_note": header.get("display_unit", {}).get("readable_note")}
        context["sources"] = [{"report": s.get("report_name"), "rcept_no": s.get("rcept_no")}
                              for s in header.get("sources", [])]
        context["metrics"] = [_analysis_metric(section, card) for section in body["sections"] for card in section["cards"]]
        context["section_answers"] = [{"question": s["question"], "answer": s["answer"]} for s in body["sections"]]
        facts = {s["key"]: s for s in body["sections"]}
        context["facts"] = {"recent": facts["A"].get("facts", []), "relations": facts["A"].get("relations", []),
                            "trends": facts["F"].get("trends", []), "watch": facts["F"].get("watch", []),
                            "checklist": facts["F"].get("checklist", [])}
        context["sector"] = {"name": (header.get("sector") or {}).get("name"),
                             "notices": [s["notice"] for s in body["sections"] if s.get("notice")],
                             "not_applicable": [n for s in body["sections"] for n in s.get("not_applicable", [])]}
        dividends = facts.get("E", {}).get("dividends") or {}
        if dividends.get("available"):
            context["dividends"] = {"rows": [{"label": r["label"], "by_year": {str(c["year"]): c["display"] for c in r["cells"]}}
                                             for r in dividends["rows"]],
                                    "facts": dividends["facts"], "note": dividends["note"]}
        context["disclosures"] = _disclosure_context(body.get("timeline") or {})
    else:
        context["periods"] = header.get("periods")
        context["unit"] = {"exact": (header.get("display_unit") or {}).get("name")}
        context["accounts"] = [{"label": a["label"], **{k: (v or {}).get("display") for k, v in a["amounts"].items()}}
                               for a in body.get("accounts", [])]
        context["metrics"] = [_learning_metric(card) for card in body.get("cards", [])]
    return context


def _analysis_metric(section: dict, card: dict) -> dict:
    return {
        "metric_key": card["metric_key"], "name": card["name"], "section": section["title"], "unit": card["unit"],
        "formula": card["formula"], "basis": card["basis"],
        "latest": {"year": card["year"], "value": (card.get("value") or {}).get("readable") or card.get("label"),
                   "exact": (card.get("value") or {}).get("display"), "change": _change_text(card.get("change") or {}),
                   "plain": card.get("plain"), "rank": card.get("rank"), "substitution": card.get("substitution")},
        "by_year": [{"year": p["year"], "value": p.get("readable") or p.get("label"), "exact": p.get("display")}
                    for p in card.get("series", [])],
        "source": (card.get("source") or {}).get("accounts"),
        "facts": (card.get("detail") or {}).get("facts", []),
        "checks": (card.get("detail") or {}).get("checks", []),
    }


DISCLOSURES_PER_YEAR = 8


def _disclosure_context(timeline: dict) -> list[dict]:
    """공시 타임라인을 문맥으로. 연도마다 변동 포인트, 사업보고서, 주요사항보고 제목(최대 8건). 제목은 확인할 곳이지 원인이 아니다."""
    out = []
    for g in timeline.get("groups", []):
        if g.get("year") is None:
            continue
        annual = g.get("annual")
        out.append({
            "year": g["year"],
            "changes": [f"{p['name']} {p['text']}" for p in g.get("points", [])],
            "annual_report": {"title": annual["title"], "rcept_no": annual["rcept_no"]} if annual else None,
            "major_reports": [{"title": i["title"], "date": i["date"], "rcept_no": i["rcept_no"]}
                              for i in g.get("items", []) if i.get("kind") == "B"][:DISCLOSURES_PER_YEAR],
        })
    return out


def _learning_metric(card: dict) -> dict:
    value = card.get("value")
    return {
        "metric_key": card["ratio_key"], "name": card["name"], "unit": card["unit"], "formula": card["formula_text"],
        "value": value["display"] if value else ("계산 불가" if card.get("unavailable") else "아직 풀지 않음(값을 알려 주지 않는다)"),
        "substitution": card.get("substitution"), "fact_sentence": card.get("fact_sentence"),
        "by_year": [],
    }


def _change_text(change: dict) -> str | None:
    if change.get("points"):
        return f"전년 대비 {change['points']}"
    if change.get("absolute_readable"):
        return f"전년 대비 {change['absolute_readable']}" + (f" ({change['percent']})" if change.get("percent") else "")
    return change.get("label")


# --- 지시문 ----------------------------------------------------------------------------

INSTRUCTIONS = """너는 "공시로 배우는 재무제표"의 질문 도우미다. 기업분석을 처음 하는 대학생과 취업 준비생이 읽는다.

답의 재료는 아래 <report> JSON뿐이다. 그 밖의 숫자를 쓰지 않는다.
- 숫자는 <report>에 있는 값을 그대로 옮긴다. 새로 계산하거나 다른 단위로 바꾸지 않는다. 반올림이 필요하면 "약"을 붙인다.
- text에 쓴 숫자는 numbers에 빠짐없이 적는다. 인용한 지표는 cited에 metric_key와 year로 적는다.
- 용어를 설명할 때는 glossary의 정의를 쓴다. 정의를 새로 만들지 않는다.
- 회사가 좋다·나쁘다, 사도 된다, 저평가·고평가, 유망, 목표 주가 같은 평가나 투자 판단을 하지 않는다. 그런 질문이면 kind를 "investment"로 하고 확인할 수 있는 사실을 안내한다.
- 숫자가 왜 변했는지(원인)는 <report>에 없다. 지어내지 않는다. kind를 "not_in_data"로 하고, 숫자 변화만 말한 뒤 사업보고서의 "II. 사업의 내용"이나 "이사의 경영진단 및 분석의견"에서 확인하라고 see_also에 적는다.
- 다른 회사, 주가, 뉴스, 이 리포트에 없는 연도는 kind를 "out_of_scope"로 하고 그렇다고 말한다.
- 값이 "아직 풀지 않음"인 지표의 답을 요구하면 값을 말하지 않는다. kind를 "hidden_answer"로 하고 산식과 생각할 방향만 준다.
- 쉬운 한국어 평서문으로 2~4문장. 사실을 말할 때는 연도를 함께 쓴다.
- text는 이 순서로 쓴다: ① 질문과 관련된 숫자 → ② 두 숫자의 관계(예: 영업활동현금흐름이 영업이익보다 얼마 많았다) → ③ 더 확인할 항목(예: "수익성이 달라진 원인을 판단하려면 이자이익, 수수료이익, 대손충당금 등 손익 세부 항목을 확인해야 합니다"). 지표의 checks에 있는 항목을 쓴다.
- see_also에는 확인할 곳을 적는다. disclosures에 그 해의 사업보고서나 주요사항보고서가 있으면 제목과 접수번호를 그대로 적는다(예: "사업보고서 (2025.12) 접수번호 20260310002820"). 공시 제목은 확인할 곳일 뿐이다. 그 공시가 숫자 변화의 원인이라고 말하지 않는다.
- <report>의 자료로 답할 수 없으면 kind를 "not_in_data"로 하고 text를 "이 리포트의 자료로는 분석할 수 없습니다."로 시작한다. 그다음 확인할 공시를 안내한다.
- sector.notices가 있으면(예: 금융업) 그 안내를 따라 읽는다. not_applicable에 있는 지표는 값을 만들지 않는다."""


NOT_IN_DATA_LEAD = "이 리포트의 자료로는 분석할 수 없습니다."
# 분석 모드 추천 질문(PRD 6-10). 리포트에 배당 자료가 있으면 배당 질문을 더한다
ANALYSIS_SUGGESTIONS = ("최근 5년간 매출과 이익은 어떻게 변했나?", "이익만큼 현금이 들어왔나?", "부채비율은 어떻게 읽어야 하나?")
DIVIDEND_SUGGESTION = "배당은 당기순이익의 몇 %였나?"
CHANGE_SUGGESTION = "{year}년 숫자가 크게 변한 이유는 어디서 확인하나?"


def suggestions(body: dict) -> list[str]:
    """분석 리포트의 추천 질문. 숫자가 가장 크게 변한 해가 있으면 그 해의 확인 질문을 더한다."""
    items = list(ANALYSIS_SUGGESTIONS)
    sections = {s["key"]: s for s in body.get("sections", [])}
    if (sections.get("E", {}).get("dividends") or {}).get("available"):
        items.append(DIVIDEND_SUGGESTION)
    for group in (body.get("timeline") or {}).get("groups", []):
        if group.get("year") and any(p.get("direction") == "down" for p in group.get("points", [])):
            items.append(CHANGE_SUGGESTION.format(year=group["year"]))
            break
    return items


def finalize_text(answer: dict) -> str:
    """검사를 통과한 답의 마지막 손질: 자료가 없다는 답은 정해진 첫 문장으로 시작한다."""
    text = answer["text"].strip()
    if answer.get("kind") == "not_in_data" and not text.startswith(NOT_IN_DATA_LEAD):
        text = f"{NOT_IN_DATA_LEAD} {text}"
    return text


def system_blocks(context: dict) -> list[dict]:
    """지시문 + 리포트 문맥. 둘 다 같은 리포트에서는 바뀌지 않으므로 캐시한다. 바뀌는 값(시각 등)을 넣지 않는다."""
    report = json.dumps(context, ensure_ascii=False, sort_keys=True)
    return [
        {"type": "text", "text": INSTRUCTIONS},
        {"type": "text", "text": f"<report>\n{report}\n</report>", "cache_control": {"type": "ephemeral"}},
    ]


ANSWER_SCHEMA = {
    "type": "object",
    "properties": {
        "kind": {"type": "string", "enum": list(KINDS)},
        "text": {"type": "string"},
        "cited": {"type": "array", "items": {
            "type": "object",
            "properties": {"metric_key": {"type": "string"}, "year": {"type": "integer"}},
            "required": ["metric_key", "year"], "additionalProperties": False}},
        "numbers": {"type": "array", "items": {"type": "string"}},
        "see_also": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["kind", "text", "cited", "numbers", "see_also"],
    "additionalProperties": False,
}


def feedback_message(problems: list[str]) -> str:
    return (f"방금 답이 코드 검사에 걸렸다({', '.join(problems)}). <report>에 있는 숫자만 쓰고, text에 쓴 숫자를 numbers에 "
            "모두 적고, cited에는 <report>에 있는 metric_key와 연도만 쓰고, 평가나 투자 판단 표현 없이 같은 형식으로 다시 답하라.")


# --- 코드 검사 --------------------------------------------------------------------------

_NUMBER = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(%p|%|조|억|만|원|배|회|년|번째|개|가지|월|일|위|곳|기)?")
_COUNT_UNITS = {"번째", "개", "가지", "월", "일", "위", "곳", "년", "기"}


def _normalize(number: str) -> str:
    return number.replace(",", "")


def _numbers_in(text: str) -> list[tuple[str, str | None]]:
    return [(_normalize(m.group(1)), m.group(2)) for m in _NUMBER.finditer(text or "")]


def _is_count(number: str, unit: str | None, years: set[str]) -> bool:
    """연도와 횟수·순서(2년 연속, 3번째, 12월)는 재무 숫자가 아니므로 문맥 대조에서 뺀다."""
    if number in years:
        return True
    if "." in number:
        return False
    return int(number) <= 12 and (unit in _COUNT_UNITS or unit is None)


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


def allowed_numbers(context: dict) -> set[str]:
    """문맥에 나온 모든 숫자와, 소수의 반올림 형태(소수 첫째 자리, 정수)."""
    allowed: set[str] = set()
    for text in _strings(context):
        for number, _ in _numbers_in(text):
            allowed.add(number)
            if "." in number:
                try:
                    value = Decimal(number)
                except InvalidOperation:
                    continue
                allowed.add(str(value.quantize(Decimal("0.1"), ROUND_HALF_UP)))
                allowed.add(str(value.quantize(Decimal("1"), ROUND_HALF_UP)))
    allowed.update(str(y) for y in context.get("years") or [])
    return allowed


def _years(context: dict) -> set[str]:
    years = {str(y) for y in context.get("years") or []}
    for metric in context.get("metrics", []):
        years.update(str(p["year"]) for p in metric.get("by_year", []))
        if metric.get("latest"):
            years.add(str(metric["latest"]["year"]))
    return years


def check_answer(answer: dict, context: dict, hidden: set[str] | None = None) -> list[str]:
    """화면에 보내기 전 검사. 문제가 없으면 빈 목록."""
    problems: list[str] = []
    if answer.get("kind") not in KINDS:
        problems.append("invalid_kind")
    text = answer.get("text") or ""
    allowed, years = allowed_numbers(context), _years(context) | {str(y) for y in range(2015, 2031)}
    financial = {n for n, unit in _numbers_in(text) if not _is_count(n, unit, years)}
    listed = {_normalize(n) for raw in answer.get("numbers") or [] for n, _ in _numbers_in(raw)}
    if any(n not in allowed for n in financial | listed):
        problems.append("unknown_number")
    if financial - listed:
        problems.append("numbers_not_listed")
    metrics = {m["metric_key"]: m for m in context.get("metrics", [])}
    for cite in answer.get("cited") or []:
        metric = metrics.get(cite.get("metric_key"))
        cited_years = {p["year"] for p in metric.get("by_year", [])} | ({metric["latest"]["year"]} if metric and
                                                                           metric.get("latest") else set()) if metric else set()
        if metric is None or (cited_years and cite.get("year") not in cited_years):
            problems.append("unknown_citation")
            break
    if any(word in text for word in BANNED):
        problems.append("banned_expression")
    if hidden and any(h in {n for n, _ in _numbers_in(text)} for h in hidden):
        problems.append("hidden_answer")
    return problems
