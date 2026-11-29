"""질문 도우미의 언어 모델 호출 (DECISIONS.md D-20, D-21).

두 공급자를 지원하고, `.env`에 있는 키로 고른다(D-21).
- APP_LLM_PROVIDER가 "openai" 또는 "anthropic"이면 그것을 쓴다.
- 없으면 ANTHROPIC_API_KEY가 있으면 Anthropic, 없고 OPENAI_API_KEY가 있으면 OpenAI.

공통 규칙
- 답 형식은 구조화 출력(JSON 스키마, assistant.ANSWER_SCHEMA)으로 강제하고, 내용은 코드가 따로 검사한다.
- effort(추론 정도)는 low. 사실 확인과 짧은 설명이라 낮게 둔다. 평가 세트로 확인한다.
- 시간 제한 20초, 재시도 1번. 인증키는 .env에서만 읽고 로그·오류·repr에 넣지 않는다.
- 거절은 AssistantRefusal, 시간 초과는 AssistantTimeout, 그 밖의 실패는 AssistantUnavailable.
"""

from __future__ import annotations

import json
import os

from ratios.assistant import ANSWER_SCHEMA, AssistantRefusal, AssistantTimeout, AssistantUnavailable
from ratios.config import ConfigError, get_anthropic_api_key, get_openai_api_key, load_env

TIMEOUT_SECONDS = 20.0
ANTHROPIC_MODEL = "claude-opus-5-5"
# OpenAI 모델 카탈로그(2026-11-29 확인)의 대표 모델. APP_OPENAI_MODEL로 바꿀 수 있다(예: gpt-6.2-sol).
OPENAI_MODEL = "gpt-6.2-astra"
PROVIDER_LABELS = {"anthropic": "Anthropic", "openai": "OpenAI"}


QUOTA_CODES = {"insufficient_quota", "project_spend_limit_exceeded", "billing_hard_limit_reached"}


def _error_code(exc) -> tuple[str | None, str | None]:
    """오류 본문에서 code와 type만 꺼낸다. 메시지(키 일부가 들어갈 수 있다)는 쓰지 않는다."""
    body = getattr(exc, "body", None)
    err = body.get("error", body) if isinstance(body, dict) else {}
    err = err if isinstance(err, dict) else {}
    return err.get("code"), err.get("type")


def _unavailable(exc, status: int | None = None) -> AssistantUnavailable:
    code, kind = _error_code(exc)
    if code in QUOTA_CODES or kind in QUOTA_CODES or kind == "billing_error":
        return AssistantUnavailable(f"quota {code or kind}", reason="quota")
    if status in (401, 403) or kind in ("authentication_error", "permission_error"):
        return AssistantUnavailable(f"auth HTTP {status}", reason="auth")
    return AssistantUnavailable(f"{type(exc).__name__} HTTP {status}")



def _flatten_system(system: list[dict]) -> str:
    return "\n\n".join(block["text"] for block in system)


class AnthropicAnswerClient:
    """Claude Opus 5.5 (D-20). 리포트 문맥 블록에 cache_control을 붙여 캐시하고, 거절에 대비해 서버 쪽 대체 모델을 켠다."""

    provider = "anthropic"

    def __init__(self, api_key: str, model: str = ANTHROPIC_MODEL, client=None):
        import anthropic

        self._errors = anthropic
        self.model = model
        self._client = client or anthropic.Anthropic(api_key=api_key, timeout=TIMEOUT_SECONDS, max_retries=1)

    def __repr__(self) -> str:
        return f"AnthropicAnswerClient(model={self.model!r})"

    def ask(self, system: list[dict], messages: list[dict]) -> dict:
        errors = self._errors
        try:
            response = self._client.beta.messages.create(
                model=self.model, max_tokens=8000,  # 생각(thinking) 토큰도 여기에 들어간다
                betas=["server-side-fallback-2026-07-01"], fallbacks="default",
                system=system, messages=messages,
                output_config={"effort": "low", "format": {"type": "json_schema", "schema": ANSWER_SCHEMA}},
            )
        except errors.APITimeoutError:
            raise AssistantTimeout() from None
        except errors.APIConnectionError as exc:
            raise AssistantUnavailable(type(exc).__name__) from None
        except errors.APIStatusError as exc:
            raise _unavailable(exc, exc.status_code) from None
        if response.stop_reason == "refusal":
            raise AssistantRefusal()
        text = next((b.text for b in response.content if b.type == "text"), "")
        usage = response.usage
        return {"answer": _parse(text), "model": response.model, "usage": {
            "input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens,
            "cache_read_input_tokens": getattr(usage, "cache_read_input_tokens", 0) or 0}}


