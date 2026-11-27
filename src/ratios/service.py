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
from ratios.calc import BalanceCheckError, compute_ratios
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
from ratios.store import FINISHED_RUN_STATUSES, Store, now

log = logging.getLogger(__name__)

NOTICE = "학습용이며 투자 판단 자료가 아님"
REPORT_NAMES = {"11011": "사업보고서"}
FS_DIV_NAMES = {"CFS": "연결", "OFS": "별도"}
LEVELS = ("basic", "intermediate")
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

    def search_companies(self, query: str) -> dict:
        query = (query or "").strip()
        if not query:
            raise ApiError(400, "invalid_input", "검색어를 입력해 주세요.", "회사 이름을 한 글자 이상 입력해 주세요.")
        return {"list_updated_at": self.store.companies_updated_at(), "candidates": self.store.search_companies(query)}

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
        company = self.store.get_company(corp_code)
        if company is None:
            raise invalid("회사 목록에 있는 상장사가 아닙니다.", "회사를 다시 검색해 골라 주세요.")

        inputs = {"corp_code": corp_code, "bsns_year": bsns_year, "reprt_code": reprt_code, "fs_div": fs_div, "level": level}

        def action():
            report_id = self.store.create_report(company, bsns_year, reprt_code, fs_div, level, self.settings.feature_stage)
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

    def _fetch_snapshot(self, report: dict) -> dict:
        client = self._dart()
        try:
            result = client.fetch_full_statements(report["corp_code"], report["bsns_year"], report["reprt_code"], report["fs_div"])
            if client.leaks_key(result.raw):
                raise DartError(DartErrorKind.UNKNOWN, "응답에 인증키가 들어 있어 저장하지 않았습니다")
        finally:
            client.close()
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
        path = self.raw_dir / (f"fnlttSinglAcntAll_{report['corp_code']}_{report['bsns_year']}_"
                               f"{report['reprt_code']}_{report['fs_div']}_{stamp}.json")
        path.write_bytes(result.raw)
        rcept_no = result.items[0].get("rcept_no") if result.items else None
        snapshot_id = self.store.add_snapshot(report["corp_code"], report["bsns_year"], report["reprt_code"],
                                              report["fs_div"], rcept_no, result.fetched_at, path)
        return self.store.get_snapshot(snapshot_id)

    @staticmethod
    def _load_items(snapshot: dict) -> list[dict]:
        return json.loads(Path(snapshot["raw_path"]).read_text(encoding="utf-8")).get("list") or []

    # --- 화면용 응답 -----------------------------------------------------------------

    def list_reports(self) -> dict:
        return {"reports": [
            {"report_id": r["id"], "corp_name": r["corp_name"], "bsns_year": r["bsns_year"], "fs_div": r["fs_div"],
             "fs_div_name": FS_DIV_NAMES[r["fs_div"]], "status": r["status"], "run_status": r["run_status"],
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
        if snapshot is None:
            return body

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
        if report["feature_stage"] != "v1":
            # v2 이상은 학습자가 풀기 전에는 값을 보내지 않는다(API_SPEC 1절, C-23).
            for card in cards:
                for key in HIDDEN_CARD_FIELDS:
                    card[key] = None
        body["cards"] = cards
        return body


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
