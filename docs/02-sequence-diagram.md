# 시퀀스 다이어그램

대상 제품: [PRD.md](../PRD.md)의 "공시로 배우는 재무제표"

누가 누구에게 어떤 순서로 무엇을 요청하는지 보여 준다. 구성 요소의 이름은 [아키텍처 다이어그램](03-architecture-diagram.md)과 같다. 구현 언어와 화면 방식은 PRD의 미정 사항이므로, 여기서는 역할만 정하고 특정 기술 이름은 쓰지 않는다.

| 참여자 | 역할 |
|---|---|
| 사용자 | 회사·보고서·난이도를 고르고 리포트를 읽는다. |
| 웹 화면 | 브라우저에서 도는 화면. 상태를 직접 갖지 않고 서버에서 받아 그린다. |
| API 서버 | 요청을 받고, 저장하고, 작업 ID를 바로 돌려준다. |
| 작업 실행기 | 수집 → 계산 → 설명을 차례로 실행한다. 웹 요청과 분리되어 돈다. |
| 저장소 | 리포트, 숫자, 설명, 작업 상태를 보관한다. |
| DART OpenAPI | 회사 고유번호 목록과 재무제표를 제공하는 외부 서비스. |
| 언어 모델 | 계산이 끝난 값을 받아 설명 문장만 쓰는 외부 서비스. |

## 1. 회사·보고서·난이도 고르기

사용자가 "리포트 만들기"를 누르기 전에는 DART 재무제표 호출이 한 번도 일어나지 않는다.

```mermaid
sequenceDiagram
    autonumber
    actor U as 사용자
    participant W as 웹 화면
    participant A as API 서버
    participant D as 저장소
    participant X as DART OpenAPI

    U->>W: 회사 이름 입력 (예: 삼성전자)
    W->>A: GET /api/companies?q=삼성전자
    A->>D: 회사 목록과 갱신일 조회
    alt 회사 목록이 아직 없다
        A->>X: 고유번호 목록 요청
        X-->>A: 전체 회사 목록
        A->>D: 목록과 받은 날짜 저장
    end
    D-->>A: 이름이 맞는 상장사 후보
    A-->>W: 후보 목록 (이름, 종목코드), 목록 갱신일
    alt 후보가 없다
        W-->>U: "DART 고유번호 목록에 없는 이름" 안내, 다시 입력
    else 후보가 여럿이다
        W-->>U: 이름과 종목코드를 함께 표시
        U->>W: 회사 하나 선택
    end
    U->>W: 사업연도, 보고서, 연결/별도, 난이도 선택
    Note over U,W: 기본값은 최근 사업보고서, 연결, 입문
    U->>W: "리포트 만들기" 누름
```

## 2. 리포트 생성: 수집 → 계산 → 설명

이 제품의 중심 흐름이다. 숫자는 작업 실행기의 코드가 만들고, 언어 모델은 문장만 쓴다. 문장은 검사를 통과해야 저장된다.

```mermaid
sequenceDiagram
    autonumber
    actor U as 사용자
    participant W as 웹 화면
    participant A as API 서버
    participant R as 작업 실행기
    participant D as 저장소
    participant X as DART OpenAPI
    participant L as 언어 모델

    U->>W: "리포트 만들기" 누름
    W->>A: POST /api/reports (회사, 연도, 보고서, 연결/별도, 난이도, requestId)
    A->>D: requestId 중복 확인
    alt 같은 requestId와 같은 입력이 이미 있다
        D-->>A: 저장해 둔 reportId, runId
    else 처음 온 요청
        A->>D: 리포트와 작업 생성 (상태: 대기)
        A->>R: 작업 시작
    end
    A-->>W: reportId, runId (바로 응답)

    loop 작업이 끝날 때까지
        W->>A: GET /api/reports/{id}
        A-->>W: 현재 단계와 지금까지의 결과
        W-->>U: "수집 중 / 계산 중 / 설명 작성 중 3/10" 표시
    end

    rect rgb(232, 240, 250)
        Note over R,X: 수집 (코드)
        R->>D: 같은 회사·연도·보고서의 수집본이 있는지 확인
        alt 수집본이 없다
            R->>X: 단일회사 전체 재무제표 요청
            X-->>R: 계정별 당기·전기 금액, 접수번호
            R->>D: 원본 응답과 수집 시각 저장
        end
    end

    rect rgb(232, 245, 236)
        Note over R,D: 계산 (코드)
        R->>R: 필요한 계정 추출 (계정 ID 우선, 없으면 이름)
        R->>R: 자산총계 = 부채총계 + 자본총계 검사
        R->>R: 비율 10개 계산, 계산할 수 없는 것은 이유 기록
        R->>D: 계정 값과 비율 결과 저장
    end

    rect rgb(250, 243, 228)
        Note over R,L: 설명 (언어 모델은 문장만)
        loop 계산된 비율마다
            R->>L: 비율 이름, 산식, 대입 값, 결과, 전기 값, 난이도
            L-->>R: "뜻"과 "주의할 점" 문장
            R->>R: 숫자 대조 검사, 금지 표현 검사
            alt 검사 통과
                R->>D: 설명 저장 (검사 통과)
            else 검사 실패
                R->>L: 한 번 더 요청
                L-->>R: 다시 쓴 문장
                R->>R: 검사 다시
                R->>D: 통과하면 저장, 또 실패하면 "설명 생성 실패"로 저장
            end
        end
    end

    R->>D: 작업 상태를 완료 또는 부분 완료로 변경
    W->>A: GET /api/reports/{id}
    A-->>W: 계정 표, 비율, 설명 카드, 출처
    W-->>U: 학습 리포트 표시
```

