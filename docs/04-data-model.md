# 데이터 모델

대상 제품: [PRD.md](../PRD.md)의 "공시로 배우는 재무제표"

무엇을 저장하고 서로 어떻게 연결되는지 정한다. 저장 방식(SQLite / 파일)은 PRD의 미정 사항이므로 표 구조와 규칙만 정하고, 열 타입은 뜻만 적는다. DART 응답 항목의 이름(`corp_code`, `rcept_no`, `sj_div`, `account_id`, `thstrm_amount` 등)은 작성자가 기억으로 적었다. 구현 2단계에서 실제 응답으로 확인한 뒤 확정한다.

## 1. 설계의 중심 생각

저장하는 것을 세 묶음으로 나눈다. 이 구분이 PRD의 원칙을 구조로 지켜 준다.

| 묶음 | 표 | 성격 |
|---|---|---|
| **사실** | COMPANY, FILING_SNAPSHOT, ACCOUNT_VALUE, RATIO_RESULT | 공시에서 온 숫자와 코드가 계산한 값. 누가 보든 난이도가 무엇이든 같다. |
| **문장** | REPORT, EXPLANATION, FEEDBACK | 언어 모델이 쓴 설명과 그에 대한 반응. 사용자와 난이도에 따라 달라진다. |
| **실행** | RUN, REQUEST_LOG | 작업의 진행 상태와 중복 요청 기록. |

비율 값은 "사실"에 한 벌만 있고 설명은 그것을 가리키기만 한다. 그래서 입문 리포트와 중급 리포트의 숫자가 서로 달라질 방법이 없다(원칙 5).

## 2. 관계도

```mermaid
erDiagram
    USER ||--o{ REPORT : "만든다"
    USER ||--o{ FEEDBACK : "남긴다"
    COMPANY ||--o{ FILING_SNAPSHOT : "공시를 수집한다"
    FILING_SNAPSHOT ||--|{ ACCOUNT_VALUE : "계정 값을 담는다"
    FILING_SNAPSHOT ||--o{ RATIO_RESULT : "비율을 계산한다"
    RATIO_DEFINITION ||--o{ RATIO_RESULT : "산식을 정한다"
    FILING_SNAPSHOT ||--o{ REPORT : "리포트의 근거가 된다"
    REPORT ||--o{ EXPLANATION : "설명 카드를 가진다"
    RATIO_RESULT ||--o{ EXPLANATION : "설명의 대상이 된다"
    EXPLANATION ||--o{ FEEDBACK : "평가를 받는다"
    REPORT ||--o{ RUN : "작업으로 만들어진다"

    USER {
        int id PK
        string name
        datetime created_at
    }
    COMPANY {
        string corp_code PK "DART 고유번호"
        string corp_name
        string stock_code "상장사만 값이 있다"
        date list_updated_at "목록을 받은 날"
    }
    FILING_SNAPSHOT {
        int id PK
        string corp_code FK
        int bsns_year "사업연도"
        string reprt_code "보고서 종류"
        string fs_div "연결 또는 별도"
        string rcept_no "접수번호"
        string currency "통화와 단위"
        datetime fetched_at "수집 시각"
        string raw_path "원본 응답 위치"
        bool is_latest "가장 최근 수집본"
    }
    ACCOUNT_VALUE {
        int id PK
        int snapshot_id FK
        string account_key "앱이 쓰는 이름"
        string sj_div "재무제표 종류"
        string account_id "DART 표준 계정 ID"
        string account_nm "원문 계정 이름"
        string matched_by "id 또는 name"
        bigint thstrm_amount "당기"
        bigint frmtrm_amount "전기"
        bigint bfefrmtrm_amount "전전기"
    }
    RATIO_DEFINITION {
        string ratio_key PK
        int formula_version PK
        string name
        string ratio_group "안정성 등"
        string formula_text "화면에 보일 산식"
        string display_unit "퍼센트 또는 회"
    }
    RATIO_RESULT {
        int id PK
        int snapshot_id FK
        string ratio_key FK
        int formula_version FK
        string status "ok 또는 unavailable"
        decimal value "당기 값"
        decimal prior_value "전기 값"
        json inputs "대입한 계정과 금액"
        string reason "계산 불가 이유"
    }
    REPORT {
        int id PK
        int user_id FK
        int snapshot_id FK
        string level "입문 또는 중급"
        string status
        datetime created_at
        datetime updated_at
    }
    EXPLANATION {
        int id PK
        int report_id FK
        int ratio_result_id FK
        string level
        int version
        text meaning_text "뜻"
        text caution_text "주의할 점"
        string model_name
        string prompt_version
        string check_status "passed 또는 failed"
        json check_detail "검사에서 걸린 내용"
        int attempts "생성 시도 횟수"
        bool is_current
        datetime created_at
    }
    FEEDBACK {
        int id PK
        int explanation_id FK
        int user_id FK
        bool helpful
        text comment
        datetime created_at
    }
    RUN {
        int id PK
        int report_id FK
        string kind "create explain refresh"
        string status
        string step "수집 계산 설명"
        int progress_done
        int progress_total
        string error_kind
        text error_message
        datetime started_at
        datetime finished_at
    }
    REQUEST_LOG {
        string request_id PK
        string scope PK "요청 종류"
        string input_hash
        json response
        datetime created_at
    }
```

