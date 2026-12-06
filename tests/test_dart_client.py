"""DART 호출부 시험. 실제 DART에 접속하지 않고 가짜 응답으로 확인한다."""

from __future__ import annotations

import json

import httpx
import pytest

from ratios.config import ConfigError, get_dart_api_key
from ratios.dart import DartClient, DartError, DartErrorKind

FAKE_KEY = "a" * 40


def _client(handler) -> DartClient:
    return DartClient(FAKE_KEY, transport=httpx.MockTransport(handler))


def _json_response(payload: dict) -> httpx.Response:
    return httpx.Response(200, content=json.dumps(payload).encode("utf-8"))


def test_sends_documented_params_and_keeps_key_out_of_result():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(dict(request.url.params))
        seen["path"] = request.url.path
        return _json_response({"status": "000", "message": "정상", "list": [{"account_nm": "자산총계"}]})

    result = _client(handler).fetch_full_statements("00126380", "2025", "11011", "CFS")

    assert seen["path"] == "/api/fnlttSinglAcntAll.json"
    assert seen["crtfc_key"] == FAKE_KEY
    assert (seen["corp_code"], seen["bsns_year"], seen["reprt_code"], seen["fs_div"]) == (
        "00126380", "2025", "11011", "CFS",
    )
    assert "crtfc_key" not in result.request
    assert FAKE_KEY not in json.dumps(result.request)
    assert len(result.items) == 1


@pytest.mark.parametrize(
    ("status", "kind"),
    [
        ("010", DartErrorKind.AUTH_KEY),
        ("013", DartErrorKind.FILING_NOT_FOUND),
        ("020", DartErrorKind.RATE_LIMIT),
        ("100", DartErrorKind.BAD_REQUEST),
        ("800", DartErrorKind.SERVICE_DOWN),
        ("999", DartErrorKind.UNKNOWN),
    ],
)
def test_maps_dart_status_to_error_kind(status, kind):
    client = _client(lambda request: _json_response({"status": status, "message": "메시지"}))
    with pytest.raises(DartError) as info:
        client.fetch_full_statements("00126380", "2025")
    assert info.value.kind == kind
    assert info.value.status == status
    assert info.value.next_action


def test_network_error_message_never_contains_key():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"연결 실패: {request.url}", request=request)

    with pytest.raises(DartError) as info:
        _client(handler).fetch_full_statements("00126380", "2025")
    assert info.value.kind == DartErrorKind.NETWORK
    assert FAKE_KEY not in str(info.value)
    assert info.value.__cause__ is None
    assert info.value.__suppress_context__ is True


def test_non_json_response_is_unknown_error():
    client = _client(lambda request: httpx.Response(200, content="<html>점검</html>".encode("utf-8")))
    with pytest.raises(DartError) as info:
        client.fetch_full_statements("00126380", "2025")
    assert info.value.kind == DartErrorKind.UNKNOWN


@pytest.mark.parametrize(
    ("corp_code", "year", "reprt", "fs_div"),
    [
        ("1234", "2025", "11011", "CFS"),
        ("00126380", "2014", "11011", "CFS"),
        ("00126380", "2025", "99999", "CFS"),
        ("00126380", "2025", "11011", "SFS"),
    ],
)
def test_rejects_invalid_input_before_calling(corp_code, year, reprt, fs_div):
    def handler(request):  # 호출되면 안 된다.
        raise AssertionError("잘못된 입력인데 DART를 호출했다")

    with pytest.raises(ValueError):
        _client(handler).fetch_full_statements(corp_code, year, reprt, fs_div)


def test_repr_hides_key():
    assert FAKE_KEY not in repr(DartClient(FAKE_KEY))


def test_missing_or_malformed_key_message_has_no_value(tmp_path, monkeypatch):
    monkeypatch.delenv("DART_API_KEY", raising=False)
    empty = tmp_path / ".env"
    empty.write_text("DART_API_KEY=\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        get_dart_api_key(empty)

    monkeypatch.delenv("DART_API_KEY", raising=False)
    bad = tmp_path / "bad.env"
    bad.write_text('DART_API_KEY="short-secret-value"\n', encoding="utf-8")
    with pytest.raises(ConfigError) as info:
        get_dart_api_key(bad)
    assert "short-secret-value" not in str(info.value)


def test_key_with_surrounding_whitespace_is_trimmed(tmp_path, monkeypatch):
    monkeypatch.delenv("DART_API_KEY", raising=False)
    env = tmp_path / ".env"
    env.write_text(f"DART_API_KEY=\t{FAKE_KEY}  \n", encoding="utf-8")
    assert get_dart_api_key(env) == FAKE_KEY


# --- 공시검색 (list.json, C-56). 요청 항목은 개발가이드 apiId=2019001, 응답 모양은 2026-12-05 실제 응답과 같다

def _item(no, name="사업보고서 (2025.12)", dt="20260310"):
    return {"corp_cls": "Y", "corp_name": "회사", "corp_code": "00126380", "stock_code": "005930", "report_nm": name,
            "rcept_no": no, "flr_nm": "회사", "rcept_dt": dt, "rm": ""}


def test_fetch_disclosures_pages_through_and_keeps_key_out():
    seen = []

    def handler(request):
        params = dict(request.url.params)
        seen.append(params)
        page = int(params["page_no"])
        return _json_response({"status": "000", "message": "정상", "page_no": page, "total_page": 2,
                               "list": [_item(f"2026000000000{page}")]})

    items = _client(handler).fetch_disclosures("00126380", "20210101", "20261205", "A")
    assert [s["page_no"] for s in seen] == ["1", "2"]
    assert seen[0]["pblntf_ty"] == "A" and seen[0]["page_count"] == "100" and seen[0]["bgn_de"] == "20210101"
    assert [i["rcept_no"] for i in items] == ["20260000000001", "20260000000002"]
    assert items[0]["kind"] == "A" and set(items[0]) == {"rcept_dt", "report_nm", "rcept_no", "rm", "flr_nm", "kind"}
    assert FAKE_KEY not in json.dumps(items)


def test_fetch_disclosures_no_data_is_empty_and_errors_are_classified():
    assert _client(lambda r: _json_response({"status": "013", "message": "조회된 데이타가 없습니다."})).fetch_disclosures(
        "00126380", "20210101", "20261205", "B") == []
    with pytest.raises(DartError) as exc:
        _client(lambda r: _json_response({"status": "020", "message": "요청 제한"})).fetch_disclosures(
            "00126380", "20210101", "20261205", "A")
    assert exc.value.kind == DartErrorKind.RATE_LIMIT
