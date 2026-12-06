"""환경 설정 읽기.

인증키 값은 화면, 로그, 오류 메시지 어디에도 내보내지 않는다(PRD 비기능 요구사항: 보안).
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DART_KEY_LENGTH = 40  # OpenDART 개발가이드: crtfc_key STRING(40)


class ConfigError(RuntimeError):
    """설정이 없거나 형식이 맞지 않을 때. 메시지에 설정 값을 넣지 않는다."""


def get_dart_api_key(env_file: Path | None = None) -> str:
    """`.env`의 DART_API_KEY를 읽어 돌려준다. 앞뒤 공백은 지운다."""
    load_dotenv(env_file or PROJECT_ROOT / ".env", override=False)
    key = (os.environ.get("DART_API_KEY") or "").strip()
    if not key:
        raise ConfigError(
            "DART_API_KEY가 비어 있습니다. .env.example을 복사해 .env를 만들고 "
            "OpenDART에서 발급받은 인증키를 넣어 주세요."
        )
    if len(key) != DART_KEY_LENGTH or not key.isalnum():
        raise ConfigError(
            f"DART_API_KEY 형식이 맞지 않습니다. 영문과 숫자 {DART_KEY_LENGTH}자리여야 합니다. "
            ".env에 따옴표나 다른 글자가 섞이지 않았는지 확인해 주세요."
        )
    return key


def get_anthropic_api_key(env_file: Path | None = None) -> str:
    """질문 도우미용 `.env`의 ANTHROPIC_API_KEY(DECISIONS.md D-20). 값은 어디에도 출력하지 않는다."""
    load_dotenv(env_file or PROJECT_ROOT / ".env", override=False)
    key = (os.environ.get("ANTHROPIC_API_KEY") or "").strip()
    if not key:
        raise ConfigError("ANTHROPIC_API_KEY가 비어 있습니다. .env에 Anthropic API 키를 넣어 주세요.")
    if not key.startswith("sk-ant-") or any(c.isspace() for c in key):
        raise ConfigError("ANTHROPIC_API_KEY 형식이 맞지 않습니다. sk-ant-로 시작하는 키인지, 따옴표나 공백이 없는지 확인해 주세요.")
    return key


def load_env(env_file: Path | None = None) -> None:
    load_dotenv(env_file or PROJECT_ROOT / ".env", override=False)


def get_ecos_api_key(env_file: Path | None = None) -> str | None:
    """한국은행 ECOS 인증키(C-67). 없으면 None이고, 거시 지표 칸에 안내만 보인다. 값은 어디에도 출력하지 않는다."""
    load_env(env_file)
    key = (os.environ.get("ECOS_API_KEY") or "").strip()
    return key if key and key.isalnum() else None


def get_openai_api_key(env_file: Path | None = None) -> str:
    """질문 도우미용 `.env`의 OPENAI_API_KEY(DECISIONS.md D-21). 값은 어디에도 출력하지 않는다."""
    load_env(env_file)
    key = (os.environ.get("OPENAI_API_KEY") or "").strip()
    if not key:
        raise ConfigError("OPENAI_API_KEY가 비어 있습니다. .env에 OpenAI API 키를 넣어 주세요.")
    if not key.startswith("sk-") or key.startswith("sk-ant-") or any(c.isspace() for c in key):
        raise ConfigError("OPENAI_API_KEY 형식이 맞지 않습니다. OpenAI 키(sk-proj- 등)인지, 따옴표나 공백이 없는지 확인해 주세요.")
    return key