REQUEST_LOG는 다른 표와 선으로 이어지지 않는다. 요청이 들어올 때 가장 먼저 확인하는 독립된 기록이다.

## 3. 표별 설명

### 사실 묶음

**COMPANY**: DART 고유번호 목록에서 받은 회사. `stock_code`가 비어 있으면 상장사가 아니므로 검색 결과에서 뺀다. `list_updated_at`은 화면에 "회사 목록 기준일"로 보인다.

**FILING_SNAPSHOT**: 특정 회사·연도·보고서·연결/별도 조합을 한 번 수집한 결과. 이 제품에서 가장 중요한 표다. 모든 숫자의 근거가 여기로 모인다.
- 같은 조합을 다시 요청하면 `is_latest`인 수집본을 다시 쓴다. DART를 또 부르지 않는다.
- "다시 가져오기"를 누르면 기존 행을 고치지 않고 새 행을 만든다. 이전 수집본은 `is_latest`만 거짓으로 바꾼다. 정정공시로 숫자가 바뀌어도 예전 리포트가 무엇을 근거로 했는지 남기기 위해서다.
- `raw_path`는 DART 응답을 그대로 저장한 파일을 가리킨다. 응답을 가공해서 저장하지 않는다.
- 원문 링크는 `rcept_no`로 만든다. 따로 저장하지 않는다.

**ACCOUNT_VALUE**: 수집본에서 뽑아낸 계정 하나. `account_key`는 앱이 정한 이름이다(예: `current_assets`, `total_equity`, `revenue`).
- `sj_div`를 반드시 채운다. 같은 이름의 계정이 여러 재무제표에 다른 값으로 있기 때문이다([사전 실행](01-wizard-of-oz-test.md)의 F3).
- `account_nm`에는 원문 이름을 고치지 않고 넣는다. 비교할 때만 주석 번호와 공백을 지운다.
- `matched_by`가 `name`이면 화면에 "이름으로 찾음"이 표시된다.
- 금액은 정수로 저장한다. 소수로 저장하면 큰 금액에서 끝자리가 틀릴 수 있다. 단위는 수집본의 `currency`를 따른다.

**RATIO_DEFINITION**: 비율의 이름과 산식. 표로 두지 않고 코드에 상수로 두어도 된다. 다만 산식을 바꾸면 `formula_version`을 올려서, 예전 결과가 어떤 산식으로 계산됐는지 알 수 있게 한다.

