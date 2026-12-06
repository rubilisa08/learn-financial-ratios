# API 명세

대상: [PRD.md](PRD.md)의 "웹 API 계약 초안"을 구현 4단계(v1)에 맞춰 확정한 문서다. v1(구현 4단계)과 v2(구현 5단계) 요청은 자세히 적고, v3~v4 요청은 이름과 의미만 남긴 뒤 해당 단계에서 확정한다. 결정의 이유는 [DECISIONS.md](DECISIONS.md)에 있다.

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

### 모드 (D-18)

리포트는 학습 모드(`learning`, 기본)와 분석 모드(`analysis`) 중 하나로 만든다. 아래 기능 단계와 값 숨기기는 학습 모드 규칙이다. 분석 모드는 값을 처음부터 보여 주고 여러 해 지표를 다룬다. 분석 모드 요청 형식은 4절에 있다.

### 기능 단계

서버는 시작할 때 환경 변수 `APP_FEATURE_STAGE`(`v1`~`v4`, 기본 `v1`)를 읽는다. 사용자 테스트에서 단계별 효과를 비교하기 위해서다(PRD 실행 구조). 리포트를 만들 때의 단계를 리포트에 저장하고(`feature_stage`), 그 리포트는 그 단계 규칙으로 보여 준다.

| 단계 | 카드에 값이 보이는가 |
|---|---|
| v1 | 처음부터 보인다 |
| v2 이상 | 그 비율을 맞히거나(기준 차이 인정 포함), 힌트 3단계를 열거나, 바로 보기를 하기 전까지 보이지 않는다. 틀린 답을 내도 열리지 않는다(서버가 값을 응답에서 뺀다, DECISIONS.md C-27) |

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
| 값 숨기기 | `feature_stage`가 v2 이상이고 아직 열리지 않은 카드(위 조건)는 `value`, `prior_value`, `substitution`, `fact_sentence`를 `null`로 보낸다 |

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

## 3. v2 요청 (구현 5단계, 2026-11-29 확정)

v2는 "먼저 계산해 보기"다. 리포트의 `feature_stage`가 `v2` 이상일 때만 쓴다. v1 리포트에 보내면 `400 invalid_input`. 판정 순서와 문구는 PRD 3단계와 docs/05 3절, 결정의 이유는 DECISIONS.md C-27~C-32에 있다.

### 카드가 열리는 조건

카드의 `value`, `prior_value`, `substitution`, `fact_sentence`, `check_questions`는 다음 중 하나가 있어야 응답에 들어간다(C-27). 틀린 답을 내도 열리지 않는다.

| `opened_by` | 언제 |
|---|---|
| `correct` | 그 비율에 정답을 냈다 |
| `accepted` | 기준 차이로 인정되는 답을 냈다(`controlling_basis`) |
| `hint` | 힌트 3단계를 열었다 |
| `reveal` | 바로 보기를 했다 |

`GET /api/reports/{report_id}`의 v2 카드에는 아래 필드가 더 붙는다.

| 필드 | 뜻 |
|---|---|
| `opened` | 카드가 열렸는가 (`true` / `false`) |
| `opened_by` | 위 표의 값. 열리지 않았으면 `null` |
| `last_attempt` | 가장 최근 답의 판정(아래 attempts 응답의 `attempt_id`, `try_no`, `answer`, `result`, `diagnosis_key`, `diagnosis`). 아직 없으면 `null` |
| `hint_step` | 이 비율에서 연 힌트의 가장 높은 단계(0~3) |
| `check_questions` | 스스로 확인할 질문(docs/05 2절, F-13). 열린 카드에만 보낸다 |

### 별도재무제표 함께 받기

v2 이상에서 연결(`CFS`) 리포트를 만들면, 수집 단계에서 같은 회사·연도의 별도(`OFS`) 재무제표도 받아 `separate_fs` 진단에만 쓴다(C-28). 이 수집이 실패하거나 보고서가 없어도 작업은 실패하지 않고 이 유형만 건너뛴다. 별도 리포트를 만들 때는 받지 않는다. "다시 가져오기"는 둘 다 다시 받는다.

