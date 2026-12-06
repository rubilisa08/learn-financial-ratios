"""한국은행 경제통계시스템(ECOS) Open API (C-67).

2026-12-06 시험용 키로 실제 응답을 확인한 통계(연간, A):
- 722Y001 / 0101000 한국은행 기준금리(연%). 연간 값은 그해 말 기준금리다(2020년 0.5 = 5월 인하 뒤 값).
- 901Y009 / 0       소비자물가지수 총지수(2020=100). 상승률은 이 지수의 전년 대비 변화로 계산한다.
- 721Y001 / 5020000 국고채(3년), 5050000 국고채(10년)(연%). 연간 값은 연평균이다.
인증키는 주소 안에 들어가므로 오류 메시지나 기록에 주소를 남기지 않는다.
"""

from __future__ import annotations

import logging

import httpx

# 인증키가 요청 주소 안에 들어간다. httpx는 INFO 수준에서 주소를 로그로 남기므로 낮춘다(dart.py와 같다, C-70)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

BASE_URL = "https://ecos.bok.or.kr/api/StatisticSearch"
SERIES = {  # 키: (통계표, 항목, 이름, 기준)
    "base_rate": ("722Y001", "0101000", "한국은행 기준금리", "연말"),
    "cpi_index": ("901Y009", "0", "소비자물가지수", "연간"),
    "ktb3": ("721Y001", "5020000", "국고채 3년 금리", "연평균"),
    "ktb10": ("721Y001", "5050000", "국고채 10년 금리", "연평균"),
}


class EcosError(Exception):
    pass


class EcosClient:
    def __init__(self, api_key: str, *, transport: httpx.BaseTransport | None = None, timeout: float = 20.0):
        self._api_key = api_key
        self._client = httpx.Client(timeout=timeout, transport=transport)

    def __repr__(self) -> str:
        return "EcosClient(api_key=***)"

    def close(self) -> None:
        self._client.close()

    def fetch_annual(self, key: str, start: int, end: int) -> dict[int, str]:
        """연간 값: {연도: 값 문자열}. 값이 없으면 빈 사전."""
        stat, item, _, _ = SERIES[key]
        url = f"{BASE_URL}/{self._api_key}/json/kr/1/100/{stat}/A/{start}/{end}/{item}"
        try:
            response = self._client.get(url)
        except httpx.HTTPError as exc:
            raise EcosError(f"ECOS에 연결하지 못했습니다: {type(exc).__name__}") from None
        if response.status_code != 200:
            raise EcosError(f"ECOS가 HTTP {response.status_code}로 응답했습니다")
        try:
            data = response.json()
        except ValueError:
            raise EcosError("ECOS 응답이 JSON 형식이 아닙니다") from None
        if self._api_key.encode() in response.content:
            raise EcosError("ECOS 응답에 인증키가 들어 있어 쓰지 않습니다")
        result = data.get("RESULT")
        if result:
            if result.get("CODE") == "INFO-200":  # 해당하는 데이터가 없습니다
                return {}
            raise EcosError(f"ECOS 오류 {result.get('CODE')}")
        rows = (data.get("StatisticSearch") or {}).get("row") or []
        return {int(r["TIME"]): r["DATA_VALUE"] for r in rows if r.get("TIME", "").isdigit() and r.get("DATA_VALUE")}
