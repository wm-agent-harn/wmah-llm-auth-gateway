# LLM Auth Gateway MVP

팀 내부용 LLM Auth Gateway(LAG)는 Provider 원본 secret을 gateway 런타임에만 두고,
개발자/애플리케이션에는 owner/team 범위의 gateway-issued secret만 발급합니다. MVP는
OpenAI 호환 `POST /v1/chat/completions` / `POST /v1/responses` 비스트리밍 프록시, 약 30일 TTL을 갖는 Redis 기반
gateway key lifecycle 기록, 그리고 `/admin/usage` 단일 운영 조회면을 검증합니다. Runtime-vault는
별도 shared component인 [`wmah-key-vault`](https://github.com/wm-agent-harn/wmah-key-vault)가 external bootstrap only로 담당하며,
LAG 프로세스는 계속 env-only consumer로 유지합니다.

## 실행 환경 변수

| 변수 | 목적 |
|---|---|
| `LAG_PROVIDER_BASE_URL` | OpenAI 호환 Provider base URL |
| `LAG_PROVIDER_API_KEY` | Provider 원본 secret. 클라이언트 예시에 넣지 않습니다. |
| `LAG_REDIS_URL` | 내부 Redis URL(단일 노드/개발용; `LAG_REDIS_CANDIDATES` 미주입 시 fallback) |
| `LAG_REDIS_CANDIDATES` | HA용 Redis 후보 URL 목록(공백 구분). 앱이 ROLE로 master를 판별해 접속하고 failover 시 재판별합니다. 설정 시 `LAG_REDIS_URL`보다 우선 |
| `LAG_SECRET_PEPPER` | gateway secret verifier용 HMAC pepper |
| `LAG_ADMIN_TOKEN` | bootstrap admin bearer token |
| `LAG_UPSTREAM_TIMEOUT_SECONDS` | upstream 요청 timeout 초 |

설정은 환경 변수에서만 로드합니다. `.env`, `*.key`, `id_rsa`, `credentials.json` 파일은
사용하지 않습니다.

`LAG_PROVIDER_BASE_URL`은 OpenAI 호환 v1 surface의 base를 가리키면 됩니다. 예를 들어
Azure OpenAI의 v1 surface를 upstream으로 쓰려면 placeholder 리소스명 기준으로
`LAG_PROVIDER_BASE_URL=https://{resource}.openai.azure.com/openai` 형태로 설정합니다.
같은 base가 `/v1/chat/completions`와 `/v1/responses`를 모두 서빙하며, deployment 선택은
요청 body의 `model` 필드(값 = Azure deployment 이름)로 이루어집니다.

자세한 secret 경계, 로컬 E2E 주입 절차, 운영 secret store 기준은
[`docs/operations/secret-boundary-and-e2e.md`](docs/operations/secret-boundary-and-e2e.md)에
문서화되어 있습니다.

## Shared runtime-vault boundary

- Phase 1 runtime-vault owner는 [`wmah-key-vault`](https://github.com/wm-agent-harn/wmah-key-vault) shared component입니다.
- `wm-secret` / `wm-secret-run`은 그 shared component가 제공하며, LAG가 제공하지 않습니다.
- LAG는 `/runtime-vault/*` route family, runtime-vault UI, runtime-vault auth surface, startup bootstrap을 호스팅하지 않습니다.
- gateway deployment가 runtime-vault-managed secret을 쓰더라도, secret 주입은 `wm-secret-run -- <gateway command>` 형태의 external bootstrap으로만 일어납니다.


## API 요약

| API | 인증 | 설명 |
|---|---|---|
| `POST /admin/secrets` | `Authorization: Bearer <admin-token>` | `owner`, `team` 필수와 `project`, `label` 선택 필드로 gateway secret을 발급합니다. raw secret은 이 응답에서 한 번만 반환됩니다. |
| `POST /admin/secrets/{kid}/reissue` | admin bearer | 명시적 재발급입니다. 기존 key를 atomically **supersede** 하고 새 raw secret을 한 번만 반환합니다. |
| `GET /admin/secrets` | admin bearer | secret metadata 조회. raw secret/verifier hash는 반환하지 않고 lifecycle metadata를 유지합니다. |
| `POST /admin/secrets/{kid}/revoke` | admin bearer | 해당 `kid`만 폐기합니다. |
| `GET /admin/usage` | admin bearer | proxy usage와 admin lifecycle audit를 함께 읽는 단일 운영 조회면입니다. 각 row는 `event_kind` discriminator를 가지며 `limit`, `event_kind`, `action`, `kid`, `owner`, `team`, `project` exact-match AND filter를 지원합니다. usage stream이 7일 마진으로 트림되므로 **최근 retention 창(기본 7일) 실시간 조회면**이며, 전체 이력은 PG `lag_audit`/Grafana가 담당합니다([stream 계약](docs/operations/usage-stream-contract.md)). |
| `POST /v1/chat/completions` | `Authorization: Bearer <gateway-issued-secret>` | OpenAI 호환 비스트리밍 chat completions 프록시입니다. Provider 선택을 넓히지 않고 단일 upstream 계약만 검증합니다. |
| `POST /v1/responses` | `Authorization: Bearer <gateway-issued-secret>` | OpenAI 호환 비스트리밍 Responses API 프록시입니다. chat completions와 동일한 인증/감사/오류 계약을 따르며, usage 이벤트는 `action=responses`로 기록됩니다. |

- `POST /admin/secrets` payload는 `owner`, `team` 필수와 `project`, `label` 선택 필드만 사용합니다.
- 기본 no-overlap 범위는 `(owner, team, project)`입니다. 동일 scope의 활성 key가 이미 있으면 revoke, expiry, explicit reissue 전까지 중복 발급하지 않습니다.
- Secret metadata에는 `status`, `created_at`, `expires_at`, `revoked_at`, `superseded_at`, `supersedes_kid`, `superseded_by_kid`가 포함되어 lifecycle 상태가 durable admin 기록으로 남습니다.
- Admin lifecycle audit의 `actor`는 이번 wave에서 공유 bootstrap admin principal(`bootstrap_admin_bearer` / `bootstrap_admin`)만 기록합니다. 사람 단위 관리자 식별은 후속 보안 과제입니다.
- `/admin/usage` admin lifecycle event는 issue / revoke / supersede 행위를 같은 피드에서 노출하고, reissue는 old key의 supersede event와 new key의 issue event를 한 correlation으로 남깁니다.
## 보안 경계

- Provider 원본 secret은 gateway가 Provider로 outbound 요청을 만들 때만 사용합니다.
- Gateway secret은 `kid`와 고엔트로피 secret으로 구성되고, Redis에는 `HMAC-SHA256(LAG_SECRET_PEPPER, raw_secret)` verifier만 저장합니다.
- **로그 리댁션 계약**: 시작 시점에 값이 존재하는 secret(`LAG_PROVIDER_API_KEY` / `LAG_SECRET_PEPPER` / `LAG_ADMIN_TOKEN`)은 `configure_logging(secrets=[...])` 목록으로 가려집니다. 요청마다 새로 생성되는 값(콘솔 session id, 임시 비밀번호)은 그 목록에 넣을 수 없으므로 구조적 prefix(`lag_cs_`, `lag_tp_`)를 달고 `logging.py`의 패턴 규칙으로 가려집니다 — `lag_sk_`와 같은 방식입니다. **이 값들이 `secrets=[...]`에 없는 것은 의도된 설계입니다.**
- `RedactionFilter`는 `record.msg`와 `record.args`만 치환합니다. `extra={...}`로 넘긴 값은 `LogRecord` 속성이 되어 **가려지지 않으므로**, session id·비밀번호·raw secret을 `extra=`에 넣으면 안 됩니다.

### 콘솔 비밀번호 정책 (ASVS 5.0 §6.2.4)

`POST /console/password`의 `new_password`는 최소 길이(12자) 외에 **레포에 동봉된 흔한 비밀번호 목록**과도 대조되고, 걸리면 `422 {"error": "password_too_common"}`으로 거부됩니다. 사용자는 거부 사유를 받지만 **어느 목록의 몇 위였는지, 아래 세 검사 중 무엇이 걸렸는지는 응답에 남지 않습니다.** `POST /console/login`은 이 목록을 조회하지 않습니다 — 로그인에 적용하면 이 통제 이전부터 쓰던 비밀번호를 가진 계정이 잠기고, 응답이 목록 멤버십 oracle이 됩니다.

**§6.2.4를 문자 그대로 구현하면 아무것도 걸러지지 않습니다.** 조항은 "top 3000 passwords **which match the application's password policy, e.g. minimum length**"를 요구하는데, 동봉 목록의 원본(99,840행) 상위 3000개 중 12자 이상은 **0개**이고 전체를 뒤져도 1,212행뿐입니다(대소문자 변형을 합치면 **1,197개**). 길이로 거른 top-3000 목록은 길이 규칙이 이미 거부하는 것만 담게 되므로, 조항의 문구는 만족하면서 취지는 하나도 만족하지 못합니다.

12자 최소 길이를 실제로 위협하는 건 흔한 비밀번호를 **길이만 채워 늘린** 형태(`password1234`, `qwerty123456`, `p@ssw0rd1234`, `passwordpassword`)입니다. 그래서 목록은 세 방향으로 조회됩니다 — 전부 오프라인, 전부 같은 파일:

| 검사 | 대조 대상 | 목록에서 쓰이는 축 |
|---|---|---|
| 직접 대조 | NFKC + casefold한 입력 그대로 | 정책 부합(12자 이상) 항목 **1,197개** |
| 축약형 대조 | 꾸밈(뒤쪽 숫자, 둘러싼 기호, leet 치환)을 벗긴 형태 | top-3000 축 **2,970개** |
| 반복 단위 대조 | 입력 전체가 한 단위의 반복일 때 그 단위 | 축약형 길이 하한(4자)의 예외 |

효과는 측정해서 고정해 뒀습니다(`tests/unit/test_common_passwords.py`): 12자 이상 약한 비밀번호 32개 코퍼스에서 직접 대조만으로는 **14개**, 세 검사를 다 쓰면 **32개** 전부가 거부되고, 강한 비밀번호 18개(한글·일본어·그리스어·passphrase 포함)는 **0개**만 거부됩니다.

ASVS §6.2.5(역시 L1)가 문자 종류 강제를 금지하므로 위 검사 중 어느 것도 대문자·숫자·특수문자 유무를 보지 않습니다.

**한계 — 알고 남긴 것:**

| 한계 | 내용 |
|---|---|
| base word가 top-3000 밖이면 못 잡음 | `company2024!`는 통과합니다. 축약형이 `company`가 되지만 그 단어가 목록에 없습니다 |
| 키보드 워크 자체를 인식하지 않음 | `1qaz2wsx3edc`, `qwertyuiop123`은 목록에 있어서 걸리지, 패턴으로 걸리는 게 아닙니다 |
| ASVS §6.2.12(breached set, L2)는 미충족 | 외부 네트워크 호출을 늘리지 않기로 한 결정(이슈 #39)의 결과입니다. 이 게이트웨이가 외부와 말하는 유일한 이유는 provider proxy이며 비밀번호 검사는 거기 해당하지 않습니다 |
| 목록은 스냅샷 | 2026-08-20에 뜬 것이고 자동 갱신되지 않습니다. 갱신은 `src/llm_auth_gateway/data/common_passwords.NOTICE.md`의 재현 절차를 손으로 다시 돌리는 작업입니다 |

목록의 출처·라이선스(SecLists, MIT)·선정 규칙·재현 명령은 데이터 파일 옆의 [`common_passwords.NOTICE.md`](src/llm_auth_gateway/data/common_passwords.NOTICE.md)에 있습니다. 게이트웨이 런타임은 이 목록을 네트워크에서 가져오지 않습니다 — `tests/security/test_password_check_is_offline.py`가 새 인터프리터에서 임포트해 네트워크 모듈이 하나도 적재되지 않는지 확인합니다.

### 개발자 콘솔의 의도적 트레이드오프

MVP에서 아래 세 가지는 **알고 받아들인 잔여 위험**입니다. 누락이 아니므로, 고치려면 먼저 이 절을 갱신하세요.

| 항목 | 결정 | 근거 |
|---|---|---|
| **CSRF 토큰 없음** | `SameSite=Strict` 쿠키 + 상태변경은 POST + `Content-Type: application/json` 강제로 갈음 | JSON 강제는 단순 폼 전송으로는 만족시킬 수 없고, 교차 사이트 요청은 preflight를 유발하는데 이 앱에는 CORS 미들웨어가 없어 응답하지 않습니다. 후속 하드닝 대상 |
| **로그인 가용성 저하 가능** | scrypt 동시 실행을 `console_hash_slots`(기본 4)로 제한, 소진 시 `503 console_busy` | 대안은 anyio 기본 40스레드가 동시에 해싱하는 것(≈1.25 GiB + CPU 포화)인데, 그러면 게이트웨이의 **본업인 프록시**가 무너집니다. 공유 VM에 상위 rate limiter가 없어 앱 계층에서 홍수 상황의 로그인 가용성은 방어 대상이 아닙니다 |
| **per-IP 락아웃 미성립** | 카운터 키 모양은 유지하되 그 성질을 **주장하지 않음** | 이 배포는 ssh 터널로 외부에 노출되고 sshd가 uvicorn으로 자기 쪽에서 접속하므로 `request.client.host`가 모든 클라이언트에 대해 동일합니다. 결과적으로 1차 카운터는 per-username으로 동작하며, 추측 가능한 username은 window 동안 잠길 수 있습니다. 신뢰할 수 있는 forwarded 헤더를 세우는 프록시를 앞에 두면 해소됩니다 |

`X-Forwarded-For`는 **의도적으로 신뢰하지 않습니다**. uvicorn이 리버스 프록시 없이 TLS를 직접 종단하므로 그 헤더는 공격자가 자유롭게 설정할 수 있고, 신뢰하면 카운터 버킷을 무한히 새로 만들 수 있어 락아웃이 무력화됩니다.
- Gateway key lifecycle authority는 durable Redis metadata입니다. 기본 TTL은 약 30일이며, issue/reissue/revoke 이후 상태가 admin metadata에 그대로 남아야 합니다.
- Redis는 MVP의 내부 vault-like registry입니다. 운영에서는 private network, ACL/TLS, backup/dump 접근통제가 필요합니다.
- Shared runtime-vault Phase 1은 [`wmah-key-vault`](https://github.com/wm-agent-harn/wmah-key-vault)가 담당하는 external bootstrap utility입니다. 같은 Redis deployment를 쓰더라도 `runtime_vault` namespace와 별도 ACL user를 사용하며, LAG는 그 API/UI/auth surface를 호스팅하지 않습니다.
- MVP 비범위: SSO/OAuth/RBAC, content filtering, KMS/Vault/HA, streaming(chat completions·Responses SSE 모두), stored-response 조회/삭제 표면(`GET`/`DELETE /v1/responses/{response_id}`), 자동 retry, multi-provider platform, admin web UI/dashboard, in-app sentinel logic.
- 위 목록의 `admin web UI/dashboard`는 **관리자용** 화면을 가리키며 여전히 비범위입니다 — `/admin/*`는 계속 `curl` + `LAG_ADMIN_TOKEN` 전용입니다. **개발자 셀프서비스 콘솔**(`/console`)은 별개이며 범위 안입니다: 개발자가 자기 계정으로 로그인해 **자기 키만** 발급·폐기하는 화면이고, 관리자 기능은 노출하지 않습니다.
- `/v1/responses` 요청 body는 검사/변형 없이 passthrough합니다. Responses API의 provider 측 저장(`store`, 기본 true)은 호출자 책임입니다.
- 외부 Provider 자격 증명 없이 AC-7 완료를 주장하지 않습니다. Provider E2E blocker는 완료 보고와 별개로 유지합니다.

## 테스트 매트릭스

| Gate | 명령 |
|---|---|
| Static/import | `uv run python -m compileall src tests` |
| Unit | `uv run pytest tests/unit -q` |
| Redis integration | `uv run pytest tests/integration -q` |
| Security | `uv run pytest tests/security -q` |
| Provider E2E | `uv run pytest tests/e2e -q` |

Redis 통합 테스트는 실제 Redis가 필요합니다. `LAG_TEST_REDIS_URL` 또는 `LAG_REDIS_URL`이
없으면 Testcontainers가 Docker로 Redis 컨테이너를 시작합니다.

실제 OpenAI 호환 Provider credential이 없으면 Provider E2E(AC-7)는 **BLOCKED**입니다.
BLOCKED는 PASSED가 아니며, 이 README는 streaming, multi-provider, UI/dashboard,
in-app sentinel logic, AC-7 완료를 범위 안이라고 주장하지 않습니다.

## Admin audit 한계

- **`/admin/*` 경로**의 admin lifecycle event actor는 공유 bootstrap admin principal(`bootstrap_admin_bearer` / `bootstrap_admin`)만 기록합니다. 따라서 그 경로의 운영 추적성은 "어떤 secret이 언제 어떤 bootstrap admin 행위로 발급/폐기/재발급됐는가" 수준까지 보장합니다.
- **개발자 셀프서비스 콘솔 경로**는 다릅니다. 콘솔에서 발급/폐기한 key의 lifecycle event actor는 `console_user` + 실제 username을 기록하므로, 그 경로에 한해 **사람 단위 추적**이 성립합니다. `AuditActor.kind`는 `bootstrap_admin_bearer` | `console_user`이며 두 기본값은 그대로라 기존 `/admin/*` 기록은 바뀌지 않습니다.
- 따라서 `/admin/usage`는 두 종류의 actor가 섞인 피드입니다. `actor.kind`로 구분하세요.
- `/admin/*` 경로의 사람 단위 관리자 식별, stronger actor attribution, SSO/OAuth/RBAC는 여전히 후속 보안 작업입니다.
- usage stream은 `wmah-data`의 sink가 커밋 후 7일 마진 `XTRIM`으로 캡합니다([stream 계약](docs/operations/usage-stream-contract.md)). `/admin/usage`는 stream 전체 스캔 구현이므로(#4) 조회 창도 최근 retention 창(기본 7일)으로 물리적으로 줄어들며, 그 이전 이력은 PG `lag_audit.usage_events`/Grafana에서 조회합니다.

## 운영 및 협업 문서

| 문서 | 설명 |
|---|---|
| [`docs/operations/secret-boundary-and-e2e.md`](docs/operations/secret-boundary-and-e2e.md) | Provider secret, gateway-issued secret, Redis registry, external runtime-vault bootstrap 경계 |
| [`docs/operations/usage-stream-contract.md`](docs/operations/usage-stream-contract.md) | usage 이벤트 Redis Stream 포맷 계약 — 필드 25종 전수, alias·직렬화 규칙, 호환성 등급, retention/trim 소유권(wmah-data sink) |
| [`wmah-key-vault`](https://github.com/wm-agent-harn/wmah-key-vault) | shared runtime-vault owner와 `wm-secret` / `wm-secret-run` bootstrap 경계 |
| [`CONTRIBUTING.md`](CONTRIBUTING.md) | 이 저장소의 공통 이슈/브랜치/PR 규칙 |