연결 리포트가 `filing_not_found`로 실패하면 화면은 오류 안내 아래에 "별도로 다시 받기" 버튼을 보여 준다. 누르면 같은 회사·연도·난이도로 `fs_div: "OFS"`인 `POST /api/reports`를 보낸다(C-30). 새 요청이 필요 없는 화면 동작이다.

### `POST /api/reports/{report_id}/attempts`

학습자의 답을 판정한다. 동기 처리.

요청

```json
{"ratio_key": "roe", "answer": "10.36%", "request_id": "…"}
```

- `answer`는 문자열. 앞뒤 공백, 천 단위 쉼표, 끝의 `%`·`회`를 지우고 Decimal로 읽는다. 음수를 받는다. 읽을 수 없으면(빈 값, `약 230`, `2.3.4`) `400 invalid_input`, 메시지 `숫자만 입력해 주세요. 예: 232.76`. 이때 풀이 기록을 남기지 않는다.
- `ratio_key`가 없는 비율이거나 계산 불가인 비율이면 `400 invalid_input`.
- 같은 비율에 가장 최근에 낸 답과 같은 수를 다시 내면 새 기록을 만들지 않고 그 기록의 응답을 `"repeated": true`로 돌려준다.
- `request_id` 규칙은 1절과 같다.

응답 `200`

```json
{
  "attempt_id": 3,
  "ratio_key": "roe",
  "try_no": 1,
  "answer": "10.36",
  "result": "wrong",
  "is_correct": false,
  "diagnosis_key": "end_balance",
  "diagnosis": "평균 대신 기말 잔액을 쓴 것 같아요.",
  "repeated": false,
  "card": { "...": "GET 리포트의 카드 한 장과 같은 형식. 열리지 않았으면 값 필드는 null" }
}
```

| `result` | `is_correct` | `diagnosis_key` | `diagnosis` |
|---|---|---|---|
| `correct` | `true` | `null` | `정답이에요.` |
| `accepted` | `true` | `controlling_basis` | docs/05의 진단 문구 |
| `wrong` (유형 있음) | `false` | docs/05 3절의 키 | docs/05의 진단 문구 |
| `almost` | `false` | `rounding` | `거의 맞아요.` |
| `wrong` (유형 없음) | `false` | `null` | `어디서 달라졌는지 찾지 못했어요.` |

판정은 PRD 3단계 순서대로 한다. ① 학습자 답과 정답을 소수 둘째 자리로 반올림해(ROUND_HALF_UP) 같으면 정답. ② 오답 값을 docs/05 3절 표의 순서로 맞춰 보고, 반올림한 값이 같은 첫 유형으로 진단한다. ③ 맞는 유형이 없고 반올림하지 않은 정답과의 차이가 0.05 이하(회 단위는 0.005 이하)면 거의 맞음. ④ 그 밖은 유형 없음.

오답 값은 학습자가 입력할 단위로 만든다. % 비율은 100을 곱한 값이고, `no_percent`만 100을 곱하지 않은 값이다. 총자산회전율은 회 단위 그대로다.

### `POST /api/attempts/{attempt_id}/hints`

힌트 한 단계를 연다. 동기 처리. 힌트는 답을 한 번 이상 낸 뒤에만 열 수 있으므로 풀이 기록에 묶인다(C-29).

요청 `{"step": 1}` (1, 2, 3)

- 같은 비율에서 이미 연 가장 높은 단계 + 1까지만 열 수 있다. 건너뛰면 `400 invalid_input` (`힌트는 한 단계씩 열 수 있어요.`). 이미 연 단계를 다시 요청하면 같은 내용을 돌려주고 기록을 늘리지 않는다.
- 정답이나 기준 차이 인정을 받은 풀이 기록에는 `400 invalid_input`(이미 카드가 열려 있다).

응답 `200`

