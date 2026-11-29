# 데이터 모델

대상 제품: [PRD.md](../PRD.md)의 "공시로 배우는 재무제표"

무엇을 저장하고 서로 어떻게 연결되는지 정한다. 저장은 SQLite로 정했다(DECISIONS.md D-12). 열 타입은 뜻만 적었으므로 구현할 때 SQLite 타입으로 옮긴다. 금액은 INTEGER, 비율 값은 정확도를 지키도록 TEXT에 Decimal 문자열로 저장하는 것을 기본안으로 한다. DART 응답 항목의 이름(`corp_code`, `rcept_no`, `sj_div`, `account_id`, `thstrm_amount` 등)은 작성자가 기억으로 적었다. 구현 2단계에서 실제 응답으로 확인한 뒤 확정한다.

## 1. 설계의 중심 생각

저장하는 것을 다섯 묶음으로 나눈다. 이 구분이 PRD의 원칙을 구조로 지켜 준다.

| 묶음 | 표 | 성격 |
|---|---|---|
| **사실** | COMPANY, FILING_SNAPSHOT, ACCOUNT_VALUE, RATIO_RESULT, WRONG_ANSWER | 공시에서 온 숫자와 코드가 계산한 값. 누가 보든 난이도가 무엇이든 같다. |
| **고정 자료** | RATIO_DEFINITION, DIAGNOSIS_RULE, GLOSSARY_TERM | 사람이 정해 두는 산식, 오답 유형, 고정 문구 힌트, 용어 정의. 코드에 상수로 두어도 된다. |
| **학습 기록** | ATTEMPT, HINT_VIEW, SENTENCE_CHECK | 학습자가 무엇을 풀고 어디서 틀리고 어떤 힌트를 봤는지. 단계별 효과 비교의 재료다. |
| **문장** | REPORT, EXPLANATION, FEEDBACK | 언어 모델이 쓴 설명과 그에 대한 반응. 사용자와 난이도에 따라 달라진다. |
| **실행** | RUN, REQUEST_LOG | 작업의 진행 상태와 중복 요청 기록. |

비율 값과 오답 값은 "사실"에 한 벌만 있고 나머지는 그것을 가리키기만 한다. 그래서 입문과 중급의 숫자와 정답이 서로 달라질 방법이 없다(원칙 6). 학습 기록이 있어야 PRD의 단계 목표(v1~v4)를 숫자로 비교할 수 있다.

## 2. 관계도

