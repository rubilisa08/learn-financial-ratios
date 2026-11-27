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
