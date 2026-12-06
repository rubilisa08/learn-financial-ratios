"""계정 추출: DART "단일회사 전체 재무제표" 응답에서 비율 계산에 필요한 계정을 뽑는다.

규칙(PRD 2단계, DECISIONS.md C-05~C-07)
- 표준 계정 ID와 재무제표 구분(sj_div)으로 먼저 찾고, 없으면 주석 번호와 공백을 지운 이름으로 찾는다.
- 손익 계정은 손익계산서(IS)에서 먼저 찾고, 없으면 포괄손익계산서(CIS)에서 찾는다.
- 학습 모드 계정은 현금흐름표(CF)와 자본변동표(SCE)에 같은 이름이나 ID가 있어도 쓰지 않는다.
- 분석 모드 계정(ANALYSIS_ACCOUNT_SPECS)은 현금흐름 항목만 CF에서 찾는다(docs/07).
- 금액은 DART가 주는 원 단위 정수다. 빈칸은 None(값 없음)으로 둔다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

BALANCE_SHEET = ("BS",)
INCOME_STATEMENTS = ("IS", "CIS")  # 앞에 있는 재무제표를 먼저 본다
CASH_FLOW = ("CF",)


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


# --- 분석 모드 계정 (docs/07 6절) ------------------------------------------------------
# 학습 모드의 extract_accounts와 화면 단위 추정에는 넣지 않는다. 계정 ID는 삼성전자 2023·2025 사업보고서
# 실제 응답에서 확인한 것만 적고, 확인하지 못한 계정은 이름으로만 찾는다(DECISIONS.md C-34).
ANALYSIS_ACCOUNT_SPECS: tuple[AccountSpec, ...] = (
    AccountSpec("cash_and_equivalents", BALANCE_SHEET, ("ifrs-full_CashAndCashEquivalents",), ("현금및현금성자산",)),
    # 단기차입금은 실제 응답에 표준 계정 ID가 없다("-표준계정코드 미사용-"). 이름으로 찾는다.
    AccountSpec("short_term_borrowings", BALANCE_SHEET, ("ifrs-full_ShorttermBorrowings",), ("단기차입금",)),
    AccountSpec("current_portion_long_term_borrowings", BALANCE_SHEET,
                ("ifrs-full_CurrentPortionOfLongtermBorrowings",), ("유동성장기부채", "유동성장기차입금")),
    AccountSpec("current_bonds", BALANCE_SHEET, (), ("유동성사채",)),
    AccountSpec("bonds", BALANCE_SHEET, ("ifrs-full_NoncurrentPortionOfNoncurrentBondsIssued",), ("사채",)),
    AccountSpec("long_term_borrowings", BALANCE_SHEET,
                ("ifrs-full_NoncurrentPortionOfNoncurrentLoansReceived",), ("장기차입금",)),
    AccountSpec("operating_cash_flow", CASH_FLOW, ("ifrs-full_CashFlowsFromUsedInOperatingActivities",),
                ("영업활동현금흐름", "영업활동으로인한현금흐름")),
    AccountSpec("investing_cash_flow", CASH_FLOW, ("ifrs-full_CashFlowsFromUsedInInvestingActivities",),
                ("투자활동현금흐름", "투자활동으로인한현금흐름")),
    AccountSpec("financing_cash_flow", CASH_FLOW, ("ifrs-full_CashFlowsFromUsedInFinancingActivities",),
                ("재무활동현금흐름", "재무활동으로인한현금흐름")),
    # 취득액은 현금 유출인데 응답에는 양수로 온다(2025 유형자산의 취득 47,522,179백만원). 쓰는 쪽에서 절댓값을 쓴다.
    AccountSpec("capex_ppe", CASH_FLOW,
                ("ifrs-full_PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities",), ("유형자산의취득",)),
    AccountSpec("capex_intangible", CASH_FLOW,
                ("ifrs-full_PurchaseOfIntangibleAssetsClassifiedAsInvestingActivities",), ("무형자산의취득",)),
    # 가치평가 연습(C-67): 손익계산서의 기본주당이익(원/주). 2026-12-06 삼성전자·KB금융 응답에서 확인
    AccountSpec("eps_basic", INCOME_STATEMENTS, ("ifrs-full_BasicEarningsLossPerShare",), ("기본주당이익", "기본주당이익(손실)")),
)


def extract_analysis_accounts(items: list[dict]) -> dict[str, AccountValue]:
    """분석 모드: 학습 모드 계정에 현금흐름·차입금·현금성자산 계정을 더해 뽑는다."""
    found = extract_accounts(items)
    for spec in ANALYSIS_ACCOUNT_SPECS:
        value = _find(spec, items)
        if value is not None:
            found[spec.key] = value
    return found
