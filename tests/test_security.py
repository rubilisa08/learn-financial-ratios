"""요청 경계와 보안 헤더 (C-70). 보안 점검(2026-12-07)에서 재현한 문제를 다시 막는지 확인한다."""

from __future__ import annotations

import io
import json
import logging

import httpx

from ratios.ecos import EcosClient

from test_web_analysis import _make

REPORT = {"corp_code": "00126380", "bsns_year": "2025", "reprt_code": "11011", "fs_div": "CFS", "level": "basic",
          "mode": "analysis", "request_id": "sec-1"}


def test_cross_site_simple_post_is_rejected(tmp_path):
    client, dart = _make(tmp_path)
    body = json.dumps(REPORT)
    # 다른 사이트가 사전 확인 없이 보낼 수 있는 형식(text/plain)
    res = client.post("/api/reports", content=body, headers={"Content-Type": "text/plain;charset=UTF-8"})
    assert res.status_code == 415 and res.json()["error"]["kind"] == "forbidden_request"
    # 다른 출처에서 온 쓰기 요청
    res = client.post("/api/reports", json=REPORT, headers={"Origin": "https://evil.example"})
    assert res.status_code == 403
    res = client.post("/api/reports", json=REPORT, headers={"Origin": "null"})
    assert res.status_code == 403
    assert dart.calls == []  # DART를 한 번도 부르지 않았다
    assert client.get("/api/reports").json()["reports"] == []


def test_same_origin_json_post_still_works(tmp_path):
    client, _ = _make(tmp_path)
    res = client.post("/api/reports", json=REPORT, headers={"Origin": "http://testserver"})
    assert res.status_code == 202
    # 본문이 없는 쓰기 요청(작업 취소 등)은 Content-Type이 없어도 된다
    run_id = res.json()["run_id"]
    assert client.post(f"/api/runs/{run_id}/cancel").status_code in (200, 409)


def test_unknown_host_is_rejected(tmp_path):
    client, _ = _make(tmp_path)
    assert client.get("/api/reports", headers={"Host": "evil.example:8000"}).status_code == 400
    assert client.get("/api/reports", headers={"Host": "127.0.0.1:8000"}).status_code == 200
    assert client.get("/api/reports", headers={"Host": "localhost:8000"}).status_code == 200


def test_security_headers_on_every_response(tmp_path):
    client, _ = _make(tmp_path)
    for path in ("/", "/static/app.js", "/api/reports", "/api/reports/999"):
        res = client.get(path)
        csp = res.headers["content-security-policy"]
        assert "default-src 'self'" in csp and "script-src 'self'" in csp and "frame-ancestors 'none'" in csp, path
        assert res.headers["x-content-type-options"] == "nosniff" and res.headers["x-frame-options"] == "DENY"
    html = client.get("/").text
    assert "<script>" not in html  # 인라인 스크립트가 없어야 CSP가 화면을 막지 않는다


def test_ecos_requests_are_not_logged_with_key():
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    root = logging.getLogger()
    root.addHandler(handler)
    old = root.level
    root.setLevel(logging.INFO)
    try:
        client = EcosClient("FAKEKEY1234567890ABC", transport=httpx.MockTransport(
            lambda r: httpx.Response(200, json={"StatisticSearch": {"row": []}})))
        client.fetch_annual("base_rate", 2024, 2025)
    finally:
        root.removeHandler(handler)
        root.setLevel(old)
    assert "FAKEKEY1234567890ABC" not in stream.getvalue()
