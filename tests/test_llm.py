"""언어 모델 공급자 선택과 OpenAI 응답 처리 테스트 (D-21). 실제 API를 부르지 않는다."""

from __future__ import annotations

import json
from types import SimpleNamespace

import openai
import pytest

from ratios import llm
from ratios.assistant import AssistantRefusal, AssistantTimeout, AssistantUnavailable, system_blocks
from ratios.config import ConfigError

ANSWER = {"kind": "answer", "text": "2025년 ROE는 10.78%다.", "cited": [{"metric_key": "roe", "year": 2025}],
          "numbers": ["10.78%"], "see_also": []}
KEYS = ("APP_LLM_PROVIDER", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "APP_OPENAI_MODEL")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for key in KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(llm, "load_env", lambda *a, **k: None)  # 실제 .env를 읽지 않는다
    monkeypatch.setattr("ratios.config.load_env", lambda *a, **k: None)


# --- 공급자 선택 ---------------------------------------------------------------------------

def test_openai_key_alone_selects_openai(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-proj-" + "x" * 20)
    assert llm.configured_provider() == "openai" and llm.provider_label() == "OpenAI"
    client = llm.default_llm()
    assert isinstance(client, llm.OpenAIAnswerClient) and client.model == "gpt-6.2-astra"
    assert "sk-proj" not in repr(client)  # 키가 출력에 섞이지 않는다


def test_anthropic_key_wins_when_both_exist_unless_set(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-proj-" + "x" * 20)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-" + "y" * 20)
    assert llm.configured_provider() == "anthropic"
    monkeypatch.setenv("APP_LLM_PROVIDER", "openai")
    assert llm.configured_provider() == "openai"


def test_model_can_be_changed(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-proj-" + "x" * 20)
    monkeypatch.setenv("APP_OPENAI_MODEL", "gpt-6.2-sol")
    assert llm.default_llm().model == "gpt-6.2-sol"


def test_no_key_is_a_config_error():
    assert llm.configured_provider() is None and llm.provider_label() == "외부 AI 서비스"
    with pytest.raises(ConfigError, match="OPENAI_API_KEY 또는 ANTHROPIC_API_KEY"):
        llm.default_llm()


@pytest.mark.parametrize("value", ["sk-ant-abc", "proj-abc", "sk-proj abc"])
def test_wrong_openai_key_format_is_rejected_without_echo(monkeypatch, value):
    monkeypatch.setenv("APP_LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", value)
    with pytest.raises(ConfigError) as info:
        llm.default_llm()
    assert value not in str(info.value)


def test_openai_key_in_anthropic_slot_is_rejected(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-proj-" + "x" * 20)
    with pytest.raises(ConfigError, match="sk-ant-"):
        llm.default_llm()


# --- OpenAI 응답 처리 ----------------------------------------------------------------------

class FakeResponses:
    def __init__(self, result):
        self.result = result
        self.kwargs = None

    def create(self, **kwargs):
        self.kwargs = kwargs
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def _response(text=json.dumps(ANSWER, ensure_ascii=False), status="completed", refusal=False):
    content = [SimpleNamespace(type="refusal", refusal="거절")] if refusal else [SimpleNamespace(type="output_text", text=text)]
    return SimpleNamespace(
        status=status, model="gpt-6.2-astra", output_text=text,
        output=[SimpleNamespace(type="message", content=content)],
        usage=SimpleNamespace(input_tokens=1200, output_tokens=80,
                              input_tokens_details=SimpleNamespace(cached_tokens=1024)))


def _client(result):
    responses = FakeResponses(result)
    return llm.OpenAIAnswerClient("unused", client=SimpleNamespace(responses=responses)), responses


SYSTEM = system_blocks({"company": {"corp_name": "삼성전자"}, "metrics": []})
MESSAGES = [{"role": "user", "content": "2025년 ROE는?"}]


def test_openai_request_shape_and_answer():
    client, responses = _client(_response())
    result = client.ask(SYSTEM, MESSAGES)
    assert result["answer"] == ANSWER
    assert result["usage"] == {"input_tokens": 1200, "output_tokens": 80, "cache_read_input_tokens": 1024}
    kwargs = responses.kwargs
    assert kwargs["model"] == "gpt-6.2-astra" and kwargs["reasoning"] == {"effort": "low"}
    assert kwargs["input"][0]["role"] == "developer" and "<report>" in kwargs["input"][0]["content"]
    assert kwargs["input"][1:] == MESSAGES
    fmt = kwargs["text"]["format"]
    assert (fmt["type"], fmt["strict"], fmt["name"]) == ("json_schema", True, "report_answer")
    assert fmt["schema"]["additionalProperties"] is False


def test_openai_refusal():
    client, _ = _client(_response(refusal=True))
    with pytest.raises(AssistantRefusal):
        client.ask(SYSTEM, MESSAGES)


@pytest.mark.parametrize("result", [_response(status="incomplete"), _response(text="not json")])
def test_openai_incomplete_or_bad_json(result):
    client, _ = _client(result)
    with pytest.raises(AssistantUnavailable):
        client.ask(SYSTEM, MESSAGES)


def test_openai_timeout():
    error = openai.APITimeoutError.__new__(openai.APITimeoutError)  # 요청 객체 없이 만든다(테스트용)
    client, _ = _client(error)
    with pytest.raises(AssistantTimeout):
        client.ask(SYSTEM, MESSAGES)


class _StatusError(openai.APIStatusError):
    """요청·응답 객체 없이 만드는 테스트용 오류."""

    def __init__(self, status_code, body):
        Exception.__init__(self, "masked")
        self.status_code, self.body = status_code, body


@pytest.mark.parametrize("status, body, reason", [
    (429, {"error": {"code": "project_spend_limit_exceeded", "type": "insufficient_quota"}}, "quota"),  # 2026-11-29 실제로 받은 오류
    (429, {"error": {"code": "insufficient_quota", "type": "insufficient_quota"}}, "quota"),
    (401, {"error": {"code": "invalid_api_key", "type": "invalid_request_error"}}, "auth"),
    (429, {"error": {"code": "rate_limit_exceeded", "type": "requests"}}, "other"),
    (500, {}, "other"),
])
def test_openai_errors_are_classified(status, body, reason):
    client, _ = _client(_StatusError(status, body))
    with pytest.raises(AssistantUnavailable) as info:
        client.ask(SYSTEM, MESSAGES)
    assert info.value.reason == reason
    assert "masked" not in str(info.value)  # 원래 오류 메시지는 옮기지 않는다
