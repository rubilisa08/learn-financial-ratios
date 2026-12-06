"""OpenDART OpenAPI 호출.

요청 인자와 응답 항목은 OpenDART 개발가이드 "단일회사 전체 재무제표"(apiId=2019020)를 따른다.
인증키는 요청 인자로만 보내고, 결과·오류·로그에는 남기지 않는다.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum

import httpx

BASE_URL = "https://opendart.fss.or.kr/api"
FULL_STATEMENTS_PATH = "/fnlttSinglAcntAll.json"
CORP_CODE_PATH = "/corpCode.xml"
COMPANY_PATH = "/company.json"
LIST_PATH = "/list.json"
DIVIDEND_PATH = "/alotMatter.json"
SHARES_PATH = "/stockTotqySttus.json"

# httpx는 INFO 수준에서 요청 주소를 로그로 남긴다. 주소에 인증키가 들어 있으므로 낮춘다.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

REPORT_CODES = {
    "11011": "사업보고서",
    "11012": "반기보고서",
    "11013": "1분기보고서",
    "11014": "3분기보고서",
}
FS_DIVS = {"CFS": "연결재무제표", "OFS": "재무제표(별도)"}


class DartErrorKind(StrEnum):
    AUTH_KEY = "auth_key"
    RATE_LIMIT = "rate_limit"
    FILING_NOT_FOUND = "filing_not_found"
    BAD_REQUEST = "bad_request"
    SERVICE_DOWN = "service_down"
    NETWORK = "network"
    UNKNOWN = "unknown"


# OpenDART 개발가이드의 메시지 설명을 오류 종류로 묶는다.
STATUS_TO_KIND = {
    "010": DartErrorKind.AUTH_KEY,  # 등록되지 않은 키
    "011": DartErrorKind.AUTH_KEY,  # 사용할 수 없는 키
    "012": DartErrorKind.AUTH_KEY,  # 접근할 수 없는 IP
    "901": DartErrorKind.AUTH_KEY,  # 개인정보 보유기간 만료
    "013": DartErrorKind.FILING_NOT_FOUND,  # 조회된 데이터 없음
    "014": DartErrorKind.FILING_NOT_FOUND,  # 파일 없음
    "020": DartErrorKind.RATE_LIMIT,  # 요청 제한 초과
    "021": DartErrorKind.RATE_LIMIT,  # 조회 가능한 회사 수 초과
    "100": DartErrorKind.BAD_REQUEST,  # 부적절한 필드 값
    "101": DartErrorKind.BAD_REQUEST,  # 부적절한 접근
    "800": DartErrorKind.SERVICE_DOWN,  # 시스템 점검
    "900": DartErrorKind.UNKNOWN,  # 정의되지 않은 오류
}

NEXT_ACTION = {
    DartErrorKind.AUTH_KEY: ".env의 DART_API_KEY가 맞는지, OpenDART에서 키가 사용 중인지 확인해 주세요.",
    DartErrorKind.RATE_LIMIT: "오늘의 요청 한도를 넘었습니다. 내일 다시 시도해 주세요.",
    DartErrorKind.FILING_NOT_FOUND: "해당 연도·보고서가 없습니다. 다른 연도나 보고서를 골라 주세요.",
    DartErrorKind.BAD_REQUEST: "요청 값이 잘못되었습니다. 회사, 연도, 보고서 종류를 확인해 주세요.",
    DartErrorKind.SERVICE_DOWN: "DART 시스템 점검 중입니다. 잠시 뒤 다시 시도해 주세요.",
    DartErrorKind.NETWORK: "DART에 연결하지 못했습니다. 인터넷 연결을 확인하고 다시 시도해 주세요.",
    DartErrorKind.UNKNOWN: "알 수 없는 오류입니다. 잠시 뒤 다시 시도해 주세요.",
}


class DartError(Exception):
    """DART 호출 실패. 메시지에는 인증키나 요청 주소를 넣지 않는다."""

    def __init__(self, kind: DartErrorKind, message: str, status: str | None = None):
        self.kind = kind
        self.status = status
        self.message = message
        super().__init__(str(self))

    @property
    def next_action(self) -> str:
        return NEXT_ACTION[self.kind]

    def __str__(self) -> str:
        code = f", DART 코드 {self.status}" if self.status else ""
        return f"{self.message} ({self.kind}{code})"


@dataclass(frozen=True)
class FetchResult:
    raw: bytes  # 응답 본문 그대로. 가공하지 않는다(PRD: 원본 보관).
    data: dict
    request: dict  # 인증키를 뺀 요청 인자
    fetched_at: str  # UTC ISO 8601
    items: list = field(default_factory=list)


def _validate(corp_code: str, bsns_year: str, reprt_code: str, fs_div: str) -> None:
    if not re.fullmatch(r"\d{8}", corp_code):
        raise ValueError("corp_code는 숫자 8자리여야 합니다.")
    if not re.fullmatch(r"\d{4}", bsns_year) or int(bsns_year) < 2015:
        raise ValueError("bsns_year는 2015 이후의 네 자리 연도여야 합니다.")
    if reprt_code not in REPORT_CODES:
        raise ValueError(f"reprt_code는 {', '.join(REPORT_CODES)} 중 하나여야 합니다.")
    if fs_div not in FS_DIVS:
        raise ValueError(f"fs_div는 {', '.join(FS_DIVS)} 중 하나여야 합니다.")


class DartClient:
    def __init__(self, api_key: str, *, transport: httpx.BaseTransport | None = None, timeout: float = 20.0):
        self._api_key = api_key
        self._client = httpx.Client(base_url=BASE_URL, timeout=timeout, transport=transport)

    def __repr__(self) -> str:  # 디버깅 출력에 키가 섞이지 않게 한다.
        return "DartClient(api_key=***)"

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "DartClient":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def leaks_key(self, data: bytes) -> bool:
        """응답에 인증키가 되돌아왔는지 확인한다. 그런 응답은 저장하지 않는다(C-10)."""
        return self._api_key.encode() in data

    def fetch_corp_codes(self) -> bytes:
        """고유번호 목록(ZIP 안의 XML)을 받는다. 개발가이드 apiId=2019018, DECISIONS.md C-22."""
        try:
            response = self._client.get(CORP_CODE_PATH, params={"crtfc_key": self._api_key}, timeout=120.0)
        except httpx.HTTPError as exc:
            raise DartError(DartErrorKind.NETWORK, f"DART에 연결하지 못했습니다: {type(exc).__name__}") from None
        if response.status_code != 200:
            raise DartError(DartErrorKind.NETWORK, f"DART가 HTTP {response.status_code}로 응답했습니다")
        content = response.content
        if content[:2] == b"PK":  # ZIP 파일
            return content
        # 오류일 때는 ZIP 대신 status와 message가 든 XML이나 JSON이 온다.
        status = re.search(rb"<status>(\d+)</status>|\"status\"\s*:\s*\"(\d+)\"", content)
        message = re.search(rb"<message>(.*?)</message>|\"message\"\s*:\s*\"(.*?)\"", content)
        code = (status.group(1) or status.group(2)).decode() if status else ""
        text = (message.group(1) or message.group(2)).decode("utf-8", "replace") if message else "DART 오류"
        raise DartError(STATUS_TO_KIND.get(code, DartErrorKind.UNKNOWN), text, status=code or None)

    def fetch_company(self, corp_code: str) -> dict:
        """기업개황(company.json). 2026-11-29 실제 응답으로 항목을 확인했다(DECISIONS.md C-37)."""
        if not re.fullmatch(r"\d{8}", corp_code or ""):
            raise DartError(DartErrorKind.BAD_REQUEST, "회사 고유번호는 숫자 8자리여야 합니다")
        try:
            response = self._client.get(COMPANY_PATH, params={"crtfc_key": self._api_key, "corp_code": corp_code})
        except httpx.HTTPError as exc:
            raise DartError(DartErrorKind.NETWORK, f"DART에 연결하지 못했습니다: {type(exc).__name__}") from None
        if response.status_code != 200:
            raise DartError(DartErrorKind.NETWORK, f"DART가 HTTP {response.status_code}로 응답했습니다")
        try:
            data = response.json()
        except ValueError:
            raise DartError(DartErrorKind.UNKNOWN, "DART 응답이 JSON 형식이 아닙니다") from None
        status = str(data.get("status", ""))
        if status != "000":
            raise DartError(STATUS_TO_KIND.get(status, DartErrorKind.UNKNOWN),
                            str(data.get("message", "")).strip() or "DART 오류", status=status)
        return data

    def fetch_disclosures(self, corp_code: str, bgn_de: str, end_de: str, pblntf_ty: str, max_pages: int = 5) -> list[dict]:
        """공시검색(list.json, 개발가이드 apiId=2019001). 2026-12-05 실제 응답으로 확인했다(DECISIONS.md C-56).
        고유번호를 주면 3개월 검색 제한이 없다. 한 번에 최대 100건이라 페이지를 넘겨 받는다. 조회된 공시가 없으면(013) 빈 목록."""
        if not re.fullmatch(r"\d{8}", corp_code or ""):
            raise DartError(DartErrorKind.BAD_REQUEST, "회사 고유번호는 숫자 8자리여야 합니다")
        items: list[dict] = []
        for page in range(1, max_pages + 1):
            params = {"corp_code": corp_code, "bgn_de": bgn_de, "end_de": end_de, "pblntf_ty": pblntf_ty,
                      "page_no": page, "page_count": 100}
            try:
                response = self._client.get(LIST_PATH, params={"crtfc_key": self._api_key, **params})
            except httpx.HTTPError as exc:
                raise DartError(DartErrorKind.NETWORK, f"DART에 연결하지 못했습니다: {type(exc).__name__}") from None
            if response.status_code != 200:
                raise DartError(DartErrorKind.NETWORK, f"DART가 HTTP {response.status_code}로 응답했습니다")
            try:
                data = response.json()
            except ValueError:
                raise DartError(DartErrorKind.UNKNOWN, "DART 응답이 JSON 형식이 아닙니다") from None
            status = str(data.get("status", ""))
            if status == "013":
                break
            if status != "000":
                raise DartError(STATUS_TO_KIND.get(status, DartErrorKind.UNKNOWN),
                                str(data.get("message", "")).strip() or "DART 오류", status=status)
            items += [{k: i.get(k) for k in ("rcept_dt", "report_nm", "rcept_no", "rm", "flr_nm")} | {"kind": pblntf_ty}
                      for i in data.get("list") or []]
            if page >= int(data.get("total_page") or 1):
                break
        return items

    def fetch_dividends(self, corp_code: str, bsns_year: str) -> list[dict]:
        """배당에 관한 사항(alotMatter.json, 개발가이드 apiId=2019005). 사업보고서 한 개에 당기·전기·전전기 세 해가 온다.
        행 이름(se)은 가이드에 없어 2026-12-05 실제 응답으로 확인했다(DECISIONS.md C-56). 조회된 값이 없으면(013) 빈 목록."""
        _validate(corp_code, bsns_year, "11011", "CFS")
        params = {"corp_code": corp_code, "bsns_year": bsns_year, "reprt_code": "11011"}
        try:
            response = self._client.get(DIVIDEND_PATH, params={"crtfc_key": self._api_key, **params})
        except httpx.HTTPError as exc:
            raise DartError(DartErrorKind.NETWORK, f"DART에 연결하지 못했습니다: {type(exc).__name__}") from None
        if response.status_code != 200:
            raise DartError(DartErrorKind.NETWORK, f"DART가 HTTP {response.status_code}로 응답했습니다")
        try:
            data = response.json()
        except ValueError:
            raise DartError(DartErrorKind.UNKNOWN, "DART 응답이 JSON 형식이 아닙니다") from None
        status = str(data.get("status", ""))
        if status == "013":
            return []
        if status != "000":
            raise DartError(STATUS_TO_KIND.get(status, DartErrorKind.UNKNOWN),
                            str(data.get("message", "")).strip() or "DART 오류", status=status)
        keys = ("rcept_no", "se", "stock_knd", "thstrm", "frmtrm", "lwfr", "stlm_dt")
        return [{k: i.get(k) for k in keys} for i in data.get("list") or []]

    def fetch_share_counts(self, corp_code: str, bsns_year: str) -> list[dict]:
        """주식의 총수 현황(stockTotqySttus.json). 2026-12-06 실제 응답으로 확인(C-67): 행 se = 보통주·우선주·합계·비고,
        istc_totqy 발행주식 총수, tesstk_co 자기주식 수, distb_stock_co 유통주식 수. 조회된 값이 없으면(013) 빈 목록."""
        _validate(corp_code, bsns_year, "11011", "CFS")
        params = {"corp_code": corp_code, "bsns_year": bsns_year, "reprt_code": "11011"}
        try:
            response = self._client.get(SHARES_PATH, params={"crtfc_key": self._api_key, **params})
        except httpx.HTTPError as exc:
            raise DartError(DartErrorKind.NETWORK, f"DART에 연결하지 못했습니다: {type(exc).__name__}") from None
        if response.status_code != 200:
            raise DartError(DartErrorKind.NETWORK, f"DART가 HTTP {response.status_code}로 응답했습니다")
        try:
            data = response.json()
        except ValueError:
            raise DartError(DartErrorKind.UNKNOWN, "DART 응답이 JSON 형식이 아닙니다") from None
        status = str(data.get("status", ""))
        if status == "013":
            return []
        if status != "000":
            raise DartError(STATUS_TO_KIND.get(status, DartErrorKind.UNKNOWN),
                            str(data.get("message", "")).strip() or "DART 오류", status=status)
        keys = ("rcept_no", "se", "istc_totqy", "tesstk_co", "distb_stock_co", "stlm_dt")
        return [{k: i.get(k) for k in keys} for i in data.get("list") or []]

    def fetch_full_statements(
        self, corp_code: str, bsns_year: str, reprt_code: str = "11011", fs_div: str = "CFS"
    ) -> FetchResult:
        """단일회사 전체 재무제표를 받는다."""
        _validate(corp_code, bsns_year, reprt_code, fs_div)
        public_params = {
            "corp_code": corp_code,
            "bsns_year": bsns_year,
            "reprt_code": reprt_code,
            "fs_div": fs_div,
        }
        try:
            response = self._client.get(
                FULL_STATEMENTS_PATH, params={"crtfc_key": self._api_key, **public_params}
            )
        except httpx.HTTPError as exc:
            # 원래 예외에는 인증키가 든 주소가 들어 있으므로 이어 붙이지 않는다(from None).
            raise DartError(DartErrorKind.NETWORK, f"DART에 연결하지 못했습니다: {type(exc).__name__}") from None

        if response.status_code != 200:
            raise DartError(DartErrorKind.NETWORK, f"DART가 HTTP {response.status_code}로 응답했습니다")
        try:
            data = response.json()
        except ValueError:
            raise DartError(DartErrorKind.UNKNOWN, "DART 응답이 JSON 형식이 아닙니다") from None

        status = str(data.get("status", ""))
        if status != "000":
            kind = STATUS_TO_KIND.get(status, DartErrorKind.UNKNOWN)
            raise DartError(kind, str(data.get("message", "")).strip() or "DART 오류", status=status)

        return FetchResult(
            raw=response.content,
            data=data,
            request={"api": "fnlttSinglAcntAll", **public_params},
            fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            items=list(data.get("list") or []),
        )