```mermaid
erDiagram
    USER ||--o{ REPORT : "만든다"
    USER ||--o{ ATTEMPT : "푼다"
    USER ||--o{ FEEDBACK : "남긴다"
    COMPANY ||--o{ FILING_SNAPSHOT : "공시를 수집한다"
    FILING_SNAPSHOT ||--|{ ACCOUNT_VALUE : "계정 값을 담는다"
    FILING_SNAPSHOT ||--o{ RATIO_RESULT : "비율을 계산한다"
    RATIO_DEFINITION ||--o{ RATIO_RESULT : "산식을 정한다"
    RATIO_RESULT ||--o{ WRONG_ANSWER : "오답 값을 가진다"
    DIAGNOSIS_RULE ||--o{ WRONG_ANSWER : "오답 유형을 정한다"
    FILING_SNAPSHOT ||--o{ REPORT : "리포트의 근거가 된다"
    REPORT ||--o{ ATTEMPT : "풀이 기록을 가진다"
    RATIO_RESULT ||--o{ ATTEMPT : "문제가 된다"
    DIAGNOSIS_RULE ||--o{ ATTEMPT : "진단 결과가 된다"
    ATTEMPT ||--o{ HINT_VIEW : "힌트를 본다"
    REPORT ||--o{ EXPLANATION : "설명 카드를 가진다"
    RATIO_RESULT ||--o{ EXPLANATION : "설명의 대상이 된다"
    EXPLANATION ||--o{ FEEDBACK : "평가를 받는다"
    REPORT ||--o{ SENTENCE_CHECK : "문장 점검을 가진다"
    REPORT ||--o{ RUN : "작업으로 만들어진다"

    USER {
        int id PK
        string name
        string segment "대학생 또는 취업 준비생"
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
        string fact_template "사실 문장 틀"
        json check_questions "스스로 확인할 질문"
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
    DIAGNOSIS_RULE {
        string diagnosis_key PK
        string applies_to "적용할 비율 묶음"
        string description "진단 문구"
        bool counts_as_correct "기준 차이면 참"
        text fixed_hint "고정 문구 힌트"
    }
    WRONG_ANSWER {
        int id PK
        int ratio_result_id FK
        string diagnosis_key FK
        decimal value "그 실수를 했을 때 나오는 값"
    }
    GLOSSARY_TERM {
        string term PK
        text definition_basic "입문용 정의"
        text definition_mid "중급용 정의"
        json allowed_numbers "통념 기준값"
    }
    REPORT {
        int id PK
        int user_id FK
        int snapshot_id FK
        string level "입문 또는 중급"
        string feature_stage "v1 v2 v3 v4"
        string status
        datetime created_at
        datetime updated_at
    }
    ATTEMPT {
        int id PK
        int report_id FK
        int ratio_result_id FK
        int user_id FK
        string kind "answer 또는 reveal"
        decimal answer "학습자 답"
        bool is_correct
        string diagnosis_key FK "맞는 유형이 없으면 비움"
        int try_no "같은 비율의 몇 번째 시도"
        datetime created_at
    }
    HINT_VIEW {
        int id PK
        int attempt_id FK
        int step "1 2 3"
        string source "fixed 또는 ai"
        text hint_text
        string check_status "passed failed timeout"
        datetime created_at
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
        string kind "helpful unclear error_report"
        text comment
        datetime created_at
    }
    SENTENCE_CHECK {
        int id PK
        int report_id FK
        text input_text "학습자가 쓴 문장"
        json number_results "숫자별 일치 여부와 출처"
        json claim_results "근거 없는 평가 표시"
        string model_name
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

GLOSSARY_TERM과 REQUEST_LOG는 다른 표와 선으로 이어지지 않는다. 용어집은 문장 생성과 검사 때 참고하는 고정 자료이고, 요청 기록은 요청이 들어올 때 가장 먼저 확인하는 독립된 기록이다.

## 3. 표별 설명

### 사실 묶음

**COMPANY**: DART 고유번호 목록에서 받은 회사. `stock_code`가 비어 있으면 상장사가 아니므로 검색 결과에서 뺀다. `list_updated_at`은 화면에 "회사 목록 기준일"로 보이고, 앱을 켤 때 7일보다 오래됐으면 갱신한다.

**FILING_SNAPSHOT**: 특정 회사·연도·보고서·연결/별도 조합을 한 번 수집한 결과. 모든 숫자의 근거가 여기로 모인다.
- 같은 조합을 다시 요청하면 `is_latest`인 수집본을 다시 쓴다. DART를 또 부르지 않는다.
- "다시 가져오기"를 누르면 기존 행을 고치지 않고 새 행을 만든다. 이전 수집본은 `is_latest`만 거짓으로 바꾼다. 정정공시로 숫자가 바뀌어도 예전 리포트와 풀이 기록이 무엇을 근거로 했는지 남기기 위해서다.
- `raw_path`는 DART 응답을 그대로 저장한 파일을 가리킨다. 응답을 가공해서 저장하지 않는다.
- 원문 링크는 `rcept_no`로 만든다. 따로 저장하지 않는다.
- 화면 표시 단위(원문 단위 추정, DECISIONS.md D-17)는 이 수집본의 ACCOUNT_VALUE 금액으로 그때그때 계산하므로 따로 저장하지 않는다. 같은 수집본이면 항상 같은 단위가 나온다.

**ACCOUNT_VALUE**: 수집본에서 뽑아낸 계정 하나. `account_key`는 앱이 정한 이름이다(예: `current_assets`, `total_equity`, `revenue`).
- `sj_div`를 반드시 채운다. 같은 이름의 계정이 여러 재무제표에 다른 값으로 있기 때문이다([사전 실행](01-wizard-of-oz-test.md)의 F3).
- `account_nm`에는 원문 이름을 고치지 않고 넣는다. 비교할 때만 주석 번호와 공백을 지운다.
- `matched_by`가 `name`이면 화면에 "이름으로 찾음"이 표시된다.
- 금액은 정수로 저장한다. 소수로 저장하면 큰 금액에서 끝자리가 틀릴 수 있다. 단위는 수집본의 `currency`를 따른다.

**RATIO_RESULT**: 수집본 하나에 대해 비율 하나를 계산한 결과.
- `inputs`에는 대입한 계정과 금액을 넣는다. 화면의 산식, 풀이, 사실 문장은 이 칸과 RATIO_DEFINITION의 틀만 보고 만든다. 사실 문장은 그때그때 만들므로 따로 저장하지 않는다.
- `status`가 `unavailable`이면 `value`는 비우고 `reason`을 채운다. 0이나 임의의 값을 넣지 않는다.
- `value`는 반올림하지 않은 값을 저장한다. 반올림은 화면에 그릴 때와 정답을 판정할 때 한다.
- 난이도 열이 없다. 의도한 것이다.

**WRONG_ANSWER**: 비율 결과 하나에 대해, 흔한 실수를 했을 때 나오는 값. 비율을 계산할 때 함께 만든다.
- 별도재무제표 숫자로 계산한 오답처럼 추가 수집이 필요한 유형은 해당 수집본이 있을 때만 만든다.
- 두 오답 유형의 값이 반올림 후 같아지면 둘 다 저장하고, 진단할 때 둘을 함께 보여 준다. 어느 쪽인지 단정하지 않는다.
- 정답과 반올림 후 같은 값이 나오는 유형은 저장하지 않는다. 정답을 오답으로 판정하지 않기 위해서다.

### 고정 자료 묶음

**RATIO_DEFINITION**: 비율의 이름, 산식, 사실 문장 틀, 스스로 확인할 질문. 산식을 바꾸면 `formula_version`을 올려서, 예전 결과가 어떤 산식으로 계산됐는지 알 수 있게 한다.

**DIAGNOSIS_RULE**: 오답 유형 목록. 전체 목록과 고정 문구는 [docs/05 3절](05-glossary-and-hints.md)에 있다. 예: `swapped`(분자와 분모를 뒤집음), `no_percent`(백분율로 바꾸지 않음), `prior_period`(전기 숫자를 씀), `end_balance`(평균 대신 기말 잔액), `begin_balance`(평균 대신 기초 잔액), `wrong_denominator_assets`(자본 대신 자산으로 나눔), `separate_fs`(별도재무제표 숫자), `controlling_basis`(지배기업 소유주지분 기준), `growth_current_base`(증가율 분모에 당기 값), `growth_ratio`(증가율 대신 배율), `rounding`(거의 맞음, 오답 값을 미리 계산하지 않고 정답과의 차이로 판정).
- `counts_as_correct`가 참인 유형(예: `controlling_basis`)은 정답으로 인정하고 기준 차이만 안내한다.
- `fixed_hint`는 v2의 힌트 1단계이고, v3에서 AI 힌트가 실패했을 때의 대체 문구다.

**GLOSSARY_TERM**: 용어 정의. 초안 내용은 [docs/05 1절](05-glossary-and-hints.md)에 있다. 힌트 2단계와 설명 카드의 용어 정의는 여기서만 가져온다. AI가 개념을 틀리게 설명하는 오류를 막기 위해서다. `allowed_numbers`에는 "유동비율 200%" 같은 교과서 통념 기준값을 넣는다. 검사기는 이 값을 AI 문장에 나와도 되는 숫자로 인정한다.

### 학습 기록 묶음

**ATTEMPT**: 학습자가 비율 하나에 답을 낸 기록 한 건. 다시 풀면 `try_no`를 올린 새 행을 만든다.
- `kind`가 `reveal`이면 답을 내지 않고 "바로 보기"를 누른 것이다. 가설 H3(먼저 계산을 귀찮아하지 않는가)을 여기서 센다.
- `diagnosis_key`는 오답이 어느 유형과도 맞지 않으면 비운다. 억지로 붙이지 않는다(원칙 4).
- 정답 판정은 서버에서 한다. 학습자의 답을 받기 전에는 RATIO_RESULT.value를 화면에 보내지 않는다.
- PRD의 상시 지표("진단받은 실수 유형을 다음 회사에서 반복하지 않은 비율")는 이 표로 센다. 같은 `user_id`와 같은 비율(RATIO_RESULT의 `ratio_key`)에서, 앞선 리포트의 풀이에 진단 X가 있었던 경우를 모은다. 그중 더 나중에 만든 다른 회사 리포트의 같은 비율 첫 시도(`try_no` 1)에서 진단 X가 다시 나오지 않은 비율을 낸다. 같은 회사를 다시 푼 기록은 넣지 않는다.

**HINT_VIEW**: 학습자가 연 힌트 한 단계.
- `source`로 고정 문구와 AI 힌트를 구분한다. PRD의 AI 품질 지표 "힌트 뒤 두 번째 시도 정답률"을 v2(fixed)와 v3(ai)로 나눠 비교할 때 쓴다.
- `check_status`가 `failed`나 `timeout`이면 학습자에게는 고정 문구가 나갔다는 뜻이다. 이때 `hint_text`에는 실제로 보여 준 고정 문구를 넣고, 실패한 AI 문장은 남기지 않는다.
- `step` 3을 연 비율은 "풀이 보고 이해함"으로 센다.

**SENTENCE_CHECK** (v4): 학습자가 쓴 문장의 점검 결과. 학습자 문장은 개인 작성물이므로 내보내기에 넣지 않고, 사용자가 지울 수 있게 한다.

### 문장 묶음

**REPORT**: 사용자가 만든 리포트 한 건. 어떤 수집본을 근거로 하는지, 지금 보고 있는 난이도, 켜진 기능 단계(`feature_stage`)를 가진다. 숫자를 직접 갖지 않는다. `feature_stage`는 사용자 테스트에서 어느 단계 기능으로 학습했는지 구분하는 데 쓴다.

**EXPLANATION** (v3부터): 비율 결과 하나에 대한 "뜻과 주의할 점" 문장.
- 언어 모델이 채우는 칸은 `meaning_text`와 `caution_text` 둘뿐이다. 값, 산식, 사실 문장, 근거는 이 표에 없다.
- 다시 만들면 행을 고치지 않고 `version`을 올린 새 행을 만든다. 화면에는 `is_current`인 것만 보인다.
- `check_status`가 `failed`인 설명은 화면과 내보내기에 나오지 않는다. 실패한 문장도 지우지 않고 남겨 두어 원인을 볼 수 있게 한다.
- `model_name`과 `prompt_version`을 남긴다. 피드백이 나쁜 설명이 어떤 지시문에서 나왔는지 추적하기 위해서다.

**FEEDBACK**: 설명에 대한 반응. `kind`는 `helpful`(도움이 됐다), `unclear`(이해가 안 됐다), `error_report`(설명이 틀린 것 같아요)다. 설명의 특정 버전에 붙는다. `error_report`가 들어오면 표본 검수 대상에 올린다.

### 실행 묶음

**RUN**: 작업 한 번. `kind`는 `create`(수집부터 설명까지), `explain`(AI 문장만), `refresh`(다시 수집)다. 답 판정과 힌트는 바로 응답하는 일이라 RUN을 만들지 않는다.

**REQUEST_LOG**: 변경을 일으키는 요청의 중복 방지 기록. 같은 `request_id`에 같은 `input_hash`면 저장해 둔 `response`를 돌려주고, `input_hash`가 다르면 충돌로 거절한다.

## 4. 상태 값

**RUN.status**

```mermaid
stateDiagram-v2
    [*] --> queued: 요청 접수
    queued --> running: 작업 시작
    running --> done: 모든 단계 성공
    running --> partial: 숫자는 성공, AI 문장 일부 실패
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
| RUN.step | collecting / calculating / explaining | 화면의 진행 표시에 쓴다. calculating이 끝나면 카드의 문제와 답 입력이 열린다. |
| RUN.error_kind | auth_key / rate_limit / filing_not_found / bad_request / service_down / network / unknown / balance_check / llm_failed | 화면이 종류별로 다른 안내를 보여 준다. DART 오류 코드와의 대응은 DECISIONS.md C-08·C-09 |
| REPORT.status | preparing / ready / partial / failed | 가장 최근 RUN의 결과를 반영한다. |
| REPORT.feature_stage | v1 / v2 / v3 / v4 | 켜진 기능 단계. 사용자 테스트 비교용 |
| RATIO_RESULT.status | ok / unavailable | |
| RATIO_RESULT.reason | account_missing / capital_impaired / prior_loss / nonpositive_denominator / not_applicable | 계정 없음 / 완전자본잠식(자본총계 0 이하) / 전기 적자 / 분모가 0 이하 / 업종상 해당 없음 |
| ATTEMPT.kind | answer / reveal | 답을 냄 / 바로 보기 |
| HINT_VIEW.source | fixed / ai | 고정 문구 / AI 문장 |
| HINT_VIEW.check_status | passed / failed / timeout | failed와 timeout이면 고정 문구가 나갔다 |
| EXPLANATION.check_status | passed / failed | |
| FEEDBACK.kind | helpful / unclear / error_report | |