**RATIO_RESULT**: 수집본 하나에 대해 비율 하나를 계산한 결과.
- `inputs`에는 대입한 계정과 금액을 넣는다. 화면의 "산식과 대입"은 이 칸만 보고 그린다. 예: `{"numerator": {"account_key": "current_assets", "amount": 247684612}, "denominator": {"account_key": "current_liabilities", "amount": 106411348}}`
- `status`가 `unavailable`이면 `value`는 비우고 `reason`을 채운다. 0이나 임의의 값을 넣지 않는다.
- `value`는 반올림하지 않은 값을 저장한다. 반올림은 화면에 그릴 때 한다.
- 난이도 열이 없다. 의도한 것이다.

### 문장 묶음

**REPORT**: 사용자가 만든 리포트 한 건. 어떤 수집본을 근거로 하는지와 지금 보고 있는 난이도를 가진다. 숫자를 직접 갖지 않는다.

**EXPLANATION**: 비율 결과 하나에 대한 설명 카드의 문장 부분.
- 언어 모델이 채우는 칸은 `meaning_text`와 `caution_text` 둘뿐이다. 값, 산식, 근거는 이 표에 없다.
- 다시 만들면 행을 고치지 않고 `version`을 올린 새 행을 만든다. 화면에는 `is_current`인 것만 보인다.
- `check_status`가 `failed`인 설명은 화면과 내보내기에 나오지 않는다. 대신 "설명 생성 실패"가 보인다. 실패한 문장도 지우지 않고 남겨 두어 나중에 원인을 볼 수 있게 한다.
- `model_name`과 `prompt_version`을 남긴다. 피드백이 나쁜 설명이 어떤 지시문에서 나왔는지 추적하기 위해서다.

**FEEDBACK**: 설명에 대한 "도움이 됐다 / 이해가 안 됐다". 리포트가 아니라 설명의 특정 버전에 붙는다. 그래야 다시 만든 뒤에 나아졌는지 비교할 수 있다.

### 실행 묶음

**RUN**: 작업 한 번. `kind`는 `create`(수집부터 설명까지), `explain`(설명만), `refresh`(다시 수집)다.

**REQUEST_LOG**: 변경을 일으키는 요청의 중복 방지 기록. 같은 `request_id`에 같은 `input_hash`면 저장해 둔 `response`를 돌려주고, `input_hash`가 다르면 충돌로 거절한다.

## 4. 상태 값

**RUN.status**

```mermaid
stateDiagram-v2
    [*] --> queued: 요청 접수
    queued --> running: 작업 시작
    running --> done: 모든 단계 성공
    running --> partial: 숫자는 성공, 설명 일부 실패
    running --> failed: 수집 실패 또는 합계 검사 실패
    running --> canceled: 사용자가 취소
    running --> interrupted: 서버가 꺼졌다 켜짐
    queued --> canceled: 시작 전에 취소
    done --> [*]
    partial --> [*]
    failed --> [*]
    canceled --> [*]
    interrupted --> [*]
```

끝난 작업의 상태는 바꾸지 않는다. 재시도는 새 RUN을 만든다.

| 열 | 값 | 뜻 |
|---|---|---|
| RUN.step | collecting / calculating / explaining | 화면의 진행 표시에 쓴다. |
| RUN.error_kind | auth_key / rate_limit / filing_not_found / network / balance_check / llm_failed | 화면이 종류별로 다른 안내를 보여 준다. |
| REPORT.status | preparing / ready / partial / failed | 가장 최근 RUN의 결과를 반영한다. |
| RATIO_RESULT.status | ok / unavailable | |
| RATIO_RESULT.reason | account_missing / capital_impaired / prior_loss / not_applicable | 계정 없음 / 자본잠식 / 전기 적자 / 업종상 해당 없음 |
| EXPLANATION.check_status | passed / failed | |

## 5. 지켜야 하는 규칙

표 구조만으로는 막을 수 없어서 코드가 지켜야 하는 것이다.

