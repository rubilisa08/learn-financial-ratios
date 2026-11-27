# API 명세

대상: [PRD.md](PRD.md)의 "웹 API 계약 초안"을 구현 4단계(v1)에 맞춰 확정한 문서다. v1에서 만드는 요청은 자세히 적고, v2~v4 요청은 이름과 의미만 남긴 뒤 해당 단계에서 확정한다. 결정의 이유는 [DECISIONS.md](DECISIONS.md)에 있다.

## 1. 공통

| 항목 | 내용 |
|---|---|
| 주소 | `http://127.0.0.1:8000` (127.0.0.1에만 바인딩. 8000을 쓰고 있으면 실행할 때 다른 포트를 안내한다) |
| 형식 | 요청·응답 모두 JSON, UTF-8 |
| 화면 | `GET /`가 HTML 화면을 내려준다. 화면은 아래 API만 호출한다 |
| 인증 | 없음(1인용, D-02). 저장 구조에는 사용자 1명(`user_id = 1`)을 둔다 |

### 숫자를 주고받는 규칙

원칙 1("숫자는 코드가 만든다")에 따라 **화면은 숫자를 계산하거나 반올림하지 않는다.** 서버가 표시용 문자열까지 만들어 보낸다.

| 종류 | JSON 형식 | 예 |
|---|---|---|
| 원 단위 금액 | 문자열(정수) | `"566942110000000"` |
| 표시용 금액 | 문자열, 표시 단위로 나누고 천 단위 쉼표 | `"566,942,110"` |
| 비율 원값 | 문자열(Decimal, 반올림 안 함) | `"2.327615..."` |
| 비율 표시값 | 문자열, 단위 기호 포함 | `"232.76%"`, `"0.617회"` |

금액과 비율 원값을 문자열로 보내는 이유: JavaScript 숫자는 큰 정수와 소수에서 정확도를 잃을 수 있다. 문자열로 보내면 화면은 그대로 보여 주기만 하면 된다.

### 중복 요청 막기 (requestId)

변경을 일으키는 요청(`POST`)은 화면이 만든 `requestId`(UUID 문자열)를 함께 보낸다.
- 같은 `requestId`, 같은 입력 → 처음 저장한 응답을 그대로 돌려준다. DART를 다시 부르지 않는다.
- 같은 `requestId`, 다른 입력 → `409 request_conflict`.

### 오류 형식

```json
{
  "error": {
    "kind": "filing_not_found",
    "message": "해당 연도·보고서가 없습니다.",
    "next_action": "다른 연도나 보고서를 골라 주세요.",
    "dart_status": "013"
  }
}
```

| kind | HTTP | 뜻 | 다음 행동 |
|---|---|---|---|
| `invalid_input` | 400 | 입력이 형식에 맞지 않음 | 입력 확인 |
| `not_found` | 404 | 리포트·작업이 없음 | 목록으로 돌아가기 |
| `request_conflict` | 409 | 같은 requestId에 다른 입력 | 새로 시도 |
| `auth_key` | 502 | DART 인증키 문제 | `.env`의 키 확인 |
| `rate_limit` | 429 | DART 하루 한도 초과 | 내일 다시 시도 |
| `filing_not_found` | 404 | 해당 연도·보고서 없음 | 다른 연도 고르기 |
| `bad_request` | 502 | DART가 요청 값을 거절 | 회사·연도 확인 |
| `service_down` | 503 | DART 점검 중 | 잠시 뒤 재시도 |
| `network` | 502 | DART 연결 실패 | 인터넷 확인 후 재시도 |
| `balance_check` | 200 (작업 실패로 기록) | 자산 ≠ 부채 + 자본 | 계정 표를 확인. 비율은 보여 주지 않음 |
| `unknown` | 500 | 그 밖의 오류 | 재시도 |

DART 오류 코드와 kind의 대응은 DECISIONS.md C-08·C-09를 따른다. 오류 메시지와 로그에는 인증키나 인증키가 든 주소를 넣지 않는다(C-12).

### 기능 단계

서버는 시작할 때 환경 변수 `APP_FEATURE_STAGE`(`v1`~`v4`, 기본 `v1`)를 읽는다. 사용자 테스트에서 단계별 효과를 비교하기 위해서다(PRD 실행 구조). 리포트를 만들 때의 단계를 리포트에 저장하고(`feature_stage`), 그 리포트는 그 단계 규칙으로 보여 준다.

| 단계 | 카드에 값이 보이는가 |
|---|---|
| v1 | 처음부터 보인다 |
| v2 이상 | 답을 내거나, 바로 보기를 하거나, 힌트 3단계를 열기 전까지 보이지 않는다(서버가 값을 응답에서 뺀다) |

## 2. v1 요청

### `GET /api/companies?q={검색어}`

회사 이름 일부로 상장사 후보를 찾는다. 동기 처리.

