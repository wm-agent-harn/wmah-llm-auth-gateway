# 관리 앱 안내서

## 관리 앱

관리자용 웹 화면입니다(#62). 게이트웨이와 **별도 프로세스**이며, `/admin/*` bearer 경로를 대체하지 않고 그 옆에 놓입니다.

| 항목 | 내용 |
|---|---|
| 진입점 | `wmah-lag-admin`(extra `admin`: `uv run --extra admin wmah-lag-admin`). `admin-ui/` 빌드를 `LAG_ADMIN_UI_DIST`에서 읽어 같은 origin의 `/`로 서빙하고, API는 `/auth/*`·`/api/*`입니다 |
| 할 수 있는 일 | 키 발급(`ttl_days` 1~365)·재발급(기존 키를 최대 24시간 유지하는 선택지)·폐기·목록(키마다 마지막 사용 시각), 콘솔 계정 생성·리셋·삭제·오프보딩, 감사 검색(PG `lag_audit.usage_events`, 기간 필수)과 구간별 건수, 기간별 사용량과 [금액](models.md#금액), 그 추이, 모델별 응답 시간, 감사와 사용량의 CSV 내보내기(아래 「관리 앱 조회 API」), 모델 추가·수정·중지·다시 제공·내보내기·가져오기([모델 관리](models.md#모델-관리)) |
| 위치 | `127.0.0.1`에만 바인드하며 설정으로 바꿀 수 없습니다(`admin_app/settings.py` `BIND_HOST`). 같은 호스트의 nginx가 유일한 입구이고, `Host`가 `127.0.0.1:<LAG_ADMIN_PORT>`나 `localhost:<LAG_ADMIN_PORT>`가 아닌 요청은 `400 host_not_allowed`로 거부합니다. 공개 포트·TLS는 `wmah-infra` 배포 런북 소관입니다 |
| 인증 | 운영자 목록 `LAG_ADMIN_OPERATORS`(scrypt) · Redis 서버측 세션(`{prefix}:admin:session:*`, 기본 1시간, 쿠키 `__Host-lag_admin_session`) · 상태 변경 요청은 세션의 CSRF 토큰을 `x-csrf-token` 헤더로 보내야 합니다 · 로그인 실패는 **운영자별로만** 셉니다 |
| 프록시 헤더 | `X-Forwarded-For`를 보지 않습니다. 진입점이 `proxy_headers=False`를 코드로 고정합니다(`admin_app/main.py`). 실제 클라이언트 주소가 이 호스트에 오지 않기 때문입니다 — [per-IP 락아웃 미성립](security-boundary.md#개발자-콘솔의-의도적-트레이드오프) 참조 |
| bearer 경로 | `/admin/*`(`curl` + `LAG_ADMIN_TOKEN`)는 그대로입니다. 자동화와 잠금 복구(아래)에 씁니다. 관리 앱은 `LAG_ADMIN_TOKEN`을 받지 않습니다 |

### 관리 앱 조회 API (감사 DB)

모두 세션이 필요한 `GET`이고, `since`·`until`(UTC 오프셋 포함, `since` 포함·`until` 제외)이 필수입니다. 읽기 전용 트랜잭션으로 `lag_audit.usage_events`만 읽습니다(`admin_app/audit_pg.py`). 감사 DB 조회는 모두 — 차트뿐 아니라 `/api/audit`·`/api/usage/summary`와 CSV 내보내기도 — 그 트랜잭션에 한정된 `statement_timeout` 10초(`PG_STATEMENT_TIMEOUT_SECONDS`)를 걸고 실행하며, 이를 넘긴 조회는 PostgreSQL 이 취소해 `504 audit_query_timeout`입니다 — DB 에 닿지 못하거나 쓸 수 없는(앱의 role 에 `lag_audit` 읽기 권한이 없거나 테이블이 없는) `503 audit_database_unavailable`과 구분되며, UI 는 기간을 줄이라고 안내합니다.

| 경로 | 추가 파라미터 | 응답 |
|---|---|---|
| `/api/audit` | `event_kind`·`action`·`kid`·`owner`·`team`·`actor_kind`·`actor_id`·`correlation_id`(정확히 일치), `limit`(1~200), `cursor` | `{"events": [...], "next_cursor"}` 최신순 |
| `/api/audit/histogram` | `bucket=hour\|6h\|day`, `tz=<IANA>`, `/api/audit`와 같은 필터 | `{"bucket", "tz", "points": [{"start", "count"}]}` |
| `/api/usage/summary` | `by=kid\|owner\|team\|project\|model`(기본 `kid`) | `{"by", "rows": [{"key", 셈}], "other": {셈, "folded"} 또는 null, "total": {셈}}`. 셈은 어디서나 `"requests", "successes", "total_tokens", "cost": [{"currency", "amount"}], "unpriced_requests", "unmeasured_requests"` |
| `/api/usage/latency` | 없음 | `{"rows": [{"model", "answers", "p50_ms", "p95_ms"}]}` |
| `/api/usage/timeseries` | `bucket=hour\|day`, `tz=<IANA>`, 선택 `kid`·`owner` | `{"bucket", "tz", "points": [{"start", "requests", "successes", "total_tokens"}]}` |
| `/api/usage/timeseries?group_by=kid` | 위와 같고 `top`(1~10, 기본 3) | `{"bucket", "tz", "group_by", "top", "series": [{"key", "other": false, "points"}, …, {"key": null, "other": true, "folded", "points"}]}` |
| `/api/audit/export` | `/api/audit`와 같은 필터(`limit`·`cursor`는 없음) | CSV 파일: 그 기간과 필터의 **모든 행**, `/api/audit`의 모든 열과 순서 |
| `/api/usage/summary/export` | `/api/usage/summary`와 같은 `by` | CSV 파일: `/api/usage/summary`의 **모든 행**(200행 제한 없음) |

- **합계가 전체와 맞습니다.** `summary`의 `rows`는 요청이 많은 순(같으면 이름순) 이름 200개까지이고, 나머지는 `other` 하나로 합쳐 몇 개인지(`folded`) 적습니다. 묶는 값이 빈 요청은 순위와 상관없이 언제나 `key: null`인 제 줄을 갖습니다. 모델별에서는 key가 거절된 요청도 이 줄에 듭니다. key 없이 아무 모델 이름이나 적어 보내 실제 모델을 200위 밖으로 밀어낼 수 없게 하려는 것입니다. `total`은 `rows`와 `other`를 더한 값이며, 그 기간의 `outcome`을 묶지 않고 센 것과 같습니다. 요청 수에는 key가 거절된 요청(`auth_failure`)도 듭니다. 키별에서는 그 요청이 주장한 `kid`가 그대로 보이므로, 발급한 적 없는 `kid`도 나올 수 있습니다. 프로젝트별은 이름만 보므로, 팀이 달라도 프로젝트 이름이 같으면 한 줄입니다.
- **금액**(`cost`)은 통화마다 하나씩, 통화 이름순입니다. `amount`는 지수도 소수점 아래 끝의 0도 없는 10진수 글이고, 아는 금액이 하나도 없으면 목록이 비어 있습니다. 계산과 두 셈의 뜻은 [금액](models.md#금액)에 있습니다. 가격은 조회할 때마다 모델 표에서 읽으므로 채우거나 바로잡은 단가가 다음 조회부터 보입니다.
- **응답 시간**(`latency`)은 한 요청의 `attempt`와 `outcome` 사이의 시간이고, 모델마다 중앙값과 95퍼센타일을 밀리초로 줍니다. Provider가 400 미만으로 답했거나 시간 초과인 요청만 셉니다. 401 같은 거절은 빨라서, 넣으면 모델이 빨라 보입니다. 많이 답한 순으로 모델 200개까지입니다. `summary`와 따로 읽으므로 이 조회가 실패해도 표는 나옵니다.
- 두 추이 차트(`histogram`, `timeseries`)는 구간을 **운영자의 시간대**(`tz`)에 맞춥니다 — `hour`·`day`는 그 시간대의 정시·자정(`date_trunc(…, tz)`), `6h`는 `since`가 속한 날의 현지 자정부터 6시간씩(`date_bin`)입니다. `start`는 그 시간대의 오프셋을 단 ISO 시각입니다.
- 차트 조회 셋(`histogram`, `timeseries`, `latency`)은 합쳐서 동시에 8개(`CHART_READS_MAX`)까지 PostgreSQL 에 보냅니다. 관리 UI 한 화면은 한 번에 많아야 3개(사용량 화면의 추이, key별 추이, 모델별일 때의 응답 시간)를 보내므로 두 화면이 함께 보내도 자리가 남습니다. 다만 기간을 바꿔도 앞의 조회는 취소하지 않으므로, 끝날 때까지 자리를 차지합니다. 넘는 조회는 자리가 날 때까지 1초(`CHART_READ_WAIT_SECONDS`) 기다리고, 그래도 없으면 연결을 열지 않고 `503 audit_reads_busy`입니다 — UI 는 잠시 후 다시 조회하라고 안내합니다. 표 조회(`/api/audit`·`/api/usage/summary`)는 이 상한을 받지 않습니다.
- 빈 구간도 0으로 돌려주므로 축이 끊기지 않습니다. 사용량은 `summary`와 같이 `proxy_usage`의 `outcome`만 세고, 토큰은 `provider_usage.total_tokens`가 0 이상 9223372036854775807(bigint 최댓값, `TOTAL_TOKENS_MAX`) 이하의 숫자일 때만 더합니다 — 숫자가 아니거나 음수이거나 bigint 를 넘는 값은 0으로 치고, 소수점 아래는 요청마다 버리고, 기간 합이 bigint 를 넘으면 그 최댓값에서 멈춥니다. provider 의 비정상 값 하나가 그 기간의 사용량 조회를 모두 500 으로 만들지 않게 하는 규칙이며 `summary`·`timeseries`가 같은 식을 씁니다.
- `group_by=kid`는 기간 전체의 요청 수가 많은 kid `top`개를 그 순서대로(같으면 kid 의 DB collation 순 — 순위를 `summary`와 같은 규칙으로 SQL 이 매기므로, 상위 N 과 그 순서는 같은 기간의 `summary` 순서와 같습니다) 한 계열씩 주고, 나머지 kid는 모두 합친 계열 하나(`other: true`, 합친 kid 수 `folded`)로 줍니다. 그 계열의 `key: null`은 `summary`에서와 달리 나머지라는 뜻입니다. 나머지가 없으면 그 계열은 없습니다. `summary`와 달리 kid가 없는 결과는 세지 않습니다 — 그래서 계열의 합은 묶지 않은 응답보다 작을 수 있습니다. 묶을 열은 코드의 고정 목록에서만 고릅니다.
- `tz`는 이 호스트의 tz 데이터베이스(없으면 `admin` extra 의 `tzdata`)에 있는 IANA 이름을 정확히 씁니다. Area/Location 이 없는 맨 이름도 받지만(`EST5EDT`·`PST8PDT`·`CST6CDT` 등. postgres:17 이미지의 tz 데이터베이스에는 이런 옛 이름이 하나도 없어서, PostgreSQL 은 `EST5EDT` 류를 POSIX 시간대 표기로 읽고 지금의 미국 DST 규칙을 씁니다 — 2007년 이후로는 IANA zone 과 같고 원장에는 그 전 행이 없습니다. `Japan` 처럼 어느 쪽으로도 읽지 못하는 이름은 아래 거부 규칙을 따릅니다), PostgreSQL 이 tz 데이터베이스보다 먼저 **시간대 약어**로 읽는 맨 이름은 받지 않습니다: `CET`·`EET`·`EST`·`GMT`·`HST`·`MET`·`MST`·`UCT`·`WET`·`Zulu`(`PG_ABBREVIATION_ZONES`, 이 호스트의 맨 이름 ∩ 기본 `timezone_abbreviations`의 `pg_timezone_abbrevs` — PG 통합 시험이 고정). 약어는 한 해 내내 오프셋 하나라, 예컨대 `CET`는 여름 하루의 시작이 이쪽 축과 한 시간 어긋납니다. `UTC`는 어느 쪽으로 읽어도 같아 받습니다.
- 거부: 이 호스트의 tz 데이터베이스에 없는 이름과 위의 약어 맨 이름은 `400 invalid_timezone`입니다. 이 호스트에는 있지만 PostgreSQL 이 tz 데이터베이스로도 POSIX 표기로도 읽지 못하는 이름(예: postgres:17 의 `Japan`)도 `400 invalid_timezone`이지만, PostgreSQL 이 그 zone 을 읽을 때만 드러납니다 — zone 이 SQL 에 들어가는 `hour`·`day` 조회가 기간에 행을 하나라도 만날 때입니다. `6h`의 SQL 에는 zone 이 들어가지 않으므로(`date_bin`의 기준 시각을 이 호스트가 계산) `6h` 히스토그램은 이 호스트의 tz 데이터베이스만으로 답합니다. 그 밖에 구간이 744개(한 달치 시간)를 넘으면 `400 period_too_long_for_bucket`, 그 zone 에서 구간이 1년 이전이나 9999년 이후로 넘어가면(예: `since` 0001-01-01Z 를 America/New_York 로) `400 period_out_of_range`, 오프셋 없는 기간은 `400 period_needs_utc_offset`, 끝이 시작보다 앞서거나 같으면 `400 period_empty`, 없는 `bucket`은 `422`입니다.
- **CSV 내보내기**(#95). 응답은 `text/csv; charset=utf-8`, `Content-Disposition: attachment; filename="lag-audit_<since>_<until>.csv"`(사용량은 `lag-usage-by-<by>_…`, 양 끝은 UTC 초 단위 `20261213T000000Z` — ASCII 만이라 RFC 6266 의 따옴표 이름 그대로)입니다. 파일은 UTF-8 BOM 으로 시작합니다 — 그래야 Excel 이 소유자·라벨의 한글을 UTF-8 로 읽습니다. 첫 줄은 API 의 필드 이름 그대로인 머리글(감사는 `audit_pg.EVENT_COLUMNS` 순서, 사용량은 `key,requests,successes,total_tokens,unpriced_requests,unmeasured_requests`와 그 뒤에 그 기간에 나온 통화마다 `cost_<통화>`)이고, 행은 `csv` 모듈의 최소 따옴표(RFC 4180, CRLF)라 쉼표·따옴표·줄바꿈이 든 값도 그대로 돌아옵니다. 빈 값은 빈 칸, jsonb 열(`provider_usage`·`actor`·`changes`)은 압축 JSON 글, 숫자는 숫자입니다.
- **수식 무력화**: 글 칸(JSON 으로 바꾼 뒤 포함)이 `=`·`+`·`-`·`@`·탭·CR 로 시작하면 앞에 `'`를 붙입니다(`csv_export.neutralize_formula`). label·project·owner 는 사람이 입력한 값이라, 스프레드시트가 그 칸을 수식으로 실행하지 않고 글로 보이게 하려는 것입니다. 숫자 칸과 빈 칸은 건드리지 않습니다.
- **조각 읽기**: 감사 내보내기는 `/api/audit`와 같은 SQL·필터·순서(`occurred_at desc, stream_entry_id desc`)와 같은 keyset 으로 1000행(`EXPORT_CHUNK_ROWS`)씩 읽고, 조각마다 새 읽기 전용 연결 하나에 문장 하나라 각 문장은 위 `statement_timeout` 안에 있고 느린 클라이언트가 받는 동안 열린 트랜잭션은 없습니다. 그래서 한 시점의 스냅샷은 아닙니다 — 페이지를 넘겨 받을 때처럼, 내보내는 동안 sink 가 이미 지나온 자리에 넣은 행은 빠집니다. 사용량 내보내기는 `summary`와 같은 집계를 행 제한 없이 한 문장으로 읽습니다(행이 묶음마다 하나라 작습니다). 묶는 값이 빈 요청의 줄은 `key`가 빈 칸이고, 합계 줄은 없습니다. `cost_<통화>`도 추정치이고, 그 통화의 금액이 없는 칸은 `0`이 아니라 빈 칸입니다.
- **실패의 모습**: 첫 조각은 응답을 시작하기 전에 읽으므로, DB 에 닿지 못하거나 쓸 수 없으면 `503 audit_database_unavailable`, 시간 초과면 `504 audit_query_timeout`, 잘못된 파라미터면 `/api/audit`와 같은 `400`·`422` — 모두 JSON 입니다. 응답이 시작된 뒤(200 이 이미 나간 뒤) 다음 조각에서 DB 가 실패하면 서버는 `lag_admin_export_ended_early`를 남기고 연결을 끊습니다. 파일이 온전한 듯 깔끔하게 끝내지 않으므로, **내려받기가 실패하거나 끝나지 않은 것이 그 실패의 신호**입니다. 기간의 한쪽 끝이 UTC 로 1년 이전·9999년 이후가 되면(파일 이름을 지을 수 없음) `400 period_out_of_range`입니다.
- **내보내기 상한**: 두 내보내기는 합쳐서 동시에 2개(`CSV_EXPORTS_MAX`)이고, 한 내보내기는 파일을 다 보낼 때까지 자리 하나를 잡습니다. 넘는 요청은 1초(`CSV_EXPORT_WAIT_SECONDS`) 기다린 뒤 `503 audit_reads_busy`입니다. 차트 조회의 자리와는 따로라 서로 막지 않습니다. UI 의 「CSV 내보내기」는 화면에 적용된 기간·필터·집계 기준(편집 중인 입력이 아님)으로 만든 일반 링크라 큰 파일도 브라우저가 디스크로 바로 받습니다 — 그래서 위 오류도 화면의 안내가 아니라 브라우저의 내려받기 실패로 보입니다.
- **키 마지막 사용**(`GET /api/keys`): 키마다 `last_used_at`(ISO 시각 또는 `null`)과 응답 전체의 `last_used_available`(참/거짓)을 줍니다. 값은 그 kid 의 `proxy_usage` **outcome** 중 가장 최근 `occurred_at`이며, `result = 'auth_failure'`는 세지 않습니다 — 거부된 요청의 kid 는 요청이 **주장한** 것이라(`routers/openai.py`), 세면 kid 를 아는 누구나 키를 쓴 것처럼 보이게 할 수 있습니다. lifecycle 이벤트도 사용이 아닙니다. 목록(필터 적용 후)에 있는 kid 만 한 문장으로 묻습니다(kid 마다 `(kid, occurred_at)` 색인을 최신부터 읽다 첫 일치에서 멈추는 LATERAL). 키 목록은 감사 DB 를 최대 2초(`LAST_USED_WAIT_SECONDS`) 기다립니다. 넘기면 조회를 취소하고(psycopg 가 서버에도 문장 취소를 보냄), 넘기거나 DB 에 닿지 못하거나 쓸 수 없으면 `200`에 `last_used_available: false`, 모든 `last_used_at: null`로 답하며 `lag_admin_last_used_unavailable`를 남깁니다 — 화면은 이때 「기록 없음」이 아니라 「읽지 못함」으로 보입니다. Redis 오류는 지금처럼 `503 redis_unavailable`입니다. 한계 둘: 감사 DB 적재 주기(분 단위)만큼 늦을 수 있고, 감사 DB 가 생기기 전에만 쓴 키는 「기록 없음」으로 보입니다.

### 관리 앱 환경 변수

모두 `LAG_ADMIN_` 접두사입니다(`admin_app/settings.py`). 필수 값이 없거나 쓸 수 없으면 기동을 거부하며, 거부 메시지는 변수 이름만 말하고 값은 말하지 않습니다.

| 변수 | 필수 | 기본값 | 설명 |
|---|---|---|---|
| `LAG_ADMIN_OPERATORS` | 필수 | — | 운영자 목록. `user:scrypt$N$r$p$salt$hash`를 `;` 또는 줄바꿈으로 구분합니다. `wmah-ops-console`·vault 관리 앱과 같은 형식입니다. 아래 「운영자 자격 발급」으로 만듭니다 |
| `LAG_ADMIN_SECRET_PEPPER` | 필수 | — | 게이트웨이의 `LAG_SECRET_PEPPER`와 **같은 값**. 관리 앱도 키를 발급하기 때문입니다 |
| `LAG_ADMIN_REDIS_URL` / `LAG_ADMIN_REDIS_CANDIDATES` | 둘 중 하나 | — | 게이트웨이와 같은 Redis 대상 |
| `LAG_ADMIN_REDIS_KEY_PREFIX` | 선택 | `lag` | 게이트웨이의 key prefix와 같아야 같은 레코드를 읽고 씁니다 |
| `LAG_ADMIN_DATABASE_URL` | 필수 | — | 감사 검색·사용량을 읽는 PostgreSQL(`lag_audit`) |
| `LAG_ADMIN_UI_DIST` | 필수 | — | `admin-ui` 빌드 디렉터리(`index.html`이 있어야 함) |
| `LAG_ADMIN_PORT` | 필수 | — | 루프백 포트. `Host` 허용 목록도 이 값으로 정해집니다 |
| `LAG_ADMIN_SESSION_TTL_SECONDS` | 선택 | `3600` | 세션 수명 |
| `LAG_ADMIN_LOCKOUT_THRESHOLD` | 선택 | `50` | 창 안의 로그인 실패 한도. 이 횟수째 실패로 잠기고, 다음 시도부터 `429 locked` |
| `LAG_ADMIN_LOCKOUT_WINDOW_SECONDS` | 선택 | `900` | 잠금 창. 첫 실패에 고정되며, 잠긴 시도는 세지 않고, 성공해도 카운터를 지우지 않습니다 |
| `LAG_ADMIN_HASH_SLOTS` | 선택 | `2` | 동시 scrypt 실행 수. 게이트웨이의 `LAG_CONSOLE_HASH_SLOTS`와 별개라 호스트 상한은 둘의 합입니다 |

### 관리 앱 운영

- **운영자 자격 발급**: `uv run --extra admin wmah-lag-admin-credential <운영자>`. stdout에 `LAG_ADMIN_OPERATORS` 항목 한 줄(vault 시크릿에 넣습니다), stderr에 생성된 비밀번호를 한 번 출력합니다. 비밀번호는 **생성값만** 씁니다 — 운영자 이름을 아는 사람은 누구나 그 이름에 잠금을 걸 수 있으므로, 추측에 대한 실제 방어선은 비밀번호입니다.
- **운영자 이름은 비밀이 아닙니다.** 감사 원장에 `actor.id`로 기록되어 원장을 읽는 사람에게 보입니다.
- **운영자 제거·비밀번호 교체 = 목록 수정 + 재기동.** 목록은 기동 때 한 번만 읽습니다. 세션은 열 때의 자격 항목 digest(`auth_epoch`)를 기록하므로, 재기동 뒤 제거·교체된 항목으로 연 세션은 다음 요청에서 `401`로 끝나고 세션 레코드도 지워집니다(`admin_app/app.py` `_check_session`).
- **잠금 복구**: 운영자별 잠금에는 해제 버튼이 없습니다. 창이 끝나기를 기다리는 동안에도 bearer `/admin/*`로 업무를 계속할 수 있습니다.
- **공개 포트의 로그인 속도 제한**(`wmah-infra#352`): ingress nginx가 공개 포트(`:28006`)의 로그인(`/auth/login`)을 초당 1건 · burst 5로만 넘기고, 나머지는 앱의 busy와 같은 `503` · `{"error":"busy", …}`로 직접 거부하고 `Retry-After: 1`을 붙입니다(앱 자신의 busy에는 `Retry-After`가 없습니다). 그래서 UI는 앱이 거부할 때와 똑같이 「요청이 많습니다」를 띄웁니다. 로그인 밖의 경로(UI · `/api/*`)는 제한하지 않습니다.
  - **얻는 것은 해시 슬롯과 호스트 CPU입니다.** 슬롯(`LAG_ADMIN_HASH_SLOTS`)이 하나 넘게 차지 않으므로, 로그인한 운영자의 콘솔 계정 생성·리셋(같은 슬롯에서 임시 비밀번호를 해시)이 홍수 때문에 `busy`가 되지 않습니다.
  - **대가는 공개 포트 자체입니다.** 앞단 SNAT 때문에 제한의 버킷이 모두에게 하나라, 누가 로그인을 쉬지 않고 보내면 공개 포트로는 사실상 들어가지 못합니다(실측 120번 중 4번, 제한이 없을 때 120번 중 23번). 관리 앱에는 정해 둔 터널 경로가 없으므로(nginx가 유일한 입구 — 위 「위치」) 그동안 업무는 bearer `/admin/*`로 합니다 — 이 제한은 그쪽을 건드리지 않습니다. 잠기는 것은 없고, 보내기를 멈추면 1초에 1건씩 풀립니다.
  - **운영자별 잠금은 막지 못하고 늦출 뿐입니다.** 8연결이 한 이름으로 틀린 로그인을 보내면 제한 없이 1.2~1.3초, 제한 아래 55초 만에 그 이름이 잠겼습니다. 수치와 측정 조건은 `wmah-infra` `docs/operations/lag-admin-deploy.md` §6-1에 있습니다.
- **오프보딩 뒤에는 대상 owner의 활성 키가 0개인지 확인하세요.** 오프보딩은 활성 키 폐기 → 계정 삭제 → 그 사이에 생긴 키 폐기 순서입니다. 계정이 삭제되면 본인의 콘솔 발급은 진행 중이던 것도 `401`로 끝나고, 그때까지 발급되거나 재발급된 키는 새 키가 더 보이지 않을 때까지 폐기합니다. 그러나 이 마지막 확인 뒤에 **다른 운영자나 bearer**가 그 owner 앞으로 새로 발급한 키는 살아 있습니다 — 관리자 발급에는 콘솔 계정이 필요 없기 때문입니다. 화면도 오프보딩 결과에서 이 확인을 안내합니다.
- **Redis failover**: 게이트웨이와 같이 master를 스스로 찾고, `ReadOnly`·연결 오류가 나면 재판별합니다([Redis failover](client-guide.md#redis-failover-시-클라이언트-동작)). 요청마다 `ROLE`을 확인하지는 않습니다. 그래서 **조회는 재판별을 일으키지 않습니다** — 강등된 노드도 읽기에는 응답하므로 목록은 복제 지연·재동기 창만큼 낡을 수 있습니다. 쓰기는 `ReadOnly`로 실패해 `503 redis_unavailable`을 내면서 재판별하므로, 다시 시도하면 새 master로 갑니다. 낡은 정도가 그 창에 묶인다는 판단은 강등된 노드가 새 master를 복제한다는 데 기대고 있습니다.

## Admin audit 한계

- **lifecycle 이벤트의 audit append가 실패하면 요청은 성공하고 그 이벤트는 유실됩니다**(`#1`이 그 반대를 결함으로 판정). 유실은 프로세스 내에서 세어지고, 다음으로 성공한 append 직후 `ledger_gap` 행으로 원장에 신고됩니다 — **재시도는 하지 않습니다**. 정책 전문과 남는 구멍(복구 전 프로세스 사망)은 [stream 계약](operations/usage-stream-contract.md)의 「append 실패 시 무슨 일이 벌어지는가」 절에 있습니다. `/v1/*`의 proxy usage 이벤트는 이 정책 밖이라, append가 실패하면 그 요청이 실패합니다. 모델 표의 변경(`model_lifecycle`)도 예외입니다 — 변경과 이벤트를 한 트랜잭션으로 저장하므로 둘 다 남거나 둘 다 남지 않습니다.
- **콘솔 계정 수명주기**(`console_lifecycle`)도 `/admin/*`로 수행하면 actor가 같은 공유 bootstrap admin principal입니다 — 그 경로로는 「누가 이 계정을 지웠는가」가 "어떤 bootstrap admin이" 수준까지만 답합니다. 관리 앱으로 수행하면 운영자 이름까지 답합니다(아래).
- **`/admin/*` 경로**의 admin lifecycle event actor는 공유 bootstrap admin principal(`bootstrap_admin_bearer` / `bootstrap_admin`)만 기록합니다. 따라서 그 경로의 운영 추적성은 "어떤 secret이 언제 어떤 bootstrap admin 행위로 발급/폐기/재발급됐는가" 수준까지 보장합니다.
- **개발자 셀프서비스 콘솔 경로**는 다릅니다. 콘솔에서 발급/폐기한 key의 lifecycle event actor는 `console_user` + 실제 username을 기록하므로, 그 경로에 한해 **사람 단위 추적**이 성립합니다. `AuditActor.kind`는 `bootstrap_admin_bearer` | `console_user` | `admin_ui`(관리 앱 운영자 — #62) | `gateway_start`(시작할 때 `LAG_MODELS`로 모델 표를 채운 게이트웨이 자신 — #127)이며 기본값은 그대로라 기존 `/admin/*` 기록은 바뀌지 않습니다.
- **[관리 앱](#관리-앱) 경로**도 사람 단위입니다. 키 발급·재발급·폐기, 콘솔 계정 생성·리셋·삭제·오프보딩, 모델 표의 변경 모두 actor `{"kind": "admin_ui", "id": <운영자 이름>}`과 관리 앱 자신의 route(`/api/...`)를 기록합니다.
- 따라서 `/admin/usage`는 네 종류의 actor가 섞인 피드입니다. `actor.kind`로 구분하세요.
- `/admin/*` 경로의 사람 단위 관리자 식별, stronger actor attribution, SSO/OAuth/RBAC는 여전히 후속 보안 작업입니다.
- usage stream은 `wmah-data`의 sink가 커밋 후 7일 마진 `XTRIM`으로 캡합니다([stream 계약](operations/usage-stream-contract.md)). `/admin/usage`는 stream에 남은 entry만 읽으므로(#4) 조회 창도 최근 retention 창(기본 7일)으로 물리적으로 줄어들며, 그 이전 이력은 PG `lag_audit.usage_events`에 있으며 [관리 앱](#관리-앱)의 감사 검색이나 Grafana로 조회합니다.
