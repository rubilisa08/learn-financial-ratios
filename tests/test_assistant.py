"""질문 도우미 테스트: 문맥 만들기, 코드 검사, 질문 API (docs/08, D-20).

실제 언어 모델을 부르지 않는다. 정해 둔 답을 차례로 돌려주는 가짜 클라이언트를 쓴다.
기대값(정답 숫자)은 손 기록과 원본 응답에서 계산한 값(test_web_analysis.py와 같음)이다.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from ratios.assistant import (
    AssistantRefusal,
    AssistantTimeout,
    allowed_numbers,
    build_context,
    check_answer,
    is_investment_question,
)
from ratios.service import Settings
from ratios.web.app import create_app

from test_web_analysis import FakeDart


def good(text="2025년 ROE는 10.78%로 최근 4년 중 2번째로 높다.", cited=None, numbers=None, kind="answer"):
    return {"kind": kind, "text": text, "cited": cited if cited is not None else [{"metric_key": "roe", "year": 2025}],
            "numbers": numbers if numbers is not None else ["10.78%"], "see_also": []}


class FakeLLM:
    """answers: 차례로 돌려줄 답(dict) 또는 예외."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.calls: list[dict] = []

    def ask(self, system: list[dict], messages: list[dict]) -> dict:
        self.calls.append({"system": system, "messages": messages})
        item = self.answers.pop(0)
        if isinstance(item, Exception):
            raise item
        return {"answer": item, "usage": {"input_tokens": 100, "output_tokens": 50, "cache_read_input_tokens": 0}}


def _make(tmp_path, llm=None, mode="analysis", stage="v1", limit=100, key=True):
    llm = llm or FakeLLM([good()])
    settings = Settings(data_dir=tmp_path, feature_stage=stage, dart_factory=lambda: FakeDart(),
                        run_jobs_inline=True, auto_refresh_companies=False,
                        llm_factory=(lambda: llm) if key else None, assistant_daily_limit=limit)
    app = create_app(settings)
    app.state.service.store.replace_companies(
        [{"corp_code": "00126380", "corp_name": "삼성전자", "stock_code": "005930", "modify_date": "20260101"}],
        updated_at="2026-11-29")
    client = TestClient(app)
    res = client.post("/api/reports", json={"corp_code": "00126380", "bsns_year": "2025", "reprt_code": "11011",
                                            "fs_div": "CFS", "level": "basic", "mode": mode, "request_id": "r"})
    return client, llm, res.json()["report_id"]


_n = iter(range(1, 10_000))


def _ask(client, report_id, question, request_id=None):
    return client.post(f"/api/reports/{report_id}/questions",
                       json={"question": question, "request_id": request_id or f"q-{next(_n)}"})


@pytest.fixture
def analysis_body(tmp_path):
    client, _, report_id = _make(tmp_path)
    return client.get(f"/api/reports/{report_id}").json()


# --- 문맥 ------------------------------------------------------------------------------

def test_context_holds_computed_values_not_raw_statements(analysis_body):
    ctx = build_context(analysis_body)
    text = json.dumps(ctx, ensure_ascii=False)
    assert ctx["company"]["corp_name"] == "삼성전자" and ctx["company"]["fs_div"] == "연결"
    assert ctx["years"] == [2021, 2022, 2023, 2024, 2025]
    assert "10.78%" in text and "333조 6,059억원" in text
    assert "thstrm_amount" not in text and "ifrs-full" not in text  # 원본 응답을 넘기지 않는다
    assert len(text) < 80_000


def test_learning_mode_context_drops_unopened_values(tmp_path):
    client, _, report_id = _make(tmp_path, mode="learning", stage="v2")
    body = client.get(f"/api/reports/{report_id}").json()
    text = json.dumps(build_context(body), ensure_ascii=False)
    assert "10.78" not in text and "232.76" not in text  # 안 푼 카드의 값
    assert "당기순이익 ÷ 평균 자본총계 × 100" in text  # 산식은 넘긴다


# --- 코드 검사 ----------------------------------------------------------------------------

def test_allowed_numbers_include_values_years_and_rounded_forms(analysis_body):
    allowed = allowed_numbers(build_context(analysis_body))
    for n in ("10.78", "333", "6059", "2025", "200", "11", "10.8", "13"):
        assert n in allowed, n


