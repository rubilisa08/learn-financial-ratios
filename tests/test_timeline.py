"""공시 타임라인과 변동 포인트 (PRD 6-9, F-30). 공시 항목은 2026-12-05 실제 응답(KB금융 정기공시·주요사항보고)의 모양을 따른다."""

from __future__ import annotations

import json

from ratios.analysis_view import build_analysis
from ratios.timeseries import ReportInput, build_series

from conftest import FIXTURES

ITEMS = [
    {"rcept_dt": "20260324", "report_nm": "[기재정정]사업보고서 (2025.12)", "rcept_no": "20260324000001", "rm": "", "flr_nm": "KB금융", "kind": "A"},
    {"rcept_dt": "20260310", "report_nm": "사업보고서 (2025.12)", "rcept_no": "20260310000002", "rm": "정", "flr_nm": "KB금융", "kind": "A"},
    {"rcept_dt": "20261116", "report_nm": "분기보고서 (2026.09)", "rcept_no": "20261116000003", "rm": "", "flr_nm": "KB금융", "kind": "A"},
    {"rcept_dt": "20251029", "report_nm": "주요사항보고서(상각형조건부자본증권발행결정)", "rcept_no": "20251029000004", "rm": "", "flr_nm": "KB금융", "kind": "B"},
    {"rcept_dt": "20250311", "report_nm": "사업보고서 (2024.12)", "rcept_no": "20250311000005", "rm": "", "flr_nm": "KB금융", "kind": "A"},
]


def _body(disclosures):
    data = json.loads((FIXTURES / "fnlttSinglAcntAll_00688996_2025_11011_CFS.json").read_text(encoding="utf-8"))
    series = build_series([ReportInput(2025, "11011", "CFS", data["list"][0]["rcept_no"], data["list"])])
    sources = {2025: {"report_name": "2025 사업보고서", "rcept_no": "R", "source_url": None, "period_names": {}}}
    return build_analysis(series, {"corp_name": "KB금융", "bsns_year": 2025, "disclosures": disclosures}, sources,
                          {"induty_code": "64992"})


def test_timeline_groups_by_related_year():
    tl = _body({"data": {"items": ITEMS}, "fetched_at": "2026-12-05T01:00:00+00:00"})["timeline"]
    assert tl["available"] and tl["count"] == 5 and tl["fetched_at"] == "2026-12-05"
    groups = {g["title"]: g for g in tl["groups"]}
    assert list(groups) == ["2025년 이후 공시", "2025년", "2024년", "2023년"]
    assert [i["rcept_no"] for i in groups["2025년 이후 공시"]["items"]] == ["20261116000003"]
    # 사업보고서 (2025.12)는 접수일이 2026년이어도 2025년에 묶인다
    y25 = groups["2025년"]
    assert [i["rcept_no"] for i in y25["items"]] == ["20260324000001", "20260310000002", "20251029000004"]
    assert y25["items"][0]["corrected"] and y25["items"][1]["corrected"] and not y25["items"][2]["corrected"]
    assert y25["annual"]["rcept_no"] == "20260324000001"  # 가장 최근(정정 반영) 사업보고서
    assert y25["items"][2]["kind_name"] == "주요사항보고"
    assert y25["items"][0]["url"] == "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260324000001"
    assert groups["2024년"]["annual"]["rcept_no"] == "20250311000005"


def test_change_points_are_numbers_only():
    tl = _body({"data": {"items": ITEMS}, "fetched_at": "2026-12-05"})["timeline"]
    y25 = next(g for g in tl["groups"] if g["year"] == 2025)
    # 금융업이라 매출액은 해당 없음으로 빠지고, 영업이익·당기순이익만 남는다(test_sector.py의 기대값과 같다)
    assert y25["points"] == [{"name": "영업이익", "text": "+5.87%", "direction": "up"},
                             {"name": "당기순이익", "text": "+16.15%", "direction": "up"}]
    assert next(g for g in tl["groups"] if g["year"] == 2023)["points"] == []  # 가장 오래된 해는 전년이 없다


def test_timeline_without_disclosures():
    tl = _body(None)["timeline"]
    assert tl["available"] is False and tl["groups"] == [] and "다시 가져오기" in tl["note"]


def test_report_file_escapes_brackets_in_link_text():
    from ratios.analysis_view import export_report
    body = _body({"data": {"items": ITEMS}, "fetched_at": "2026-12-05"})
    body["header"].update({"display_unit": body["header"]["display_unit"], "sources": [{"report_name": "2025 사업보고서", "rcept_no": "R", "source_url": "u"}]})
    md = export_report(body)
    assert r"[\[기재정정\]사업보고서 (2025.12)](https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260324000001)" in md