1. FILING_SNAPSHOT, ACCOUNT_VALUE, RATIO_RESULT는 만든 뒤에 고치지 않는다. 바뀌어야 하면 새 수집본을 만든다. `is_latest`만 예외다.
2. 같은 회사·연도·보고서·연결/별도 조합에서 `is_latest`가 참인 수집본은 하나뿐이다.
3. EXPLANATION은 자기 리포트의 수집본에 속한 RATIO_RESULT만 가리킨다. 다른 회사의 비율을 설명하는 일이 없어야 한다.
4. 같은 리포트·비율·난이도에서 `is_current`가 참인 설명은 하나뿐이다.
5. 인증키는 어느 표에도 넣지 않는다. RUN.error_message와 REQUEST_LOG.response에도 섞여 들어가지 않게 한다.
6. 모의 데이터로 만든 수집본을 실제 수집본과 같은 표에 넣어야 한다면 구분하는 열을 추가하고 화면에 "모의 데이터"로 표시한다.

## 6. 예시: 삼성전자 2025 사업보고서

[사전 실행](01-wizard-of-oz-test.md)에서 DART 원문으로 확인한 숫자를 이 모델에 넣으면 다음과 같다. 금액은 원문 표의 단위인 백만원이다. OpenAPI 응답의 단위와 코드 값은 확인하지 않았으므로 `reprt_code`, `fs_div`, `sj_div`, `account_id`는 예상 값이다.

FILING_SNAPSHOT

| id | corp_code | bsns_year | reprt_code | fs_div | rcept_no | currency |
|---|---|---|---|---|---|---|
| 1 | 00126380 | 2025 | 11011 (사업보고서, 예상) | CFS (연결, 예상) | 20260310002820 | KRW, 백만원 |

ACCOUNT_VALUE (일부)

| snapshot_id | account_key | sj_div | account_nm | matched_by | thstrm_amount | frmtrm_amount |
|---|---|---|---|---|---:|---:|
| 1 | current_assets | BS | 유동자산 | id | 247,684,612 | 227,062,266 |
| 1 | current_liabilities | BS | 유동부채 | id | 106,411,348 | 93,326,299 |
| 1 | total_equity | BS | 자본총계 | id | 436,320,337 | 402,192,070 |
| 1 | revenue | IS | 매출액 | id | 333,605,938 | 300,870,903 |

RATIO_RESULT (일부)

| id | snapshot_id | ratio_key | status | value | prior_value | reason |
|---|---|---|---|---:|---:|---|
| 1 | 1 | current_ratio | ok | 2.327615… | 2.432993… | |
| 6 | 1 | roe | ok | 0.107826… | (비움) | |

`roe`의 `prior_value`가 비어 있는 것은 전기 ROE를 계산하려면 전전기 말 자본이 필요하기 때문이다. 수집본에 전전기 값(`bfefrmtrm_amount`)이 있으면 채울 수 있다.

REPORT와 EXPLANATION

| 표 | 행 | 내용 |
|---|---|---|
| REPORT | id 1 | user 1, snapshot 1, level 입문 |
| EXPLANATION | id 1 | report 1, ratio_result 1, level 입문, version 1, passed, is_current 참 |
| EXPLANATION | id 2 | report 1, ratio_result 1, level 중급, version 1, passed, is_current 참 |

설명 1과 2는 난이도가 다르지만 둘 다 `ratio_result 1`을 가리킨다. 그래서 두 카드에 보이는 유동비율은 똑같이 232.76%다.

## 7. 여러 사람용으로 넓힐 때

- USER에 로그인 정보를 더하고, REPORT·FEEDBACK 조회에 `user_id` 조건을 건다. 열은 이미 있다.
- 사실 묶음은 사용자와 무관하므로 그대로 함께 쓴다. 한 사람이 수집한 회사를 다른 사람이 요청하면 DART를 다시 부르지 않는다.
- REQUEST_LOG에 `user_id`를 더해 다른 사용자의 요청 ID와 섞이지 않게 한다.
- 사용자별 호출 횟수를 세려면 RUN에 `user_id`를 더하거나 REPORT를 거쳐 센다.
