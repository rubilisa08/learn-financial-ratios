"""리포트 서비스: 리포트 만들기, 수집 → 계산 작업, 화면용 응답 만들기 (API_SPEC.md 2절).

긴 작업(DART 수집)은 작업 ID를 바로 돌려주고 뒤에서 실행한다(PRD 실행 구조).
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import re
import threading
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from ratios.accounts import extract_accounts
from ratios.analysis_view import EXPLANATIONS, build_analysis, valuation_result, compare_companies, export_facts, export_report, export_table
from ratios.examples import EXAMPLE_NOTE, EXAMPLES
from ratios import assistant
from ratios.calc import display_value
from ratios.calc import BalanceCheckError, compute_ratios
from ratios.learn import NUMERIC_FIELDS, learn_detail
from ratios.config import ConfigError, get_dart_api_key
from ratios.dart import FS_DIVS, NEXT_ACTION, DartClient, DartError, DartErrorKind
from ratios.display import (
    DISPLAY_ACCOUNTS,
    UNIT_NOTE,
    account_label,
    build_cards,
    format_amount,
    infer_display_unit,
)
from ratios.glossary import CATEGORIES as GLOSSARY_CATEGORIES
from ratios.glossary import META as GLOSSARY_META
from ratios.glossary import SOURCE_NAMES as GLOSSARY_SOURCE_NAMES
from ratios.glossary import TERMS
from ratios.hangul import choseong
from ratios.ecos import SERIES as ECOS_SERIES
from ratios.ecos import EcosClient, EcosError
from ratios.metrics import METRICS, apply_financial, compute_metrics, is_financial
from ratios.store import FINISHED_RUN_STATUSES, Store, now
from ratios.timeseries import ReportInput, SeriesError, build_series

log = logging.getLogger(__name__)

NOTICE = "학습용이며 투자 판단 자료가 아님"
REPORT_NAMES = {"11011": "사업보고서"}
FS_DIV_NAMES = {"CFS": "연결", "OFS": "별도"}
LEVELS = ("basic", "intermediate")
MODES = ("learning", "analysis")  # D-18
PROFILE_MAX_AGE = timedelta(days=7)
FIRST_DART_YEAR = 2015
FEATURE_STAGES = ("v1", "v2", "v3", "v4")
COMPANY_LIST_MAX_AGE = timedelta(days=7)
HIDDEN_CARD_FIELDS = ("value", "prior_value", "substitution", "fact_sentence")


class ApiError(Exception):
    """화면에 돌려줄 오류. API_SPEC.md 1절 오류 형식."""

    def __init__(self, status_code: int, kind: str, message: str, next_action: str = "", dart_status: str | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.body = {"kind": kind, "message": message, "next_action": next_action, "dart_status": dart_status}


def _dart_error_body(error: DartError) -> dict:
    return {"kind": str(error.kind), "message": error.message, "next_action": error.next_action,
            "dart_status": error.status}


@dataclass
class Settings:
    data_dir: Path
    feature_stage: str = "v1"
    dart_factory: Callable[[], object] | None = None  # 테스트에서 가짜 클라이언트를 넣는다
    run_jobs_inline: bool = False  # 테스트에서 작업을 요청 안에서 바로 실행한다
    auto_refresh_companies: bool = True
    llm_factory: Callable[[], object] | None = None  # 질문 도우미. None이면 꺼져 있다(테스트 기본값)
    assistant_daily_limit: int = 100  # 하루 언어 모델 호출 상한(C-43)
    assistant_in_learning: bool = True  # 학습 모드에서도 질문 창을 연다(C-43)
    assistant_provider_label: str = "외부 AI 서비스"  # 화면 안내 문구에 쓴다(D-21)
    ecos_factory: Callable[[], EcosClient | None] | None = None  # 거시 지표(C-67). None이면 받지 않는다


@dataclass
class ReportService:
    settings: Settings
    store: Store = field(init=False)

    def __post_init__(self):
        if self.settings.feature_stage not in FEATURE_STAGES:
            raise ValueError(f"APP_FEATURE_STAGE는 {', '.join(FEATURE_STAGES)} 중 하나여야 합니다.")
        self.store = Store(self.settings.data_dir / "app.db")
        self.raw_dir = self.settings.data_dir / "raw"
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.store.interrupt_unfinished_runs()

    # --- DART 클라이언트 -----------------------------------------------------------

    def _dart(self):
        if self.settings.dart_factory:
            return self.settings.dart_factory()
        return DartClient(get_dart_api_key())

    # --- 회사 목록 -----------------------------------------------------------------

    def companies_need_refresh(self) -> bool:
        updated = self.store.companies_updated_at()
        if not updated:
            return True
        return date.today() - date.fromisoformat(updated) > COMPANY_LIST_MAX_AGE

    def refresh_companies(self) -> int:
        """DART 고유번호 목록을 받아 상장사만 저장한다. 저장한 회사 수를 돌려준다."""
        client = self._dart()
        try:
            content = client.fetch_corp_codes()
        finally:
            client.close()
        companies = parse_corp_codes(content)
        self.store.replace_companies(companies, updated_at=date.today().isoformat())
        return sum(1 for c in companies if c["stock_code"].strip())

    def refresh_companies_in_background(self) -> None:
        def work():
            try:
                count = self.refresh_companies()
                log.info("회사 목록 갱신: 상장사 %d곳", count)
            except (DartError, ConfigError) as exc:
                log.warning("회사 목록 갱신 실패: %s", exc)  # 기존 목록으로 계속 검색한다
            except Exception as exc:  # noqa: BLE001 - 뒤에서 도는 작업이 서버를 멈추지 않게 한다
                log.warning("회사 목록 갱신 실패: %s", type(exc).__name__)

        threading.Thread(target=work, name="company-refresh", daemon=True).start()

    def search_companies(self, query: str, limit: int = 20) -> dict:
        query = (query or "").strip()
        if not query:
            raise ApiError(400, "invalid_input", "검색어를 입력해 주세요.", "회사 이름을 한 글자 이상 입력해 주세요.")
        limit = max(1, min(int(limit or 20), 20))
        return {"list_updated_at": self.store.companies_updated_at(),
                "candidates": self.store.search_companies(query, limit=limit)}

    def glossary(self) -> dict:
        """용어 사전(C-61). 정의는 glossary.py에서만, 지표 용어의 비유와 산식은 지표 카드 설명에서 가져온다."""
        terms = []
        for name, entry in TERMS.items():
            meta = GLOSSARY_META[name]
            metric = METRICS[meta.metric][0] if meta.metric else None
            terms.append({
                "term": name, "category": meta.category, "basic": entry.basic, "intermediate": entry.intermediate,
                "reviewed": entry.reviewed, "aliases": list(meta.aliases), "metric": meta.metric, "caution": meta.caution,
                "analogy": EXPLANATIONS[meta.metric].analogy if meta.metric else None,
                "formula": metric.formula if metric else None,
                "choseong": choseong(name),
                "source": {"name": GLOSSARY_SOURCE_NAMES[meta.source[0]], "entry": meta.source[1], "url": meta.source[2]}
                if meta.source else None,
            })
        return {"categories": list(GLOSSARY_CATEGORIES), "terms": terms,
                "note": "\"초안\" 표시가 있는 용어는 검토 전입니다. 정의는 학습용으로 쉽게 줄인 것입니다."}

    def examples(self) -> dict:
        """회사 고르기 화면의 학습 예시와 최근 본 회사(C-46). 회사 목록에 있는 상장사만 보인다."""
        items = []
        for example in EXAMPLES:
            company = self.store.get_company(example["corp_code"])
            if company:
                items.append({**company, "lesson": example["lesson"], "detail": example["detail"],
                              "suggest": example["suggest"]})
        return {"note": EXAMPLE_NOTE, "examples": items, "recent": self.store.recent_companies()}

    # --- 중복 요청 -----------------------------------------------------------------

    def _idempotent(self, request_id: str, scope: str, inputs: dict, action: Callable[[], dict]) -> dict:
        if not request_id:
            raise ApiError(400, "invalid_input", "request_id가 필요합니다.", "화면을 새로 고친 뒤 다시 시도해 주세요.")
        input_hash = hashlib.sha256(json.dumps(inputs, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        saved = self.store.find_request(request_id, scope)
        if saved:
            if saved["input_hash"] != input_hash:
                raise ApiError(409, "request_conflict", "같은 요청 번호로 다른 내용을 보냈습니다.", "새로 시도해 주세요.")
            return json.loads(saved["response_json"])
        response = action()
        self.store.save_request(request_id, scope, input_hash, response)
        return response

    # --- 리포트 만들기 ---------------------------------------------------------------

    def create_report(self, body: dict) -> dict:
        corp_code = str(body.get("corp_code", ""))
        bsns_year = str(body.get("bsns_year", ""))
        reprt_code = str(body.get("reprt_code", ""))
        fs_div = str(body.get("fs_div", ""))
        level = str(body.get("level", "basic"))
        mode = str(body.get("mode", "learning"))

        def invalid(message, action="입력을 확인해 주세요."):
            return ApiError(400, "invalid_input", message, action)

        if not re.fullmatch(r"\d{8}", corp_code):
            raise invalid("회사 고유번호는 숫자 8자리여야 합니다.")
        if not re.fullmatch(r"\d{4}", bsns_year) or not 2015 <= int(bsns_year) <= datetime.now().year:
            raise invalid("사업연도는 2015년부터 올해까지의 네 자리 연도여야 합니다.")
        if reprt_code != "11011":
            raise invalid("첫 버전은 사업보고서(11011)만 다룹니다.")
        if fs_div not in FS_DIVS:
            raise invalid("연결(CFS) 또는 별도(OFS)를 골라 주세요.")
        if level not in LEVELS:
            raise invalid("난이도는 입문 또는 중급을 골라 주세요.")
        if mode not in MODES:
            raise invalid("모드는 학습(learning) 또는 분석(analysis)을 골라 주세요.")
        company = self.store.get_company(corp_code)
        if company is None:
            raise invalid("회사 목록에 있는 상장사가 아닙니다.", "회사를 다시 검색해 골라 주세요.")

        inputs = {"corp_code": corp_code, "bsns_year": bsns_year, "reprt_code": reprt_code, "fs_div": fs_div,
                  "level": level, "mode": mode}

        def action():
            report_id = self.store.create_report(company, bsns_year, reprt_code, fs_div, level,
                                                 self.settings.feature_stage, mode)
            run_id = self.store.create_run(report_id, "create")
            return {"report_id": report_id, "run_id": run_id, "status": "queued", "_start": True}

        response = self._idempotent(str(body.get("request_id", "")), "create_report", inputs, action)
        if response.pop("_start", False):
            self._start(response["run_id"], response["report_id"], force_fetch=False)
        return response

    def refresh_report(self, report_id: int, request_id: str) -> dict:
        if self.store.get_report(report_id) is None:
            raise ApiError(404, "not_found", "리포트를 찾을 수 없습니다.", "목록으로 돌아가 주세요.")

        def action():
            run_id = self.store.create_run(report_id, "refresh")
            self.store.update_report(report_id, status="preparing")
            return {"report_id": report_id, "run_id": run_id, "status": "queued", "_start": True}

        response = self._idempotent(request_id, f"refresh:{report_id}", {"report_id": report_id}, action)
        if response.pop("_start", False):
            self._start(response["run_id"], report_id, force_fetch=True)
        return response

    def cancel_run(self, run_id: int) -> dict:
        run = self.store.get_run(run_id)
        if run is None:
            raise ApiError(404, "not_found", "작업을 찾을 수 없습니다.", "목록으로 돌아가 주세요.")
        if run["status"] not in FINISHED_RUN_STATUSES:
            self.store.update_run(run_id, status="canceled", finished_at=now())
            report = self.store.get_report(run["report_id"])
            self.store.update_report(run["report_id"], status="ready" if report and report["snapshot_id"] else "failed")
            run = self.store.get_run(run_id)
        return {"run_id": run_id, "status": run["status"]}

    # --- 작업 ---------------------------------------------------------------------

    def _start(self, run_id: int, report_id: int, force_fetch: bool) -> None:
        if self.settings.run_jobs_inline:
            self._run_job(run_id, report_id, force_fetch)
        else:
            threading.Thread(target=self._run_job, args=(run_id, report_id, force_fetch),
                             name=f"run-{run_id}", daemon=True).start()

    def _canceled(self, run_id: int) -> bool:
        run = self.store.get_run(run_id)
        return run is None or run["status"] == "canceled"

    def _fail(self, run_id: int, report_id: int, error: dict) -> None:
        if self._canceled(run_id):
            return
        self.store.update_run(run_id, status="failed", error=error, finished_at=now())
        report = self.store.get_report(report_id)
        # 다시 가져오기에 실패해도 예전 수집본은 그대로 볼 수 있다. 합계 검사 실패는 비율을 보여 주지 않는다.
        usable = report and report["snapshot_id"] and error["kind"] != "balance_check"
        self.store.update_report(report_id, status="ready" if usable else "failed")

    def _run_job(self, run_id: int, report_id: int, force_fetch: bool) -> None:
        report = self.store.get_report(report_id)
        self.store.update_run(run_id, status="running", step="collecting", started_at=now())
        try:
            snapshot = None if force_fetch else self.store.latest_snapshot(
                report["corp_code"], report["bsns_year"], report["reprt_code"], report["fs_div"])
            if snapshot is None:
                snapshot = self._fetch_snapshot(report)
            if self._canceled(run_id):
                return
            self.store.update_run(run_id, step="calculating")
            self.store.update_report(report_id, snapshot_id=snapshot["id"])
            if report["mode"] == "analysis":
                self._prepare_analysis(report, report_id, force_fetch)
            else:
                accounts = extract_accounts(self._load_items(snapshot))
                compute_ratios(accounts)  # 합계 검사가 맞지 않으면 여기서 멈춘다
        except BalanceCheckError as exc:
            self._fail(run_id, report_id, {
                "kind": "balance_check", "message": f"자산총계와 부채총계 + 자본총계가 맞지 않습니다. {exc}",
                "next_action": "계정 표를 확인해 주세요. 비율은 보여 주지 않습니다.", "dart_status": None,
            })
            return
        except DartError as exc:
            self._fail(run_id, report_id, _dart_error_body(exc))
            return
        except SeriesError as exc:
            self._fail(run_id, report_id, {"kind": "data_check", "message": str(exc),
                                           "next_action": "같은 기준의 보고서인지 확인해 주세요.", "dart_status": None})
            return
        except ConfigError as exc:
            self._fail(run_id, report_id, {"kind": "auth_key", "message": str(exc),
                                           "next_action": NEXT_ACTION[DartErrorKind.AUTH_KEY], "dart_status": None})
            return
        except Exception as exc:  # noqa: BLE001 - 알 수 없는 오류도 작업 실패로 기록한다
            log.exception("작업 %d 실패", run_id)
            self._fail(run_id, report_id, {"kind": "unknown", "message": f"알 수 없는 오류({type(exc).__name__})",
                                           "next_action": NEXT_ACTION[DartErrorKind.UNKNOWN], "dart_status": None})
            return
        if self._canceled(run_id):
            return
        self.store.update_run(run_id, status="done", finished_at=now())
        self.store.update_report(report_id, status="ready")

    def _fetch_snapshot(self, report: dict, bsns_year: str | None = None) -> dict:
        bsns_year = bsns_year or report["bsns_year"]
        client = self._dart()
        try:
            result = client.fetch_full_statements(report["corp_code"], bsns_year, report["reprt_code"], report["fs_div"])
            if client.leaks_key(result.raw):
                raise DartError(DartErrorKind.UNKNOWN, "응답에 인증키가 들어 있어 저장하지 않았습니다")
        finally:
            client.close()
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
        path = self.raw_dir / (f"fnlttSinglAcntAll_{report['corp_code']}_{bsns_year}_"
                               f"{report['reprt_code']}_{report['fs_div']}_{stamp}.json")
        path.write_bytes(result.raw)
        rcept_no = result.items[0].get("rcept_no") if result.items else None
        snapshot_id = self.store.add_snapshot(report["corp_code"], bsns_year, report["reprt_code"],
                                              report["fs_div"], rcept_no, result.fetched_at, path)
        return self.store.get_snapshot(snapshot_id)

    @staticmethod
    def _load_items(snapshot: dict) -> list[dict]:
        return json.loads(Path(snapshot["raw_path"]).read_text(encoding="utf-8")).get("list") or []

    # --- 분석 모드 (docs/07, D-18) ---------------------------------------------------

    def _prepare_analysis(self, report: dict, report_id: int, force_fetch: bool) -> None:
        """2년 전 사업보고서와 기업개황을 더 받는다. 둘 다 실패해도 리포트는 만든다. 합칠 수 없으면 SeriesError."""
        year = str(int(report["bsns_year"]) - 2)
        history, note = None, None
        if int(year) < FIRST_DART_YEAR:
            note = f"DART 재무제표 API는 {FIRST_DART_YEAR}년부터라 {year} 사업보고서는 받지 않았습니다."
        else:
            history = None if force_fetch else self.store.latest_snapshot(
                report["corp_code"], year, report["reprt_code"], report["fs_div"])
            if history is None:
                try:
                    history = self._fetch_snapshot(report, year)
                except DartError as exc:
                    note = f"{year} 사업보고서를 받지 못해 3개 연도만 보여 줍니다({exc.message})."
        self.store.update_report(report_id, history_snapshot_id=history["id"] if history else None, history_note=note)
        self._refresh_profile(report["corp_code"], force_fetch)
        self._refresh_disclosures(report["corp_code"], int(report["bsns_year"]) - 4, force_fetch)
        for div_year in (report["bsns_year"], str(int(report["bsns_year"]) - 2)):
            self._refresh_dividends(report["corp_code"], div_year, force_fetch)
        self._refresh_shares(report["corp_code"], report["bsns_year"], force_fetch)
        self._refresh_macro(int(report["bsns_year"]) - 5, int(report["bsns_year"]), force_fetch)
        build_series(self._analysis_inputs(self.store.get_report(report_id)))

    def _refresh_profile(self, corp_code: str, force: bool) -> None:
        cached = self.store.get_profile(corp_code)
        if cached and not force:
            age = datetime.now(timezone.utc) - datetime.fromisoformat(cached["fetched_at"])
            if age < PROFILE_MAX_AGE:
                return
        client = self._dart()
        try:
            if hasattr(client, "fetch_company"):
                self.store.save_profile(corp_code, client.fetch_company(corp_code))
        except DartError as exc:
            log.warning("기업개황을 받지 못했습니다: %s", exc.kind)
        finally:
            client.close()

    def _refresh_disclosures(self, corp_code: str, first_year: int, force: bool) -> None:
        """공시 타임라인용 목록(정기공시 A, 주요사항보고 B). 기업개황처럼 하루 동안 다시 쓰고, 실패해도 리포트는 만든다."""
        cached = self.store.get_disclosures(corp_code)
        if cached and not force and cached["data"].get("from") <= f"{first_year}0101":
            age = datetime.now(timezone.utc) - datetime.fromisoformat(cached["fetched_at"])
            if age < PROFILE_MAX_AGE:
                return
        client = self._dart()
        try:
            if not hasattr(client, "fetch_disclosures"):
                return
            end = datetime.now(timezone.utc).strftime("%Y%m%d")
            items = [*client.fetch_disclosures(corp_code, f"{first_year}0101", end, "A"),
                     *client.fetch_disclosures(corp_code, f"{first_year}0101", end, "B")]
            self.store.save_disclosures(corp_code, {"from": f"{first_year}0101", "to": end, "items": items})
        except DartError as exc:
            log.warning("공시 목록을 받지 못했습니다: %s", exc.kind)
        finally:
            client.close()

    def _refresh_dividends(self, corp_code: str, bsns_year: str, force: bool) -> None:
        """배당(alotMatter). 사업보고서 기준이라 한 번 받으면 바뀌지 않는다. 다시 가져오기에서만 새로 받는다. 실패해도 리포트는 만든다."""
        if int(bsns_year) < FIRST_DART_YEAR or (self.store.get_dividends(corp_code, bsns_year) and not force):
            return
        client = self._dart()
        try:
            if hasattr(client, "fetch_dividends"):
                self.store.save_dividends(corp_code, bsns_year, client.fetch_dividends(corp_code, bsns_year))
        except DartError as exc:
            log.warning("배당 자료를 받지 못했습니다: %s", exc.kind)
        finally:
            client.close()

    def _refresh_shares(self, corp_code: str, bsns_year: str, force: bool) -> None:
        """주식의 총수 현황(PER·PBR 연습의 주당순자산에 쓴다, C-67). 실패해도 리포트는 만든다."""
        if self.store.get_shares(corp_code, bsns_year) and not force:
            return
        client = self._dart()
        try:
            if hasattr(client, "fetch_share_counts"):
                self.store.save_shares(corp_code, bsns_year, client.fetch_share_counts(corp_code, bsns_year))
        except DartError as exc:
            log.warning("주식 수를 받지 못했습니다: %s", exc.kind)
        finally:
            client.close()

    def _refresh_macro(self, start: int, end: int, force: bool) -> None:
        """한국은행 ECOS 거시 지표(C-67). 인증키가 없으면 받지 않는다. 회사와 무관하므로 하루 동안 다시 쓴다."""
        factory = self.settings.ecos_factory
        if factory is None:
            return
        cached = self.store.get_macro()
        fresh = all(k in cached and str(start) in cached[k]["values"] and str(end) in cached[k]["values"]
                    and datetime.now(timezone.utc) - datetime.fromisoformat(cached[k]["fetched_at"]) < PROFILE_MAX_AGE
                    for k in ECOS_SERIES)
        if fresh and not force:
            return
        client = factory()
        if client is None:
            return
        try:
            for key in ECOS_SERIES:
                values = client.fetch_annual(key, start, end)
                if values:
                    merged = {**(cached.get(key, {}).get("values") or {}), **{str(y): v for y, v in values.items()}}
                    self.store.save_macro(key, merged)
        except EcosError as exc:
            log.warning("거시 지표를 받지 못했습니다: %s", exc)
        finally:
            client.close()

    def valuation(self, report_id: int, price: str) -> dict:
        """가치평가 계산 연습(C-67): 사용자가 넣은 주가로 PER·PBR을 계산한다. 이 서비스는 주가를 가져오지 않는다."""
        body = self.get_report(report_id)
        if body.get("mode") != "analysis" or not body.get("valuation"):
            raise ApiError(409, "not_ready", "분석 리포트가 준비된 뒤에 계산할 수 있습니다.", "잠시 뒤 다시 시도해 주세요.")
        if not re.fullmatch(r"\d{1,9}", (price or "").replace(",", "")) or int(price.replace(",", "")) <= 0:
            raise ApiError(400, "invalid_input", "주가는 1원 이상의 숫자로 넣어 주세요.", "예: 70000")
        return valuation_result(body["valuation"], int(price.replace(",", "")), body.get("macro"))

    def _analysis_snapshots(self, report: dict) -> list[dict]:
        ids = [report["snapshot_id"], report.get("history_snapshot_id")]
        return [s for s in (self.store.get_snapshot(i) for i in ids if i) if s]

    def _analysis_inputs(self, report: dict) -> list[ReportInput]:
        return [ReportInput(int(s["bsns_year"]), s["reprt_code"], s["fs_div"], s["rcept_no"], self._load_items(s))
                for s in self._analysis_snapshots(report)]

    def _analysis_body(self, report: dict, body: dict) -> dict:
        sources = {}
        for snap in self._analysis_snapshots(report):
            items = self._load_items(snap)
            rcept = snap["rcept_no"]
            sources[int(snap["bsns_year"])] = {
                "bsns_year": int(snap["bsns_year"]), "report_name": f"{snap['bsns_year']} 사업보고서",
                "period_names": _period_names(items) or {}, "rcept_no": rcept,
                "source_url": f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcept}" if rcept else None,
                "fetched_at": snap["fetched_at"],
            }
        try:
            series = build_series(self._analysis_inputs(report))
        except SeriesError:
            return body
        company = self.store.get_company(report["corp_code"]) or {}
        profile = self.store.get_profile(report["corp_code"])
        analysis = build_analysis(
            series,
            {"corp_name": report["corp_name"], "stock_code": company.get("stock_code"),
             "bsns_year": report["bsns_year"], "history_note": report.get("history_note"),
             "collection": _collection_status(report),
             "disclosures": self.store.get_disclosures(report["corp_code"]),
             "dividends": {int(y): d for y in (report["bsns_year"], str(int(report["bsns_year"]) - 2))
                           if (d := self.store.get_dividends(report["corp_code"], y))},
             "shares": self.store.get_shares(report["corp_code"], report["bsns_year"]),
             "macro": self.store.get_macro(), "macro_enabled": self.settings.ecos_factory is not None},
            sources, profile["data"] if profile else None, report["level"],
        )
        analysis["header"].update({"level": report["level"], "report_name": REPORT_NAMES.get(report["reprt_code"]),
                                   "corp_code": report["corp_code"]})
        analysis["suggestions"] = assistant.suggestions(analysis)
        body.update(analysis)
        return body

    # --- 질문 도우미 (docs/08, D-20) -------------------------------------------------

    def compare(self, report_id: int, body: dict) -> dict:
        """지금 보는 분석 리포트와 사용자가 고른 회사(1~3곳)를 나란히 본다(F-28).
        같은 사업연도·같은 연결/별도 기준의 분석 리포트를 다시 쓰고, 없으면 새로 받는다. 준비 중인 회사는 pending으로 알린다."""
        base = self.store.get_report(report_id)
        if base is None:
            raise ApiError(404, "not_found", "리포트를 찾을 수 없습니다.", "목록으로 돌아가 주세요.")
        if base["mode"] != "analysis" or base["status"] != "ready":
            raise ApiError(409, "not_ready", "분석 리포트가 준비된 뒤에 비교할 수 있습니다.", "잠시 뒤 다시 시도해 주세요.")
        codes = body.get("corp_codes")
        if not isinstance(codes, list) or not 1 <= len(codes) <= 3 or not all(isinstance(c, str) for c in codes):
            raise ApiError(400, "invalid_input", "비교할 회사는 1~3곳을 골라 주세요.", "지금 보는 회사를 합쳐 최대 4곳까지 볼 수 있습니다.")
        codes = [c for c in dict.fromkeys(codes) if c != base["corp_code"]]
        reports, pending, failed = [base], [], []
        for code in codes:
            company = self.store.get_company(code)
            if company is None:
                raise ApiError(400, "invalid_input", "회사 목록에 있는 상장사가 아닙니다.", "회사를 다시 검색해 골라 주세요.")
            found = self.store.find_analysis_report(code, base["bsns_year"], base["fs_div"])
            if found is None:
                new_id = self.store.create_report(company, base["bsns_year"], "11011", base["fs_div"], base["level"],
                                                  self.settings.feature_stage, "analysis")
                self._start(self.store.create_run(new_id, "create"), new_id, force_fetch=False)
                found = self.store.get_report(new_id)
            if found["status"] == "ready":
                reports.append(found)
            elif found["status"] == "failed":
                # 실패한 리포트가 있으면 새로 만들지 않는다. 다시 받으려면 그 리포트에서 "다시 가져오기"를 쓴다(C-68)
                failed.append(found["corp_name"])
            else:
                pending.append(found["corp_name"])
        entries = []
        for report in reports:
            try:
                series = build_series(self._analysis_inputs(report))
            except SeriesError:
                failed.append(report["corp_name"])
                continue
            profile = self.store.get_profile(report["corp_code"])
            metrics = compute_metrics(series)
            financial = is_financial(series, ((profile or {}).get("data") or {}).get("induty_code"))
            if financial:
                apply_financial(metrics)
            entries.append({"name": report["corp_name"], "report_id": report["id"], "metrics": metrics,
                            "financial": financial})
        result = compare_companies(entries, int(base["bsns_year"])) if len(entries) >= 2 else None
        return {"pending": pending, "failed": failed, "fs_div_name": FS_DIV_NAMES[base["fs_div"]],
                "bsns_year": int(base["bsns_year"]), "comparison": result}

    def export_report(self, report_id: int, part: str, fmt: str) -> str:
        """재무 요약표(CSV·Markdown)나 사실 문장(Markdown)을 글자로 내보낸다(PRD 6-11, F-33)."""
        if (part, fmt) not in (("table", "csv"), ("table", "md"), ("facts", "md"), ("report", "md")):
            raise ApiError(400, "invalid_input", "내보낼 수 없는 형식입니다.",
                           "표는 csv·md, 사실 문장과 리포트는 md로 받을 수 있습니다.")
        body = self.get_report(report_id)
        if body.get("mode") != "analysis" or not body.get("table"):
            raise ApiError(409, "not_ready", "분석 리포트가 아직 준비되지 않았습니다.", "준비가 끝난 뒤 다시 시도해 주세요.")
        if part == "report":
            return export_report(body)
        return export_table(body, fmt) if part == "table" else export_facts(body)

    def list_questions(self, report_id: int) -> dict:
        if self.store.get_report(report_id) is None:
            raise ApiError(404, "not_found", "리포트를 찾을 수 없습니다.", "목록으로 돌아가 주세요.")
        notice = self._notice()
        return {"notice": notice, "questions": [{**_chat_view(row), "notice": notice} for row in self.store.list_chats(report_id)]}

    def _notice(self) -> str:
        return assistant.NOTICE_TEMPLATE.format(provider=self.settings.assistant_provider_label)

    def ask_question(self, report_id: int, body: dict) -> dict:
        question = " ".join(str(body.get("question", "")).split())
        if not question:
            raise ApiError(400, "invalid_input", "질문을 입력해 주세요.", "리포트의 숫자나 용어에 대해 물어봐 주세요.")
        if len(question) > 500:
            raise ApiError(400, "invalid_input", "질문은 500자까지 받습니다.", "질문을 짧게 나눠 주세요.")
        report = self.get_report(report_id)
        has_data = report.get("sections") is not None or bool(report.get("cards"))
        if not has_data:
            raise ApiError(400, "invalid_input", "리포트가 준비된 뒤에 물어봐 주세요.", "숫자가 보이면 다시 시도해 주세요.")
        if report.get("mode", "learning") == "learning" and not self.settings.assistant_in_learning:
            raise ApiError(400, "invalid_input", "이 리포트에서는 질문 도우미를 쓰지 않습니다.", "분석 모드 리포트에서 물어봐 주세요.")
        return self._idempotent(str(body.get("request_id", "")), f"question:{report_id}", {"question": question},
                                lambda: self._answer(report_id, report, question))

    def _answer(self, report_id: int, report: dict, question: str) -> dict:
        raw = self.store.get_report(report_id)
        snapshot_key = f"{raw['snapshot_id']}:{raw.get('history_snapshot_id')}:{raw['feature_stage']}"
        saved = self.store.find_chat(report_id, snapshot_key, question)
        if saved:
            return {**_chat_view(saved), "reused": True, "notice": self._notice()}
        row = {"report_id": report_id, "snapshot_key": snapshot_key, "question": question, "normalized": question,
               "cited_json": "[]", "see_also_json": "[]", "attempts": 0, "llm_calls": 0, "problems_json": "[]",
               "local_date": date.today().isoformat()}
        if assistant.is_investment_question(question):
            row.update(kind="investment", text=assistant.FIXED["investment"], source="fixed", checked=1)
            return {**_chat_view({**row, "id": self.store.save_chat(row)}), "notice": self._notice()}
        if self.settings.llm_factory is None:
            raise _assistant_unavailable()
        try:
            llm = self.settings.llm_factory()
        except ConfigError:
            raise _assistant_unavailable() from None
        if self.store.count_llm_calls(row["local_date"]) >= self.settings.assistant_daily_limit:
            raise ApiError(429, "ai_limit", f"오늘 질문 도우미 사용 한도({self.settings.assistant_daily_limit}번)에 닿았습니다.",
                           "내일 다시 물어보거나 카드의 설명을 확인해 주세요.")
        context = assistant.build_context(report)
        hidden = self._hidden_values(raw, report)
        messages = []
        for past in self.store.list_chats(report_id, limit=6):
            if past["source"] == "ai" and past["checked"]:
                messages += [{"role": "user", "content": past["question"]}, {"role": "assistant", "content": past["text"]}]
        messages.append({"role": "user", "content": question})
        system = assistant.system_blocks(context)
        started, answer, problems, usage, model = datetime.now(timezone.utc), None, [], {}, None
        for attempt in (1, 2):
            row["attempts"], row["llm_calls"] = attempt, attempt
            try:
                result = llm.ask(system, messages)
            except assistant.AssistantTimeout:
                row.update(kind="error", text=assistant.FIXED["timeout"], source="fixed", checked=0)
                break
            except assistant.AssistantRefusal:
                row.update(kind="refusal", text=assistant.FIXED["refusal"], source="fixed", checked=0)
                break
            except assistant.AssistantUnavailable as exc:
                text = assistant.FIXED.get(f"unavailable_{exc.reason}", assistant.FIXED["unavailable"])
                row.update(kind="error", text=text, source="fixed", checked=0)
                break
            answer, usage, model = result["answer"], result.get("usage", {}), result.get("model")
            problems = assistant.check_answer(answer, context, hidden)
            if not problems:
                row.update(kind=answer["kind"], text=assistant.finalize_text(answer), source="ai", checked=1,
                           cited_json=json.dumps(_cited(answer, context), ensure_ascii=False),
                           see_also_json=json.dumps(answer.get("see_also") or [], ensure_ascii=False))
                break
            messages = messages + [{"role": "assistant", "content": json.dumps(answer, ensure_ascii=False)},
                                   {"role": "user", "content": assistant.feedback_message(problems)}]
        else:
            row.update(kind="check_failed", text=assistant.FIXED["check_failed"], source="fixed", checked=0)
        row.update(problems_json=json.dumps(problems), model=model, input_tokens=usage.get("input_tokens"),
                   output_tokens=usage.get("output_tokens"), cache_read_tokens=usage.get("cache_read_input_tokens"),
                   elapsed_ms=int((datetime.now(timezone.utc) - started).total_seconds() * 1000))
        return {**_chat_view({**row, "id": self.store.save_chat(row)}), "notice": self._notice()}

    def _hidden_values(self, raw: dict, report: dict) -> set[str]:
        """학습 모드에서 아직 열리지 않은 카드의 정답 표시값. 답에 나오면 안 된다(C-27)."""
        if report.get("mode") == "analysis" or not report.get("cards"):
            return set()
        closed = {c["ratio_key"] for c in report["cards"] if c.get("value") is None and not c.get("unavailable")}
        if not closed:
            return set()
        snapshot = self.store.get_snapshot(raw["snapshot_id"])
        results = compute_ratios(extract_accounts(self._load_items(snapshot)))
        values = set()
        for key in closed:
            for which in ("current", "prior"):
                shown = display_value(results[key], which)
                if shown is not None:
                    values.add(str(shown))
        return values

    # --- 화면용 응답 -----------------------------------------------------------------

    def list_reports(self) -> dict:
        return {"reports": [
            {"report_id": r["id"], "corp_name": r["corp_name"], "bsns_year": r["bsns_year"], "fs_div": r["fs_div"],
             "fs_div_name": FS_DIV_NAMES[r["fs_div"]], "mode": r["mode"], "status": r["status"],
             "run_status": r["run_status"],
             "created_at": r["created_at"]}
            for r in self.store.list_reports()
        ]}

    def get_report(self, report_id: int) -> dict:
        report = self.store.get_report(report_id)
        if report is None:
            raise ApiError(404, "not_found", "리포트를 찾을 수 없습니다.", "목록으로 돌아가 주세요.")
        run = self.store.latest_run(report_id)
        header = {
            "corp_name": report["corp_name"], "report_name": REPORT_NAMES.get(report["reprt_code"], report["reprt_code"]),
            "bsns_year": report["bsns_year"], "fs_div": report["fs_div"], "fs_div_name": FS_DIV_NAMES[report["fs_div"]],
            "level": report["level"], "rcept_no": None, "source_url": None, "fetched_at": None,
            "periods": None, "display_unit": None, "notice": NOTICE,
        }
        body = {
            "report_id": report_id, "status": report["status"], "feature_stage": report["feature_stage"],
            "run": None if run is None else {k: run[k] for k in ("id", "kind", "status", "step", "error")},
            "header": header, "accounts": [], "cards": [],
        }
        if body["run"]:
            body["run"]["run_id"] = body["run"].pop("id")
        snapshot = self.store.get_snapshot(report["snapshot_id"]) if report["snapshot_id"] else None
        body["mode"] = report["mode"]
        if snapshot is None:
            return body
        if report["mode"] == "analysis":
            body.pop("accounts")
            return self._analysis_body(report, body)

        items = self._load_items(snapshot)
        accounts = extract_accounts(items)
        unit = infer_display_unit(accounts)
        header.update({
            "rcept_no": snapshot["rcept_no"],
            "source_url": f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={snapshot['rcept_no']}" if snapshot["rcept_no"] else None,
            "fetched_at": snapshot["fetched_at"],
            "periods": _period_names(items),
            "display_unit": {"name": unit.name, "divisor": str(unit.divisor), "estimated": True, "note": UNIT_NOTE},
        })
        body["accounts"] = [_account_row(accounts[key], unit) for key in DISPLAY_ACCOUNTS if key in accounts]

        balance_failed = run and run["status"] == "failed" and (run["error"] or {}).get("kind") == "balance_check"
        if balance_failed:
            return body
        try:
            results = compute_ratios(accounts)
        except BalanceCheckError:
            return body
        context = {"corp_name": report["corp_name"], "bsns_year": report["bsns_year"],
                   "report_name": header["report_name"], "fs_div_name": header["fs_div_name"]}
        cards = build_cards(results, unit, context)
        names = {card["ratio_key"]: card["name"] for card in cards}
        for card in cards:  # 자세히 알아보기(C-74)
            card["learn"] = learn_detail(card["ratio_key"], results[card["ratio_key"]], accounts, unit, names)
        if report["feature_stage"] != "v1":
            # v2 이상은 학습자가 풀기 전에는 값을 보내지 않는다(API_SPEC 1절, C-23). 뜻·주의할 점·다음 지표는 값이 없어 남긴다
            for card in cards:
                for key in HIDDEN_CARD_FIELDS:
                    card[key] = None
                for key in NUMERIC_FIELDS:
                    card["learn"][key] = None
        body["cards"] = cards
        return body


def _assistant_unavailable() -> ApiError:
    return ApiError(503, "ai_unavailable", "질문 도우미가 꺼져 있습니다.",
                    ".env에 OPENAI_API_KEY 또는 ANTHROPIC_API_KEY를 넣고 서버를 다시 켜 주세요.")


def _cited(answer: dict, context: dict) -> list[dict]:
    names = {m["metric_key"]: m["name"] for m in context.get("metrics", [])}
    return [{"metric_key": c["metric_key"], "year": c["year"], "name": names.get(c["metric_key"])}
            for c in answer.get("cited") or []]


def _chat_view(row: dict) -> dict:
    return {"question_id": row["id"], "question": row["question"], "kind": row["kind"], "text": row["text"],
            "cited": json.loads(row["cited_json"]), "see_also": json.loads(row["see_also_json"]),
            "source": row["source"], "checked": bool(row["checked"]), "attempts": row["attempts"],
            "reused": False, "notice": row.get("notice") or assistant.NOTICE}


def _period_names(items: list[dict]) -> dict | None:
    row = next((i for i in items if i.get("sj_div") == "BS"), items[0] if items else None)
    if row is None:
        return None
    clean = lambda text: re.sub(r"\s+", "", text or "") or None  # noqa: E731 - "제 57 기" → "제57기"
    return {"current": clean(row.get("thstrm_nm")), "prior": clean(row.get("frmtrm_nm")),
            "prior2": clean(row.get("bfefrmtrm_nm"))}


def _account_row(account, unit) -> dict:
    def amount(value):
        return None if value is None else {"won": str(value), "display": format_amount(value, unit)}

    return {
        "key": account.account_key, "label": account_label(account), "account_nm": account.account_nm,
        "sj_div": account.sj_div, "matched_by": account.matched_by,
        "amounts": {"current": amount(account.current), "prior": amount(account.prior), "prior2": amount(account.prior2)},
    }


def parse_corp_codes(content: bytes) -> list[dict]:
    """고유번호 ZIP을 풀어 회사 목록을 돌려준다(DECISIONS.md C-22)."""
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        name = next(n for n in archive.namelist() if n.lower().endswith(".xml"))
        root = ET.fromstring(archive.read(name))
    companies = []
    for node in root.iter("list"):
        get = lambda tag: (node.findtext(tag) or "").strip()  # noqa: E731
        companies.append({"corp_code": get("corp_code"), "corp_name": get("corp_name"),
                          "stock_code": get("stock_code"), "modify_date": get("modify_date")})
    return companies


def _collection_status(report: dict) -> dict | None:
    """분석 리포트의 수집 상태(PRD 6-3 \"수집 오류\"). 2년 전 사업보고서를 받지 못했으면 빠진 두 해를 알린다."""
    note = report.get("history_note") or ""
    if report.get("history_snapshot_id") or "받지 못해" not in note:
        return None
    year = int(report["bsns_year"]) - 2
    return {"status": "error", "label": "수집 오류", "missing_years": [year - 2, year - 1],
            "report_name": f"{year} 사업보고서", "note": note}