## 3. 실패했을 때

어느 단계에서 실패했는지에 따라 사용자가 보는 것이 다르다. 앞 단계의 결과는 실패해도 남는다.

```mermaid
sequenceDiagram
    autonumber
    actor U as 사용자
    participant W as 웹 화면
    participant A as API 서버
    participant R as 작업 실행기
    participant D as 저장소
    participant X as DART OpenAPI
    participant L as 언어 모델

    Note over R,X: 경우 1. 수집 실패
    R->>X: 단일회사 전체 재무제표 요청
    X-->>R: 오류 (인증키 문제, 호출 한도, 보고서 없음, 통신 실패)
    R->>D: 작업 실패 저장 (오류 종류와 메시지)
    W->>A: GET /api/reports/{id}
    A-->>W: 실패, 오류 종류
    W-->>U: 원인과 다음 행동 표시 (키 확인, 내일 재시도, 다른 연도 선택, 재시도 버튼)

    Note over R,D: 경우 2. 합계 검사 실패
    R->>R: 자산총계가 부채총계 + 자본총계와 다르다
    R->>D: 작업 실패 저장 (계정을 잘못 집었을 가능성)
    W-->>U: 수집한 계정 표와 경고 표시, 비율은 보여 주지 않음

    Note over R,L: 경우 3. 설명만 실패
    R->>L: 설명 요청
    L-->>R: 오류 또는 검사를 통과하지 못한 문장
    R->>D: 작업 부분 완료 저장
    W-->>U: 숫자 표와 산식은 그대로 표시, 해당 카드에 "설명 생성 실패"와 재시도 버튼

    Note over U,R: 경우 4. 사용자가 취소
    U->>W: 취소 누름
    W->>A: POST /api/runs/{id}/cancel
    A->>R: 작업 중단
    R->>D: 작업 취소 저장
    A-->>W: 취소됨

    Note over A,D: 경우 5. 서버를 다시 켰다
    A->>D: 끝나지 않은 작업 조회
    D-->>A: 실행 중으로 남아 있는 작업
    A->>D: 해당 작업을 "중단됨"으로 변경
    W-->>U: 리포트 목록에 "중단됨"과 재시도 버튼 표시
```

## 4. 난이도 바꾸기, 카드 하나 다시 만들기, 피드백

숫자는 다시 수집하지도 다시 계산하지도 않는다. 저장된 비율 결과를 그대로 쓰기 때문에 난이도가 달라도 값·산식·출처가 같다.

```mermaid
sequenceDiagram
    autonumber
    actor U as 사용자
    participant W as 웹 화면
    participant A as API 서버
    participant R as 작업 실행기
    participant D as 저장소
    participant L as 언어 모델

    U->>W: 난이도를 중급으로 바꿈 (또는 카드 하나의 "다시 만들기")
    W->>A: POST /api/reports/{id}/explanations (level, ratioKeys, requestId)
    A->>D: 설명 작업 생성
    A->>R: 작업 시작
    A-->>W: runId
    R->>D: 저장된 비율 결과 읽기 (DART 호출 없음)
    loop 대상 비율마다
        R->>L: 같은 값과 산식, 새 난이도
        L-->>R: 새 문장
        R->>R: 숫자 대조 검사, 금지 표현 검사
        R->>D: 새 버전으로 저장, 이전 버전은 보관
    end
    W->>A: GET /api/reports/{id}
    A-->>W: 새 설명 카드, 값과 출처는 이전과 동일
    W-->>U: 리포트 다시 표시

    U->>W: 카드에 "이해가 안 됐다" 표시
    W->>A: POST /api/reports/{id}/feedback (ratioKey, explanationVersion, helpful)
    A->>D: 피드백 저장 (어느 버전의 설명에 대한 것인지 함께)
    A-->>W: 저장됨
```

## 다이어그램에서 읽어야 할 것

- **언어 모델로 가는 화살표에는 재무제표 전체가 없다.** 비율 하나의 이름, 산식, 대입 값, 결과만 간다. 모델이 숫자를 새로 만들 여지를 줄이기 위해서다.
- **언어 모델에서 돌아온 문장은 곧바로 저장소로 가지 않는다.** 반드시 작업 실행기의 검사를 거친다.
- **DART 호출은 수집 단계에만 있다.** 난이도를 바꾸거나 설명을 다시 만들 때는 DART를 부르지 않는다.
- **API 서버는 긴 작업을 기다리지 않는다.** 작업 ID를 바로 돌려주고, 화면이 상태를 다시 물어본다.
