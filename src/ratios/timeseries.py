"""여러 사업보고서를 연도별 계정 값으로 합친다 (분석 모드, docs/07).

사업보고서 하나에는 당기·전기·전전기 3개 연도가 있다. 2025와 2023 보고서를 합치면 2021~2025 5개 연도가 된다.

정합성 규칙(브리프 3절, docs/07 2절)
- 연결과 별도를 섞지 않는다. 섞이면 MixedStatementsError.
- 기간을 맞춘다. 지금은 연간 사업보고서(11011)끼리만 합친다. 그 밖이면 PeriodMismatchError(D-14).
- 금액은 원(KRW) 단위 정수다. 다른 통화가 있으면 CurrencyError.
- 같은 연도 값이 보고서마다 다르면(정정) 최신 보고서 값을 쓰고 Restatement로 남긴다.
- 연도마다 자산 = 부채 + 자본을 확인하고, 맞지 않는 연도는 balance_failures에 남긴다.
- 값이 없으면 지어내지 않는다. 그 연도·계정은 비워 두고 지표 쪽에서 "공시 미제공"으로 표시한다.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ratios.accounts import AccountValue, extract_analysis_accounts
from ratios.display import _UNIT_CANDIDATES, DisplayUnit

ANNUAL_REPORT = "11011"
FINANCIAL_STATEMENTS = ("BS", "IS", "CIS", "CF")
_OFFSETS = (("current", 0), ("prior", 1), ("prior2", 2))


class SeriesError(ValueError):
    """시계열로 합칠 수 없는 보고서 묶음."""


class MixedStatementsError(SeriesError):
    pass


class PeriodMismatchError(SeriesError):
    pass


class CurrencyError(SeriesError):
    pass


@dataclass(frozen=True)
class ReportInput:
    bsns_year: int
    reprt_code: str
    fs_div: str  # "CFS" | "OFS"
    rcept_no: str | None
    items: list[dict]


@dataclass(frozen=True)
class Point:
    """한 연도·한 계정의 값과 그 출처."""
    amount: int  # 원
    account_nm: str
    matched_by: str  # "id" | "name"
    rcept_no: str | None
    report_year: int  # 이 값을 가져온 사업보고서의 사업연도
    period: str  # 그 보고서 안의 칸: "current" | "prior" | "prior2"


@dataclass(frozen=True)
class Restatement:
    year: int
    account_key: str
    kept: Point  # 최신 보고서 값(쓰는 값)
    older: Point  # 예전 보고서 값


@dataclass
class Series:
    fs_div: str
    years: list[int]  # 오래된 해부터
    values: dict[int, dict[str, Point]]
    restatements: list[Restatement] = field(default_factory=list)
    balance_failures: dict[int, str] = field(default_factory=dict)

    def point(self, year: int, key: str) -> Point | None:
        return self.values.get(year, {}).get(key)

    def amount(self, year: int, key: str) -> int | None:
        point = self.point(year, key)
        return None if point is None else point.amount


def _check_reports(reports: list[ReportInput]) -> None:
    if not reports:
        raise SeriesError("합칠 보고서가 없습니다.")
    other = sorted({r.reprt_code for r in reports if r.reprt_code != ANNUAL_REPORT})
    if other:
        raise PeriodMismatchError(f"연간 사업보고서(11011)끼리만 합칩니다. 다른 보고서: {', '.join(other)}")
    divs = sorted({r.fs_div for r in reports})
    if len(divs) > 1:
        raise MixedStatementsError(f"연결재무제표와 별도재무제표를 섞을 수 없습니다: {', '.join(divs)}")
    years = [r.bsns_year for r in reports]
    if len(years) != len(set(years)):
        raise SeriesError("같은 사업연도의 보고서가 두 개 있습니다.")
    for report in reports:
        currencies = sorted({(i.get("currency") or "").strip() for i in report.items
                             if i.get("sj_div") in FINANCIAL_STATEMENTS} - {""})
        if currencies and currencies != ["KRW"]:
            raise CurrencyError(f"{report.bsns_year} 보고서에 원화가 아닌 금액이 있습니다: {', '.join(currencies)}")


def _point(account: AccountValue, period: str, report: ReportInput) -> Point | None:
    amount = getattr(account, period)
    if amount is None:
        return None
    return Point(amount, account.account_nm, account.matched_by, report.rcept_no, report.bsns_year, period)


def build_series(reports: list[ReportInput]) -> Series:
    """보고서들을 연도별 계정 값으로 합친다. 최신 보고서가 앞선다."""
    _check_reports(reports)
    values: dict[int, dict[str, Point]] = {}
    restatements: list[Restatement] = []
    for report in sorted(reports, key=lambda r: r.bsns_year, reverse=True):
        accounts = extract_analysis_accounts(report.items)
        for key, account in accounts.items():
            for period, offset in _OFFSETS:
                point = _point(account, period, report)
                if point is None:
                    continue
                year_values = values.setdefault(report.bsns_year - offset, {})
                kept = year_values.get(key)
                if kept is None:
                    year_values[key] = point
                elif kept.amount != point.amount and kept.report_year != point.report_year:
                    restatements.append(Restatement(report.bsns_year - offset, key, kept, point))
    series = Series(fs_div=reports[0].fs_div, years=sorted(values), values=values, restatements=restatements)
    for year in series.years:
        assets, liabilities, equity = (series.amount(year, k) for k in ("total_assets", "total_liabilities",
                                                                          "total_equity"))
        if None not in (assets, liabilities, equity) and assets != liabilities + equity:
            series.balance_failures[year] = f"자산총계 {assets} ≠ 부채총계 {liabilities} + 자본총계 {equity}"
    return series


PER_SHARE_KEYS = {"eps_basic"}


def series_display_unit(series: Series) -> DisplayUnit:
    """화면 금액 단위(D-17): 모든 연도·계정 금액이 나누어떨어지는 가장 큰 단위."""
    # 주당 값(기본주당이익, 원/주)은 금액 단위를 정하는 데 쓰지 않는다(C-67)
    amounts = [p.amount for year in series.values.values() for key, p in year.items() if key not in PER_SHARE_KEYS]
    if not amounts:
        return DisplayUnit("원", 1)
    for divisor, name in _UNIT_CANDIDATES:
        if all(a % divisor == 0 for a in amounts):
            return DisplayUnit(name, divisor)
    return DisplayUnit("원", 1)