class OpenAIAnswerClient:
    """OpenAI Responses API (D-21). 지시문과 리포트 문맥은 input 맨 앞의 developer 메시지로 넣는다.

    공식 문서(2026-11-29): GPT-6.2 계열은 top-level instructions를 input 뒤에 붙이고 매번 캐시 없이 과금하므로
    재사용할 지시문은 developer 메시지로 앞에 둔다. 프롬프트 캐시는 1,024토큰 이상이면 자동으로 켜진다.
    """

    provider = "openai"

    def __init__(self, api_key: str, model: str = OPENAI_MODEL, client=None):
        import openai

        self._errors = openai
        self.model = model
        self._client = client or openai.OpenAI(api_key=api_key, timeout=TIMEOUT_SECONDS, max_retries=1)

    def __repr__(self) -> str:
        return f"OpenAIAnswerClient(model={self.model!r})"

    def ask(self, system: list[dict], messages: list[dict]) -> dict:
        errors = self._errors
        try:
            response = self._client.responses.create(
                model=self.model,
                input=[{"role": "developer", "content": _flatten_system(system)}, *messages],
                text={"format": {"type": "json_schema", "name": "report_answer", "schema": ANSWER_SCHEMA,
                                 "strict": True}},
                reasoning={"effort": "low"},
                max_output_tokens=8000,
            )
        except errors.APITimeoutError:
            raise AssistantTimeout() from None
        except errors.APIConnectionError as exc:
            raise AssistantUnavailable(type(exc).__name__) from None
        except errors.APIStatusError as exc:
            raise _unavailable(exc, exc.status_code) from None
        for output in getattr(response, "output", None) or []:
            if getattr(output, "type", None) == "message":
                if any(getattr(item, "type", None) == "refusal" for item in output.content or []):
                    raise AssistantRefusal()
        if getattr(response, "status", "completed") != "completed":
            raise AssistantUnavailable(f"응답이 끝나지 않음({response.status})")
        usage = response.usage
        details = getattr(usage, "input_tokens_details", None)
        return {"answer": _parse(response.output_text), "model": response.model, "usage": {
            "input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens,
            "cache_read_input_tokens": getattr(details, "cached_tokens", 0) or 0}}


def _parse(text: str) -> dict:
    try:
        answer = json.loads(text or "")
    except ValueError:
        raise AssistantUnavailable("응답이 JSON이 아님") from None
    if not isinstance(answer, dict):
        raise AssistantUnavailable("응답 형식이 맞지 않음")
    return answer


def configured_provider() -> str | None:
    """설정과 키로 공급자를 고른다. 키 값은 읽기만 하고 형식은 검사하지 않는다(검사는 default_llm에서)."""
    load_env()
    explicit = (os.environ.get("APP_LLM_PROVIDER") or "").strip().lower()
    if explicit in PROVIDER_LABELS:
        return explicit
    if (os.environ.get("ANTHROPIC_API_KEY") or "").strip():
        return "anthropic"
    if (os.environ.get("OPENAI_API_KEY") or "").strip():
        return "openai"
    return None


def provider_label() -> str:
    return PROVIDER_LABELS.get(configured_provider() or "", "외부 AI 서비스")


def default_llm():
    """서버 기본 설정용. 쓸 수 있는 키가 없거나 형식이 틀리면 ConfigError(질문 API가 503으로 바꾼다)."""
    provider = configured_provider()
    if provider == "anthropic":
        return AnthropicAnswerClient(get_anthropic_api_key(), model=os.environ.get("APP_ANTHROPIC_MODEL") or ANTHROPIC_MODEL)
    if provider == "openai":
        return OpenAIAnswerClient(get_openai_api_key(), model=os.environ.get("APP_OPENAI_MODEL") or OPENAI_MODEL)
    raise ConfigError("질문 도우미용 키가 없습니다. .env에 OPENAI_API_KEY 또는 ANTHROPIC_API_KEY를 넣어 주세요.")