| 단계 | `source` | 내용 |
|---|---|---|
| 1 | `fixed` | `text`: 그 풀이 기록의 진단에 맞춘 docs/05 3절의 1단계 힌트. `{비율}`, `{분자}`, `{분모}`, `{연도}`, `{연결/별도}`, 단위를 채운다 |
| 2 | `glossary` | `terms`: 그 비율의 관련 용어 `[{"term": "평균 잔액", "definition": "…"}]`. 리포트 난이도(입문/중급)의 정의를 docs/05 1절에서 그대로 가져온다 |
| 3 | `code` | `card`: 열린 카드(값, 숫자 풀이, 사실 문장, 확인 질문). 그 비율은 `opened_by: "hint"`가 된다 |

```json
{"attempt_id": 3, "step": 1, "source": "fixed", "text": "분자는 1년 동안 쌓인 값이고, …", "terms": null, "card": null}
```

### `POST /api/reports/{report_id}/reveal`

바로 보기. 동기 처리.

요청 `{"request_id": "…", "ratio_keys": ["roe"]}` (`ratio_keys`를 빼면 계산된 모든 비율)

- 아직 열리지 않은 비율마다 풀이 기록을 `kind: "reveal"`로 하나씩 남기고 카드를 연다(`opened_by: "reveal"`). 가설 H3을 센다(docs/04 ATTEMPT).

응답 `200` `{"report_id": 1, "revealed": ["current_ratio", "…"]}`. 이미 열린 비율은 `revealed`에 넣지 않는다.

### 저장

SQLite에 표 두 개를 더한다. 계정·비율·오답 값은 지금처럼 원본 응답에서 다시 계산한다(C-24).

| 표 | 열 |
|---|---|
| `attempts` | id, report_id, user_id, ratio_key, kind(`answer`/`reveal`), answer, result, is_correct, diagnosis_key, correct_value(판정 당시 정답 원값), try_no, request_id, created_at |
| `hint_views` | id, attempt_id, step, source, created_at |

`reports`에 `separate_snapshot_id`(함께 받은 별도 수집본)를 더한다. 이미 있는 DB에는 시작할 때 열을 추가한다.

## 4. 분석 모드 요청 (분석 모드 5단계, 2026-11-29 확정, D-18)

### 만들기: `POST /api/reports`에 `mode`

`mode`는 `learning`(기본) 또는 `analysis`. 그 밖이면 `400 invalid_input`. 나머지 입력과 중복 요청 규칙은 2절과 같고 `mode`도 입력 비교에 들어간다.

분석 모드 작업은 수집 단계에서 다음을 한다(C-39).

| 순서 | 내용 | 실패하면 |
|---|---|---|
| 1 | 고른 사업연도의 사업보고서(`bsns_year`) | 작업 실패(2절과 같은 오류) |
| 2 | 2년 전 사업보고서(`bsns_year − 2`). 2015년보다 이전이면 받지 않는다 | 작업은 계속한다. `header.history_note`에 이유를 쓰고 3개 연도만 보여 준다 |
| 3 | 기업개황(`company.json`). 7일 안에 받은 것이 있으면 다시 받지 않는다 | 작업은 계속한다. `header.profile`이 `null` |
| 4 | 두 보고서를 연도별로 합쳐 검사(연간끼리, 연결·별도 혼용 금지, 원화) | `data_check` 오류로 작업 실패 |

"다시 가져오기"는 1~3을 모두 새로 받는다. 연결/별도 전환은 같은 회사·연도·난이도로 `fs_div`만 바꾼 분석 리포트를 새로 만든다.

### 보기: `GET /api/reports/{report_id}` (분석 모드)

학습 모드의 `accounts`·`cards` 대신 `summary`, `core`, `sections`가 온다. 숫자는 모두 표시용 문자열이다. 금액은 원문 단위(`display`, 예: `333,605,938`)와 읽기 쉬운 단위(`readable`, 예: `333조 6,059억원`, D-19)를 함께 준다. 차트용 수(`plot`)는 `header.display_unit.plot_unit`(예: 조원) 단위의 수를 문자열로 준다.

