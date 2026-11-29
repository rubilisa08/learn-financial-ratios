"""한글 초성 검색 (C-48).

- choseong("삼성전자") == "ㅅㅅㅈㅈ". 한글 음절만 첫소리로 바꾸고 영문·숫자 등은 그대로 둔다.
- search_pattern(query)는 회사 이름에서 찾을 정규식을 만든다.
  · 초성(ㄱ~ㅎ)은 그 첫소리로 시작하는 모든 음절과 맞는다: "ㅅ" → 사~싷
  · 받침이 없는 완성 음절은 같은 첫소리·가운뎃소리의 모든 음절과 맞는다: "저" → 저~젛(전 포함).
    입력 중인 마지막 글자가 아직 받침 전이어도 후보가 끊기지 않게 하기 위해서다.
  · 받침이 있는 음절과 그 밖의 글자는 그대로 맞춘다(영문은 대소문자 무시).
"""

from __future__ import annotations

import re

SYLLABLE_START, SYLLABLE_END = 0xAC00, 0xD7A3
CHOSEONG = "ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ"  # 첫소리 19개(호환용 자모)
PER_INITIAL = 21 * 28  # 첫소리 하나에 딸린 음절 수
FINALS = 28


def _is_syllable(ch: str) -> bool:
    return SYLLABLE_START <= ord(ch) <= SYLLABLE_END


def choseong(text: str) -> str:
    out = []
    for ch in text or "":
        if _is_syllable(ch):
            out.append(CHOSEONG[(ord(ch) - SYLLABLE_START) // PER_INITIAL])
        else:
            out.append(ch)
    return "".join(out)


def has_hangul(text: str) -> bool:
    return any(_is_syllable(ch) or ch in CHOSEONG for ch in text or "")


def _char_class(ch: str) -> str:
    if ch in CHOSEONG:
        start = SYLLABLE_START + CHOSEONG.index(ch) * PER_INITIAL
        return f"[{chr(start)}-{chr(start + PER_INITIAL - 1)}]"
    if _is_syllable(ch) and (ord(ch) - SYLLABLE_START) % FINALS == 0:
        return f"[{ch}-{chr(ord(ch) + FINALS - 1)}]"
    return re.escape(ch)


def search_pattern(query: str) -> re.Pattern:
    return re.compile("".join(_char_class(ch) for ch in query or ""), re.IGNORECASE)
