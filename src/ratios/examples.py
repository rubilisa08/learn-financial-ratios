"""회사 고르기 화면의 학습 예시 (DECISIONS.md C-46).

고르는 기준은 "좋은 회사"나 "화제인 회사"가 아니라 재무제표 구조가 서로 달라 비교하며 배우기 좋은가다.
투자 추천처럼 보이지 않도록 화면에 그 기준을 함께 쓴다(PRD 원칙 3, 브리프 2절).
설명 속 숫자는 2025 사업보고서 실제 응답(tests/fixtures/dart)으로 tests/test_examples.py가 확인한다.
"""

from __future__ import annotations

EXAMPLE_NOTE = "투자 추천이 아니라, 재무제표 구조가 서로 달라 비교하며 배우기 좋은 예시입니다."

EXAMPLES: tuple[dict, ...] = (
    {"corp_code": "00126380", "corp_name": "삼성전자", "lesson": "연결과 별도의 차이",
     "detail": "2025년 부채비율이 연결 29.94%, 별도 41.12%로 다르다. 상단의 연결/별도 토글로 비교해 보자.",
     "suggest": {"mode": "analysis", "fs_div": "CFS", "bsns_year": "2025"}},
    {"corp_code": "00164779", "corp_name": "SK하이닉스", "lesson": "적자전환·흑자전환",
     "detail": "2023년 영업손실(-7조 7,303억원)이 나서 영업이익 성장률이 2023년 '적자전환', 2024년 '흑자전환'으로 나온다.",
     "suggest": {"mode": "analysis", "fs_div": "CFS", "bsns_year": "2025"}},
    {"corp_code": "00688996", "corp_name": "KB금융", "lesson": "금융회사는 계산 안 되는 비율이 있다",
     "detail": "재무상태표에 유동자산·유동부채가, 손익계산서에 매출액이 없어 유동비율과 영업이익률이 나오지 않는다. "
               "은행은 고객 예금이 부채로 잡혀 2025년 부채비율이 1,211.73%다.",
     "suggest": {"mode": "analysis", "fs_div": "CFS", "bsns_year": "2025"}},
    {"corp_code": "00120021", "corp_name": "LG", "lesson": "지주회사의 연결과 별도",
     "detail": "2025년 매출액이 연결 7조 2,525억원, 별도 8,850억원이다. 자회사 매출은 연결에만 들어간다.",
     "suggest": {"mode": "analysis", "fs_div": "CFS", "bsns_year": "2025"}},
)