| 필드 | 내용 |
|---|---|
| `header` | `corp_name`, `corp_code`, `stock_code`, `fs_div`, `fs_div_name`, `bsns_year`, `level`, `years`(오래된 해부터), `latest_year`, `display_unit`, `sources`(보고서별 `report_name`, `rcept_no`, `source_url`, `period_names`, `fetched_at`), `profile`(`market`, `induty_code`, `acc_mt`, `est_dt`, `hm_url`), `history_note`, `restatements`, `balance_failures`, `notice` |
| `summary[]` | 최근 연도의 매출액·영업이익·당기순이익·영업활동현금흐름: `display`, `readable`, `change` |
| `core[]` | "처음이라면 이 세 가지부터": 자리마다 값이 있는 첫 후보(매출액→영업이익→당기순이익, 영업이익률→ROE→순이익률, 영업활동현금흐름→FCF)의 `readable`, `plain`, `relation`(관계 한 줄, 없으면 null) (C-53) |
| `header.sector` | `{key: "financial" \| "general", name}`. 금융업 재무제표이면 일부 지표의 `status`가 `not_applicable`("해당 없음(금융업)")이 된다 (C-53) |
| `steps[]` | 분석 순서 5단계: `title`, `target`(구역 키, 첫 단계는 null), `items[]`(`name`, `value`), `note` (C-54). `summary[]`는 해당 없는 지표를 빼고 ROE로 채운다 |
| `sections[].cards[].detail` | 지표 상세(C-55): `title`, `fraction`(분자·분모·배수, 나눗셈 산식만), `badge`(2년 이상 같은 방향일 때), `facts[]`, `checks[]`. 카드의 `source`에 `bsns_year`, `fs_div_name`, `fetched_at`, `series[].source`(연도별 보고서), `searched[]`(공시 미제공일 때 찾으려 한 계정) |
| `sections[].charts[]`, `sections[E].waterfall` | 구역 차트 목록(각 차트에 `see` 한 줄)과 현금 증감 폭포 차트(`steps[]`: `label`, `kind`, `start`, `end`, `readable`. 그릴 수 없으면 `note`) |
| `sections[A].relations[]`, `header.collection` | 숫자 사이의 관계 문장, 수집 오류 상태(`missing_years`, `report_name`, `note`. 없으면 null) |
| `timeline` | 공시 타임라인(C-56): `available`, `groups[]`(`year`, `title`, `points[]`, `annual`, `items[]`: `date`, `title`, `kind_name`, `corrected`, `rcept_no`, `url`), `count`, `fetched_at`, `guide` |
| `sections[E].dividends`, `suggestions[]` | 배당 표(`available`, `rows[]`, `facts[]`, `sources[]`, `note`, `gauge`(최근 연도 배당성향 값과 이름표, C-63), C-58), 질문 도우미 추천 질문(C-59) |
| `summary[].range`, `summary[].updown`, `table.rows[].yoy[].heat` | 핵심 타일의 5년 범위 위치(`position` 0~100, `low`·`high`와 연도), 전년보다 늘어난·줄어든 해의 수와 연도별 방향(`updown.years[]`: `year`, `direction` up·down·flat·null, C-64), 요약표 전년 대비 칸의 진하기 0~3 (C-62) |
| `valuation`, `macro` | 가치평가 재료(`eps`, `bps`(산식·대입), `shares`, `source`, `notice`), 같은 해의 거시 환경(`available`, `rows[]` 기준금리·물가 상승률·국고채 3년·10년, `company[]`, `facts[]`, `links[]`, `guide`, `source` 또는 `note`) (C-67) |

**분석 모드 추가 요청 (2026-12-05)**

