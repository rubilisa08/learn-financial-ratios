"""계정 추출: DART "단일회사 전체 재무제표" 응답에서 비율 계산에 필요한 계정을 뽑는다.

규칙(PRD 2단계, DECISIONS.md C-05~C-07)
- 표준 계정 ID와 재무제표 구분(sj_div)으로 먼저 찾고, 없으면 주석 번호와 공백을 지운 이름으로 찾는다.
- 손익 계정은 손익계산서(IS)에서 먼저 찾고, 없으면 포괄손익계산서(CIS)에서 찾는다.
- 현금흐름표(CF)와 자본변동표(SCE)에 같은 이름이나 ID가 있어도 쓰지 않는다.
- 금액은 DART가 주는 원 단위 정수다. 빈칸은 None(값 없음)으로 둔다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

BALANCE_SHEET = ("BS",)
INCOME_STATEMENTS = ("IS", "CIS")  # 앞에 있는 재무제표를 먼저 본다


@dataclass(frozen=True)
class AccountSpec:
    key: str
    statements: tuple[str, ...]
    account_ids: tuple[str, ...]
    # 이름으로 찾을 때 쓰는 이름. 비워 두면 이름으로 찾지 않는다(같은 이름이 여러 뜻으로 쓰이는 계정).
    names: tuple[str, ...] = ()


ACCOUNT_SPECS: tuple[AccountSpec, ...] = (
    AccountSpec("current_assets", BALANCE_SHEET, ("ifrs-full_CurrentAssets",), ("유동자산",)),
    AccountSpec("total_assets", BALANCE_SHEET, ("ifrs-full_Assets",), ("자산총계",)),
    AccountSpec("current_liabilities", BALANCE_SHEET, ("ifrs-full_CurrentLiabilities",), ("유동부채",)),
    AccountSpec("total_liabilities", BALANCE_SHEET, ("ifrs-full_Liabilities",), ("부채총계",)),
    AccountSpec("total_equity", BALANCE_SHEET, ("ifrs-full_Equity",), ("자본총계",)),
    # "지배기업 소유주지분"은 같은 이름이 자본과 순이익에 모두 쓰이므로 ID로만 찾는다(C-06).
    AccountSpec("equity_owners", BALANCE_SHEET, ("ifrs-full_EquityAttributableToOwnersOfParent",)),
    AccountSpec("revenue", INCOME_STATEMENTS, ("ifrs-full_Revenue",), ("매출액", "수익(매출액)", "영업수익")),
    AccountSpec("operating_income", INCOME_STATEMENTS, ("dart_OperatingIncomeLoss",), ("영업이익", "영업이익(손실)")),
    AccountSpec(
        "net_income", INCOME_STATEMENTS, ("ifrs-full_ProfitLoss",),
        ("당기순이익", "당기순이익(손실)", "연결당기순이익"),
    ),
    AccountSpec("net_income_owners", INCOME_STATEMENTS, ("ifrs-full_ProfitLossAttributableToOwnersOfParent",)),
)

_NOTE_PATTERN = re.compile(r"\(주[\d,\s]*\)")  # 예: "(주30)", "(주4,5,7,29)"


@dataclass(frozen=True)
class AccountValue:
    account_key: str
    sj_div: str
    account_id: str
    account_nm: str  # 원문 이름 그대로
    matched_by: str  # "id" 또는 "name"
    current: int | None  # 당기, 원
    prior: int | None  # 전기, 원
    prior2: int | None  # 전전기, 원 (사업보고서에만 있다)


def normalize_name(name: str) -> str:
    """이름 비교용: 주석 번호와 공백을 지운다."""
    return re.sub(r"\s+", "", _NOTE_PATTERN.sub("", name or ""))


def parse_amount(text: str | None) -> int | None:
    """DART 금액 문자열을 원 단위 정수로 바꾼다. 빈칸이나 읽을 수 없는 값은 None."""
    if text is None:
        return None
    cleaned = str(text).replace(",", "").strip()
    if cleaned in ("", "-"):
        return None
    try:
        return int(cleaned)
    except ValueError:
        return None


def _to_value(spec: AccountSpec, item: dict, matched_by: str) -> AccountValue:
    return AccountValue(
        account_key=spec.key,
        sj_div=item.get("sj_div", ""),
        account_id=item.get("account_id", ""),
        account_nm=item.get("account_nm", ""),
        matched_by=matched_by,
        current=parse_amount(item.get("thstrm_amount")),
        prior=parse_amount(item.get("frmtrm_amount")),
        prior2=parse_amount(item.get("bfefrmtrm_amount")),
    )


def _find(spec: AccountSpec, items: list[dict]) -> AccountValue | None:
    wanted_names = {normalize_name(n) for n in spec.names}
    for statement in spec.statements:
        rows = [item for item in items if item.get("sj_div") == statement]
        for item in rows:
            if item.get("account_id") in spec.account_ids:
                return _to_value(spec, item, "id")
        if wanted_names:
            for item in rows:
                if normalize_name(item.get("account_nm", "")) in wanted_names:
                    return _to_value(spec, item, "name")
    return None


def extract_accounts(items: list[dict]) -> dict[str, AccountValue]:
    """응답 항목 목록에서 계정을 뽑는다. 찾지 못한 계정은 결과에 넣지 않는다."""
    found: dict[str, AccountValue] = {}
    for spec in ACCOUNT_SPECS:
        value = _find(spec, items)
        if value is not None:
            found[spec.key] = value
    return found
