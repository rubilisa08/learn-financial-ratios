"""웹 서버 (FastAPI). API_SPEC.md 2절의 v1 요청과 화면(HTML)을 내려준다.

실행: uv run uvicorn --factory ratios.web.app:create_app --host 127.0.0.1 --port 8000
"""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from ratios.config import PROJECT_ROOT
from ratios.llm import default_llm, provider_label
from ratios.service import ApiError, ReportService, Settings

STATIC_DIR = Path(__file__).parent / "static"


def default_settings() -> Settings:
    return Settings(
        data_dir=Path(os.environ.get("APP_DATA_DIR", PROJECT_ROOT / "data")),
        feature_stage=os.environ.get("APP_FEATURE_STAGE", "v1"),
        llm_factory=default_llm,
        assistant_provider_label=provider_label(),
        assistant_daily_limit=int(os.environ.get("APP_ASSISTANT_DAILY_LIMIT", "100")),
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or default_settings()
    service = ReportService(settings)
    app = FastAPI(title="공시로 배우는 재무제표", docs_url=None, redoc_url=None)
    app.state.service = service

    if settings.auto_refresh_companies and service.companies_need_refresh():
        service.refresh_companies_in_background()

    @app.exception_handler(ApiError)
    async def api_error(_: Request, exc: ApiError):
        return JSONResponse(status_code=exc.status_code, content={"error": exc.body})

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError):
        return JSONResponse(status_code=400, content={"error": {
            "kind": "invalid_input", "message": "요청 형식이 맞지 않습니다.", "next_action": "입력을 확인해 주세요.",
            "dart_status": None}})

    @app.get("/api/companies")
    def companies(q: str = "", limit: int = 20):
        return service.search_companies(q, limit)

    @app.get("/api/examples")
    def examples():
        return service.examples()

    @app.post("/api/reports", status_code=202)
    async def create_report(request: Request):
        body = await request.json()
        if not isinstance(body, dict):
            raise ApiError(400, "invalid_input", "요청 형식이 맞지 않습니다.", "입력을 확인해 주세요.")
        return service.create_report(body)

    @app.get("/api/reports")
    def list_reports():
        return service.list_reports()

    @app.get("/api/reports/{report_id}")
    def get_report(report_id: int):
        return service.get_report(report_id)

    @app.post("/api/reports/{report_id}/refresh", status_code=202)
    async def refresh_report(report_id: int, request: Request):
        body = await request.json()
        return service.refresh_report(report_id, str((body or {}).get("request_id", "")))

    @app.get("/api/reports/{report_id}/questions")
    def list_questions(report_id: int):
        return service.list_questions(report_id)

    @app.post("/api/reports/{report_id}/questions")
    async def ask_question(report_id: int, request: Request):
        body = await request.json()
        if not isinstance(body, dict):
            raise ApiError(400, "invalid_input", "요청 형식이 맞지 않습니다.", "입력을 확인해 주세요.")
        return service.ask_question(report_id, body)

    @app.post("/api/runs/{run_id}/cancel")
    def cancel_run(run_id: int):
        return service.cancel_run(run_id)

    @app.get("/")
    def index():
        return FileResponse(STATIC_DIR / "index.html", media_type="text/html; charset=utf-8")

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app