| 요청 | 보내는 값 | 받는 값 |
|---|---|---|
| GET /api/reports/{id}/export?part=table\|facts\|report&format=csv\|md | 없음 | 표 CSV·Markdown(원문 단위 정확한 값), 사실 문장 Markdown, 분석 리포트 Markdown 파일(`part=report`, 내려받기 헤더 포함, C-60). 다른 조합은 400 (C-55) |
| POST /api/reports/{id}/comparison | `corp_codes`(1~3개) | `pending[]`(받는 중인 회사), `failed[]`, `comparison`(`companies`, `groups[].rows[]`(`cells`, `average`), `facts[]`, `charts[]`, `average_note`, `mixed_note`). 같은 연도·기준의 분석 리포트를 다시 쓰고 없으면 새로 받는다 (C-57) |
| GET /api/glossary | 없음 | 용어 사전(C-61): `categories[]`, `terms[]`(`term`, `category`, `basic`, `intermediate`, `reviewed`, `aliases[]`, `metric`, `caution`, `analogy`, `formula`, `choseong`, `source`(`name`, `entry`, `url` 또는 null, C-66)), `note` |
| GET /api/reports/{id}/valuation?price= | 주가(원, 숫자 1~9자리, 쉼표 허용) | 가치평가 계산 연습(C-67): `items[]`(`key` per·earnings_yield·pbr, `display`, `formula`, `substitution`, `reading` 또는 `label`), `macro_fact`, `notice`. 잘못된 주가는 400 |
| `sections[].chart` | 구역 차트: `title`, `unit`(`won` \| `percent`), `series[]`(`metric_key`, `kind`), `note`. 값이 한 해도 없는 지표는 빠져서 온다. F 구역은 null |
| `sections[].notice`, `sections[].not_applicable[]` | 업종 안내 한 줄(없으면 null), 이 회사에 맞지 않아 카드로 만들지 않는 지표의 `name`과 `reason`. 카드에는 `applicable`, `reason`이 있다 |
| `table.omitted[]`, `dashboard.lines[]` | 요약표에서 뺀 행 이름, 대시보드 추세선에 그릴 지표 |
| `sections[]` | `key`(A~F), `title`, `question`(구역 질문), `answer`(코드가 만든 한 줄 답), `cards[]`. A에는 `facts`(최근 실적 사실 문장), F에는 `trends`(2년 이상 이어진 증가·감소), `watch`(전년 대비 눈여겨 확인할 변화), `checklist`(함께 확인할 공시 항목) |

`cards[]` 한 장(5요소)

| 필드 | 내용 |
|---|---|
| `value.display`, `value.readable`, `year`, `unit` | 1. 실제 수치와 기간. `display`는 원문 단위(`header.display_unit`), `readable`은 조·억 단위(억 미만 반올림) |
| `change` | 2. 전년 대비: 금액은 `absolute`(원문 단위)·`absolute_readable`(조·억)·`percent`(증감률), 비율은 `points`(표시값끼리 뺀 %p), `direction`(up/down/flat). 비교할 수 없으면 `label` |
| `plain`, `rank`, `primary` | 그 회사 숫자로 쓴 쉬운 문장("매출 100원마다 본업 이익 약 13원을 남겼다."), 자기 기록 안의 위치("최근 5년 중 3번째로 높다"), 처음부터 펼칠 핵심 카드인지(C-41) |
| `formula`, `basis`, `substitution` | 3. 산식, 기간 기준(예: 평균 자기자본), 실제 대입 수치 |
| `source` | 4. 출처 보고서, 기수, 접수번호, 원문 링크, 원문 계정 이름 |
| `explanation`, `terms` | 5. 1줄 일상 비유와 회계적 의미, 용어 툴팁(리포트 난이도의 정의) |
| `status`, `label`, `missing` | 계산할 수 없으면 `value`가 `null`이고 `label`에 "공시 미제공", "산출 불가(자본잠식)", "적자전환" 등 |
| `series[]` | 연도별 `display`, `readable`, `plot`, `label`. 차트와 연도 표에 쓴다 |

지표 산식과 예외 규칙은 `src/ratios/metrics.py` 맨 위 주석과 docs/07 6절에 있다.

## 4-1. 질문 도우미 (docs/08, D-20, 2026-11-29)

