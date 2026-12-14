# redash-mcp-gateway

> LLM(Claude 등)이 **사내 데이터를 안전하게 조회**할 수 있게 해 주는 Redash 기반 MCP 서버
> A Model Context Protocol server that lets an AI assistant query company data through Redash — **read-only SQL, automatic PII masking, and an audit trail**.

![tests](https://img.shields.io/badge/tests-36%20passed-brightgreen) ![python](https://img.shields.io/badge/python-3.10%2B-blue) ![mcp](https://img.shields.io/badge/MCP-Python%20SDK-purple)

---

## 왜 만들었나

실무에서 경영진이 *"대시보드 말고, Claude한테 그냥 물어보면 데이터가 나오게 해 달라"* 고 요청한 적이 있습니다.
DB 접속 정보를 LLM 도구에 바로 넘기면 빠르지만, 곧바로 세 가지 문제가 생깁니다.

| 문제 | 이 프로젝트의 해결 |
|---|---|
| LLM이 `DELETE`·`DROP` 같은 쿼리를 실행할 수 있다 | SQL을 **파싱**해서 SELECT 외에는 차단 (+ DB 레벨 read-only 권한) |
| 고객 이름·전화번호가 모델 컨텍스트로 그대로 들어간다 (개인정보보호법) | 결과가 모델에 전달되기 **전에** PII 자동 마스킹 |
| 누가 무슨 데이터를 봤는지 알 수 없다 | 모든 호출을 목적(purpose)과 함께 **감사 로그**로 기록 |

이미 사내에 있는 **Redash를 게이트웨이로** 사용하기 때문에 DB 자격증명은 Redash 안에만 있고, LLM 쪽에는 권한이 제한된 API 키만 노출됩니다.

> ⚠️ 이 저장소의 데이터는 모두 **가상으로 생성한 샘플 데이터**(자동차 렌트·리스 상담)입니다.

## 아키텍처

```mermaid
flowchart LR
    U[사용자] --> C["MCP Client<br/>(Claude Desktop / Claude Code)"]
    C -- MCP stdio --> G

    subgraph G[redash-mcp-gateway]
        direction TB
        T["Tools / Resources / Prompts"] --> SG["SQL Guard<br/>SELECT-only · LIMIT 강제"]
        SG --> RC[Redash Client]
        RC --> PII["PII Masking<br/>컬럼 규칙 + 본문 패턴"]
        PII --> A[(Audit Log<br/>JSONL)]
    end

    RC -- REST API key --> R[Redash]
    R -- read-only role --> DB[(Analytics DB)]
```

**4단계 방어 (defense in depth)**

1. **SQL Guard** – `sqlglot`으로 SQL을 AST로 파싱. 단일 SELECT만 허용, CTE 안에 숨긴 `DELETE`, `SELECT … INTO`, `pg_sleep` 같은 위험 함수, 다중 statement 모두 차단. 사용자가 `LIMIT 100000`을 써도 서버가 감싸서 행 수 제한을 강제
2. **Redash 저장 쿼리 태그** – 데이터팀이 검토하고 `mcp` 태그를 붙인 저장 쿼리만 LLM에 노출
3. **PII 마스킹** – 컬럼명 규칙(`name`, `phone`, `email`, `birth`, `address` …) + 자유 텍스트 안의 전화번호·이메일·주민번호·카드번호 패턴 마스킹 (예: 메모란에 적힌 `010-9876-5432` → `010-****-5432`)
4. **DB 권한** – Redash는 `default_transaction_read_only = on`인 읽기 전용 role로 접속 (가드를 우회해도 DB가 거부)

## MCP 인터페이스

| 종류 | 이름 | 설명 |
|---|---|---|
| Tool | `list_tables` | 조회 가능한 테이블과 컬럼 목록 |
| Tool | `describe_table` | 한 테이블의 컬럼·타입 |
| Tool | `list_saved_queries` | `mcp` 태그가 붙은 검증된 저장 쿼리 목록 |
| Tool | `run_saved_query` | 저장 쿼리 실행 (파라미터 지원) |
| Tool | `run_sql` | 임의 SELECT 실행. `purpose`(조회 목적)가 필수이며 감사 로그에 남음 |
| Resource | `schema://tables`, `schema://tables/{table}` | 스키마를 컨텍스트로 바로 주입 |
| Prompt | `daily_report`, `funnel_analysis`, `investigate_metric` | 검증된 분석 프롬프트 템플릿 |

응답 예시 (`run_sql`):

```json
{
  "columns": ["name", "phone", "car_model", "memo"],
  "rows": [{"name": "서*원", "phone": "010-****-6313", "car_model": "G80",
            "memo": "배우자 번호로 연락 요청 010-****-8870"}],
  "row_count": 1, "truncated": false,
  "masked_columns": ["name", "phone"], "masked_values": 3,
  "note": "Personal data has been masked by the gateway."
}
```

## 빠르게 실행해 보기 (Redash 없이, 1분)

전체 Redash 스택 없이도 동작을 확인할 수 있도록, SQLite 기반의 **가짜 Redash 서버**(`demo/fake_redash.py`)를 포함했습니다.

```bash
git clone https://github.com/dochaewon/redash-mcp-gateway && cd redash-mcp-gateway
pip install -e ".[dev]"
python demo/seed.py            # 가상 데이터 생성 (고객 400명, 상담 503건)
python demo/fake_redash.py     # http://127.0.0.1:5055, API key: demo-key
```

다른 터미널에서 MCP Inspector로 도구를 직접 호출해 볼 수 있습니다.

```bash
npx @modelcontextprotocol/inspector \
  -e REDASH_URL=http://127.0.0.1:5055 -e REDASH_API_KEY=demo-key \
  redash-mcp-gateway
```

### Claude Desktop / Claude Code에 연결

```json
{
  "mcpServers": {
    "redash": {
      "command": "redash-mcp-gateway",
      "env": {
        "REDASH_URL": "http://127.0.0.1:5055",
        "REDASH_API_KEY": "demo-key",
        "REDASH_DATA_SOURCE_ID": "1",
        "MCP_MAX_ROWS": "200",
        "MCP_AUDIT_LOG": "/tmp/redash-mcp-audit.jsonl"
      }
    }
  }
}
```

Claude Code: `claude mcp add redash -e REDASH_URL=http://127.0.0.1:5055 -e REDASH_API_KEY=demo-key -- redash-mcp-gateway`

예시 질문: *"지난달 채널별 상담 대비 계약 전환율을 비교해줘"*, *"/funnel_analysis 2026-10-01 2026-10-31"*

## 실제 Redash로 실행 (Docker)

```bash
./docker/setup.sh     # Redash + 분석용 Postgres(가상 데이터) + 읽기 전용 role + 저장 쿼리 생성
```

스크립트가 끝나면 출력되는 `REDASH_API_KEY`와 `REDASH_DATA_SOURCE_ID`를 위 설정에 넣으면 됩니다.

## 설정

| 환경 변수 | 기본값 | 설명 |
|---|---|---|
| `REDASH_URL` | (필수) | Redash 주소 |
| `REDASH_API_KEY` | (필수) | 권한을 최소화한 사용자의 API 키 권장 |
| `REDASH_DATA_SOURCE_ID` | `1` | 임의 SQL을 실행할 데이터 소스 |
| `MCP_MAX_ROWS` | `200` | 응답 최대 행 수 (컨텍스트 낭비·대량 유출 방지) |
| `MCP_QUERY_TIMEOUT` | `30` | 쿼리 대기 시간(초) |
| `MCP_ALLOWED_TABLES` | (전체) | 쉼표로 구분한 허용 테이블 목록 |
| `MCP_PII_COLUMNS` | – | 추가로 항상 마스킹할 컬럼 (예: `plate_no,driver_license`) |
| `MCP_QUERY_TAG` | `mcp` | 이 태그가 붙은 저장 쿼리만 노출 |
| `MCP_AUDIT_LOG` | `audit.log.jsonl` | 감사 로그 경로 |

감사 로그 한 줄 예시:

```json
{"ts": "2026-12-14T13:02:11+00:00", "actor": "ceo", "tool": "run_sql", "purpose": "채널별 전환율 비교",
 "tables": ["consultations"], "status": "ok", "rows": 7, "masked_values": 0, "duration_ms": 84,
 "sql_sha256": "3f1c0a9e2b7d4c11"}
```

## 테스트

```bash
pytest -q      # 36 passed
```

- `test_sql_guard.py` – 허용/차단 SQL 22종 (CTE 안의 DELETE, 문자열 안의 'DROP', 다중 statement, `pg_sleep` 등)
- `test_pii.py` – 컬럼 규칙, 자유 텍스트 스크러빙, 별칭 컬럼, 설정 기반 추가 컬럼
- `test_gateway_e2e.py` – 실제 MCP 툴 → HTTP → 가짜 Redash 전체 경로 (마스킹, 행 제한, 차단, 감사 로그, 태그 필터)

## 설계에서 고민한 점

- **정규식이 아니라 파서로 SQL을 검사** – `'DROP TABLE'`이라는 문자열 리터럴은 허용하고, CTE 안에 숨긴 `DELETE`는 차단하려면 AST가 필요합니다.
- **마스킹은 서버에서, 모델에 전달되기 전에** – "모델에게 개인정보를 출력하지 말라고 지시"하는 방식은 데이터가 이미 컨텍스트에 들어간 뒤라서 보호가 되지 않습니다.
- **저장 쿼리 우선** – 서버 instructions와 프롬프트가 검증된 저장 쿼리를 먼저 쓰도록 유도해, 임의 SQL의 비율과 오답률을 줄입니다.
- **`purpose` 필수 파라미터** – 감사 로그를 사람이 읽을 수 있게 만들고, 모델이 조회 의도를 먼저 정리하게 하는 효과도 있습니다.
- **Redash를 게이트웨이로** – 새 인프라 없이 기존 권한·데이터 소스·쿼리 자산을 재사용합니다.

## 로드맵

- [ ] 사용자별 API 키 매핑 (감사 로그의 actor를 Redash 사용자와 연결)
- [ ] 결과 행 수·조회 빈도 기반 rate limit
- [ ] Streamable HTTP transport + OAuth로 원격 배포
- [ ] LLM이 작성한 SQL의 정답률을 측정하는 eval 세트

## License

MIT © Chaewon Do