## 5. 지켜야 하는 규칙

표 구조만으로는 막을 수 없어서 코드가 지켜야 하는 것이다.

1. FILING_SNAPSHOT, ACCOUNT_VALUE, RATIO_RESULT, WRONG_ANSWER는 만든 뒤에 고치지 않는다. 바뀌어야 하면 새 수집본을 만든다. `is_latest`만 예외다.
2. 같은 회사·연도·보고서·연결/별도 조합에서 `is_latest`가 참인 수집본은 하나뿐이다.
3. EXPLANATION, ATTEMPT는 자기 리포트의 수집본에 속한 RATIO_RESULT만 가리킨다. 다른 회사의 비율을 설명하거나 채점하는 일이 없어야 한다.
4. 같은 리포트·비율·난이도에서 `is_current`가 참인 설명은 하나뿐이다.
5. 학습자가 그 비율을 맞히거나(ATTEMPT kind answer이고 정답 또는 기준 차이 인정) 바로 보기를 하거나(kind reveal) 힌트 3단계를 열기 전에는, 틀린 답을 냈더라도, 화면에 보내는 응답에 RATIO_RESULT.value와 WRONG_ANSWER.value를 넣지 않는다.
6. 인증키는 어느 표에도 넣지 않는다. RUN.error_message와 REQUEST_LOG.response에도 섞여 들어가지 않게 한다.
7. 모의 데이터로 만든 수집본을 실제 수집본과 같은 표에 넣어야 한다면 구분하는 열을 추가하고 화면에 "모의 데이터"로 표시한다.