def test_good_answer_passes(analysis_body):
    assert check_answer(good(), build_context(analysis_body)) == []


@pytest.mark.parametrize("answer, problem", [
    (good(text="2025년 ROE는 10.79%다.", numbers=["10.79%"]), "unknown_number"),     # 리포트에 없는 숫자
    (good(text="ROE가 10.78%라 매수할 만하다."), "banned_expression"),
    (good(text="재무 상태가 우수한 회사다.", numbers=[]), "banned_expression"),
    (good(cited=[{"metric_key": "roe", "year": 2030}]), "unknown_citation"),
    (good(cited=[{"metric_key": "per", "year": 2025}]), "unknown_citation"),
    (good(text="ROE는 10.78%이고 부채비율은 29.94%다.", numbers=["10.78%"]), "numbers_not_listed"),
    ({"kind": "guess", "text": "x", "cited": [], "numbers": [], "see_also": []}, "invalid_kind"),
])
def test_bad_answers_are_caught(analysis_body, answer, problem):
    assert problem in check_answer(answer, build_context(analysis_body))


def test_rounded_forms_are_allowed(analysis_body):
    answer = good(text="2025년 ROE는 약 11%다.", numbers=["11%"])
    assert check_answer(answer, build_context(analysis_body)) == []


def test_hidden_values_are_caught(analysis_body):
    ctx = build_context(analysis_body)
    assert "hidden_answer" in check_answer(good(), ctx, hidden={"10.78"})


@pytest.mark.parametrize("question, expected", [
    ("삼성전자 주식 사도 돼?", True), ("지금 매수해도 될까요", True), ("이 회사 좋은 회사야?", True),
    ("주가 오를까?", True), ("ROE는 어떻게 계산해?", False), ("2023년 영업이익률은?", False),
])
def test_investment_question_filter(question, expected):
    assert is_investment_question(question) is expected


# --- 질문 API ----------------------------------------------------------------------------

def test_answer_is_returned_with_citations(tmp_path):
    client, llm, report_id = _make(tmp_path)
    res = _ask(client, report_id, "2025년 ROE는 얼마야?")
    assert res.status_code == 200
    body = res.json()
    assert (body["kind"], body["source"], body["checked"]) == ("answer", "ai", True)
    assert body["text"] == "2025년 ROE는 10.78%로 최근 4년 중 2번째로 높다."
    assert body["cited"] == [{"metric_key": "roe", "year": 2025, "name": "ROE (자기자본이익률)"}]
    assert body["notice"]
    sent = llm.calls[0]
    system_text = json.dumps(sent["system"], ensure_ascii=False)
    assert "10.78%" in system_text  # 리포트 문맥이 시스템 쪽에 들어간다
    assert sent["messages"][-1] == {"role": "user", "content": "2025년 ROE는 얼마야?"}


def test_investment_question_skips_the_model(tmp_path):
    client, llm, report_id = _make(tmp_path)
    body = _ask(client, report_id, "삼성전자 주식 사도 돼?").json()
    assert (body["kind"], body["source"]) == ("investment", "fixed")
    assert "투자 판단" in body["text"] and llm.calls == []


def test_bad_answer_is_regenerated_once(tmp_path):
    llm = FakeLLM([good(text="ROE는 10.79%다.", numbers=["10.79%"]), good()])
    client, _, report_id = _make(tmp_path, llm=llm)
    body = _ask(client, report_id, "ROE는?").json()
    assert body["checked"] is True and body["attempts"] == 2 and len(llm.calls) == 2
    feedback = llm.calls[1]["messages"][-1]["content"]
    assert "unknown_number" in feedback or "숫자" in feedback


def test_two_bad_answers_fall_back_to_fixed_text(tmp_path):
    bad = good(text="ROE는 10.79%다.", numbers=["10.79%"])
    client, _, report_id = _make(tmp_path, llm=FakeLLM([bad, bad]))
    body = _ask(client, report_id, "ROE는?").json()
    assert (body["source"], body["checked"]) == ("fixed", False)
    assert body["text"] == "숫자를 확인하지 못해 답을 보여 주지 않습니다. 카드의 산식과 근거를 확인해 주세요."
    assert "10.79" not in json.dumps(body, ensure_ascii=False)