- `q`: 앞뒤 공백을 지운 뒤 1글자 이상. 비면 `400 invalid_input`.
- 고유번호 목록에서 `stock_code`가 있는 회사만 찾는다. 이름에 `q`가 들어간 회사를 이름이 짧은 순으로 최대 20개.

응답 `200`
```json
{
  "list_updated_at": "2026-11-27",
  "candidates": [
    {"corp_code": "00126380", "corp_name": "삼성전자", "stock_code": "005930"}
  ]
}
```

회사 목록은 OpenDART "고유번호" API(`/api/corpCode.xml`, ZIP 안의 XML)로 받아 SQLite의 COMPANY 표에 저장한다. 앱을 켤 때 목록이 없거나 7일보다 오래됐으면 뒤에서 다시 받는다(F-02). 갱신에 실패해도 기존 목록으로 검색하고 기준일은 그대로 보여 준다. 이 API는 시장 구분(유가증권·코스닥)을 주지 않으므로 화면에 시장을 표시하지 않는다(C-22).

### `POST /api/reports`

리포트를 만들고 수집 → 계산 작업을 시작한다. 비동기 처리: 작업 ID를 바로 돌려준다.

요청
```json
{
  "corp_code": "00126380",
  "bsns_year": "2025",
  "reprt_code": "11011",
  "fs_div": "CFS",
  "level": "basic",
  "request_id": "6f1c…"
}
```

| 필드 | 규칙 |
|---|---|
| `corp_code` | 숫자 8자리, 회사 목록에 있는 상장사 |
| `bsns_year` | 2015 이후 네 자리 연도 |
| `reprt_code` | `11011`(사업보고서)만 받는다(D-14). 다른 값은 `400` |
| `fs_div` | `CFS`(연결) 또는 `OFS`(별도) |
| `level` | `basic`(입문) 또는 `intermediate`(중급). v1은 저장만 하고 화면에는 쓰지 않는다 |
| `request_id` | 필수 |

응답 `202`
```json
{"report_id": 1, "run_id": 1, "status": "queued"}
```

같은 회사·연도·보고서·연결/별도의 최신 수집본이 이미 있으면 DART를 다시 부르지 않고 그 수집본으로 계산한다(docs/04 FILING_SNAPSHOT).

### `GET /api/reports`

저장된 리포트 목록. 최근 것부터.

응답 `200`
```json
{
  "reports": [
    {
      "report_id": 1, "corp_name": "삼성전자", "bsns_year": "2025",
      "fs_div": "CFS", "status": "ready", "created_at": "2026-11-27T07:10:00+00:00"
    }
  ]
}
```

### `GET /api/reports/{report_id}`

리포트 한 건의 상태와 내용. 화면은 작업이 끝날 때까지 1초 간격으로 이 요청을 다시 보낸다(폴링).

응답 `200` (계산이 끝난 경우의 예, 일부만)
```json
{
  "report_id": 1,
  "status": "ready",
  "feature_stage": "v1",
  "run": {"run_id": 1, "status": "done", "step": "calculating", "error": null},
  "header": {
    "corp_name": "삼성전자",
    "report_name": "사업보고서",
    "bsns_year": "2025",
    "fs_div": "CFS",
    "fs_div_name": "연결",
    "rcept_no": "20260310002820",
    "source_url": "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260310002820",
    "fetched_at": "2026-11-27T05:46:00+00:00",
    "periods": {"current": "제57기", "prior": "제56기", "prior2": "제55기"},
    "display_unit": {"name": "백만원", "divisor": "1000000", "estimated": true,
                     "note": "원문 단위로 추정, 원문과 다를 수 있음"},
    "notice": "학습용이며 투자 판단 자료가 아님"
  },
  "accounts": [
    {
      "key": "total_equity",
      "label": "자본총계(자기자본)",
      "account_nm": "자본총계",
      "sj_div": "BS",
      "matched_by": "id",
      "amounts": {
        "current": {"won": "436320337000000", "display": "436,320,337"},
        "prior": {"won": "402192070000000", "display": "402,192,070"},
        "prior2": {"won": "363677865000000", "display": "363,677,865"}
      }
    }
  ],
  "cards": [
    {
      "ratio_key": "roe",
      "name": "ROE (자기자본이익률)",
      "group": "수익성",
      "unit": "percent",
      "formula_text": "당기순이익 ÷ 평균 자본총계 × 100",
      "status": "ok",
      "value": {"raw": "0.10782620…", "display": "10.78%"},
      "prior_value": {"raw": "0.08996658…", "display": "9.00%"},
      "substitution": "45,206,805 ÷ ((402,192,070 + 436,320,337) ÷ 2) × 100 = 10.78%",
      "fact_sentence": "2025년 ROE는 10.78%로 전기 9.00%보다 1.78%p 높다(삼성전자 2025 사업보고서, 연결).",
      "unavailable": null,
      "sources": ["net_income", "total_equity"]
    }
  ]
}
```