### `POST /api/reports/{report_id}/questions`

요청 `{"question": "2025년 ROE는 얼마야?", "request_id": "…"}` (질문은 공백을 정리한 뒤 1~500자)

응답 `200`

```json
{
  "question_id": 3, "question": "2025년 ROE는 얼마야?",
  "kind": "answer", "text": "2025년 ROE는 10.78%로 최근 4년 중 2번째로 높다.",
  "cited": [{"metric_key": "roe", "year": 2025, "name": "ROE (자기자본이익률)"}],
  "see_also": [], "source": "ai", "checked": true, "attempts": 1, "reused": false,
  "notice": "질문과 이 리포트의 공시 숫자가 Anthropic으로 보내집니다. …"
}
```

| `kind` | `source` | 뜻 |
|---|---|---|
| `answer`, `not_in_data`, `out_of_scope`, `hidden_answer` | `ai` | 검사를 통과한 언어 모델 답 |
| `investment` | `fixed` 또는 `ai` | 투자 판단 질문. 미리 거르면 언어 모델을 부르지 않는다 |
| `check_failed` | `fixed` | 두 번 모두 검사에 걸림. 걸린 답은 보내지 않는다 |
| `error`, `refusal` | `fixed` | 시간 초과(20초)·연결 실패·거절 |

| 오류 | HTTP | 뜻 |
|---|---|---|
| `invalid_input` | 400 | 빈 질문, 500자 초과, 아직 준비 안 된 리포트 |
| `ai_unavailable` | 503 | `.env`에 `OPENAI_API_KEY`나 `ANTHROPIC_API_KEY`가 없거나 형식이 틀림(D-21) |
| `ai_limit` | 429 | 하루 호출 상한(기본 100번, `APP_ASSISTANT_DAILY_LIMIT`) |
| `request_conflict` | 409 | 같은 `request_id`에 다른 질문 |

### `GET /api/reports/{report_id}/questions`

이 리포트의 질문과 답 목록(오래된 것부터)과 `notice`.

## 5. v3~v4 요청 (해당 단계에서 확정)

| 요청 | 단계 | 뜻 |
|---|---|---|
| `POST /api/attempts/{id}/hints` | v3 | 힌트 1·2단계에 AI 문장을 더한다(10초 제한, 실패하면 고정 문구) |
| `POST /api/reports/{id}/explanations` | v3 | AI 문장만 다시 만들기 (비동기) |
| `POST /api/reports/{id}/feedback` | v4 | 도움이 됐다 / 이해가 안 됐다 / 설명 오류 신고 |
| `POST /api/reports/{id}/sentence-checks` | v4 | 내 문장 점검 |
| `GET /api/reports/{id}/export?format=md` | v4 | Markdown 내보내기 |

## 6. 확인 방법

v1 구현은 아래를 테스트로 확인한다. 기대값은 구현 전에 쓰고 사용자가 검토한다(구현 순서 3단계와 같은 방식).

- 회사 검색: `삼성전` → 삼성전자가 후보에 있다. 빈 검색어 → 400. 비상장사는 나오지 않는다.
- 리포트 만들기: 저장한 삼성전자 응답(tests/fixtures)으로 DART 호출 없이 `ready`가 된다. 같은 requestId를 두 번 보내도 리포트가 하나다. 같은 requestId에 다른 입력 → 409.
- 리포트 내용: 표시 단위 `백만원`, 자본총계 표시 `436,320,337`, ROE 카드 `10.78%`·전기 `9.00%`, 사실 문장이 위 예와 같다.
- 표시 단위 추정: 천원으로만 나누어떨어지는 가짜 응답 → `천원`, 원 단위 끝자리가 있는 가짜 응답 → `원`.
- 오류: DART가 013을 주는 가짜 응답 → `filing_not_found`와 다음 행동. 오류 응답 어디에도 인증키가 없다.
- 응답 시간: 회사 검색과 저장된 리포트 열기는 비기능 요구사항의 시간 안에 응답한다.