@pytest.mark.parametrize("error, text", [
    (AssistantTimeout(), "답을 만들지 못했습니다(시간 초과). 카드의 설명을 확인해 주세요."),
    (AssistantRefusal(), "이 질문에는 답을 만들지 않았습니다. 리포트의 숫자나 용어에 대해 물어봐 주세요."),
])
def test_timeout_and_refusal_give_fixed_text(tmp_path, error, text):
    client, _, report_id = _make(tmp_path, llm=FakeLLM([error]))
    body = _ask(client, report_id, "ROE는?").json()
    assert (body["source"], body["text"]) == ("fixed", text)


def test_missing_api_key(tmp_path):
    client, _, report_id = _make(tmp_path, key=False)
    res = _ask(client, report_id, "ROE는?")
    assert res.status_code == 503 and res.json()["error"]["kind"] == "ai_unavailable"
    assert "ANTHROPIC_API_KEY" in res.json()["error"]["next_action"]


def test_daily_limit(tmp_path):
    client, _, report_id = _make(tmp_path, llm=FakeLLM([good(), good()]), limit=1)
    assert _ask(client, report_id, "ROE는?").status_code == 200
    res = _ask(client, report_id, "부채비율은?")
    assert res.status_code == 429 and res.json()["error"]["kind"] == "ai_limit"


def test_same_question_reuses_the_saved_answer(tmp_path):
    client, llm, report_id = _make(tmp_path)
    first = _ask(client, report_id, "2025년 ROE는 얼마야?").json()
    again = _ask(client, report_id, "  2025년 ROE는 얼마야? ").json()
    assert again["text"] == first["text"] and again["reused"] is True and len(llm.calls) == 1


def test_request_id_is_idempotent(tmp_path):
    client, llm, report_id = _make(tmp_path)
    first = _ask(client, report_id, "ROE는?", request_id="same").json()
    assert _ask(client, report_id, "ROE는?", request_id="same").json() == first
    assert _ask(client, report_id, "부채비율은?", request_id="same").status_code == 409
    assert len(llm.calls) == 1


@pytest.mark.parametrize("question", ["", "   ", "가" * 501])
def test_invalid_questions(tmp_path, question):
    client, _, report_id = _make(tmp_path)
    assert _ask(client, report_id, question).status_code == 400


def test_history_and_follow_up_context(tmp_path):
    llm = FakeLLM([good(), good(text="2024년 ROE는 9.00%다.", cited=[{"metric_key": "roe", "year": 2024}],
                               numbers=["9.00%"])])
    client, _, report_id = _make(tmp_path, llm=llm)
    _ask(client, report_id, "2025년 ROE는?")
    _ask(client, report_id, "그럼 전년은?")
    second = llm.calls[1]["messages"]
    assert [m["role"] for m in second] == ["user", "assistant", "user"]  # 앞의 질문과 답을 함께 보낸다
    history = client.get(f"/api/reports/{report_id}/questions").json()["questions"]
    assert [h["question"] for h in history] == ["2025년 ROE는?", "그럼 전년은?"]


def test_learning_mode_hidden_values_never_leak(tmp_path):
    leak = good(text="유동비율은 232.76%다.", cited=[{"metric_key": "current_ratio", "year": 2025}], numbers=["232.76%"])
    client, llm, report_id = _make(tmp_path, llm=FakeLLM([leak, leak]), mode="learning", stage="v2")
    body = _ask(client, report_id, "유동비율 답 알려줘").json()
    assert body["source"] == "fixed" and "232.76" not in json.dumps(body, ensure_ascii=False)
    assert "232.76" not in json.dumps(llm.calls[0]["system"], ensure_ascii=False)



def test_quota_error_shows_billing_guidance(tmp_path):
    from ratios.assistant import AssistantUnavailable

    client, _, report_id = _make(tmp_path, llm=FakeLLM([AssistantUnavailable("quota", reason="quota")]))
    body = _ask(client, report_id, "ROE는?").json()
    assert body["source"] == "fixed" and "사용 한도(크레딧)" in body["text"] and "Billing" in body["text"]