| 필드 | 규칙 |
|---|---|
| `status` | `preparing` / `ready` / `partial` / `failed` (docs/04 REPORT.status) |
| `run.step` | `collecting` / `calculating` / `explaining` |
| `accounts[].label` | DART 원문 이름 뒤에 교재 이름을 괄호로 붙인다(D-10, docs/05 1절 표) |
| `accounts[].amounts.*.display` | 표시 단위로 나눈 값. 나누어떨어지는 단위만 쓰므로 반올림이 없다(D-17) |
| `cards[].substitution` | 산식에 표시 금액을 대입한 풀이. 학습자가 계산기로 같은 값을 얻을 수 있어야 한다 |
| `cards[].fact_sentence` | PRD 3단계의 틀. 차이는 표시값끼리 뺀다(C-16). 전기 값이 없으면 비교 없이 쓴다 |
| `cards[].unavailable` | 계산 불가면 `{"reason": "capital_impaired", "message": "완전자본잠식으로 의미 없음"}`. 이때 `value`, `prior_value`, `substitution`, `fact_sentence`는 `null` |
| 값 숨기기 | `feature_stage`가 v2 이상이고 아직 풀지 않은 카드는 `value`, `prior_value`, `substitution`, `fact_sentence`를 `null`로 보낸다 |

계산 불가 이유의 화면 문구:

| reason | 문구 |
|---|---|
| `account_missing` | 계산 불가({계정 이름} 계정 없음) |
| `capital_impaired` | 완전자본잠식으로 의미 없음 |
| `prior_loss` | 전기 적자로 증가율 계산 안 함 |
| `nonpositive_denominator` | 계산 불가(분모가 0 이하) |

작업이 실패하면 `status: "failed"`, `run.error`에 1절의 오류 형식이 들어간다. 합계 검사 실패(`balance_check`)면 `accounts`는 보여 주고 `cards`는 빈 목록이다.

### `POST /api/reports/{report_id}/refresh`

같은 조건으로 DART에서 다시 받는다("다시 가져오기", 정정공시 대비). 새 수집본을 만들고 이전 수집본은 지우지 않는다(docs/04). 비동기 처리.

요청 `{"request_id": "…"}` · 응답 `202` `{"report_id": 1, "run_id": 2, "status": "queued"}`

### `POST /api/runs/{run_id}/cancel`

진행 중인 작업을 취소한다. 이미 끝난 작업이면 상태를 바꾸지 않고 현재 상태를 돌려준다.

응답 `200` `{"run_id": 2, "status": "canceled"}`

### 서버를 다시 켰을 때

`running`이나 `queued`로 남은 작업은 시작할 때 `interrupted`로 바꾼다. 화면은 리포트 목록에서 "중단됨"과 다시 가져오기 버튼을 보여 준다.

## 3. v2~v4 요청 (해당 단계에서 확정)

| 요청 | 단계 | 뜻 |
|---|---|---|
| `POST /api/reports/{id}/attempts` | v2 | 학습자 답 판정, 오답 진단 (PRD 3단계 판정 순서) |
| `POST /api/attempts/{id}/hints` | v2 (v3에서 AI) | 힌트 1·2·3단계 |
| `POST /api/reports/{id}/reveal` | v2 | 바로 보기 |
| `POST /api/reports/{id}/explanations` | v3 | AI 문장만 다시 만들기 (비동기) |
| `POST /api/reports/{id}/feedback` | v4 | 도움이 됐다 / 이해가 안 됐다 / 설명 오류 신고 |
| `POST /api/reports/{id}/sentence-checks` | v4 | 내 문장 점검 |
| `GET /api/reports/{id}/export?format=md` | v4 | Markdown 내보내기 |

## 4. 확인 방법

v1 구현은 아래를 테스트로 확인한다. 기대값은 구현 전에 쓰고 사용자가 검토한다(구현 순서 3단계와 같은 방식).

- 회사 검색: `삼성전` → 삼성전자가 후보에 있다. 빈 검색어 → 400. 비상장사는 나오지 않는다.
- 리포트 만들기: 저장한 삼성전자 응답(tests/fixtures)으로 DART 호출 없이 `ready`가 된다. 같은 requestId를 두 번 보내도 리포트가 하나다. 같은 requestId에 다른 입력 → 409.
- 리포트 내용: 표시 단위 `백만원`, 자본총계 표시 `436,320,337`, ROE 카드 `10.78%`·전기 `9.00%`, 사실 문장이 위 예와 같다.
- 표시 단위 추정: 천원으로만 나누어떨어지는 가짜 응답 → `천원`, 원 단위 끝자리가 있는 가짜 응답 → `원`.
- 오류: DART가 013을 주는 가짜 응답 → `filing_not_found`와 다음 행동. 오류 응답 어디에도 인증키가 없다.
- 응답 시간: 회사 검색과 저장된 리포트 열기는 비기능 요구사항의 시간 안에 응답한다.