## 6. 예시: 삼성전자 2025 사업보고서

[사전 실행](01-wizard-of-oz-test.md)에서 DART 원문으로 확인한 숫자를 이 모델에 넣으면 다음과 같다. `reprt_code`, `fs_div`, `sj_div`, `account_id`는 2026-11-27 실제 OpenAPI 응답으로 확인했다(DECISIONS.md C-01~C-06). 아래 표의 금액은 읽기 쉽게 백만원으로 적었다. 실제 응답과 저장 값은 원 단위다(예: 247,684,612백만원 = `247684612000000`).

FILING_SNAPSHOT

| id | corp_code | bsns_year | reprt_code | fs_div | rcept_no | currency |
|---|---|---|---|---|---|---|
| 1 | 00126380 | 2025 | 11011 (사업보고서) | CFS (연결) | 20260310002820 | KRW, 원 |

ACCOUNT_VALUE (일부)

| snapshot_id | account_key | sj_div | account_nm | matched_by | thstrm_amount | frmtrm_amount |
|---|---|---|---|---|---:|---:|
| 1 | current_assets | BS | 유동자산 | id | 247,684,612 | 227,062,266 |
| 1 | current_liabilities | BS | 유동부채 | id | 106,411,348 | 93,326,299 |
| 1 | total_equity | BS | 자본총계 | id | 436,320,337 | 402,192,070 |
| 1 | revenue | IS | 매출액 | id | 333,605,938 | 300,870,903 |

