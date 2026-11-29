"""구현 5단계 기대값 테스트: 답 읽기, 오답 값, 판정, 고정 힌트 (PRD 3단계, docs/05 3절, API_SPEC.md 3절).

기대값의 출처
- 오답 값: 사전 실행에서 DART 원문 화면으로 손으로 옮긴 연결재무제표 값(docs/01 4-1, 백만원)과
  지배기업 소유주지분(순이익 44,260,956, 자본 424,313,255 / 평균 408,000,429, docs/01 4-4),
  별도재무제표 부채총계 104,571,968·자본총계 254,330,083(docs/01 4-3)으로 Decimal 계산해
  소수 둘째 자리로 반올림한 값이다. API 응답이나 구현 코드로 만든 값이 아니다.
- 문구: docs/05 3절의 진단과 1단계 힌트를 그대로 옮겼다.

이 파일의 기대값은 사람이 검토한 뒤 고정한다. 구현(Ralph 포함)은 기대값을 고치지 않는다.

이 테스트가 정하는 인터페이스 (구현 5단계에서 만든다)
- ratios.diagnosis.parse_answer(text: str) -> Decimal
    앞뒤 공백, 천 단위 쉼표, 끝의 "%"·"회"를 지우고 읽는다. 읽을 수 없으면 AnswerFormatError.
- ratios.diagnosis.wrong_answers(accounts, results, separate_accounts=None) -> dict[str, list[WrongAnswer]]
    WrongAnswer: diagnosis_key(str), value(Decimal, 학습자가 입력할 단위), accepted(bool)
    % 비율은 100을 곱한 값, no_percent만 곱하지 않은 값, 총자산회전율은 회 단위 그대로.
    목록 순서는 docs/05 3절 표의 순서다. 계산할 수 없는 유형은 넣지 않는다.
- ratios.diagnosis.grade(result: RatioResult, wrongs: list[WrongAnswer], answer: Decimal) -> Grade
    Grade: result("correct" | "accepted" | "almost" | "wrong"), is_correct(bool), diagnosis_key(str | None)
- ratios.diagnosis.DIAGNOSIS_MESSAGES: dict[str, str]  (docs/05 3절 "진단" 열, rounding과 유형 없음 포함)
- ratios.diagnosis.first_hint(diagnosis_key: str | None, ratio_key: str, context: dict) -> str
    context: bsns_year, fs_div_name("연결" | "별도"), unit_name("백만원" 등)
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

import pytest

from ratios.accounts import extract_accounts
from ratios.calc import compute_ratios
from ratios.diagnosis import (
    DIAGNOSIS_MESSAGES,
    AnswerFormatError,
    first_hint,
    grade,
    parse_answer,
    wrong_answers,
)


def r2(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), ROUND_HALF_UP)


# 손 기록으로 계산한 오답 값(소수 둘째 자리). 순서는 docs/05 3절 표 순서.
EXPECTED_WRONG = {
    "current_ratio": [("swapped", "42.96"), ("no_percent", "2.33"), ("prior_period", "243.30")],
    "debt_ratio": [("swapped", "334.03"), ("no_percent", "0.30"), ("prior_period", "27.93"),
                   ("wrong_denominator_assets", "23.04")],
    "equity_ratio": [("swapped", "129.94"), ("no_percent", "0.77"), ("prior_period", "78.17")],
    "operating_margin": [("swapped", "765.13"), ("no_percent", "0.13"), ("prior_period", "10.88")],
    "net_margin": [("swapped", "737.96"), ("no_percent", "0.14"), ("prior_period", "11.45"),
                   ("controlling_basis", "13.27")],
    "roe": [("swapped", "927.42"), ("no_percent", "0.11"), ("prior_period", "9.00"),
            ("end_balance", "10.36"), ("begin_balance", "11.24"), ("controlling_basis", "10.85")],
    "roa": [("swapped", "1196.14"), ("no_percent", "0.08"), ("prior_period", "7.10"),
            ("end_balance", "7.97"), ("begin_balance", "8.79"), ("controlling_basis", "8.19")],
    # 총자산회전율은 회 단위라 no_percent가 없다
    "asset_turnover": [("swapped", "1.62"), ("prior_period", "0.62"), ("end_balance", "0.59"),
                       ("begin_balance", "0.65")],
    # 증가율은 swapped가 없다
    "revenue_growth": [("no_percent", "0.11"), ("prior_period", "16.20"),
                       ("growth_current_base", "9.81"), ("growth_ratio", "110.88")],
    "operating_income_growth": [("no_percent", "0.33"), ("prior_period", "398.34"),
                                ("growth_current_base", "24.94"), ("growth_ratio", "133.23")],
}


@pytest.fixture(scope="module")
def cfs(samsung_cfs_items):
    accounts = extract_accounts(samsung_cfs_items)
    return accounts, compute_ratios(accounts)


@pytest.fixture(scope="module")
def ofs_accounts(samsung_ofs_items):
    return extract_accounts(samsung_ofs_items)


# --- 답 읽기 -----------------------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("232.76", "232.76"),
    ("232.76%", "232.76"),
    (" 1,234.5 ", "1234.5"),
    ("0.62회", "0.62"),
    ("-5.3", "-5.3"),
    ("10", "10"),
])
def test_parse_answer_accepts_numbers(text, expected):
    assert parse_answer(text) == Decimal(expected)


@pytest.mark.parametrize("text", ["", "   ", "약 230", "2.3.4", "abc", "%"])
def test_parse_answer_rejects_non_numbers(text):
    with pytest.raises(AnswerFormatError):
        parse_answer(text)


# --- 오답 값 -----------------------------------------------------------------------

@pytest.mark.parametrize("ratio_key", list(EXPECTED_WRONG))
def test_wrong_answer_values_match_hand_calculation(cfs, ratio_key):
    accounts, results = cfs
    wrongs = wrong_answers(accounts, results)[ratio_key]
    actual = [(w.diagnosis_key, r2(w.value)) for w in wrongs]
    expected = [(key, Decimal(value)) for key, value in EXPECTED_WRONG[ratio_key]]
    assert actual == expected


def test_only_controlling_basis_is_accepted(cfs):
    accounts, results = cfs
    for ratio_key, wrongs in wrong_answers(accounts, results).items():
        for w in wrongs:
            assert w.accepted is (w.diagnosis_key == "controlling_basis"), (ratio_key, w.diagnosis_key)


def test_separate_fs_needs_separate_statements(cfs, ofs_accounts):
    accounts, results = cfs
    without = wrong_answers(accounts, results)
    assert all(w.diagnosis_key != "separate_fs" for ws in without.values() for w in ws)

    with_separate = wrong_answers(accounts, results, separate_accounts=ofs_accounts)
    debt = {w.diagnosis_key: r2(w.value) for w in with_separate["debt_ratio"]}
    assert debt["separate_fs"] == Decimal("41.12")  # 104,571,968 ÷ 254,330,083
    # separate_fs는 docs/05 표 순서대로 wrong_denominator_assets 다음, controlling_basis 앞에 온다
    roe_keys = [w.diagnosis_key for w in with_separate["roe"]]
    assert roe_keys.index("separate_fs") == roe_keys.index("begin_balance") + 1
    assert roe_keys[-1] == "controlling_basis"


# --- 판정 -------------------------------------------------------------------------

GRADE_CASES = [
    # (비율, 학습자 답, result, diagnosis_key)
    ("current_ratio", "232.76", "correct", None),
    ("current_ratio", "232.756", "correct", None),       # 반올림하면 232.76
    ("current_ratio", "42.96", "wrong", "swapped"),
    ("current_ratio", "2.33", "wrong", "no_percent"),   # 단위 실수도 입력 오류가 아니라 오답(PRD 3단계)
    ("current_ratio", "243.30", "wrong", "prior_period"),
    ("current_ratio", "232.8", "almost", "rounding"),   # 정답 232.7615…와 0.04 차이
    ("current_ratio", "230", "wrong", None),            # 어느 유형에도 맞지 않음
    ("debt_ratio", "23.04", "wrong", "wrong_denominator_assets"),
    ("debt_ratio", "334.03", "wrong", "swapped"),
    ("roe", "10.78", "correct", None),
    ("roe", "10.36", "wrong", "end_balance"),
    ("roe", "11.24", "wrong", "begin_balance"),
    ("roe", "10.85", "accepted", "controlling_basis"),  # 기준 차이는 정답으로 인정
    ("roe", "9.00", "wrong", "prior_period"),
    ("roe", "10.8", "almost", "rounding"),
    ("roe", "10.70", "wrong", None),                    # 0.08 차이라 거의 맞음이 아님
    ("roa", "8.19", "accepted", "controlling_basis"),
    ("net_margin", "13.27", "accepted", "controlling_basis"),
    ("asset_turnover", "0.617", "correct", None),       # 판정은 소수 둘째 자리(D-13, C-16)
    ("asset_turnover", "0.62", "correct", None),
    ("asset_turnover", "1.62", "wrong", "swapped"),
    ("asset_turnover", "0.59", "wrong", "end_balance"),
    ("asset_turnover", "0.613", "almost", "rounding"),  # 회 단위 거의 맞음은 0.005 이하
    ("asset_turnover", "0.60", "wrong", None),
    ("revenue_growth", "10.88", "correct", None),
    ("revenue_growth", "9.81", "wrong", "growth_current_base"),
    ("revenue_growth", "110.88", "wrong", "growth_ratio"),
    ("operating_income_growth", "33.23", "correct", None),
    ("operating_income_growth", "24.94", "wrong", "growth_current_base"),
    ("operating_income_growth", "133.23", "wrong", "growth_ratio"),
    ("operating_income_growth", "0.33", "wrong", "no_percent"),
    ("operating_income_growth", "-33.23", "wrong", None),
]


@pytest.mark.parametrize("ratio_key, answer, result, diagnosis_key", GRADE_CASES)
def test_grade(cfs, ratio_key, answer, result, diagnosis_key):
    accounts, results = cfs
    wrongs = wrong_answers(accounts, results)[ratio_key]
    graded = grade(results[ratio_key], wrongs, parse_answer(answer))
    assert (graded.result, graded.diagnosis_key) == (result, diagnosis_key)
    assert graded.is_correct is (result in ("correct", "accepted"))


def test_correct_wins_over_colliding_wrong_value(cfs):
    """알려진 한계(DECISIONS.md C-32): 총자산회전율의 전기 값 0.620회는 둘째 자리로 정답 0.617회와 같다."""
    accounts, results = cfs
    wrongs = wrong_answers(accounts, results)["asset_turnover"]
    prior = next(w for w in wrongs if w.diagnosis_key == "prior_period")
    assert grade(results["asset_turnover"], wrongs, prior.value).result == "correct"


def test_separate_fs_answer_is_diagnosed(cfs, ofs_accounts):
    accounts, results = cfs
    wrongs = wrong_answers(accounts, results, separate_accounts=ofs_accounts)["debt_ratio"]
    graded = grade(results["debt_ratio"], wrongs, Decimal("41.12"))
    assert (graded.result, graded.diagnosis_key) == ("wrong", "separate_fs")


# --- 문구 -------------------------------------------------------------------------

def test_diagnosis_messages_follow_docs05():
    assert DIAGNOSIS_MESSAGES["swapped"] == "분자와 분모가 바뀐 것 같아요."
    assert DIAGNOSIS_MESSAGES["end_balance"] == "평균 대신 기말 잔액을 쓴 것 같아요."
    assert DIAGNOSIS_MESSAGES["controlling_basis"] == "지배기업 소유주지분 기준으로 계산했네요."
    assert DIAGNOSIS_MESSAGES["rounding"] == "거의 맞아요."
    assert DIAGNOSIS_MESSAGES[None] == "어디서 달라졌는지 찾지 못했어요."


CONTEXT = {"bsns_year": "2025", "fs_div_name": "연결", "unit_name": "백만원"}


@pytest.mark.parametrize("key, ratio_key, expected", [
    ("swapped", "current_ratio",
     "유동비율은 유동부채 1원에 유동자산이 얼마인지 보는 값이에요. 어느 숫자를 위에 놓았나요?"),
    ("no_percent", "current_ratio", "나눈 결과에 100을 곱했나요? 이 비율은 %로 나타내요."),
    ("prior_period", "roe", "표에는 당기와 전기 숫자가 나란히 있어요. 2025년 숫자를 썼는지 확인해 볼까요?"),
    ("end_balance", "roe",
     "분자는 1년 동안 쌓인 값이고, 분모는 한 시점의 잔액이에요. 분모에 어느 시점의 잔액을 넣었나요?"),
    ("separate_fs", "debt_ratio",
     "이 문제는 연결재무제표 기준이에요. 요약재무정보에는 연결과 별도 숫자가 함께 나오니 어느 표에서 가져왔는지 확인해 볼까요?"),
    ("rounding", "roe", "계산 중간에 반올림하지 않았는지 확인해 볼까요? 마지막에 한 번만 반올림해 보세요."),
    (None, "roe",
     "산식의 분자와 분모에 어떤 숫자를 넣었는지 하나씩 다시 확인해 볼까요? 단위(백만원)는 나눗셈 결과에 영향을 주지 않아요."),
])
def test_first_hint_fills_docs05_template(key, ratio_key, expected):
    assert first_hint(key, ratio_key, CONTEXT) == expected


def test_first_hint_never_contains_the_answer(cfs):
    """docs/05 작성 규칙 2: 힌트에 정답 값을 넣지 않는다."""
    accounts, results = cfs
    for ratio_key, wrongs in wrong_answers(accounts, results).items():
        for key in [w.diagnosis_key for w in wrongs] + ["rounding", None]:
            text = first_hint(key, ratio_key, CONTEXT)
            for correct in ("232.76", "29.94", "76.96", "13.07", "13.55", "10.78", "8.36", "0.617", "0.62",
                            "10.88", "33.23"):
                assert correct not in text, (ratio_key, key)
