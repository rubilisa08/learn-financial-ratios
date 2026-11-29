"""초성 검색과 자동완성 테스트 (C-48).

- 초성만 입력해도 찾는다: "ㅅㅅㅈㅈ" → 삼성전자
- 글자와 초성을 섞어도 찾는다: "삼ㅅ", "삼성전ㄱ"
- 입력 중인 마지막 글자(받침 전)도 찾는다: "삼성저" → 삼성전자, 삼성전기 (전·전 모두 "저"로 시작)
- 영문·숫자는 그대로: "SK하" → SK하이닉스, "005930" → 삼성전자
"""

from __future__ import annotations

import pytest

from ratios.hangul import choseong, search_pattern
from ratios.store import Store

COMPANIES = [
    {"corp_code": "00126380", "corp_name": "삼성전자", "stock_code": "005930"},
    {"corp_code": "00126371", "corp_name": "삼성전기", "stock_code": "009150"},
    {"corp_code": "00126186", "corp_name": "삼성SDI", "stock_code": "006400"},
    {"corp_code": "00164779", "corp_name": "SK하이닉스", "stock_code": "000660"},
    {"corp_code": "00120021", "corp_name": "LG", "stock_code": "003550"},
    {"corp_code": "00266961", "corp_name": "NAVER", "stock_code": "035420"},
    {"corp_code": "00688996", "corp_name": "KB금융", "stock_code": "105560"},
    {"corp_code": "00164742", "corp_name": "현대자동차", "stock_code": "005380"},
    {"corp_code": "00999999", "corp_name": "삼성전자서비스", "stock_code": ""},  # 비상장
]


@pytest.mark.parametrize("text, expected", [
    ("삼성전자", "ㅅㅅㅈㅈ"), ("현대자동차", "ㅎㄷㅈㄷㅊ"), ("SK하이닉스", "SKㅎㅇㄴㅅ"), ("LG", "LG"),
    ("까치", "ㄲㅊ"), ("삼성SDI", "ㅅㅅSDI"),
])
def test_choseong(text, expected):
    assert choseong(text) == expected


@pytest.mark.parametrize("query, name, matches", [
    ("ㅅㅅㅈㅈ", "삼성전자", True),
    ("ㅅㅅㅈㄱ", "삼성전자", False),
    ("삼ㅅ", "삼성전기", True),
    ("삼성전ㄱ", "삼성전자", False),
    ("삼성저", "삼성전자", True),     # 입력 중인 "저"는 "전"으로 이어질 수 있다
    ("삼성전", "삼성전자", True),
    ("sk하", "SK하이닉스", True),     # 영문 대소문자 무시
    ("ㄷㅊ", "현대자동차", True),     # 이름 중간도 찾는다
])
def test_search_pattern(query, name, matches):
    assert bool(search_pattern(query).search(name)) is matches


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "app.db")
    s.replace_companies(COMPANIES, updated_at="2026-11-29")
    return s


def _names(store, query, limit=20):
    return [c["corp_name"] for c in store.search_companies(query, limit=limit)]


def test_choseong_only(store):
    assert _names(store, "ㅅㅅㅈㅈ") == ["삼성전자"]
    # 모두 초성 "ㅅㅅ"로 시작 → 짧은 이름 → 종목코드 순
    assert _names(store, "ㅅㅅ") == ["삼성전자", "삼성전기", "삼성SDI"]
    assert "삼성전자서비스" not in _names(store, "ㅅㅅㅈㅈ")  # 비상장사는 목록에 없다


def test_mixed_and_typing(store):
    assert set(_names(store, "삼ㅅ")) == {"삼성전자", "삼성전기", "삼성SDI"}
    assert _names(store, "삼성전ㄱ") == ["삼성전기"]
    assert set(_names(store, "삼성저")) == {"삼성전자", "삼성전기"}
    assert _names(store, "ㅎㄷㅈ") == ["현대자동차"]


def test_latin_digits_and_order(store):
    assert _names(store, "SK하") == ["SK하이닉스"]
    assert _names(store, "005930") == ["삼성전자"]
    assert _names(store, "LG")[0] == "LG"
    # 초성이 정확히 같은 회사가 먼저, 그다음 초성으로 시작하는 회사, 짧은 이름 순
    assert _names(store, "ㅅㅅㅈㄱ") == ["삼성전기"]


def test_limit(store):
    assert len(store.search_companies("ㅅ", limit=2)) == 2


def test_existing_db_gets_choseong_column(tmp_path):
    """초성 열이 없던 DB도 서버를 켤 때 채운다."""
    import sqlite3

    path = tmp_path / "old.db"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE companies (corp_code TEXT PRIMARY KEY, corp_name TEXT NOT NULL, "
                   "stock_code TEXT NOT NULL, modify_date TEXT)")
        db.execute("INSERT INTO companies VALUES ('00126380', '삼성전자', '005930', '20260101')")
    store = Store(path)
    assert [c["corp_name"] for c in store.search_companies("ㅅㅅㅈㅈ")] == ["삼성전자"]