RATIO_RESULT (일부)

| id | snapshot_id | ratio_key | status | value | prior_value |
|---|---|---|---|---:|---:|
| 1 | 1 | current_ratio | ok | 2.327615… | 2.432993… |
| 6 | 1 | roe | ok | 0.107826… | 0.089966… |

`roe`의 `prior_value`(2024년, 표시 9.00%)는 전기 말과 전전기 말 자본의 평균으로 계산했다. 사업보고서 응답에 전전기 값(`bfefrmtrm_amount`)이 있어서 가능하다(DECISIONS.md C-14). 전전기 값이 없는 응답이면 평균 잔액이 필요한 비율의 `prior_value`는 비운다.

WRONG_ANSWER (ROE 일부)

| ratio_result_id | diagnosis_key | value |
|---|---|---:|
| 6 | end_balance | 0.103609… (10.36%) |
| 6 | begin_balance | 0.112401… (11.24%) |
| 6 | controlling_basis | 0.108482… (10.85%, 정답으로 인정) |

ATTEMPT와 HINT_VIEW: 학습자가 ROE에 10.36을 입력했다가 힌트를 보고 고친 경우

| 표 | 행 | 내용 |
|---|---|---|
| ATTEMPT | id 1 | report 1, ratio_result 6, kind answer, answer 10.36, is_correct 거짓, diagnosis end_balance, try_no 1 |
| HINT_VIEW | id 1 | attempt 1, step 1, source ai, check_status passed |
| ATTEMPT | id 2 | report 1, ratio_result 6, kind answer, answer 10.78, is_correct 참, try_no 2 |

