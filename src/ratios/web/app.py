"""웹 서버 (FastAPI). API_SPEC.md 2절의 v1 요청과 화면(HTML)을 내려준다.

실행: uv run uvicorn --factory ratios.web.app:create_app --host 127.0.0.1 --port 8000
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from ratios.config import PROJECT_ROOT
from ratios.llm import default_llm, provider_label
from ratios.service import ApiError, ReportService, Settings

STATIC_DIR = Path(__file__).parent / "static"


def versioned_index() -> str:
    """화면 파일 주소에 수정 시각을 붙인다(예: /static/app.js?v=1733380000).
    파일이 바뀌면 주소가 바뀌므로, 예전에 받아 둔 파일을 브라우저가 계속 쓰는 일이 없다."""
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")

    def stamp(match: re.Match) -> str:
        path = STATIC_DIR / match.group(2)
        version = int(path.stat().st_mtime) if path.exists() else 0
        return f'{match.group(1)}/static/{match.group(2)}?v={version}"'

    return re.sub(r'((?:src|href)=")/static/([\w.-]+\.(?:js|css))"', stamp, html)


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

    @app.middleware("http")
    async def revalidate_screen_files(request: Request, call_next):
        """화면 파일(HTML·CSS·JS)은 브라우저가 매번 바뀌었는지 확인하게 한다. 고친 화면이 캐시 때문에 안 보이는 일을 막는다.
        바뀌지 않았으면 서버가 304로 답하므로 다시 받지 않는다."""
        response = await call_next(request)
        if request.url.path == "/" or request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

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

    @app.get("/api/glossary")
    def glossary():
        return service.glossary()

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

    @app.post("/api/reports/{report_id}/comparison")
    async def compare(report_id: int, request: Request):
        body = await request.json()
        if not isinstance(body, dict):
            raise ApiError(400, "invalid_input", "요청 형식이 맞지 않습니다.", "입력을 확인해 주세요.")
        return service.compare(report_id, body)

    @app.get("/api/reports/{report_id}/export")
    def export_report(report_id: int, part: str = "table", format: str = "csv"):  # noqa: A002
        text = service.export_report(report_id, part, format)
        media = "text/csv" if format == "csv" else "text/markdown"
        headers = {}
        if part == "report":  # 파일로 내려받는다. 파일 이름은 영문(브라우저마다 한글 처리가 달라서)
            headers["Content-Disposition"] = f'attachment; filename="analysis-report-{report_id}.md"'
        return PlainTextResponse(text, media_type=f"{media}; charset=utf-8", headers=headers)

    @app.post("/api/runs/{run_id}/cancel")
    def cancel_run(run_id: int):
        return service.cancel_run(run_id)

    @app.get("/")
    def index():
        return HTMLResponse(versioned_index())

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app