이 두 행으로 "힌트 1단계를 본 뒤 두 번째 시도에서 맞혔다"를 셀 수 있다. HINT_VIEW의 `source`가 fixed였는지 ai였는지에 따라 v2와 v3의 효과를 나눠 본다.

REPORT와 EXPLANATION

| 표 | 행 | 내용 |
|---|---|---|
| REPORT | id 1 | user 1, snapshot 1, level 입문, feature_stage v3 |
| EXPLANATION | id 1 | report 1, ratio_result 1, level 입문, version 1, passed, is_current 참 |
| EXPLANATION | id 2 | report 1, ratio_result 1, level 중급, version 1, passed, is_current 참 |

설명 1과 2는 난이도가 다르지만 둘 다 `ratio_result 1`을 가리킨다. 그래서 두 카드에 보이는 유동비율은 똑같이 232.76%다.

## 7. 여러 사람용으로 넓힐 때

- USER에 로그인 정보를 더하고, REPORT·ATTEMPT·FEEDBACK·SENTENCE_CHECK 조회에 `user_id` 조건을 건다. REPORT와 ATTEMPT에는 열이 이미 있다.
- 사실 묶음과 고정 자료는 사용자와 무관하므로 그대로 함께 쓴다. 한 사람이 수집한 회사를 다른 사람이 요청하면 DART를 다시 부르지 않는다.
- REQUEST_LOG에 `user_id`를 더해 다른 사용자의 요청 ID와 섞이지 않게 한다.
- 사용자별 호출 횟수를 세려면 RUN에 `user_id`를 더하거나 REPORT를 거쳐 센다.
- 학습 기록이 쌓이면 회사·비율별로 자주 나오는 오답 유형을 집계해 DIAGNOSIS_RULE과 고정 문구를 고치는 데 쓴다.
