# LLM Auth Gateway MVP

팀 내부용 LLM Auth Gateway(LAG)는 Provider 원본 secret을 gateway 런타임에만 두고,
개발자/애플리케이션에는 owner/team 범위의 gateway-issued secret만 발급합니다. MVP는
OpenAI 호환 `POST /v1/chat/completions` / `POST /v1/responses` 비스트리밍 프록시, 기본 30일 TTL(관리자 발급은 1~365일)을 갖는 Redis 기반
gateway key lifecycle 기록, 그리고 `/admin/usage` 운영 조회면을 검증합니다. OpenAI 호환 서비스와 Claude API를 몇 곳이든
연결할 수 있고, 호출자에게 제공할 모델은 운영자가 재시작 없이 더합니다([모델 관리](#모델-관리)). 호출자는 Claude 모델도 같은
`/v1/chat/completions`로 부릅니다([Claude 모델을 부를 때](#claude-모델을-부를-때)). 개발자가 자기 key를 발급·폐기하는
콘솔(`/console`)과, 별도 프로세스인 관리자용 웹 화면([관리 앱](#관리-앱))도 이 저장소에 있습니다. Runtime-vault는
별도 shared component인 [`wmah-key-vault`](https://github.com/wm-agent-harn/wmah-key-vault)가 external bootstrap only로 담당하며,
LAG 프로세스는 계속 env-only consumer로 유지합니다.

## 실행 방법

```bash
uv sync
uv run python main.py
```

`main.py`는 uvicorn으로 `llm_auth_gateway.app:create_app`을 factory로 기동합니다. 설정은
환경 변수에서만 읽으므로(`.env` 미지원), 아래 **최소 필수 세트**가 없으면 기동 시점에 검증 오류로
실패합니다. 값은 모두 placeholder입니다.

```bash
export LAG_PROVIDERS__AZURE__BASE_URL="https://{resource}.openai.azure.com/openai/v1"
export LAG_PROVIDERS__AZURE__API_KEY="<provider-api-key>"
export LAG_SECRET_PEPPER="<16자 이상 랜덤 문자열>"
export LAG_ADMIN_TOKEN="<16자 이상 랜덤 문자열>"
export LAG_CONSOLE_ALLOWED_ORIGINS="https://<콘솔이 열리는 호스트>:<포트>"
export LAG_UPSTREAM_TIMEOUT_SECONDS=30
export LAG_REDIS_URL="redis://:<password>@127.0.0.1:6379/0"   # 또는 LAG_REDIS_CANDIDATES
uv run python main.py
```

처음 시작한 게이트웨이에는 제공할 모델이 없어서 모든 요청을 `404 model_not_found`로 거절합니다. 다른 셸에서 첫
모델을 더하면 재시작 없이 바로 쓸 수 있습니다. `demo-small`은 호출자가 쓸 이름으로, 지어낸 예입니다.

```bash
curl -sS http://127.0.0.1:8000/admin/models \
  -H "Authorization: Bearer <admin-token>" \
  -d '{"name": "demo-small", "provider": "azure", "provider_model": "<deployment-name>"}'
```

운영 배포에서는 이 값들을 셸 export가 아니라 `wmah-secret-run -- <gateway command>` external
bootstrap으로 주입합니다(아래 *Shared runtime-vault boundary*). 나머지 선택 변수와 기본값은
다음 표에 있습니다.

## 실행 환경 변수

`src/llm_auth_gateway/config.py`의 `Settings`가 읽는 변수 전부입니다. 기본값이 `—`인 항목은
pydantic이 기본값을 제공하지 않으므로 미설정 시 기동이 실패합니다.

| 변수 | 필수 | 기본값 | 목적 |
|---|---|---|---|
| `LAG_PROVIDERS__<NAME>__BASE_URL` | 하나 이상 | — | Provider 한 곳의 base URL. **LAG가 여기에 `/v1/...` 라우트를 직접 덧붙입니다**([Provider 연결](#provider-연결)) |
| `LAG_PROVIDERS__<NAME>__API_KEY` | 위와 한 쌍 | — | 그 Provider의 원본 secret. 공백, `"`, `\` 없는 ASCII 16자 이상. 클라이언트 예시에 넣지 않습니다. Azure OpenAI upstream이면 **Azure API key**입니다 |
| `LAG_PROVIDERS__<NAME>__KIND` | 선택 | `openai-compatible` | 그 Provider의 API 종류. Claude API면 `anthropic`이고, 그 밖의 값이면 기동이 실패합니다 |
| `LAG_REDIS_URL` | 조건부 | (빈 값) | 내부 Redis URL(단일 노드/개발용; `LAG_REDIS_CANDIDATES` 미주입 시 fallback) |
| `LAG_REDIS_CANDIDATES` | 조건부 | (빈 값) | HA용 Redis 후보 URL 목록(공백 구분). 앱이 ROLE로 master를 판별해 접속하고 failover 시 재판별합니다. 설정 시 `LAG_REDIS_URL`보다 우선 |
| `LAG_SECRET_PEPPER` | 필수 | — | gateway secret verifier용 HMAC pepper. 16자 이상 |
| `LAG_ADMIN_TOKEN` | 필수 | — | bootstrap admin bearer token. 16자 이상 |
| `LAG_UPSTREAM_TIMEOUT_SECONDS` | 필수 | — | upstream이 답할 때까지 기다리는 시간(초). 연결만은 단계마다(TCP, TLS) 5초까지 기다립니다. **기본값이 없습니다** — 미설정 시 기동 실패입니다 |
| `LAG_CONSOLE_ALLOWED_ORIGINS` | 필수 | — | 개발자 콘솔이 서비스되는 origin 목록(공백 구분, `scheme://host[:port]`). **기본값이 없습니다** — 콘솔의 상태 변경 요청은 `Origin`이 이 목록과 정확히 일치할 때만 통과하고, 헤더가 없으면 거절합니다. 포트까지 비교하는 것이 핵심입니다: 세션 쿠키의 `SameSite=Strict`는 scheme + registrable domain 범위라 **포트를 구분하지 않아**, 같은 호스트의 다른 포트에 뜬 형제 앱이 콘솔과 same-site이고 그쪽 요청에 콘솔 쿠키가 실려 나갑니다 |
| `LAG_REDIS_KEY_PREFIX` | 선택 | `lag` | 이 배포가 쓰는 모든 Redis 키의 namespace prefix. 공백과 `:`를 포함할 수 없습니다 |
| `LAG_CONSOLE_HASH_SLOTS` | 선택 | `4` | 동시에 실행 가능한 scrypt 해시 수 상한. 초과 요청은 대기 없이 `503 console_busy`입니다 — 동시성 한계는 아래 *의도적 트레이드오프* 표를 보세요 |
| `LAG_CONSOLE_SESSION_TTL_SECONDS` | 선택 | `28800`(8시간) | 개발자 콘솔 세션 TTL |
| `LAG_CONSOLE_LOCKOUT_THRESHOLD` | 선택 | `5` | 1차 락아웃 카운터(`username` + IP 해시) 임계 실패 횟수. 로그인 성공 시 초기화됩니다 |
| `LAG_CONSOLE_LOCKOUT_GLOBAL_THRESHOLD` | 선택 | `50` | 2차 락아웃 카운터(`username` 단위) 임계 실패 횟수. 분산 시도에 예산을 새로 주지 않기 위해 **성공해도 초기화하지 않습니다** |
| `LAG_CONSOLE_LOCKOUT_WINDOW_SECONDS` | 선택 | `900`(15분) | 락아웃 window 길이. 첫 실패 시점에 고정되며(`EXPIRE ... NX`) 슬라이딩하지 않습니다 |
| `LAG_MODELS` | 선택 | (빈 값) | **이전 버전에서 옮길 때만** 씁니다. 모델 표가 비어 있고 Provider가 정확히 하나 연결되어 있으면, 시작할 때 이 이름들(공백 구분)로 표를 한 번 채웁니다. 이름 규칙에 어긋나는 것이 있으면 기동이 실패합니다. 채운 뒤에는 지우세요 — [Provider가 하나이던 버전에서 옮기기](#provider가-하나이던-버전에서-옮기기) |

Redis 대상은 **`LAG_REDIS_CANDIDATES`와 `LAG_REDIS_URL` 중 최소 하나**가 필요합니다. 둘 다
비어 있으면 설정 검증이 실패합니다. 게이트웨이는 시작할 때 Redis에 씁니다(연결된 Provider의 이름). 그래서
`LAG_REDIS_URL` 하나만 주었는데 그것이 읽기 전용 복제본이면 `ReadOnlyError`로 기동이 실패합니다.
**Redis 7.0 이상**이어야 합니다. 그보다 낮으면 호출은 되지만 콘솔의 [내 사용량](#콘솔의-내-사용량)이
답하지 못하고, 로그에 `lag_daily_usage_failed: KeyError`가 남습니다.

설정은 환경 변수에서만 로드합니다. `.env`, `*.key`, `id_rsa`, `credentials.json` 파일은
사용하지 않습니다.

### Provider 연결

Provider마다 변수 두 개를 둡니다. OpenAI 호환 서비스면 무엇이든, 몇 곳이든 됩니다. Claude API는 변수가 하나 더
있습니다([Claude API 연결](#claude-api-연결)). Provider를 더하거나 바꾸면 재시작해야 하고, 모델은 재시작 없이
더합니다([모델 관리](#모델-관리)).

```bash
export LAG_PROVIDERS__AZURE__BASE_URL="https://{resource}.openai.azure.com/openai/v1"
export LAG_PROVIDERS__AZURE__API_KEY="<provider-api-key>"
export LAG_PROVIDERS__MY_VLLM__BASE_URL="http://<vllm-host>:8000/v1"
export LAG_PROVIDERS__MY_VLLM__API_KEY="$(openssl rand -hex 16)"   # 인증이 없는 서버라 임의의 값
```

- **이름**: `<NAME>`을 소문자로 바꾼 것이 Provider의 이름입니다(`azure`, `my_vllm`). 영문자로 시작해 영문자·숫자·`_`만
  쓰고, `__`는 구분자라 넣을 수 없습니다. 모델 표가 이 이름으로 Provider를 가리키므로, 이름을 바꾸거나 Provider를
  빼면 그 모델들은 제공되지 않습니다(표에서 지워지지는 않습니다).
- **URL**: 절대 `http(s)` URL입니다. 어디까지 적는지는 아래 표에 있습니다.
- **key**: 공백, `"`, `\`가 없는 출력 가능한 ASCII 16자 이상입니다. 게이트웨이는 연결된 모든 Provider의 key를 모든
  Provider의 응답에서 글자 그대로 찾아 가립니다. 그래서 짧은 key는 멀쩡한 응답을 망가뜨립니다 — key가 `none`이면
  `{"level": "none"}`이 `{"level": "[REDACTED]"}`로 나갑니다. `"`와 `\`는 응답 속 JSON 문자열에서 모양이 바뀌어 가리지
  못하므로 받지 않습니다. 인증이 없는 서버에는 위처럼 임의의 긴 문자열을 넣습니다.
- 두 변수 중 하나가 없거나 규칙에 어긋나거나 Provider가 하나도 없으면 기동이 실패합니다. 오류는 어느 설정인지만
  말하고 값은 말하지 않습니다.
- **동시 호출**: Provider 하나에 한꺼번에 나가는 요청은 100건까지이고, 그보다 많으면 줄을 섭니다. 줄에서
  `LAG_UPSTREAM_TIMEOUT_SECONDS`가 지나면 `504 upstream_timeout`입니다.

**`BASE_URL`은 LAG가 `/v1/chat/completions`·`/v1/responses`(Claude API면 `/v1/messages`) 라우트를 직접 덧붙이는 base**입니다.
Azure OpenAI의 v1 surface를 upstream으로 쓰는 실배포는 placeholder 리소스명 기준으로
`https://{resource}.openai.azure.com/openai/v1` 형태를 씁니다.

`provider.py`의 `provider_url()`이 `/v1` 인지형 결합을 하므로(base가 이미 `/v1`로 끝나면 라우트의
`/v1` 접두를 떼고 붙입니다) 아래 네 형태가 모두 같은 최종 URL로 수렴합니다.

| `BASE_URL` | 최종 요청 URL(`/v1/chat/completions` 기준) |
|---|---|
| `https://{resource}.openai.azure.com/openai` | `https://{resource}.openai.azure.com/openai/v1/chat/completions` |
| `https://{resource}.openai.azure.com/openai/v1` | 〃 |
| `https://{resource}.openai.azure.com/openai/v1/` | 〃 |
| `https://api.openai.com/v1` | `https://api.openai.com/v1/chat/completions` |

> **이 값은 OpenAI SDK의 `base_url`과 같은 의미가 아닙니다.** Microsoft 공식 문서는 SDK용
> `base_url`을 `.../openai/v1`로 지정합니다 — "Pass the Azure OpenAI endpoint to `base_url` and
> append `/openai/v1` to the endpoint address"([API version lifecycle](https://learn.microsoft.com/azure/foundry/openai/api-version-lifecycle#code-changes)).
> LAG는 라우트를 스스로 조립하므로 `.../openai`도 받아들이지만, 같은 `.../openai`를 OpenAI SDK의
> `base_url`에 넣으면 `.../openai/chat/completions`가 되어 404입니다. 혼동을 없애려면 실배포와
> 같은 `.../openai/v1`을 쓰세요.

같은 base가 `/v1/chat/completions`와 `/v1/responses`를 모두 서빙하며, Azure는 요청 body의 `model`로
deployment를 고릅니다. LAG가 그 자리에 넣는 값은 모델 표의 `provider_model`이므로, 거기에는 모델 이름이 아니라
**Azure deployment 이름**을 적습니다. 이 저장소와 `wmah-infra` 런북은 placeholder 관례를 따르므로
실제 deployment 이름·리소스명을 문서에 적지 않습니다. Azure Portal / Microsoft Foundry 포털에서 해당 리소스의
**Deployments** 목록으로 확인하고, 이미 더한 모델의 것은 `GET /admin/models`에서 봅니다.

Azure OpenAI의 `API_KEY`는 **Azure API key**이며 Microsoft Entra ID
토큰이 아닙니다. LAG는 이 값을 `Authorization: Bearer <key>`로 보냅니다(`provider.py`의
`build_provider_headers`) — Azure v1 surface는 OpenAI SDK와 동일하게 API key를 Bearer로 받습니다.

**알려진 제약 — preview 전용 오퍼레이션은 도달 불가**: v1 GA 라우트는 `api-version` 없이
동작하지만, Azure의 preview 전용 오퍼레이션은 `?api-version=preview` 쿼리 파라미터를 요구합니다.
LAG에는 upstream 요청에 쿼리 파라미터를 붙이는 배선이 없어(`provider_url()`은 path만 조립합니다)
그 계열은 **원리적으로 도달할 수 없습니다**. 현재 MVP 범위(`/v1/chat/completions`, `/v1/responses`)에는
영향이 없습니다.

#### Claude API 연결

```bash
export LAG_PROVIDERS__ANTHROPIC__KIND="anthropic"
export LAG_PROVIDERS__ANTHROPIC__BASE_URL="https://api.anthropic.com"
export LAG_PROVIDERS__ANTHROPIC__API_KEY="<provider-api-key>"
```

- **`KIND`를 빠뜨리면 동작하는 것처럼 보입니다.** OpenAI 호환 서비스로 보고 부르는데, Claude API에도 시험용 호환 경로가 있어
  답이 오기 때문입니다. 그 답에는 대화를 이어 갈 추론이 없고, `reasoning_effort`와 캐시도 듣지 않습니다. 모델을 더한 뒤 그
  모델로 `POST /v1/responses`를 불러 `400 responses_unsupported`가 오면 맞게 연결된 것입니다.
- **key**: workspace 하나에 묶인 API key를 씁니다. 조직 범위의 key는 요청마다 workspace를 헤더로 적어야 하는데 게이트웨이는 그
  헤더를 보내지 않으므로, 모든 요청이 Provider의 400이 됩니다.
- **시간**: `LAG_UPSTREAM_TIMEOUT_SECONDS`를 600초보다 조금 짧게 잡습니다. 30초면 추론이 긴 답이 `504`로 끊깁니다. 요청에 최대
  출력이 없을 때의 상한인 21,333 토큰을 다 쓰는 데 600초쯤 걸리고(초당 약 35 토큰으로 본 값), OpenAI SDK도 기본으로 600초를
  기다립니다. 게이트웨이가 더 오래 기다리면 호출자가 먼저 포기하고 같은 요청을 다시 보냅니다. 게이트웨이 앞의 프록시는
  게이트웨이보다 길게 기다려야 합니다. 이 값은 모든 Provider에 적용됩니다.
  답을 기다리는 동안 중간 네트워크가 조용한 연결을 끊지 않도록 모든 Provider에 60초마다 TCP keep-alive를 보냅니다.
  `HTTPS_PROXY` 같은 프록시 변수가 있으면 보내지 않습니다.
- **모델**: [모델 표](#모델-관리)에 더할 때 `max_output_tokens`를 적습니다. 요청에 최대 출력이 없으면 이 값(21,333까지)을
  보냅니다. 이미지 입력은 받지 않으므로 `features`에 `vision`은 적지 않습니다.
- **되돌릴 때**: Claude를 모르는 이전 버전은 `KIND`가 있으면 기동하지 않습니다. 이 변수 셋을 먼저 지웁니다.

자세한 secret 경계, 로컬 E2E 주입 절차, 운영 secret store 기준은
[`docs/operations/secret-boundary-and-e2e.md`](docs/operations/secret-boundary-and-e2e.md)에
문서화되어 있습니다.

## Shared runtime-vault boundary

- Phase 1 runtime-vault owner는 [`wmah-key-vault`](https://github.com/wm-agent-harn/wmah-key-vault) shared component입니다.
- `wmah-secret` / `wmah-secret-run`은 그 shared component가 제공하며, LAG가 제공하지 않습니다.
- LAG는 `/runtime-vault/*` route family, runtime-vault UI, runtime-vault auth surface, startup bootstrap을 호스팅하지 않습니다.
- gateway deployment가 runtime-vault-managed secret을 쓰더라도, secret 주입은 `wmah-secret-run -- <gateway command>` 형태의 external bootstrap으로만 일어납니다.


## API 요약

| API | 인증 | 설명 |
|---|---|---|
| `POST /admin/secrets` | `Authorization: Bearer <admin-token>` | `owner`, `team` 필수와 `project`, `label`, `ttl_days` 선택 필드로 gateway secret을 발급합니다. raw secret은 이 응답에서 한 번만 반환됩니다. |
| `POST /admin/secrets/{kid}/reissue` | admin bearer | 명시적 재발급입니다. 기존 key를 atomically **supersede** 하고 새 raw secret을 한 번만 반환합니다. 선택 body `{"ttl_days": N}`으로 새 key의 기간을 정하며, 생략하면 기존 key의 기간을 물려받습니다. `{"keep_old_key": true}`이면 기존 key를 바로 막지 않고 최대 24시간 더 유지합니다(아래 「교체 유예」). 응답의 `replaced_key`는 기존 key의 metadata입니다. |
| `GET /admin/secrets` | admin bearer | secret metadata 조회. raw secret/verifier hash는 반환하지 않고 lifecycle metadata를 유지합니다. |
| `POST /admin/secrets/{kid}/revoke` | admin bearer | 해당 `kid`만 폐기합니다. |
| `GET /admin/usage` | admin bearer | proxy usage, admin lifecycle audit, 콘솔 계정 수명주기(`console_lifecycle`) audit, 모델 표의 변경(`model_lifecycle`), 그리고 원장 자신의 결손 신고(`ledger_gap`)를 함께 읽는 운영 조회면입니다. 각 row는 `event_kind` discriminator를 가지며 `limit`, `event_kind`, `action`, `kid`, `owner`, `team`, `project`, `correlation_id`([요청 번호](#x-request-id와-재시도)) exact-match AND filter를 지원합니다. 조건에 맞는 이벤트 가운데 **가장 최근 `limit`개**(기본 100, 최대 1000)를 **오래된 순**으로 돌려줍니다. usage stream이 7일 마진으로 트림되므로 **최근 retention 창(기본 7일) 실시간 조회면**이며, 전체 이력은 PG `lag_audit`([관리 앱](#관리-앱)의 감사 검색, Grafana)가 담당합니다([stream 계약](docs/operations/usage-stream-contract.md)). |
| `GET`·`POST /admin/models`, `POST /admin/models/edit`·`/stop`·`/resume`, `GET /admin/models/export`, `POST /admin/models/import` | admin bearer | 호출자에게 제공할 모델의 목록, 추가, 수정, 중지, 다시 제공, 내보내기, 가져오기입니다. [모델 관리](#모델-관리) 참조 |
| `POST /v1/chat/completions` | `Authorization: Bearer <gateway-issued-secret>` | OpenAI 호환 비스트리밍 chat completions 프록시입니다. 요청은 body의 `model`에 적힌 모델의 Provider 한 곳으로만 가고, 제공하지 않는 모델이면 어디에도 보내지 않고 `404 model_not_found`로 답합니다. OpenAI 호환 Provider에는 body를 그대로 보냅니다. 바꾸는 것은 `model`(그 Provider가 아는 이름으로)과, 대화에 Claude의 답이 있을 때 거기 붙은 게이트웨이의 `reasoning_details` 항목을 빼는 것뿐입니다. Claude 모델이면 요청과 답을 Claude API의 형식과 서로 바꿉니다([Claude 모델을 부를 때](#claude-모델을-부를-때)). Provider의 상태 코드와 body, 그리고 `retry-after`·`retry-after-ms` 헤더만 전달합니다. body의 문자열 값과 JSON 객체의 필드 이름에 게이트웨이 자신의 비밀값(연결된 모든 Provider의 key, admin token, pepper, `lag_sk_`·`lag_cs_`·`lag_tp_` 모양의 값)이 들어 있으면 그 부분만 `[REDACTED]`로 가리고, 나머지는 바꾸지 않습니다. 단, Provider의 401·402·403은 게이트웨이의 자격 증명, 결제, 접근이 거부된 것이므로 전달하지 않고 `502 upstream_auth_error`로 답합니다. |
| `POST /v1/responses` | `Authorization: Bearer <gateway-issued-secret>` | OpenAI 호환 비스트리밍 Responses API 프록시입니다. chat completions와 동일한 인증/감사/오류 계약을 따르며, usage 이벤트는 `action=responses`로 기록됩니다. Claude 모델은 이 경로로 부를 수 없습니다(`400 responses_unsupported`). |
| `GET /v1/models` | `Authorization: Bearer <gateway-issued-secret>` | 지금 제공하는 모델을 이름순으로, OpenAI list 형식으로 반환합니다. Provider의 목록을 프록시하지 않습니다. 인증 실패는 usage에 `action=models`로 기록되고 성공은 기록되지 않습니다. |
| `/v1/*` 공통 | — | 모든 응답에 `x-request-id` 헤더, 모든 오류가 OpenAI 형식 envelope(`message`·`type`·`param`·`code` + `correlation_id`)입니다. 등록되지 않은 `/v1/*` 경로도 같은 envelope의 `404 not_found`입니다. [클라이언트 빠른 시작](#클라이언트-빠른-시작) 참조 |
| `POST /admin/console/users` | admin bearer | 콘솔 계정을 만듭니다(`username`, `team` 필수). 임시 비밀번호(`temporary_password`)는 이 응답에서 한 번만 반환됩니다. |
| `GET /admin/console/users`, `GET /admin/console/users/{username}` | admin bearer | 콘솔 계정 목록과 단건 조회. 비밀번호 hash와 salt는 반환하지 않습니다. |
| `POST /admin/console/users/{username}/reset` | admin bearer | 새 임시 비밀번호를 한 번만 반환합니다. 그 계정의 기존 세션은 모두 무효가 되고, 그 세션이 보내 처리 중이던 비밀번호 변경도 `401`로 끝납니다. |
| `DELETE /admin/console/users/{username}` | admin bearer | 계정만 삭제합니다. 그 사람의 활성 key는 폐기하지 않으므로, 따로 폐기하거나 만료될 때까지 유효합니다. key까지 폐기하려면 아래 offboard를 씁니다. |
| `POST /admin/console/users/{username}/offboard` | admin bearer | 그 사람의 활성 key를 모두 폐기하고 계정을 삭제한 뒤 폐기한 `kid` 목록을 반환합니다. 폐기하지 못한 key가 있으면 `500 offboard_incomplete`로 남은 `kid`와 계정 삭제 여부를 알립니다. |
| `GET /console`, `/console/*` | 콘솔 세션 쿠키(페이지·글꼴·로그인·로그아웃 제외) | 개발자 콘솔 페이지와 그 API(로그인·로그아웃·세션 확인·자기 key 목록·발급·폐기·[자기 사용량](#콘솔의-내-사용량)·비밀번호 변경). 상태 변경 요청은 `LAG_CONSOLE_ALLOWED_ORIGINS`에 있는 `Origin`이 필요합니다. [페이지 전달](#개발자-콘솔-페이지-전달) 참조 |
| `GET /healthz` | 없음 | `{"status": "ok"}`를 반환합니다. Redis와 Provider 상태는 확인하지 않습니다. |

- `POST /admin/secrets` payload는 `owner`, `team` 필수와 `project`, `label`, `ttl_days` 선택 필드만 사용합니다.
- **key 기간(`ttl_days`)**: 정수 일수 1~365, 생략하면 30일입니다. 범위를 벗어나면 `422`이고 key는 만들어지지 않습니다. 환경변수로 들고 다니는 서비스 key처럼 30일마다 교체하기 어려운 경우를 위한 것이며, 정해진 기간은 응답과 `GET /admin/secrets`의 `expires_at`으로 확인합니다(교체 유예 중인 key의 `expires_at`은 앞당겨진 시각입니다). 재발급은 `ttl_days`를 주지 않으면 **기존 key의 기간(`expires_at − created_at`)을 그대로** 씁니다 — 90일 key를 재발급했는데 30일로 줄어드는 일이 없도록 하기 위함입니다. **개발자 콘솔(`POST /console/keys`)에서 직접 발급하는 key는 30일 고정**이며, 콘솔 요청에 `ttl_days`를 넣으면 `422`입니다. 기간은 관리자가 정합니다.
- 기본 no-overlap 범위는 `(owner, team, project)`입니다. 동일 scope의 활성 key가 이미 있으면 revoke, expiry, explicit reissue 전까지 중복 발급하지 않습니다. 교체 유예를 고른 재발급만 예외이며, 한 scope에서 동작하는 key는 최대 둘입니다.
- **교체 유예(`keep_old_key`)**: 재발급은 옛 key를 바로 막습니다. `{"keep_old_key": true}`를 보내면 옛 key가 24시간 더 동작하고 그 뒤 저절로 막히므로(`401`), 그동안 서비스에 새 key를 넣습니다. 옛 key의 원래 만료가 24시간보다 먼저면 그때 막힙니다. **key가 유출됐다면 쓰지 마세요.** 유예 중에도 두 key를 따로 폐기할 수 있고, 새 key를 폐기해도 옛 key는 정해진 시각까지 동작합니다. 오프보딩은 둘 다 폐기합니다.
- 교체 유예 중에는 그 scope에서 동작하는 어느 key도 재발급할 수 없습니다. `409 previous_key_still_valid`와 함께 아직 동작하는 옛 key의 `kid`와 막히는 시각 `grace_until`을 돌려줍니다. 새 key가 유출됐거나 raw secret을 잃었다면 길은 둘입니다.
  - 서비스가 아직 옛 key를 쓰면: 새 key를 폐기하고 같은 scope로 새로 발급합니다. 서비스는 끊기지 않습니다. 재발급이 아니라 발급이므로 `ttl_days`와 `label`을 다시 적어야 합니다(`ttl_days`를 생략하면 30일).
  - 서비스가 이미 새 key를 쓰면: 옛 key를 폐기하고 새 key를 재발급합니다. 기간과 `label`은 이어지지만, 옛 key를 쓰는 곳이 남아 있으면 그곳은 바로 끊깁니다.
- Secret metadata에는 `status`, `created_at`, `expires_at`, `revoked_at`, `superseded_at`, `supersedes_kid`, `superseded_by_kid`, `grace_until`이 포함되어 lifecycle 상태가 durable admin 기록으로 남습니다. `grace_until`은 교체 유예 중인 key에만 있고 그 key가 막히는 시각입니다. 그동안 `status`는 `active`이며, 지나면 `expired`가 되고 `grace_until`은 `null`입니다. `superseded_by_kid`가 있어도 유예 중이면 아직 동작합니다.
- 위 `/admin/*`(bearer) 경로의 admin lifecycle audit `actor`는 공유 bootstrap admin principal(`bootstrap_admin_bearer` / `bootstrap_admin`)만 기록합니다. 사람 단위 관리자 식별은 [관리 앱](#관리-앱)을 거친 조작에서 성립합니다 — 그 경로는 `admin_ui` + 운영자 이름을 기록합니다.
- `/admin/usage` admin lifecycle event는 issue / revoke / supersede 행위를 같은 피드에서 노출하고, reissue는 old key의 supersede event와 new key의 issue event를 한 correlation으로 남깁니다. 교체 유예를 고른 재발급이면 supersede event에 옛 key가 막히는 시각 `grace_until`이 있습니다. 이때도 `status_after`는 `superseded`입니다([stream 계약](docs/operations/usage-stream-contract.md)).
- `console_lifecycle` event는 콘솔 **계정**의 create / reset / delete / offboard를 남깁니다. 계정에는 키가 없으므로 `kid`가 비고 `status_after`가 발행되지 않습니다 — 키 이벤트와 형태가 다른 것이 의도이며 근거는 [stream 계약](docs/operations/usage-stream-contract.md)에 있습니다. 오프보딩은 계정 event 1건과 폐기된 키마다의 revoke event를 한 correlation으로 남기므로, **키를 0개 들고 있던 계정의 오프보딩도 원장에 남습니다**.

## 클라이언트 빠른 시작

다른 프로젝트에서 LAG를 OpenAI 호환 엔드포인트로 붙이는 법입니다. OpenAI SDK와 LangChain은 아래 환경
변수 두 개를 스스로 읽으므로 코드에 주소나 key를 적지 않습니다. 값은 모두 placeholder입니다.

```bash
export OPENAI_BASE_URL="https://<gateway-host>/v1"
export OPENAI_API_KEY="lag_sk_..."   # 개발자 콘솔(/console)에서 발급한 gateway key
```

- `OPENAI_API_KEY`는 Provider key가 아니라 **이 게이트웨이가 발급한 key**(`lag_sk_...`)입니다. 콘솔에서
  발급하며 30일 뒤 만료됩니다.
- `model`에는 `GET /v1/models`가 돌려주는 이름을 넣습니다. 아래 예시의 `<model-name>`이 그 자리입니다.
- Claude 모델이면 [Claude 모델을 부를 때](#claude-모델을-부를-때)도 읽으세요. 받지 않는 값이 있고, 대화를 이어 가는
  법이 다릅니다. 아래 예시의 `client.responses`는 쓸 수 없습니다.

**curl**

```bash
curl -sS "$OPENAI_BASE_URL/chat/completions" \
  -H "Authorization: Bearer $OPENAI_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model": "<model-name>", "messages": [{"role": "user", "content": "hello"}]}'
curl -sS "$OPENAI_BASE_URL/models" -H "Authorization: Bearer $OPENAI_API_KEY"
```

**OpenAI Python**

```python
from openai import APIStatusError, OpenAI

client = OpenAI()  # OPENAI_BASE_URL, OPENAI_API_KEY를 읽습니다

completion = client.chat.completions.create(
    model="<model-name>",
    messages=[{"role": "user", "content": "hello"}],
)
print(completion.choices[0].message.content, completion._request_id)
print(client.responses.create(model="<model-name>", input="hello").output_text)
print([model.id for model in client.models.list()])

try:
    client.chat.completions.create(
        model="<model-name>",
        messages=[{"role": "user", "content": "hello"}],
        stream=True,
    )
except APIStatusError as exc:
    # 400 streaming_unsupported <x-request-id> Error code: 400 - Streaming is not supported ...
    print(exc.status_code, exc.code, exc.request_id, exc)
```

**LangChain `ChatOpenAI`**

```python
from langchain_openai import ChatOpenAI

llm = ChatOpenAI(model="<model-name>", disable_streaming=True)
print(llm.invoke("hello").content)
```

**LangGraph** — `disable_streaming=True`가 필요한 이유: 노드 안에서 `invoke()`만 불러도 그래프를
`stream_mode="messages"`로 돌리면 LangChain이 토큰을 모으려고 그 호출을 스트리밍 요청(`stream: true`)으로
바꿔 보냅니다. 게이트웨이는 스트리밍을 지원하지 않으므로 `400 streaming_unsupported`가 납니다.
`disable_streaming=True`가 그 전환을 끕니다. `stream_mode="updates"`로 돌리는 그래프는 이 설정 없이도
성공하지만, 같은 모델 객체를 어느 그래프에서 쓸지 모르므로 켜 두는 편이 안전합니다.

```python
from langchain_openai import ChatOpenAI
from langgraph.graph import START, MessagesState, StateGraph

llm = ChatOpenAI(model="<model-name>", disable_streaming=True)


def chat(state: MessagesState) -> dict:
    return {"messages": [llm.invoke(state["messages"])]}


builder = StateGraph(MessagesState)
builder.add_node("chat", chat)
builder.add_edge(START, "chat")
graph = builder.compile()

for message, _metadata in graph.stream({"messages": [("user", "hello")]}, stream_mode="messages"):
    print(message.content)
```

**비스트리밍만 지원합니다.** `stream: true` 요청은 upstream에 보내지 않고 `400 streaming_unsupported`로
거절합니다. 토큰 단위 출력(SSE)이 필요한 기능은 쓸 수 없습니다.

### 오류 형식

`/v1/*`에서 게이트웨이가 내는 오류는 모두 OpenAI와 같은 모양에 `correlation_id`를 더한 것입니다.
`type`과 `code`는 같은 값입니다. `param`은 요청의 어느 자리가 문제인지이고, `unsupported_parameter`와 게이트웨이가
찾아낸 `reasoning_details_rejected`에만 있습니다. 나머지는 `null`입니다. `message`는 오류 종류마다 정해진 영어 한
문장(이유와 다음 행동)이며 요청에서 온 값을 담지 않습니다. `unsupported_parameter`의 문장에만 그 자리의 이름과 고치는 법이
들어갑니다. OpenAI SDK는 `message`를 예외 문자열에 넣으므로
(openai-python 3.x 기준 `Error code: 400 - Streaming is not supported by this gateway: ...`, 이전 버전은
오류 body 전체를 넣습니다) 예외만 보고 이유를 알 수 있습니다.

```json
{"error": {"message": "...", "type": "streaming_unsupported", "param": null, "code": "streaming_unsupported", "correlation_id": "..."}}
```

| `type` = `code` | HTTP | 뜻과 대응 |
|---|---|---|
| `unauthorized` | 401 | key가 없거나 받아들여지지 않습니다. 없음·형식 오류·폐기·교체·만료를 **구분해 알려 주지 않습니다** — 유출된 key가 아직 쓸 수 있는지 응답으로 떠볼 수 없게 하기 위함입니다. 콘솔에서 key 상태를 보거나 새로 발급하세요 |
| `streaming_unsupported` | 400 | `stream: true` 요청입니다. `stream: false`로 보내고, LangChain은 `disable_streaming=True` |
| `invalid_request_body` | 422 (UTF-8이 아니면 400) | body가 게이트웨이가 읽을 수 있는 JSON 객체가 아닙니다. 만 겹 가까이 겹쳤거나, 4,300자리가 넘는 정수나 `1e999`처럼 범위를 넘는 숫자, `NaN`이 들어 있어도 같습니다 |
| `model_not_found` | 404 | body에 `model`이 없거나, 이 게이트웨이가 제공하지 않는 이름입니다. Provider에는 보내지 않았습니다. `GET /v1/models`가 돌려주는 이름으로 고쳐 보내세요. 쓰던 이름이 그 목록에서 사라졌으면 운영자에게 알려 주세요 |
| `unsupported_parameter` | 400 | 그 모델의 Provider가 받지 않는 필드나 값이 요청에 있습니다. Provider에는 보내지 않았습니다. 어느 자리이고 어떻게 고치는지는 `message`에 있고, 자리는 `param`에도 있습니다 |
| `reasoning_details_rejected` | 400 | 대화에 든 `reasoning_details`가 그 앞의 메시지, system, 도구 정의와 맞지 않습니다. 앞의 내용을 받은 그대로 보내거나, 저장해 둔 기록까지 모든 assistant 메시지에서 `reasoning_details`를 빼고 보내세요 |
| `responses_unsupported` | 400 | 그 모델은 `POST /v1/responses`로 부를 수 없습니다. `POST /v1/chat/completions`로 부르세요 |
| `upstream_timeout` | 504 | Provider가 `LAG_UPSTREAM_TIMEOUT_SECONDS` 안에 답하지 않았습니다. 잠시 뒤 재시도 |
| `upstream_network_error` | 502 | Provider에 닿지 못했거나, 답을 기다리는 동안 연결이 끊겼습니다. 연결의 한 단계(TCP, TLS)가 5초(`LAG_UPSTREAM_TIMEOUT_SECONDS`가 더 짧으면 그 값) 안에 끝나지 않은 경우도 여기에 듭니다. 잠시 뒤 재시도 |
| `upstream_auth_error` | 502 | Provider가 **게이트웨이의** 자격 증명, 결제, 접근을 거부했습니다(Provider의 401·402·403). 호출자의 key 문제가 아니므로 key를 다시 발급하지 말고 `x-request-id`를 운영자에게 알려 주세요 |
| `invalid_provider_json` | Provider의 상태 코드(Claude 모델은 200 대신 502) | Provider 응답이 게이트웨이가 읽을 수 있는 JSON 객체가 아닙니다. 반복되면 `x-request-id`를 운영자에게 알려 주세요 |
| `not_found` | 404 | 게이트웨이에 없는 경로입니다(`/v1/embeddings` 등). 서비스하는 것은 `POST /v1/chat/completions`, `POST /v1/responses`, `GET /v1/models`뿐입니다 |
| `method_not_allowed` | 405 | 그 경로가 받지 않는 메서드입니다. `Allow` 헤더를 보세요 |
| `internal_error` | 500 | 게이트웨이 내부 오류입니다. 반복되면 `x-request-id`를 운영자에게 알려 주세요 |
| `redis_unavailable` | 503 | Redis failover 중입니다. 아래 [Redis failover 시 클라이언트 동작](#redis-failover-시-클라이언트-동작) |

운영자는 `model_not_found`의 원인을 usage 이벤트의 `error_category`에서 봅니다. `model_not_found`면 표에 없거나
중지된 이름(또는 [읽을 수 없는 항목](#백업과-복구))이고, `provider_not_connected`면 제공 중인 모델이지만 그 Provider가 이 게이트웨이에 연결되어 있지 않은
것입니다(이름이 바뀌었거나 빠졌습니다). 호출자에게는 둘을 구분해 알려 주지 않습니다.

Provider가 직접 낸 오류(너무 긴 입력의 400, 한도 초과 429 등)는 상태 코드를 그대로 전달합니다. body는 Provider의
종류에 따라 다릅니다.

- **OpenAI 호환 Provider**: body도 **그대로**입니다. 이 표가 아니라 Provider의 형식입니다.
- **Claude**: 위의 모양에 담습니다. `message`와 `type`은 Provider가 쓴 것이고, `code`는 Provider가 준 세부 코드(없으면
  `type`과 같은 값), `param`은 `null`입니다. `message`에 나오는 이름과 번호는 Claude API의 것입니다. `messages.2`는
  Claude에 보낸 요청의 번호라 호출자가 보낸 `messages`의 번호와 다를 수 있습니다(이어진 user와 tool 메시지를 하나로
  합쳐 보냅니다). 그 문구가 권하는 설정이 이 게이트웨이에는 없을 수도 있습니다.

401, 402, 403만 예외로, 위 표의 `upstream_auth_error`로 바꿔 답하고 Provider의 body는 전달하지 않습니다. Provider가 준
상태 코드는 usage 이벤트의 `provider_status_code`에 남습니다. 운영자는 그 값으로 원인을 나눠 봅니다 — 401은 Provider key나 endpoint, 402는 결제,
403은 자격 증명이 유효해도 네트워크 규칙이나 리소스 정지로 접근이 막힌 경우일 수 있습니다.

### `x-request-id`와 재시도

- **`x-request-id`**: 모든 `/v1/*` 응답(성공·오류·404·failover 503)에 붙습니다. 오류 body의 `correlation_id`,
  게이트웨이가 Provider에 보낸 `X-Request-ID`, 그 요청이 남긴 usage 이벤트의 `correlation_id`와 같은
  값이므로 문의할 때는 이 값 하나를 알려 주세요. OpenAI Python SDK에서는 결과의
  `_request_id`, 예외의 `request_id`입니다. 클라이언트가 보낸 `X-Request-ID`는 쓰지 않고, Provider가 붙인
  자기 request id도 전달하지 않습니다.
- **운영자가 이 값으로 요청 찾기**: [관리 앱](#관리-앱)의 감사 화면에서 「요청 번호」로 거릅니다. 기간은 여기서도
  필수이고, 방금 보낸 요청은 1분쯤 뒤에 나옵니다. stream에 남은 최근 7일은 `/admin/usage`로 바로 찾습니다.
  한 요청의 이벤트는 `attempt`와 `outcome` 둘이라, `limit=2`면 둘을 찾은 자리에서 읽기를 멈춥니다.
  `LAG_URL`과 `LAG_ADMIN_TOKEN`은 [`curl`로 관리하기](#curl로-관리하기)와 같습니다.

  ```bash
  curl -sS "$LAG_URL/admin/usage?correlation_id=<x-request-id>&limit=2" -H "Authorization: Bearer $LAG_ADMIN_TOKEN"
  ```

  번호가 맞아도 이벤트가 없는 응답이 있습니다: `invalid_request_body`, 404 `not_found`, `method_not_allowed`, 성공한
  `GET /v1/models`. `internal_error`와 Redis 전환 중의 `redis_unavailable`은 이벤트가 일부만 남거나 없습니다.
- **재시도**: 게이트웨이는 재시도하지 않습니다(자동 retry는 범위 밖). Provider 응답 헤더 중 `retry-after`와
  `retry-after-ms` **두 개만**, 값이 0 이상 정수(초·밀리초)이거나 `retry-after`가 IMF-fixdate 형식
  HTTP-date일 때 그대로 전달하고, 그 밖의 값과 다른 헤더는 버립니다. `x-ratelimit-*`도 전달하지 않습니다
  — 공유 Provider 계정의 한도라 key 하나에는 의미가 없습니다.
- OpenAI SDK는 408/409/429/5xx를 기본 2회 재시도하며, 위 두 헤더가 있으면 그만큼(2분 이하일 때) 기다립니다.
  재시도는 같은 요청을 다시 보내므로 Provider 사용량도 다시 듭니다. 끄려면 `OpenAI(max_retries=0)`,
  LangChain은 `ChatOpenAI(max_retries=0)`입니다. `upstream_auth_error`는 다시 보내도 또 거부되므로
  게이트웨이가 `x-should-retry: false`를 붙이고, SDK는 이 헤더를 보고 재시도하지 않습니다.

### `GET /v1/models`

프록시 라우트와 같은 gateway key 인증을 거쳐, 지금 제공하는 모델을 이름순으로 돌려줍니다. 하나도 없으면
`data`가 빈 목록입니다. 목록은 운영자가 [모델 표](#모델-관리)를 바꾸는 즉시 바뀝니다.

```json
{"object": "list", "data": [{"id": "demo-small", "object": "model", "created": 0, "owned_by": "llm-auth-gateway", "max_output_tokens": 8000, "features": ["tools"]}]}
```

- `max_output_tokens`와 `features`는 운영자가 적어 둔 모델에만 있습니다. 알려 주는 값이고, 게이트웨이가 이 값으로 요청을
  막지는 않습니다. Claude 모델에서는 `max_output_tokens`가 기본값으로도 쓰입니다. 요청에 최대 출력
  (`max_completion_tokens`나 `max_tokens`)이 없으면 이 값과 21,333 가운데 작은 쪽을, 이 값이 없으면 21,333을 보냅니다.
  가격과 Provider는 담지 않습니다.
- upstream의 `/v1/models`를 프록시하지 않습니다. Azure v1 목록은 deployment 이름이 아니라 base model
  전체라 이 게이트웨이로 쓸 수 없는 이름이 섞이기 때문입니다.
- 인증 실패는 프록시 라우트와 똑같이 usage에 `action=models`, `result=auth_failure` 쌍(attempt·outcome)으로
  기록됩니다. 그래서 폐기·만료·위조된 key로 이 경로를 두드린 흔적은 프록시 경로와 똑같이 남습니다.
  성공 호출은 Provider에 닿지 않으므로 기록하지 않습니다 — 따라서 **아직 유효한** key로 이 경로를 부른 일은
  usage에 남지 않습니다. 인증된 요청이 본문 오류(`invalid_request_body`)로 끝날 때와 같은 한계입니다.

### Claude 모델을 부를 때

주소, key, 요청과 답의 형식은 다른 모델과 같습니다. 다른 점은 아래 네 가지입니다. `POST /v1/chat/completions`로만 부를 수
있고, `/v1/responses`는 `400 responses_unsupported`입니다. 어느 모델이 Claude인지는 `GET /v1/models`에 나오지 않으므로
모르면 운영자에게 물어보세요.

#### 1. assistant 메시지를 받은 그대로 돌려보냅니다

Claude의 추론은 assistant 메시지의 `reasoning_details`에 담겨 옵니다(없는 답도 있습니다). 게이트웨이만 쓰는 값이고 형식은
예고 없이 바뀔 수 있으니, 풀어 보거나 고치지 말고 받은 메시지를 통째로 대화에 넣으면 됩니다.

```python
import json

from openai import OpenAI

client = OpenAI()
tools = [
    {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "도시의 지금 날씨",
            "parameters": {
                "type": "object",
                "properties": {"city": {"type": "string"}},
                "required": ["city"],
            },
        },
    }
]


def get_weather(city: str) -> str:
    return f"{city}: 맑음, 21도"


messages = [{"role": "user", "content": "서울과 부산 중 어디가 더 따뜻해?"}]
while True:
    completion = client.chat.completions.create(
        model="<model-name>", messages=messages, tools=tools
    )
    message = completion.choices[0].message
    messages.append(message)  # 새로 만들지 않고 받은 객체 그대로
    if not message.tool_calls:
        break
    for call in message.tool_calls:
        result = get_weather(**json.loads(call.function.arguments))
        messages.append({"role": "tool", "tool_call_id": call.id, "content": result})
print(message.content)
```

- 대화를 저장할 때는 `reasoning_details`도 함께 저장합니다. `message.model_dump()`에 들어 있습니다.
- **앞에 보낸 메시지, system, 도구 정의를 바꾸지 마세요.** 추론은 그 앞의 내용에 묶여 있습니다. 바꾸면 모델에 따라
  `400 reasoning_details_rejected`가 나거나, 오류 없이 낡은 추론을 그대로 쓰고 비용도 듭니다. system에 넣은 날짜가 바뀌거나,
  길어진 대화의 앞을 잘라 낼 때 흔히 생깁니다.
- 바꿔야 하거나 이미 `400 reasoning_details_rejected`가 났으면, 저장해 둔 것까지
  모든 assistant 메시지에서 `reasoning_details`를 지웁니다. 대화는 이어지고 그때까지의 추론만 잃습니다.
- 모든 메시지에서 필드를 잃으면 오류가 나지 않습니다. 답이 나빠질 수 있을 뿐이라 알아채기 어렵습니다. 어떤 클라이언트가
  잃는지는 아래 표에 있습니다.
- 중간의 메시지에서만 잃으면 `400 reasoning_details_rejected`가 날 수 있습니다. 모두 남기거나 모두 뺍니다.
- 대화 중에 모델을 다른 Provider의 것으로 바꿔도 됩니다. 게이트웨이가 자기 항목을 빼고 보냅니다.

| 대화에 넣는 것 | `reasoning_details` |
|---|---|
| OpenAI SDK(Python, Node)가 준 메시지 객체. Python은 `.model_dump()`한 것도 | 남습니다 |
| OpenAI SDK의 답에서 `role`, `content`, `tool_calls`만 골라 다시 만든 메시지 | **잃습니다** |
| Vercel AI SDK와 `@openrouter/ai-sdk-provider`의 `response.messages` | 남습니다 |
| Vercel AI SDK와 `@ai-sdk/openai-compatible`이나 `@ai-sdk/openai`의 `response.messages` | **잃습니다** |

위 표는 가짜 Claude API를 연결한 게이트웨이로 확인했습니다(openai-python 3.76.1, openai-node 7.82.1, `ai` 7.1.21,
`@openrouter/ai-sdk-provider` 3.1.0, `@ai-sdk/openai-compatible` 3.0.112, `@ai-sdk/openai` 4.0.145). LangChain
`ChatOpenAI`는 시험하지 않았습니다. LiteLLM 문서는 받은 메시지를 그대로 돌려보내게 할 수 없다고 설명하니, 도구를 여러 번
쓰는 대화라면 필드가 남는지 먼저 확인하세요.

#### 2. 받지 않는 값은 이름을 대고 거절합니다

Claude가 들어주지 못하는 필드나 값은 보내지 않고 `400 unsupported_parameter`로 답합니다. 어느 필드인지는 오류 문장과
`param`에 있습니다. `null`은 보내지 않은 것과 같습니다.

| 필드 | 받는 값 |
|---|---|
| `max_completion_tokens`, `max_tokens` | 정수. 둘 다 보내면 값이 같아야 합니다. 추론에 쓴 토큰도 이 한도에 듭니다 |
| `stop`, `tools`, `parallel_tool_calls` | OpenAI 형식 그대로. 도구는 `function`만 |
| `tool_choice` | `auto`, `none`, `required`, 함수 하나 지정 |
| `reasoning_effort` | `low`, `medium`, `high`, `xhigh`, `max`, 그리고 추론을 끄는 `none`. `minimal`은 받지 않습니다. 도구를 주고받는 중에 `none`으로 바꾸거나 되돌리지 마세요. 오류 없이 그 차례의 추론이 빠집니다 |
| `response_format` | `text`, 그리고 `schema`가 있는 `json_schema`. `json_object`는 받지 않습니다. Claude는 schema 없이 JSON만 쓰게 할 수 없습니다. schema의 조건은 표 아래에 있습니다 |
| `temperature`, `top_p`, `n` | `1` |
| `presence_penalty`, `frequency_penalty` | `0` |
| `logprobs`, `store`, `stream` | `false` |
| `logit_bias`, `modalities`, `verbosity` | `{}`, `["text"]`, `"medium"` |
| `service_tier` | `"auto"`, `"default"` |
| 메시지의 `content` | 글만. 이미지, 음성, 파일은 받지 않습니다 |
| 그 밖의 모든 필드(`seed`, `top_logprobs`, `functions`, user와 system 메시지의 `name` 등) | 없음 |

**`json_schema`의 schema**에서 게이트웨이가 바꾸는 것은 하나입니다: `json_schema`에 `description`이 있으면 그 글을 schema의
`description`으로, 이미 있으면 그 앞에 붙여 보냅니다. 나머지는 그대로 가므로, 아래에 어긋나면 어느 Claude 모델이든 Provider의
400입니다. `strict: true`인 도구의 `parameters`도 같습니다.

- 모든 객체에 `"additionalProperties": false`가 있어야 합니다.
- OpenAI의 strict에서는 되지만 여기서는 안 됩니다: 숫자의 범위(`minimum`, `maximum`, `multipleOf`), 배열의
  길이(`maxItems`, 2 이상의 `minItems`), 재귀 `$ref`.

모델이나 키워드에 따라 다른 것도 있습니다.

- `nullable`처럼 JSON Schema에 없는 키워드는 최신 모델에서 400입니다. `"type": ["string", "null"]`처럼 적습니다.
- `minLength`와 `maxLength`는 400이 나지 않지만 답의 길이를 제한하지도 않습니다. 길이는 직접 확인하세요.

아래는 **말없이 받고 Claude에 보내지 않습니다.** 답의 뜻을 바꾸지 않는 것들입니다.

- 꼬리표인 `user`, `safety_identifier`, `prompt_cache_key`, `metadata`
- 이름표인 `json_schema`의 `name`, tool 메시지의 `name`
- `json_schema`의 `strict`. Claude는 이 값과 상관없이 답을 schema에 맞춥니다
- `tools` 없이, 또는 `tool_choice: "none"`과 함께 보낸 `parallel_tool_calls: false`. 부를 도구가 없어 뜻이 없습니다
- user, system, tool 메시지의 빈 글과 assistant 메시지의 공백뿐인 글
- 돌려보낸 `arguments`에 같은 key가 두 번 있을 때 앞쪽 값. `arguments`는 JSON 객체여야 하고, 빈 문자열은 `{}`로 봅니다.
  깨진 것이 기록에 있으면 400이니 그 호출과 결과를 함께 뺍니다
- assistant 메시지와 그 `tool_calls` 안의 모르는 필드. 다른 모델이 쓴 기록도 이어 갈 수 있게 하기 위함입니다

모델마다 다른 것(추론 단계, 추론 끄기, 도구를 꼭 부르게 하는 `tool_choice`, assistant 메시지로 끝나는 대화)은
게이트웨이가 막지 않습니다. 안 되는 모델이면 Provider의 400이 옵니다.

스스로 추론하지 않는 이전 모델도 있습니다. 그런 모델의 추론은 게이트웨이로는 켤 수 없습니다. `reasoning_effort`를 보내도
켜지지 않습니다.

#### 3. system 메시지는 맨 앞에 둡니다

맨 앞의 system(`developer`도 같습니다)은 모든 모델이 받습니다. 대화 중간의 것은 그다음 답이 나오기 전까지의 user와 tool
메시지 뒤로 옮겨 보냅니다. 여기에는 두 가지 한계가 있습니다.

- 대화 중간의 system을 받지 않는 모델이 있습니다. Provider의 400이 옵니다.
- 도구 결과 바로 뒤의 system을 무시하는 모델이 있습니다. 오류는 없습니다.

#### 4. 답이 어떻게 끝났는지 봅니다

| `finish_reason` | 뜻과 할 일 |
|---|---|
| `stop`, `tool_calls` | 완성된 답 |
| `length` | 완성되지 않은 답입니다. 최대 출력이나 문맥의 한도에 닿았거나, `json_schema` 또는 `strict: true`인 도구의 schema에 맞추지 못했습니다. `content`가 비어 있을 수 있고, JSON으로 읽으면 안 됩니다. 한도에 닿은 답에는 쓰다 만 마지막 도구 호출이 빠져 있고, 그 밖의 답에는 도구 호출이 하나도 남지 않습니다 |
| `content_filter` | Claude가 거절했습니다. `content`는 `null`이고 설명은 `message.refusal`에 있습니다. 그 질문과 답을 대화에서 빼세요. 남겨 두면 다음 질문도 거절되기 쉽습니다 |

- **시간**: 추론이 긴 답은 몇 분이 걸립니다. 클라이언트의 대기 시간(OpenAI SDK는 600초)을 줄이지 마세요. SDK는 시간
  초과(504)와 끊긴 연결에 같은 요청을 기본 두 번 더 보내므로, 긴 답을 부를 때는 `OpenAI(max_retries=0)`으로 끕니다.
  그러면 한도 초과(429)와 과부하(529)도 SDK가 다시 보내지 않으니, `retry-after`를 보고 직접 다시 보내세요.
- **`usage`**: `prompt_tokens`는 입력 전체이고, 그 가운데 캐시에서 읽은 것이 `cached_tokens`, 캐시에 쓴 것이
  `cache_write_tokens`입니다. `completion_tokens`에는 추론에 쓴 `reasoning_tokens`가 들어 있습니다.
- **캐시**: 게이트웨이가 언제나 켭니다. 같은 앞부분을 5분 안에 다시 보내면 입력 비용이 크게 줄고, 한 번뿐인 호출은 조금
  늘어납니다.

## 모델 관리

호출자가 쓸 수 있는 모델은 Redis의 **모델 표**(`{prefix}:models`)에 있습니다. 호출자가 보낸 `model`을 요청마다 이
표에서 찾아, 그 모델의 Provider 한 곳에 그 Provider가 아는 이름으로 바꿔 보냅니다. 그래서 바꾼 내용은 재시작 없이
다음 요청부터 적용됩니다. 응답의 `model`은 Provider가 준 그대로입니다. 이 절의 이름과 가격은 모두 지어낸 것입니다.

| 필드 | 필수 | 내용 |
|---|---|---|
| `name` | 필수 | 호출자가 쓰는 이름. 공백 없는 출력 가능한 ASCII 1~200자이고 대소문자를 구분합니다. 나중에 바꿀 수 없습니다 |
| `provider` | 필수 | 연결된 Provider의 이름([Provider 연결](#provider-연결)) |
| `provider_model` | 필수 | 그 Provider가 아는 이름. Azure면 deployment 이름입니다. 글자 규칙은 `name`과 같습니다 |
| `max_output_tokens`, `features` | 선택 | `GET /v1/models`로 호출자에게 알려 줄 내용. 1 이상 1,000,000,000 이하의 정수와, `tools`·`json_schema`·`vision`·`reasoning` 가운데 해당하는 것의 목록. Claude 모델은 요청에 최대 출력이 없으면 `max_output_tokens`(21,333까지)를 보냅니다 |
| `price` | 선택 | 가격 한 줄. 아래 [가격](#가격) |

모든 변경은 누가 무엇을 어떻게 바꿨는지(`changes`)와 함께 `model_lifecycle` 이벤트로 남습니다
(`GET /admin/usage?event_kind=model_lifecycle`). 삭제는 없습니다 — 잘못 더한 모델은 중지합니다.
[손으로 고치는 두 경우](#백업과-복구)의 `DEL`과 `HDEL`은 게이트웨이를 거치지 않아 이벤트를 남기지 않습니다.

### 관리 앱에서 관리하기

[관리 앱](#관리-앱)의 **모델** 화면에서 아래 `curl`의 일을 모두 합니다. 저장한 내용은 다음 요청부터 적용됩니다.

- **추가와 수정**: Provider 목록에는 연결된 것만 나옵니다. 수정하는 모델의 Provider가 연결되어 있지 않으면 그것도
  「연결 안 됨」으로 나오고, 그대로 둔 채 가격 같은 다른 값을 고칠 수 있습니다. 창을 연 뒤 다른 운영자가 그 모델을
  고쳤으면 저장을 거절하므로, 창을 닫고 새로 불러온 목록에서 다시 고칩니다.
- **가격**: 수정 창에 지난 가격과 예정된 가격이 기간과 함께 나옵니다. 이미 적용된 가격은 「이미 적용된 가격
  바로잡기」를 선택해야 바뀝니다([가격](#가격)). 선택하면 지금 적용 중인 가격이 채워지고, 시작일을 바꾸면 그날
  시작한 가격으로 바뀝니다. 직접 적은 칸은 그대로 둡니다.
- **제공 중지와 다시 제공**: 행의 메뉴에 있습니다.
- **내보내기와 가져오기**: 표를 바꾼 뒤마다 「내보내기」로 파일을 받아 둡니다. 「가져오기」는 표가 비어 있을 때만
  나옵니다([백업과 복구](#백업과-복구)).

관리 앱은 게이트웨이가 시작할 때 Redis에 적는 이름(`{prefix}:providers`)으로 연결된 Provider를 압니다. 「연결된
Provider 없음」이 나오면 그 이름이 없는 것입니다. 게이트웨이가 아직 시작하지 않았거나, 시작한 뒤에 Redis를 잃었습니다.
게이트웨이를 시작하거나 다시 시작할 때까지 화면에서는 모델을 더하거나, 다시 제공하거나, 다른 Provider로 옮길 수
없습니다. bearer API는 게이트웨이 자신의 설정으로 알기 때문에, 게이트웨이가 떠 있으면 그동안에도 `curl`로는 됩니다.

### `curl`로 관리하기

```bash
export LAG_URL="https://<gateway-host>"
export LAG_ADMIN_TOKEN="<admin-token>"
```

**목록** — 표 전체와, 모델에 적을 수 있는 `providers`·`features`를 줍니다. `served`는 지금 호출자가 쓸 수 있는지입니다
(중지되지 않았고 Provider가 연결되어 있음).

```bash
curl -sS "$LAG_URL/admin/models" -H "Authorization: Bearer $LAG_ADMIN_TOKEN"
```

**추가** — 답은 저장된 모델입니다.

```bash
curl -sS "$LAG_URL/admin/models" -H "Authorization: Bearer $LAG_ADMIN_TOKEN" -d '{
  "name": "demo-small", "provider": "azure", "provider_model": "demo-small-eu",
  "max_output_tokens": 8000, "features": ["tools"],
  "price": {"effective_from": "2026-01-01", "currency": "USD",
            "input_per_1m": "1.00", "cached_input_per_1m": "0.10", "output_per_1m": "4.00"}
}'
```

```json
{"name": "demo-small", "provider": "azure", "provider_model": "demo-small-eu", "max_output_tokens": 8000, "prices": [{"effective_from": "2026-01-01", "currency": "USD", "input_per_1m": "1.00", "cached_input_per_1m": "0.10", "output_per_1m": "4.00"}], "offered": true, "features": ["tools"], "revision": 1, "served": true}
```

**더한 뒤에는 자기 key로 한 번 불러 보세요.** 게이트웨이는 `provider_model`이 맞는지 확인하지 않습니다. 이름이
틀렸으면 Provider의 오류가 오고, Provider가 key를 거부하면 `502 upstream_auth_error`가 옵니다.

```bash
curl -sS "$LAG_URL/v1/chat/completions" -H "Authorization: Bearer <gateway-issued-secret>" \
  -H "Content-Type: application/json" \
  -d '{"model": "demo-small", "messages": [{"role": "user", "content": "hello"}]}'
```

**수정** — 정의 전체를 새로 보냅니다. 빠뜨린 선택 필드는 지워지지만, `price`를 빼면 가격은 그대로입니다.
`revision`에는 목록에서 본 값을 넣습니다. 그 사이 다른 사람이 고쳤으면 `409 model_changed`로 거절하므로, 목록을 다시
보고 보냅니다.

```bash
curl -sS "$LAG_URL/admin/models/edit" -H "Authorization: Bearer $LAG_ADMIN_TOKEN" -d '{
  "name": "demo-small", "revision": 1, "provider": "azure", "provider_model": "demo-small-us",
  "max_output_tokens": 8000, "features": ["tools", "vision"]
}'
```

**중지와 다시 제공**

```bash
curl -sS "$LAG_URL/admin/models/stop" -H "Authorization: Bearer $LAG_ADMIN_TOKEN" -d '{"name": "demo-small"}'
curl -sS "$LAG_URL/admin/models/resume" -H "Authorization: Bearer $LAG_ADMIN_TOKEN" -d '{"name": "demo-small"}'
```

**거절** — bearer API는 `{"detail": {"error": "…"}}`로 답하고, 거절된 요청은 아무것도 바꾸지 않습니다.

| 오류 | 뜻 |
|---|---|
| `422 invalid_model` | 규칙에 어긋난 곳을 `detail`에 모두 담습니다(`[{"loc": ["price", "currency"], "msg": "…"}]`). 보낸 값은 되풀이하지 않습니다. 추가, 다시 제공, `provider`를 바꾸는 수정은 연결된 Provider여야 합니다 |
| `404 model_not_found` | 그 이름의 모델이 없습니다(수정, 중지, 다시 제공) |
| `409 model_exists` | 같은 이름이 이미 있습니다. 중지된 모델이면 `resume`으로 되돌립니다 |
| `409 model_changed` | `revision`이 지금 것이 아닙니다 |
| `409 price_already_applied` | 이미 적용된 가격을 바꾸려 했습니다. 아래 [가격](#가격) |
| `409 model_table_not_empty`, `409 model_unreadable` | 아래 [백업과 복구](#백업과-복구) |

**관리 앱의 API**는 같은 작업을 `/api/models` 아래에 둡니다. 로그인 세션이 필요하고 변경에는 `x-csrf-token`도
필요하며, 오류는 `detail`로 싸지 않은 `{"error": "…"}`입니다.

### 가격

`price`는 토큰 1,000,000개당 금액입니다. 입력, 캐시된 입력, 출력 세 금액이 모두 있어야 하고, 0 이상
1,000,000,000 이하에 소수점 아래 6자리까지입니다. 캐시된 입력의 가격이 따로 없는 Provider면 입력 금액을 그대로 다시
적고, 아예 없는 금액(예: 출력 토큰이 없는 모델의 출력)은 `0`으로 적습니다. 관리 앱과 콘솔은 이 가격으로 사용량의
[금액](#금액)을 계산합니다.

- **캐시 쓰기** `cache_write_per_1m`은 선택입니다. Provider가 자기 캐시에 쓴 입력을 다른 단가로 과금하는 모델에
  적습니다. 따로 과금하지 않는 모델은 입력과 같은 값을 적습니다. 비우면 캐시에 쓴 요청은 금액 대신 「단가 없음」으로
  셉니다. 다른 단가로 대신 셈하면 틀린 금액이 표시 없이 나오기 때문입니다. 칸이 하나라서, 캐시를 보존하는 시간에
  따라 쓰기 단가가 다른 모델은 구분하지 못합니다.
- 가격은 언제나 **줄 전체**를 보냅니다. `cache_write_per_1m`을 빼고 보내면, 바로잡는 줄에 있던 값은 지워지고 새 줄은
  앞줄의 값을 물려받지 않습니다.
- 가격은 `effective_from` 날짜의 **00:00 UTC**(한국 시각 09:00)부터 다음 줄의 날짜까지 적용됩니다. 반면 `provider`를
  바꾸는 수정은 바로 적용됩니다.
- 새 가격은 수정으로 더하고, 이전 줄은 남습니다. 오늘(UTC)이나 그 뒤의 날짜로 더할 수 있고, 아직 시작하지 않은 줄은
  같은 날짜로 다시 보내 고칠 수 있습니다. 모델의 첫 가격은 어느 날짜든 됩니다.
- **이미 적용된 가격**을 고치거나 지난 날짜로 더하는 것은 `409 price_already_applied`로 거절합니다. 잘못 적은 것을
  바로잡으려면 `"correct_price": true`를 함께 보냅니다. 이전 값은 그 이벤트의 `changes`에 남습니다.

```bash
# 2030-01-01부터 새 가격
curl -sS "$LAG_URL/admin/models/edit" -H "Authorization: Bearer $LAG_ADMIN_TOKEN" -d '{
  "name": "demo-small", "revision": 4, "provider": "azure", "provider_model": "demo-small-us",
  "max_output_tokens": 8000, "features": ["tools", "vision"],
  "price": {"effective_from": "2030-01-01", "currency": "USD",
            "input_per_1m": "0.80", "cached_input_per_1m": "0.08", "output_per_1m": "3.20"}
}'
# 이미 적용된 2026-01-01 가격을 바로잡기
curl -sS "$LAG_URL/admin/models/edit" -H "Authorization: Bearer $LAG_ADMIN_TOKEN" -d '{
  "name": "demo-small", "revision": 5, "provider": "azure", "provider_model": "demo-small-us",
  "max_output_tokens": 8000, "features": ["tools", "vision"], "correct_price": true,
  "price": {"effective_from": "2026-01-01", "currency": "USD",
            "input_per_1m": "1.00", "cached_input_per_1m": "0.25", "output_per_1m": "4.00"}
}'
```

### 금액

관리 앱의 사용량과 콘솔의 「내 사용량」은 요청마다 Provider가 답에 적은 토큰 수에 그 모델의 단가를 곱합니다.
**추정치이며 실제 청구액과 다를 수 있습니다.**

```
금액 = ((입력 - 캐시된 입력 - 캐시 쓰기) × 입력 단가 + 캐시된 입력 × 캐시된 입력 단가
        + 캐시 쓰기 × 캐시 쓰기 단가 + 출력 × 출력 단가) / 1,000,000

예   단가 1.00 / 0.10 / 1.25 / 4.00에 입력 1,000(캐시된 입력 300, 캐시 쓰기 200), 출력 50
     (500 × 1.00 + 300 × 0.10 + 200 × 1.25 + 50 × 4.00) / 1,000,000 = 0.00098
```

- **단가는 요청이 끝난 날(UTC)의 것**입니다. 금액은 저장하지 않고 볼 때마다 계산하므로, 가격을 바로잡으면 지난
  금액도 바뀝니다. 이미 쓴 것의 금액을 보려면 첫 가격을 그 사용보다 앞선 날짜로 넣습니다.
- **모르는 금액은 0으로 적지 않고** 빠진 요청의 수를 따로 셉니다. `0`은 단가가 0일 때만 나옵니다.

  | 셈 | 뜻 |
  |---|---|
  | 단가 없음(`unpriced_requests`) | 토큰은 아는데 단가를 모릅니다. 표에 없거나 읽을 수 없는 모델, 가격이 없는 모델, 첫 가격보다 앞선 사용, 캐시에 썼는데 캐시 쓰기 단가가 빈 모델입니다 |
  | 토큰 기록 없음(`unmeasured_requests`) | Provider가 400 미만으로 답했거나 시간 초과인데 토큰 수를 모릅니다. 과금됐을 수 있습니다 |

- **어느 셈에도 들지 않는 것**: Provider의 답을 받다가 끊긴 요청(`upstream_network_error`)은 과금됐을 수 있지만
  금액에도 두 셈에도 들지 않습니다. Provider가 토큰 수 없이 400 이상으로 답한 요청과 게이트웨이가 거절한 요청도
  그렇습니다. 게이트웨이가 멈추거나 Redis에 쓰지 못해 끝을 기록하지 못한 요청은 요청 수에도 없습니다.
- 토큰 수는 0 이상 12자리 이하의 정수만 믿습니다. 입력이 1 이상이고 출력이 적혀 있어야 셈하며, 캐시된 입력과 캐시
  쓰기는 합쳐서 입력을 넘지 않게 자르고 그런 정수가 아니면 없는 것으로 칩니다. 모델이 거절한 답도 토큰이 적혀 있으면 셈합니다.
- 통화는 환산하지 않습니다. 단가의 통화마다 금액이 따로 나옵니다.

모델마다 가격과 캐시 쓰기 단가를 채운 뒤 관리 앱의 사용량을 모델별로 보면, 아직 「단가 없음」인 모델과 일부만 빠져
「N건 제외」인 모델이 보입니다. 단가 때문에 빠진 수는 CSV의 `unpriced_requests`에 있습니다.

### 콘솔의 「내 사용량」

콘솔에 로그인한 사람은 자기 key가 최근 30일이나 7일에 쓴 요청, 토큰, 금액을 key와 모델별로 봅니다
(`GET /console/usage?days=30|7`). 날짜는 **UTC**이고 오늘을 포함하므로, 한국 시각으로는 오전 9시에 바뀝니다.

- **「내 key」는 화면의 key 목록과 같습니다**: owner와 team이 로그인한 계정의 이름과 팀인 key입니다. 요청에는 사람이나
  key를 고르는 자리가 없습니다. 관리자가 같은 owner와 team으로 발급한 key도 보이고, 계정을 지우고 같은 이름과 팀으로
  다시 만들면 30일 안의 이전 사용도 보입니다. 거절된 key의 요청은 세지 않습니다. 누구나 남의 `kid`를 적어 보낼 수
  있기 때문입니다.
- **감사 DB와 관리 앱이 없어도 됩니다.** 게이트웨이가 자기 usage stream을 읽어 하루 합계를 Redis에 31일 동안 둡니다.
  콘솔이 사용량을 읽을 때마다, 그리고 게이트웨이가 시작할 때와 한 시간마다 셉니다.
- **모으기 시작한 날보다 앞은 보이지 않습니다.** 처음에는 stream에 남아 있는 것부터 셉니다(sink가 자르면 보통 최근
  7일). 세기 전에 stream에서 사라진 이벤트가 있으면(한참 이전 버전으로 되돌려 두었거나 세기가 오래 실패함) 그 뒤부터
  다시 시작하고, 로그에 `lag_daily_usage_gap`이 남습니다. 시작한 날이 보고 있는 기간 안이면 화면이 그 날짜를 말합니다.
- 시작할 때나 한 시간마다 하는 세기가 실패하면 `lag_daily_usage_failed: <오류 종류>`를 남기고 다음 시간에 다시 합니다.
  콘솔이 읽을 때 실패하면 그 조회만 오류로 답합니다. 호출에는 영향이 없습니다.
- Redis를 잃으면 이 합계도 사라지고 그때부터 다시 모읍니다. 관리 앱의 이력은 PostgreSQL에 있어 남습니다.

**관리 앱의 소유자별 사용량과 다를 수 있습니다.** 금액을 셈하는 규칙은 같고, 다음 때문에 다릅니다.

1. 콘솔은 UTC 날짜로 자르고, 관리 앱은 운영자가 고른 시각으로 자릅니다.
2. 콘솔은 모으기 시작한 뒤의 사용만 압니다.
3. 관리 앱의 소유자별은 팀을 가리지 않습니다. 이름이 같고 팀이 다른 owner가 한 줄입니다.
4. 관리 앱의 요청 수에는 거절된 key의 요청이 듭니다. 토큰이 없어 금액은 같습니다.
5. 관리 앱은 1분쯤 늦고, sink가 멈추면 더 늦습니다. 숫자가 어긋나면 이것부터 봅니다.

모델도 다르게 묶일 수 있습니다. Provider에 보내기 전에 거절한 요청(표에 없는 모델, 지원하지 않는 매개변수)은 콘솔에서
「(없음)」에 모이고, 관리 앱의 모델별에서는 요청에 적힌 이름으로 셉니다.

### 백업과 복구

모델 표는 Redis에만 있어서 Redis를 잃으면 key, 계정과 함께 사라집니다. **되살릴 수 있는 백업은 export 파일뿐이므로,
표를 바꾼 뒤마다 받아 두세요.** 파일에는 중지된 모델과 모든 가격이 들어 있습니다. `-f`는 거절된 응답이 지난 백업을
덮어쓰지 않게 합니다.

```bash
curl -fsS "$LAG_URL/admin/models/export" -H "Authorization: Bearer $LAG_ADMIN_TOKEN" -o lag-models.json
```

**import**는 이 파일을 **빈 표에만** 되살립니다. 비어 있지 않으면 `409 model_table_not_empty`입니다. 파일 전체를 먼저
검사해서 하나라도 틀리면 `422 invalid_model`로 모두 알려 주고 아무것도 쓰지 않습니다. 틀린 곳이 1,000개를 넘으면
목록 대신 맞는 파일인지 묻습니다. 한 파일에 모델은 10,000개까지입니다. export한 게이트웨이와 **같은 버전이나 더 새
버전**에만 넣을 수 있습니다(`cache_write_per_1m`을 쓴 모델이 없는 파일은 그 칸을 모르는 이전 버전도 받습니다).
연결되지 않은 Provider의 모델도 저장하되, 제공되지 않는 이름을 `not_served`로 알려 줍니다.

```bash
curl -sS "$LAG_URL/admin/models/import" -H "Authorization: Bearer $LAG_ADMIN_TOKEN" --data-binary @lag-models.json
```

```json
{"imported": 1, "not_served": []}
```

- **Redis를 잃었을 때**: `LAG_MODELS`가 설정되어 있지 않은지 보고(있으면 그것이 표를 먼저 채웁니다), 게이트웨이를
  재시작한 뒤 마지막 파일을 import합니다. 재시작해야 관리 앱이 볼 Provider 목록이 다시 생깁니다. 파일에는 모델만
  있으므로 gateway key와 콘솔 계정은 다시 발급해야 합니다. 콘솔의 「내 사용량」은 그때부터 다시 모읍니다.
- **import 되돌리기**: 표를 통째로 지우고 다시 import합니다. 그 사이 모든 요청은 `404 model_not_found`입니다.
  `redis-cli DEL <prefix>:models` (`<prefix>`는 `LAG_REDIS_KEY_PREFIX`, 기본 `lag`). 감사 이벤트는 남지 않습니다.
- **읽을 수 없는 항목**: 손으로 고치다 망가진 항목은 그 모델만 제공되지 않고, 목록의 `unreadable`과 오류 로그
  `lag_model_unreadable`에 이름이 나옵니다. 그동안 export와 그 이름의 변경은 `409 model_unreadable`입니다. 그 항목만
  지우고 모델을 다시 더합니다: `redis-cli HDEL <prefix>:models demo-small`. 이름에 UTF-8이 아닌 바이트가 있으면
  목록에 `demo\xff`처럼 나오고(JSON과 로그에서는 `\\xff`), 그때는
  `redis-cli --quoted-input HDEL <prefix>:models '"demo\xff"'`로 지웁니다. 지운 일은 감사 이벤트로 남지 않습니다.
  이전 가격은 마지막 파일에서 찾아 `correct_price`로 넣습니다. 그때까지 그 모델의 지난 사용은 「단가 없음」입니다.

### 시작할 때의 경고

어느 것도 기동을 막지 않습니다.

| 로그 | 뜻 |
|---|---|
| `lag_model_table_empty` | 표가 비어 있습니다. 모델을 더할 때까지 모든 요청을 거절합니다 |
| `lag_models_not_served` | 제공 중인데 Provider가 연결되어 있지 않은 모델과 그 Provider의 이름. Provider를 다시 연결하거나 모델의 `provider`를 고칩니다 |
| `lag_models_ignored` | `LAG_MODELS`가 있고 표가 비어 있지만, Provider가 둘 이상이라 채우지 않았습니다 |

### Provider가 하나이던 버전에서 옮기기

이전 버전은 Provider 한 곳을 `LAG_PROVIDER_BASE_URL`·`LAG_PROVIDER_API_KEY`로 받고, 어떤 `model`이든 그대로
보냈습니다. 새 버전은 이 두 변수를 읽지 않고, 표에 없는 모델을 거절합니다. 아래 순서면 호출자가 모르게 옮길 수
있습니다. 다만 `model` 없이 불러 Provider의 기본값을 쓰던 호출(1번 질의에 `model`이 빈 행이 있으면 그런 호출자가
있는 것입니다)과, 공백이나 ASCII가 아닌 글자가 들어 있거나 200자를 넘는 이름은 표로 옮길 수 없어 404가 되므로
호출자가 먼저 바꿔야 합니다.

1. **쓰이는 이름을 모읍니다.** 빠뜨린 이름은 옮긴 뒤 404가 됩니다(그때 더해도 됩니다). 감사 DB가 있으면:

   ```sql
   select model, count(*) as calls, max(occurred_at) as last_call
   from lag_audit.usage_events
   where event_kind = 'proxy_usage' and phase = 'outcome' and result = 'success'
     and occurred_at > now() - interval '90 days'
   group by model order by calls desc;
   ```

   없으면 `GET /admin/usage?event_kind=proxy_usage&limit=1000`에서 `result`가 `success`인 이벤트의 `model`을 봅니다.
2. **새 변수를 더합니다.** 이전 것은 남겨 둡니다. `LAG_PROVIDERS__<NAME>__BASE_URL`과 `__API_KEY`에는 지금 두
   변수의 값을, `LAG_MODELS`에는 1번의 이름을 공백으로 구분해 넣습니다(systemd 유닛이면
   `Environment="LAG_MODELS=demo-small demo-large"`처럼 전체를 따옴표로 묶습니다). 이 이름들은 `provider_model`도 같은
   이름으로 들어가므로, Provider가 받는 요청은 그대로입니다. 이제 16자보다 짧거나 공백, `"`, `\`가 든 key는 기동을
   막으므로, 지금 key가 그렇다면 먼저 Provider에서 새로 발급합니다.
3. **게이트웨이를 새 버전으로 올려 재시작합니다.** Provider는 아직 하나만 연결합니다. 의존성을 따로 설치하는
   배포라면 pydantic이 2.12 이상이어야 합니다. 그리고 확인합니다: `GET /v1/models`가 1번의 이름과 같은지, 호출 하나가
   성공하고 그 outcome 이벤트에 `provider`가 있는지, 없는 이름이 `404 model_not_found`인지.
4. **`LAG_MODELS`를 지웁니다.** 재시작은 필요 없지만, systemd 유닛이면 `systemctl --user daemon-reload`(시스템
   유닛은 `--user` 없이)까지 해야 다음 재시작이 지운 유닛을 읽습니다. 남겨 두면 Redis를 잃은 뒤의 재시작이 import보다
   먼저 표를 채웁니다.
5. **관리 앱을 같은 버전으로 올립니다.** 새 설정은 없습니다. 새 게이트웨이가 먼저 시작해야 모델을 더할 수 있습니다.
6. 가격, `max_output_tokens`, `features`를 채우고 export 파일을 받아 둡니다.
7. 두 번째 Provider가 있으면 변수 두 개를 더해 재시작하고, 그 모델을 더합니다.
8. 되돌릴 일이 없어지면 `LAG_PROVIDER_BASE_URL`과 `LAG_PROVIDER_API_KEY`를 지웁니다.

**되돌리기**: 이전 버전을 설치하고 재시작합니다(8번 전까지). 모델 표는 Redis에 남지만 이전 버전은 보지 않고, 어떤
`model`이든 이전의 한 Provider에 그대로 보냅니다. 그래서 두 번째 Provider의 모델과 `name`이 `provider_model`과 다른
모델은 실패하고, 중지한 모델은 다시 불립니다. `GET /v1/models`는 `LAG_MODELS`의 이름만 보여 주므로 4번 뒤라면
비어 있습니다. 그리고 이전 버전의 `GET /admin/usage`는 답에 `model_lifecycle` 이벤트가 하나라도 들면 500입니다. 그
이벤트가 stream에서 빠질 때까지(기본 7일) `event_kind=proxy_usage`나 `admin_lifecycle`을 붙여 조회합니다.

## Redis failover 시 클라이언트 동작

이 배포는 Sentinel이 없는 standalone Redis 쌍이므로, 게이트웨이가 스스로 master를 찾습니다
(`redis_master.py`). master가 우리 아래에서 강등되면(failover) **그 순간의 요청 하나는 실패합니다.**
읽기는 복제본에서 그대로 응답되므로 보통 쓰기 요청에서 먼저 드러납니다.

**이것은 결함이 아니라 선택입니다.** 실패한 요청은 응답 직전에 master를 재판별(`reselect()`)하므로
다음 요청은 승격된 노드로 갑니다. 게이트웨이가 대신 재시도하지 않는 이유는 두 가지입니다.

- 진행 중이던 `WATCH`/`MULTI`/`EXEC`를 통째로 버려야 부분 쓰기가 남지 않습니다.
- RFC 9110 §9.2.2 — *"A client SHOULD NOT automatically retry a request with a non-idempotent
  method"*. 재시도 여부는 요청의 멱등성을 아는 호출자가 판단합니다. 자동 retry는 여전히 비범위입니다.

대신 응답이 **일시적 상태임을 명시**합니다(RFC 9110 §15.6은 본문이 temporary/permanent를 구분하도록
요구합니다 — 영구 Redis 장애도 같은 503이라 상태코드만으로는 구분되지 않습니다).

| 필드 | 값 | 근거 |
|---|---|---|
| HTTP status | `503` | |
| `Retry-After` 헤더 | 정수 delay-seconds | RFC 9110 §15.6.4(MAY), 형식은 §10.2.3 |
| `condition` | `"temporary"` | RFC 9110 §15.6. `google.rpc.Code.UNAVAILABLE`과 같은 의미 |
| `retry_after_seconds` | `Retry-After`와 동일한 정수 | 헤더를 읽지 않는 클라이언트용 |
| `message` | 사람이 읽는 설명 | |
| 에러 코드 | `redis_unavailable` (변경 없음) | 기존 대시보드/런북 매칭 유지 |

**봉투는 라우트 계열을 따릅니다.** 전역 핸들러가 하나의 모양으로 답하면, 평소 `error.type`만
파싱하던 OpenAI 호환 클라이언트가 failover 당일에만 그 자리에서 문자열을 받게 됩니다.

| 라우트 계열 | failover 503 본문 |
|---|---|
| `/v1/*` | `{"error": {"type": "redis_unavailable", "param": null, "code": "redis_unavailable", "message": ..., "correlation_id": ..., "condition": "temporary", "retry_after_seconds": N}}` + `x-request-id` 헤더(= `correlation_id`) |
| `/admin/*`, `/console/*` | `{"detail": {"error": "redis_unavailable", "message": ..., "condition": "temporary", "retry_after_seconds": N}}` |

**클라이언트 대응**: `503` + `condition: "temporary"`를 받으면 `Retry-After`만큼 기다린 뒤 한 번
재시도하십시오. 그 시점에는 master 재판별이 끝나 있습니다. 재시도해도 같은 응답이 계속 오면
일시적 failover가 아니라 Redis 쌍 전체가 도달 불가능한 상태이므로 운영 확인이 필요합니다.

## 관리 앱

관리자용 웹 화면입니다(#62). 게이트웨이와 **별도 프로세스**이며, `/admin/*` bearer 경로를 대체하지 않고 그 옆에 놓입니다.

| 항목 | 내용 |
|---|---|
| 진입점 | `wmah-lag-admin`(extra `admin`: `uv run --extra admin wmah-lag-admin`). `admin-ui/` 빌드를 `LAG_ADMIN_UI_DIST`에서 읽어 같은 origin의 `/`로 서빙하고, API는 `/auth/*`·`/api/*`입니다 |
| 할 수 있는 일 | 키 발급(`ttl_days` 1~365)·재발급(기존 키를 최대 24시간 유지하는 선택지)·폐기·목록(키마다 마지막 사용 시각), 콘솔 계정 생성·리셋·삭제·오프보딩, 감사 검색(PG `lag_audit.usage_events`, 기간 필수)과 구간별 건수, 기간별 사용량과 [금액](#금액), 그 추이, 모델별 응답 시간, 감사와 사용량의 CSV 내보내기(아래 「관리 앱 조회 API」), 모델 추가·수정·중지·다시 제공·내보내기·가져오기([모델 관리](#모델-관리)) |
| 위치 | `127.0.0.1`에만 바인드하며 설정으로 바꿀 수 없습니다(`admin_app/settings.py` `BIND_HOST`). 같은 호스트의 nginx가 유일한 입구이고, `Host`가 `127.0.0.1:<LAG_ADMIN_PORT>`나 `localhost:<LAG_ADMIN_PORT>`가 아닌 요청은 `400 host_not_allowed`로 거부합니다. 공개 포트·TLS는 `wmah-infra` 배포 런북 소관입니다 |
| 인증 | 운영자 목록 `LAG_ADMIN_OPERATORS`(scrypt) · Redis 서버측 세션(`{prefix}:admin:session:*`, 기본 1시간, 쿠키 `__Host-lag_admin_session`) · 상태 변경 요청은 세션의 CSRF 토큰을 `x-csrf-token` 헤더로 보내야 합니다 · 로그인 실패는 **운영자별로만** 셉니다 |
| 프록시 헤더 | `X-Forwarded-For`를 보지 않습니다. 진입점이 `proxy_headers=False`를 코드로 고정합니다(`admin_app/main.py`). 실제 클라이언트 주소가 이 호스트에 오지 않기 때문입니다 — [per-IP 락아웃 미성립](#개발자-콘솔의-의도적-트레이드오프) 참조 |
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
- **금액**(`cost`)은 통화마다 하나씩, 통화 이름순입니다. `amount`는 지수도 소수점 아래 끝의 0도 없는 10진수 글이고, 아는 금액이 하나도 없으면 목록이 비어 있습니다. 계산과 두 셈의 뜻은 [금액](#금액)에 있습니다. 가격은 조회할 때마다 모델 표에서 읽으므로 채우거나 바로잡은 단가가 다음 조회부터 보입니다.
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
- **Redis failover**: 게이트웨이와 같이 master를 스스로 찾고, `ReadOnly`·연결 오류가 나면 재판별합니다([Redis failover](#redis-failover-시-클라이언트-동작)). 요청마다 `ROLE`을 확인하지는 않습니다. 그래서 **조회는 재판별을 일으키지 않습니다** — 강등된 노드도 읽기에는 응답하므로 목록은 복제 지연·재동기 창만큼 낡을 수 있습니다. 쓰기는 `ReadOnly`로 실패해 `503 redis_unavailable`을 내면서 재판별하므로, 다시 시도하면 새 master로 갑니다. 낡은 정도가 그 창에 묶인다는 판단은 강등된 노드가 새 master를 복제한다는 데 기대고 있습니다.

## 보안 경계

- Provider 원본 secret은 gateway가 Provider로 outbound 요청을 만들 때만 사용합니다. 여러 곳을 연결해도 각 key는 자기 Provider로만 나갑니다. 모델 표와 그 export에는 Provider의 이름만 있고 URL과 key는 없습니다.
- Gateway secret은 `kid`와 고엔트로피 secret으로 구성되고, Redis에는 `HMAC-SHA256(LAG_SECRET_PEPPER, raw_secret)` verifier만 저장합니다.
- **로그 리댁션 계약**: 시작 시점에 값이 존재하는 secret(연결된 모든 Provider의 `LAG_PROVIDERS__<NAME>__API_KEY` / `LAG_SECRET_PEPPER` / `LAG_ADMIN_TOKEN`)은 `configure_logging(secrets=[...])` 목록으로 가려집니다. 요청마다 새로 생성되는 값(콘솔 session id, 임시 비밀번호)은 그 목록에 넣을 수 없으므로 구조적 prefix(`lag_cs_`, `lag_tp_`)를 달고 `logging.py`의 패턴 규칙으로 가려집니다 — `lag_sk_`와 같은 방식입니다. **이 값들이 `secrets=[...]`에 없는 것은 의도된 설계입니다.**
- `RedactionFilter`는 `record.msg`와 `record.args`만 치환합니다. `extra={...}`로 넘긴 값은 `LogRecord` 속성이 되어 **가려지지 않으므로**, session id·비밀번호·raw secret을 `extra=`에 넣으면 안 됩니다.

### 콘솔 비밀번호 정책 (ASVS 5.0 §6.2.4)

`POST /console/password`의 `new_password`는 최소 길이(12자) 외에 **레포에 동봉된 흔한 비밀번호 목록**과도 대조되고, 걸리면 `422 {"detail": {"error": "password_too_common"}}`으로 거부됩니다. 사용자는 거부 사유를 받지만 **어느 목록의 몇 위였는지, 아래 세 검사 중 무엇이 걸렸는지는 응답에 남지 않습니다.** `POST /console/login`은 이 목록을 조회하지 않습니다 — 로그인에 적용하면 이 통제 이전부터 쓰던 비밀번호를 가진 계정이 잠기고, 응답이 목록 멤버십 oracle이 됩니다.

**§6.2.4를 문자 그대로 구현하면 아무것도 걸러지지 않습니다.** 조항은 "top 3000 passwords **which match the application's password policy, e.g. minimum length**"를 요구하는데, 동봉 목록의 원본(99,840행) 상위 3000개 중 12자 이상은 **0개**이고 전체를 뒤져도 1,212행뿐입니다(대소문자 변형을 합치면 **1,197개**). 길이로 거른 top-3000 목록은 길이 규칙이 이미 거부하는 것만 담게 되므로, 조항의 문구는 만족하면서 취지는 하나도 만족하지 못합니다.

12자 최소 길이를 실제로 위협하는 건 흔한 비밀번호를 **길이만 채워 늘린** 형태(`password1234`, `qwerty123456`, `p@ssw0rd1234`, `passwordpassword`)입니다. 그래서 목록은 세 방향으로 조회됩니다 — 전부 오프라인, 전부 같은 파일:

| 검사 | 대조 대상 | 목록에서 쓰이는 축 |
|---|---|---|
| 직접 대조 | NFKC + casefold한 입력 그대로 | 정책 부합(12자 이상) 항목 **1,190개**(위 1,197개에서 이메일·접속 정보 꼴 7개를 뺀 수) |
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

### 개발자 콘솔 페이지 전달

`/console`은 외부 origin을 하나도 쓰지 않는 단일 HTML 페이지입니다. 페이지와 함께 오가는 것은 아래가 전부입니다.

| 항목 | 내용 |
|---|---|
| `GET /console` 응답 헤더 | `Content-Security-Policy: <페이지 CSP 전체>; frame-ancestors 'none'`, `X-Frame-Options: DENY`. 헤더 CSP는 아래 meta CSP와 **같은 정책 전체**에 `frame-ancestors 'none'` 하나를 더한 것입니다(#83). 두 정책은 `page.py`의 `CONSOLE_PAGE_CSP` 한 곳에서 만들어지므로 서로 어긋날 수 없고, `tests/security/test_console_page_presentation.py`가 헤더 정책이 같은 페이지의 meta 정책 + `frame-ancestors 'none'`과 정확히 같은지 확인합니다. `frame-ancestors`는 `<meta>` CSP가 담을 수 없어 헤더에만 있습니다 — 1회성 secret과 key 폐기 확인 dialog가 있는 페이지라, 다른 사이트가 iframe에 넣고 그 위를 덮어 누르게 하는 것(clickjacking)을 막습니다. 헤더가 정책 전체를 싣는 것은 문서의 첫 바이트부터 정책이 걸리게 하려는 것이고, meta를 남기는 것은 헤더 없이 저장된 페이지 사본에도 같은 정책이 걸리게 하려는 것입니다 — 브라우저는 둘 다 적용하며 둘은 같은 말을 합니다. `X-Frame-Options`는 `frame-ancestors`를 모르는 브라우저용입니다 |
| 페이지 CSP(meta) | `default-src 'none'; script-src 'sha256-…'; style-src 'sha256-…'; font-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'`. `'unsafe-inline'`은 없습니다. 페이지의 inline `<script>`와 `<style>`은 하나씩이고, 각각 그 내용의 sha256 hash로만 허용되므로 페이지에 끼어든 다른 script·style은 실행되지 않습니다. hash는 `page.py`가 import 시점에 자리표시자를 모두 채운 페이지에서 계산해 `CONSOLE_PAGE_CSP` 한 곳에 넣고, meta와 응답 헤더가 둘 다 그것을 씁니다. 그래서 inline 코드를 고칠 때 손으로 맞출 hash는 없고, `tests/security/test_console_page_presentation.py`가 페이지에서 두 요소를 따로 꺼내 hash를 다시 계산해 meta와 대조합니다. hash는 속성을 허용하지 못하므로 `style="…"` 속성과 inline 이벤트 핸들러(`onclick="…"` 등)는 쓰지 않으며, 같은 테스트가 이를 확인합니다. 폰트 때문에 늘어난 것은 `font-src 'self'` 하나이고, 외부 origin과 `data:`는 없습니다 |
| `/console/*` 응답의 `Cache-Control` | 페이지(`GET /console`)와 글꼴을 뺀 `/console/*`의 **모든 응답**이 `Cache-Control: no-store`입니다(#83). 성공 응답만이 아니라 401·403·404·409·415·422와 `503 console_busy`, 그리고 `app.py`의 예외 처리기가 그리는 Redis failover `503`까지 같습니다 — 한 사람의 session과 key(1회성 secret 포함)에 관한 응답이라 브라우저나 중간 캐시가 남기면 안 되기 때문입니다. 라우트마다 붙이지 않고 `routers/console.py`의 `ConsoleNoStore` middleware가 경로 기준으로 한 번 선언하므로, 나중에 더한 `/console/*` 라우트도 그대로 물려받습니다(라우터 수준의 Origin 검사와 같은 이유). 이 middleware는 관리 앱의 보안 header middleware와 같은 구현(`security_headers.py`의 `SecurityHeaders`)에 콘솔의 규칙 하나만 준 것입니다(#87). 관리 앱은 모든 응답에 framing 거부(`frame-ancestors 'none'`, `X-Frame-Options: DENY`)를 붙이지만 콘솔은 그렇지 않습니다 — 콘솔에서 그 두 header는 페이지 라우트가 `CONSOLE_PAGE_HEADERS`로 붙이는 페이지 응답에만 있습니다. **페이지는 일부러 no-store가 아닙니다**: 스크립트가 묻기 전에는 누구의 정보도 담지 않고, no-store면 back/forward cache에서 빠지는데 그 복원은 `pagehide`가 이미 안전하게 만듭니다(`admin-ui/console-e2e/bfcache.spec.ts`가 HTML은 no-store가 아니고 JSON 응답은 no-store임을 함께 확인). 콘솔에는 `429` 응답이 없습니다(로그인 잠금은 `401 invalid_credentials`로 답합니다). **빠지는 것 둘**: 처리되지 않은 예외의 `500`은 Starlette의 `ServerErrorMiddleware`가 이 middleware 바깥에서 그리므로 no-store가 붙지 않습니다(평문 `Internal Server Error`, session이나 key 정보 없음). 또 예외는 method가 아니라 **경로** 기준이라 `/console`과 글꼴 경로에는 어떤 method로 와도(예: `405`) no-store가 붙지 않습니다. **경로 접두사 아래 서빙은 지원하지 않습니다**: 페이지가 콘솔을 `/console` 절대 경로로 부르기 때문입니다. 대신 `ConsoleNoStore`는 라우팅처럼(`starlette._utils.get_route_path`) `scope["path"]`에서 `scope["root_path"]`를 뗀 경로로 판정하므로, 실수로 준 `--root-path`가 no-store를 조용히 빼지 못합니다. 이 떼기는 공용 `SecurityHeaders`가 어떤 규칙보다 먼저 하므로(`security_headers.py`의 `route_path`, #87) 관리 앱의 header 규칙도 같은 경로로 판정합니다. `tests/unit/test_console_no_store_app.py`, `tests/integration/test_console_no_store.py`, `tests/unit/test_security_headers.py` |
| `GET /console/fonts/pretendard-1.3.9/<파일 이름>` | 화면 글꼴(Pretendard, 관리 앱과 같은 글꼴)을 **같은 origin**에서 서빙합니다. woff2 두 파일, 합계 535,848 B입니다 — `Pretendard-Regular.subset.woff2`(400, 267,096 B)와 `Pretendard-SemiBold.subset.woff2`(600, 268,752 B). 파일마다 영문·숫자·문장부호와 한글 2,780자(KS X 1001의 2,350자 포함)가 들어 있고, 두 파일에 없는 글자(그 밖의 한글 음절, 한자 등)는 그 글자만 시스템 글꼴로 그립니다. 한글과 영문이 실제로 이 파일로 그려지는지는 브라우저 시험이 확인합니다(`admin-ui/console-e2e/font.spec.ts`). 굵기는 400과 600뿐이라 스타일시트도 그 둘만 씁니다. 응답 헤더는 `content-type: font/woff2`, `cache-control: public, max-age=31536000, immutable`, `x-content-type-options: nosniff`입니다. **경로에 버전이 있는 이유**: 1년 immutable 캐시라 한 URL 뒤의 바이트는 바뀌면 안 됩니다. 파일을 바꿀 때는 새 버전 경로와 NOTICE의 버전·sha256을 한 변경에서 함께 바꾸며, 테스트가 경로의 버전을 NOTICE의 Package 행과 대조합니다(`tests/unit/test_console_font_route.py`). 요청한 파일 이름은 기동할 때 읽어 둔 두 파일 가운데서만 찾으므로 다른 이름은 `404 font_not_found`이고, 요청에서 온 경로가 파일 시스템에 닿지 않습니다. 세션 없이 응답합니다. 라우터 수준의 Origin 검사는 이 경로에도 걸리지만 GET은 상태를 바꾸지 않으므로 그대로 통과합니다. 핸들러의 인자는 파일 이름 하나뿐이라 함께 실려 오는 콘솔 쿠키(`path=/console`)를 읽지 않으며 `set-cookie`도 내지 않습니다. 파일이 하나라도 패키지에 없으면 게이트웨이는 import 시점에 기동을 거부합니다(흔한 비밀번호 목록과 같은 fail-fast). 파일은 npm `pretendard` 1.3.9의 **원본 그대로**입니다 — "Pretendard"는 OFL의 Reserved Font Name이라 여기서 subset·병합·변환한 파일에는 쓸 수 없습니다(이 subset은 배포자가 만든 것입니다). 출처·재현 절차·sha256은 [`src/llm_auth_gateway/data/fonts/Pretendard.NOTICE.md`](src/llm_auth_gateway/data/fonts/Pretendard.NOTICE.md), 라이선스는 SIL Open Font License 1.1(OFL-1.1, 같은 폴더의 `Pretendard.LICENSE.txt`)입니다 |
| key 응답의 `remaining_days` | `GET /console/keys`, `POST /console/keys`, `POST /console/keys/{kid}/revoke`가 돌려주는 각 key에 `remaining_days`(정수 또는 `null`)가 있습니다. 활성 key만 값이 있고(남은 시간을 일 단위로 올림 — 활성이면 1 이상), 그 밖의 상태는 `null`입니다. 응답 시점의 서버 시계로 계산하며, 관리 앱의 남은 일수도 같은 함수(`vault.remaining_days`)에서 나옵니다(`tests/unit/test_key_remaining_days.py`). 화면은 이 값이 7 이하인 활성 key에 「만료 임박」 badge를 붙입니다 — 관리 앱 `EXPIRING_SOON_DAYS`와 같은 수이며 테스트로 고정되어 있습니다 |
| 「비밀번호 표시」와 디스크 | 스위치로 드러낸 비밀번호 칸은 브라우저에게 평범한 텍스트 칸이라, Chromium은 그 값을 비정상 종료·재시작 뒤 복원용 session 상태 파일에 **평문으로** 씁니다 — 실측(#83, Chromium 153, 영구 프로필을 SIGKILL로 종료): 드러낸 채 입력한 비밀번호가 몇 초 안에 프로필의 `Sessions/` 파일에 UTF-16으로 남았습니다. 종료된 브라우저는 `pagehide`를 실행하지 않으므로 재마스킹으로는 막을 수 없습니다. 그래서 페이지는 비밀번호로 전달된 칸마다 **드러나 있는 동안만** `autocomplete="off"`를 달고, 다시 가리면 원래 토큰(`current-password`/`new-password` — password manager가 읽는 값)을 돌려줍니다. WHATWG 표준은 autofill field name이 `off`인 칸에 대해 user agent가 "should not remember the control's data"라고 하며([4.10.19.7 Autofill](https://html.spec.whatwg.org/multipage/form-control-infrastructure.html#autofill)), Chromium은 그런 칸을 그 상태에서 뺍니다(같은 실측에서 수정 뒤 미검출, 같은 파일에 쓴 대조용 텍스트 칸 값은 검출). 브라우저 레인의 `session-restore.spec.ts`가 실제 Chromium으로 이를 다시 잽니다. **두 스위치(checkbox)의 `autocomplete="off"`는 표준이 아니라 측정된 Chromium 동작에 기댑니다**: WHATWG는 checkbox에서 `autocomplete`를 "must not be specified and do not apply" 목록에 둡니다([4.10.5.1.15 Checkbox state](https://html.spec.whatwg.org/multipage/input.html#checkbox-state-(type=checkbox))). Chromium 153은 이 속성이 있는 checkbox를 history 이동 뒤 복원하지 않았고(#81 실측, `form-state.spec.ts`), 다른 브라우저는 스위치를 켠 채 복원할 수 있습니다. 그래도 복원되는 것은 가려진 칸 옆의 스위치뿐이고 비밀번호는 아닙니다 — 드러난 칸은 저장되지 않고, 로드할 때와 `pagehide`에서 두 스위치를 끕니다. 표준에 기대는 대안(스위치를 `aria-pressed` 토글 버튼으로 바꿔 복원 대상이 아니게 하기)은 컨트롤의 역할·label 연결·접근성 평가를 바꾸는 일이라 이번에 하지 않았습니다 |
| 화면 motion | 페이지의 motion은 그 `<style>` 하나 안의 CSS뿐입니다(#90). JS를 바꾸지 않고 `style=""` 속성도 쓰지 않아 CSP hash 규칙은 그대로이고, 새 의존성도 없습니다. 지속 시간과 curve는 `:root`의 토큰 넷(`--motion-ease-standard`, `--motion-ease-entrance`, `--motion-fast` 110 ms, `--motion-moderate` 200 ms)에서만 읽고, 관리 앱(`admin-ui/src/index.css`)이 같은 값을 선언합니다. 폐기 확인 dialog는 열릴 때 fade와 약한 scale(0.96→1, `::backdrop`은 fade만), 1회성 secret 패널은 나타날 때 fade와 작은 상승, 버튼은 색 전환과 1px 눌림, `role="alert"`·상태 줄은 글이 생길 때 fade입니다. 모두 `[open]`, `#secret-box`의 `.hidden`, 글 유무처럼 스크립트가 이미 바꾸는 상태에서 시작하므로 `pagehide`나 back/forward cache 복원이 애니메이션 도중의 상태를 남기지 못합니다. `prefers-reduced-motion: reduce`에서는 fade만 남고 scale·상승·눌림이 빠집니다. `transform`·`opacity`·`filter`만 움직이고(버튼 색 전환 제외) 레이아웃 속성은 움직이지 않습니다. `tests/security/test_console_page_motion.py`가 CSS를, `admin-ui/console-e2e/motion.spec.ts`가 실제 브라우저에서 두 모드의 중간 frame을 확인합니다 |
| 1회성 secret의 「복사」 | 「복사」는 secret을 **OS 클립보드**에 넣습니다. 그 뒤에 남는 위험은 아래 [의도적 트레이드오프](#개발자-콘솔의-의도적-트레이드오프)의 **1회성 secret 클립보드 잔존** 행에 있습니다 |
| Enter 제출 | 로그인·key 발급·비밀번호 변경의 입력 묶음은 각각 `<form novalidate>`이고 버튼은 `type="submit"`이라, 칸에서 Enter를 누르면 브라우저가 그 form의 제출 버튼을 누릅니다(#107). 각 동작은 form의 `submit` listener 하나에서만 실행되며 그 첫 문장이 `preventDefault()`라 페이지는 이동하지 않습니다 — CSP의 `form-action 'none'`은 그대로이고, 어떤 입력란에도 `name`이 없어 멈추지 못한 제출이 있더라도 실어 보낼 칸이 없습니다. `novalidate`는 짧은 새 비밀번호 같은 값을 브라우저 말풍선이 아니라 지금처럼 페이지의 검사와 서버 응답이 live region에서 설명하게 둡니다. 꾹 누른 Enter의 반복(`KeyboardEvent.repeat`)은 아무것도 제출하지 않습니다 — 반복마다 로그인을 다시 보내면 잘못된 비밀번호로 1초 남짓 만에 로그인 잠금에 닿기 때문입니다(실측, Chromium: Enter를 누른 채 반복 4번까지 모두 5번의 keydown을 보내면 반복 방지를 꺼 둔 페이지는 로그인 요청 5건, 이 페이지는 1건). key 발급은 **한 번에 하나만** 나갑니다: 그 로그인의 발급 요청이 응답을 기다리는 동안 다시 누르거나 Enter를 치거나 두 번 클릭해도 아무것도 보내지 않습니다(아래 행). 로그인과 비밀번호 변경은 그 전처럼, 버튼을 두 번 누르는 것과 같이 Enter를 따로 두 번 누르면 요청도 두 번 나갑니다 — 진행 중 요청 동안 버튼을 막지 않는다는 기존 설계(`returnToSignIn` 주석)는 그대로입니다. `tests/unit/test_console_page_forms.py`, `admin-ui/console-e2e/enter.spec.ts` |
| secret이 떠 있는 동안의 「발급」 | 1회성 secret 패널이 떠 있는 동안 「발급」은 `disabled`이고 바로 옆에 「secret을 저장하고 패널을 닫으면 새 key를 발급할 수 있습니다.」가 보입니다(#107). 전에는 다시 누르면 패널부터 닫았기 때문에 두 번째 발급이 409로 거절되면 첫 secret을 다시 볼 수 없었습니다. 안내 문구는 버튼의 disabled 상태 하나로 CSS가 보이고 숨기므로 사실과 어긋날 수 없습니다. disabled 버튼은 클릭도 Enter 제출도 받지 않고, 다른 경로로 들어온 제출도 발급 처리기가 패널이 떠 있으면 아무것도 하지 않습니다. disabled인 동안 「발급」은 `aria-describedby`로 그 안내 문구를 가리키며, 이 연결은 disabled와 같은 두 곳(발급 성공, `hideSecretPanel`)에서만 걸고 풉니다 — 마크업에 두면 안내가 숨어 있는 동안에도 설명으로 계산됩니다. **발급 요청은 한 번에 하나**입니다(#107 리뷰): 응답을 기다리는 동안의 두 번째 제출은 무시됩니다. 전에는 project A를 보내고 응답 전에 B로 바꿔 다시 보내면 둘 다 201이라 B의 secret이 A를 덮어 A의 secret은 사라졌고(key A는 활성으로 남음), 같은 project를 두 번 클릭하면 201과 409가 와서 방금 받은 secret 옆에 그 key를 폐기하라는 문구가 섰습니다. 버튼을 막는 대신 그 로그인의 세대 번호(`issuingGeneration`)를 표시해 두고 요청이 어떻게 끝나든(201·409·다른 거절·읽을 수 없는 본문·응답 없음·끝난 로그인의 응답) `finally`에서 자기 표시만 지웁니다 — 포커스가 움직이지 않고, 다른 컨트롤의 규칙도 그대로입니다. 끝난 로그인의 요청은 아무것도 쓰지 못하므로 로그아웃이나 다음 로그인으로 세대가 바뀌면 그 표시는 더 이상 발급을 막지 않고, 끝나지 않는 요청도 다음 로그인을 막지 못합니다. 성공하면 `#issue-error`도 비웁니다. 「다 저장했어요, 닫기」는 물론 패널을 숨기는 모든 경로(로그아웃, `pagehide`, session 종료 teardown, 다음 로그인)가 `hideSecretPanel` 한 곳을 지나며 거기서 「발급」을 돌려줍니다. 발급이 성공하면 포커스는 disabled가 된 「발급」 대신 「복사」로 갑니다(disabled가 된 포커스 버튼은 포커스를 `<body>`로 떨어뜨립니다) — 단 포커스가 발급 form 안이나 `<body>`에 있었을 때만이고, 응답을 기다리는 사이 비밀번호 변경 칸 같은 다른 곳에서 입력하고 있었다면 그 자리를 빼앗지 않습니다. 「복사」는 `aria-describedby`로 패널의 경고(「지금 한 번만 보입니다…」)를 가리킵니다 — 포커스 이동이 같은 순간의 `role="status"` 알림을 화면 낭독기에서 밀어낼 수 있어서입니다. secret 값 자체는 어떤 설명에도 쓰지 않습니다. key 목록을 가리키는 409 문구는 방향어 대신 「내 API key 목록」이라는 이름을 씁니다 — 목록은 1280px 이상에서 옆 칸, 그 아래에서는 위에 있습니다 |
| 「이 key 쓰는 법」 | 「새 API key 발급」 카드에 늘 보이는 안내입니다(#107). base URL은 페이지가 로드될 때 자기 origin(`window.origin`) + `/v1`을 textContent로 씁니다 — 콘솔과 `/v1`은 같은 origin에서 서빙되고 경로 접두사 아래 서빙은 지원하지 않기 때문입니다(위 `Cache-Control` 행). origin이 불투명하면(파일로 저장한 사본을 열면 `window.origin`이 `"null"`) `null/v1` 대신 `<게이트웨이 주소>/v1`이라고 씁니다. `OPENAI_BASE_URL=<origin>/v1`과 `OPENAI_API_KEY=<방금 받은 secret>` 두 줄은 secret 값을 다시 쓰지 않고 자리표시 글자로만 가리키며, streaming 미지원과 LangChain·LangGraph의 `ChatOpenAI(disable_streaming=True)`를 알립니다. 새 요청이나 외부 링크는 없습니다 |
| 700px 미만의 key 표 | 각 key 행이 카드처럼 쌓입니다(#107): 칸마다 한 줄이고 앞에 열 이름(kid, project, label, 상태, 만료)을 CSS 생성 글자로 그립니다. 머리글 행은 `display: none`이 아니라 `.visually-hidden`과 같은 방식으로 숨겨 보조기술은 여전히 `<th>`로 각 칸의 열을 알고, 생성 글자는 빈 대체 텍스트(`content: "…" / ""`)라 두 번 읽히지 않습니다. 이 display 값에서도 Chromium 접근성 트리는 표 그대로입니다(실측 390px: table 1, columnheader 6, row 2, cell 6, 칸 이름에 열 이름 없음). 390px에서 표는 324px 안에 들어가 상태·만료·「폐기」가 가로 스크롤 없이 화면 안에 있습니다(전에는 표 497px, 「폐기」 x=475). 700px 이상은 이 규칙이 적용되지 않아 #94/#96 배치 그대로입니다. `admin-ui/console-e2e/layout.spec.ts` |

### 개발자 콘솔의 의도적 트레이드오프

MVP에서 아래 다섯 가지는 **알고 받아들인 잔여 위험**입니다. 누락이 아니므로, 고치려면 먼저 이 절을 갱신하세요.

| 항목 | 결정 | 근거 |
|---|---|---|
| **CSRF 토큰 없음** | `SameSite=Strict` 쿠키 + 상태변경은 POST + 모든 상태변경 요청의 `Origin` 정확 일치 검사(`LAG_CONSOLE_ALLOWED_ORIGINS`) + 본문을 받는 요청(로그인·key 발급·비밀번호 변경)의 `Content-Type: application/json` 강제로 갈음 | JSON 강제는 단순 폼 전송으로는 만족시킬 수 없고, 교차 사이트 요청은 preflight를 유발하는데 이 앱에는 CORS 미들웨어가 없어 응답하지 않습니다. 본문이 없는 로그아웃·key 폐기와, 쿠키가 함께 실리는 같은 호스트의 다른 포트(same-site)에서 온 요청은 `Origin` 검사가 `403 origin_not_allowed`로 거절합니다. 후속 하드닝 대상 |
| **로그인 가용성 저하 가능** | scrypt 동시 실행을 `console_hash_slots`(환경 변수 **`LAG_CONSOLE_HASH_SLOTS`**, 기본 4)로 제한, 소진 시 `503 console_busy`. 대기열이 없어 초과분은 **즉시 거절**됩니다 — 실측 동시 로그인 4건은 전부 200, **5건부터 1건이 503**, 8건이면 4건, 20건이면 16건이 503입니다. 팀이 커져 동시 로그인이 4를 넘으면 `LAG_CONSOLE_HASH_SLOTS`를 올리세요 — 메모리·CPU 비용은 슬롯 수에 비례하므로 근거 칸의 계산을 함께 보세요 | 대안은 anyio 기본 40스레드가 동시에 해싱하는 것(≈1.25 GiB + CPU 포화)인데, 그러면 게이트웨이의 **본업인 프록시**가 무너집니다. 공유 VM에서 콘솔 로그인 앞에는 상위 rate limiter가 없어 앱 계층에서 홍수 상황의 로그인 가용성은 방어 대상이 아닙니다(ingress의 로그인 속도 제한 `wmah-infra#352`는 [관리 앱](#관리-앱) 공개 포트의 `/auth/login`에만 걸립니다) |
| **per-IP 락아웃 미성립** | 카운터 키 모양은 유지하되 그 성질을 **주장하지 않음** | 앞단 호스트가 외부 포트를 이 호스트로 포워드하면서 **SNAT** 하므로, 앱이 보는 접속 주소(`request.client.host`, nginx의 `$remote_addr`)는 모든 외부 클라이언트에 대해 같은 내부 주소 하나입니다(2026-10-10 실측: nginx access log 최근 2000행 중 1997행이 그 주소, 나머지 3행은 루프백. 다른 공개 포트 두 곳의 ESTABLISHED 피어도 같은 주소). 결과적으로 1차 카운터는 per-username으로 동작하며, 추측 가능한 username은 window 동안 잠길 수 있습니다. 실제 클라이언트 주소는 이 호스트에 도달하지 않으므로 이 호스트 쪽 프록시로는 해소되지 않고, **앞단 호스트가 주소를 넘겨야**(PROXY protocol 또는 그 호스트가 세우는 forwarded 헤더) 해소됩니다. [관리 앱](#관리-앱)도 같은 조건이라 IP 축 카운터 없이 per-user 잠금만 둡니다 |
| **임시 비밀번호 수명주기 없음** | 관리자가 발급/리셋한 임시 비밀번호(`lag_tp_*`)에 **TTL도 최초 로그인 강제 변경도 두지 않기로 결정**. 계정 레코드의 `password_changed_at`은 기록일 뿐 만료 게이트가 아닙니다 | OWASP ASVS 5.0 §6.4.1(L1)은 시스템이 생성한 최초 비밀번호가 "must not be permitted to become the long term password"라고 요구하므로, 이 칸은 **표준 미충족을 알고 수용**한다는 기록입니다([ASVS 5.0 V6](https://github.com/OWASP/ASVS/blob/master/5.0/en/0x15-V6-Authentication.md)). 값 자체의 엔트로피는 쟁점이 아닙니다 — `token_urlsafe(24)` 기반 39자입니다. 발급 경로가 관리자 전용(admin bearer `POST /admin/console/users`, `POST /admin/console/users/{username}/reset`, 또는 [관리 앱](#관리-앱)의 계정 생성·리셋)이라, MVP에서는 만료 강제 대신 **관리자 리셋**으로 대응합니다 |
| **1회성 secret 클립보드 잔존** | 복사는 사람이 「복사」를 누를 때만 일어납니다. 복사가 거부되면 그 사실을 알리고, secret은 화면에 남아 직접 선택할 수 있습니다 | 「복사」가 secret을 OS 클립보드에 넣은 뒤로는 클립보드 기록이나 기기 간 클립보드 동기화에 남을 수 있고, 페이지는 그것을 지울 수 없습니다 |

`X-Forwarded-For`는 **의도적으로 신뢰하지 않습니다**. uvicorn이 리버스 프록시 없이 TLS를 직접 종단하므로 그 헤더는 공격자가 자유롭게 설정할 수 있고, 신뢰하면 카운터 버킷을 무한히 새로 만들 수 있어 락아웃이 무력화됩니다.
- Gateway key lifecycle authority는 durable Redis metadata입니다. 기본 TTL은 약 30일(admin 발급 시 기간 지정 가능 — 범위는 [API 요약](#api-요약))이며, issue/reissue/revoke 이후 상태가 admin metadata에 그대로 남아야 합니다.
- Redis는 MVP의 내부 vault-like registry입니다. 운영에서는 private network, ACL/TLS, backup/dump 접근통제가 필요합니다.
- Shared runtime-vault Phase 1은 [`wmah-key-vault`](https://github.com/wm-agent-harn/wmah-key-vault)가 담당하는 external bootstrap utility입니다. 같은 Redis deployment를 쓰더라도 `runtime_vault` namespace와 별도 ACL user를 사용하며, LAG는 그 API/UI/auth surface를 호스팅하지 않습니다.
- MVP 비범위: SSO/OAuth/RBAC, content filtering, KMS/Vault/HA, streaming(chat completions·Responses SSE 모두), stored-response 조회/삭제 표면(`GET`/`DELETE /v1/responses/{response_id}`), 자동 retry, 한 모델을 여러 Provider에 나누거나 다른 Provider로 넘기는 라우팅, OpenAI 호환 서비스와 Claude API가 아닌 Provider, Claude 모델의 이미지 입력, 운영 dashboard(Grafana·`wmah-ops-console` 소관), in-app sentinel logic.
- **관리자용 웹 화면은 범위 안입니다**(#62 결정으로 이전의 비범위를 번복). 게이트웨이와 별도 프로세스인 [관리 앱](#관리-앱)이며, `/admin/*` bearer 경로(`curl` + `LAG_ADMIN_TOKEN`)도 그대로 둡니다. **개발자 셀프서비스 콘솔**(`/console`)은 또 다른 별개의 화면입니다: 개발자가 자기 계정으로 로그인해 **자기 키만** 발급·폐기하는 화면이고, 관리자 기능은 노출하지 않습니다.
- 콘솔에는 **자기 비밀번호 변경 폼**도 있습니다(`POST /console/password`). 관리자가 발급한 임시 비밀번호를 받은 개발자가 `curl` 없이 화면에서 바로 바꿀 수 있습니다. 변경이 성공하면 `auth_epoch`가 재발급되어 **그 사용자의 모든 세션이 즉시 무효화**되므로(변경을 수행한 탭 포함), 화면은 로그인 폼으로 되돌아가 그 이유와 함께 새 비밀번호로 다시 로그인하도록 안내합니다. 비밀번호 정책(최소 12자·최대 1024자)은 `schemas.py`의 `CONSOLE_PASSWORD_MIN_LENGTH` / `CONSOLE_PASSWORD_MAX_LENGTH` 한 곳에서 나오며 폼도 같은 값을 렌더링하므로, 화면이 서버가 강제하지 않는 정책을 약속할 수 없습니다.
- 콘솔의 **로그아웃**은 `POST /console/logout`이 2xx로 답할 때만 페이지를 새로 불러옵니다(#83). 누르는 순간 화면의 1회성 secret과 드러낸 비밀번호를 지우고, 그 전에 나간 요청의 응답은 무엇도 화면에 쓰지 못하게 하며, 요청 동안 버튼을 막고 「로그아웃하는 중입니다.」를 알립니다. 거절되거나 응답이 없으면 서버 session이 살아 있을 수 있으므로 로그인 화면으로 가지 않고 로그인한 화면을 유지한 채 「로그아웃하지 못했습니다. session이 아직 유효할 수 있으니 다시 시도하세요.」를 알리고 버튼을 돌려줍니다. 이때 key 목록을 다시 읽습니다 — 로그아웃 전에 나간 응답(폐기 성공, 방금 발급한 key 등)은 버려졌으므로 목록을 서버 상태에 맞추고, session이 이미 끝났다면 그 자리에서 로그인 화면으로 돌아갑니다.
- `/v1/responses` 요청 body(Claude 모델은 받지 않습니다)는 `model`을 그 Provider가 아는 이름으로 바꾸는 것 말고는 검사/변형 없이 passthrough합니다. Responses API의 provider 측 저장(`store`, 기본 true)은 호출자 책임입니다.
- 외부 Provider 자격 증명 없이 AC-7 완료를 주장하지 않습니다. Provider E2E blocker는 완료 보고와 별개로 유지합니다.

## 테스트 매트릭스

| Gate | 명령 |
|---|---|
| Static/import | `uv run python -m compileall src tests` |
| Unit | `uv run pytest tests/unit -q` |
| Redis integration | `LAG_TEST_REQUIRE_REDIS=1 uv run pytest tests/integration -q` |
| Security | `LAG_TEST_REQUIRE_REDIS=1 uv run pytest tests/security -q` |
| Provider E2E | `uv run pytest tests/e2e -q -rs` |
| Claude 요청과 답의 모양(SDK 타입과 대조) | `uv run --with anthropic==2.25.0 --with openai==3.76.1 pytest tests/e2e/test_claude_shapes.py -q` |
| 관리 앱 감사(PG) | `LAG_ADMIN_REQUIRE_PG=1 uv run pytest tests/integration -q` |
| 관리 앱 UI | `cd admin-ui && npm ci && npm run build && npm test` |
| 관리 앱 브라우저 E2E | `cd admin-ui && LAG_ADMIN_REQUIRE_E2E=1 npm run e2e` |
| 개발자 콘솔 브라우저 E2E | `cd admin-ui && LAG_CONSOLE_REQUIRE_E2E=1 npm run e2e:console` |

Redis 통합 테스트는 실제 Redis가 필요합니다. `LAG_TEST_REDIS_URL` 또는 `LAG_REDIS_URL`이
없으면 Testcontainers가 Docker로 Redis 컨테이너를 시작합니다. 단 `tests/integration/test_console_no_store.py`와
`test_daily_usage.py`는 Redis를 `REPLICAOF`로 강등하는 시험이 있어(서버 전체가 바뀝니다) 두 변수와 관계없이 **언제나 직접 띄운 컨테이너**를
쓰므로 Docker가 필요합니다. `tests/security`의 일부(secret 누출 검사 등)도 같은 Redis를 씁니다. 컨테이너를 띄우지 못하면 `AC-6 BLOCKED`로 **SKIP하고 종료 코드는 0**입니다 —
`LAG_TEST_REQUIRE_REDIS=1`이 그 SKIP을 실패로 바꿉니다. 검증 기록에는 이 스위치를 켠 결과를 적습니다.

관리 앱의 감사 검색 테스트와 브라우저 E2E는 `wmah-data`의 `V003__lag_audit_schema.sql`을
형제 체크아웃(`../wmah-data/migration`) 또는 `WMAH_DATA_MIGRATION_DIR`에서 읽습니다. 그 파일이나
Docker·`uv`·Chromium이 없으면 **조용히 SKIP**합니다 — `LAG_ADMIN_REQUIRE_PG=1` /
`LAG_ADMIN_REQUIRE_E2E=1`이 그 SKIP을 실패로 바꿉니다. 브라우저 레인의 구성은
[`admin-ui/README.md`](admin-ui/README.md)에 있습니다.

개발자 콘솔(`/console`)의 브라우저 회귀 시험은 관리 앱과 같은 `admin-ui` 도구(Playwright)를 쓰는
**별도 레인**입니다(`admin-ui/console-e2e/`). 실제 게이트웨이(`uv run uvicorn`)를 버리는 Redis
컨테이너 위에 띄우고 Chromium으로 로그인, 발급, 복사, 닫기, 폐기 확인(「유지」·Esc·「key 폐기」),
비밀번호 표시, teardown, 로그아웃(secret을 띄운 채, 서버가 거절할 때와 재시도), 로그아웃 뒤 늦게
도착한 응답, 패널이 바뀐 뒤 끝난 복사, back/forward cache 복원, 드러낸 비밀번호가 Chromium의
session 복원 파일에 남지 않음, 1280px 경계의 열 배치, 화면 motion, 글자를 실제로 그린 글꼴을 확인합니다. #107 뒤로는 세 form의
Enter 제출(이동 없음, 꾹 누른 Enter는 1건), 한 번에 하나인 발급(응답 전 다른 project로 다시 보내기·두 번 클릭 모두 요청 1건, 첫 secret 유지, 409 문구 없음), 응답을 기다리는 동안 비밀번호 칸에서 입력하던 포커스 유지, secret이 떠 있는 동안 막힌 「발급」(클릭·Enter·스크립트 제출 모두
요청 0건, 닫으면 다시 발급), 409 문구, 「이 key 쓰는 법」의 base URL과 두 줄(secret 미노출, 밝은 테마와 어두운
테마·reduced motion 각각), 390·320·699px의 카드 배치와 접근성 트리, 700px의 표 배치도 확인합니다. #129 뒤로는 「내 사용량」의
기간과 합계, 읽는 중·없음·실패의 문장, 다음 사람의 화면, 늦게 온 응답, 열려 있는 폐기 창, 거절된 로그아웃도 확인합니다(`usage.spec.ts`).
PostgreSQL과 migration은 필요 없고 Docker·`uv`·Chromium만 있으면 됩니다. 없으면 SKIP하며,
`LAG_CONSOLE_REQUIRE_E2E=1`이 그 SKIP을 실패로 바꿉니다.

실제 OpenAI 호환 Provider credential이 없으면 Provider E2E(AC-7)는 **BLOCKED**입니다. Claude API의 실제 호출도
key가 없으면 BLOCKED입니다([실행 방법](docs/operations/secret-boundary-and-e2e.md#claude-api-실제-호출)).
BLOCKED는 PASSED가 아니며, 이 README는 streaming, 운영 dashboard,
in-app sentinel logic, AC-7 완료를 범위 안이라고 주장하지 않습니다.

## 개발자 콘솔 접근성

`/console` 페이지는 **WCAG 2.2 Level AA에 적합**합니다(2026-12-16 평가 — 색을 RentalBooking Blue 테마로, 글꼴을 IBM Plex Sans KR로 바꾼 뒤 다시 잰 결과. 2026-12-26에 글꼴을 Pretendard로 바꾸고 글꼴이 바꾸는 항목을, 2026-12-29에 「내 사용량」을 더하고 그 부분을 다시 쟀습니다. 직전 평가 2026-12-05, 최초 평가 2026-08-20).

WCAG 2.2 §5.2.1은 적합성 레벨을 *"met in full"*로 규정하고 §5.2.2는 *"cannot be achieved if part of a web page is excluded"*라고 못박습니다. 따라서 이 선언은 일부 항목만 고친 결과가 아니라 Level A·AA 전 항목을 훑은 결과입니다. 공식 부분 적합성 진술(§5.4 third-party content / §5.5 language)은 둘 다 *"does not conform"*으로 시작하는 비준수 선언이라 여기에 해당하지 않습니다.

| 항목 | 내용 |
|---|---|
| 대상 | `GET /console` 단일 페이지(글꼴 `GET /console/fonts/…`는 이 페이지의 리소스). 로그인 → key 발급과 1회성 secret 복사·닫기 → 확인 dialog를 거친 key 폐기 → 내 사용량 보기 → 비밀번호 변경(성공하면 모든 session에서 로그아웃)까지 이 한 페이지 안에서 닫히므로 §5.2.3(complete processes)상 자기완결적입니다 |
| 범위 밖 | `/admin/*`는 `curl` 전용이라 UI가 없습니다. [관리 앱](#관리-앱)(`admin-ui/`)은 별도 프로세스가 별도 origin에서 서빙하는 별개 페이지라 이 선언에 들지 않으며, **접근성 평가를 하지 않았습니다**. `wmah-ops-console`은 별도 제품입니다 |
| 평가 방법 | 실제 게이트웨이(일회용 Redis)에 Chromium(headless shell 153.0.8010.12)으로 접속한 실측 — 대비·타깃 크기·포커스 표시·포커스 순서·reflow·텍스트 확대(1.4.4)·텍스트 간격(1.4.12)·포커스 가림(2.4.11). 밝은/어두운 테마 각각, 로그인 전·로그인 후·secret 패널 열림(비밀번호 변경 펼침)·폐기 dialog 열림 네 상태에서 잽니다 + 마크업 검사(레이블·role·autocomplete·언어) + 해당없음 판정(미디어·다중 페이지 SC) |
| 회귀 방지 | `tests/security/test_console_page_invariants.py`, `tests/security/test_console_page_presentation.py`, `tests/unit/test_console_page_behaviour.py`, `tests/unit/test_console_page_forms.py`, `tests/unit/test_console_page_usage.py` — **마크업·CSS·스크립트의 모양만** 고정합니다. 아래 측정값은 렌더링 결과라 이 테스트가 지키지 못하므로, CSS를 바꾸면 다시 재야 합니다 |

WCAG 2.2 §5.3은 적합성 선언이 담아야 할 항목을 규정합니다. 그 형식으로 다시 적으면:

| 필수 항목 | 값 |
|---|---|
| 선언 일자 | 2026-12-16(그 뒤 바뀐 항목은 2026-12-23, 2026-12-26, 2026-12-29에 다시 측정) |
| 지침 제목·버전·URI | Web Content Accessibility Guidelines (WCAG) 2.2, W3C Recommendation — https://www.w3.org/TR/WCAG22/ |
| 충족 등급 | Level AA |
| 대상 웹 페이지 | `GET /console` — 개발자 셀프서비스 콘솔 단일 페이지 |
| 의존 기술 | HTML, CSS, JavaScript, WAI-ARIA |

의존 기술은 모두 접근성 지원(accessibility-supported) 기술이며, 스크립트가 비활성일 때 이 페이지는 기능하지 않습니다 — 콘솔은 스크립트에 의존하는 애플리케이션입니다.

최초 감사(2026-08-20)에서 **4건이 실패**했고 모두 수정했습니다. 수정 칸은 지금의 구현입니다.

| SC | 등급 | 실패 내용 | 수정 |
|---|---|---|---|
| 4.1.3 Status Messages | AA | 동적 텍스트가 쓰이는 6곳 중 4곳에 live region이 없었습니다. 가장 무거운 사례는 **1회성 secret** — 한 번만 표시되고 다시 꺼낼 수 없는 값이 보조기술에 무음으로 나타났습니다 | 에러에 `role="alert"`, secret·상태에 `role="status"`를 **정적 마크업에** 선언. secret 영역(`#secret-box`)에는 경고 문구와 secret만 두고, 복사 결과는 그 밖의 `#copy-status`(`role="status"`)에 알립니다 — `role="status"`는 암묵적으로 `aria-atomic`이라 영역 안의 글자가 바뀌면 secret 전체를 다시 읽기 때문입니다(실측: secret을 쓴 뒤 복사 성공·거부를 거치는 동안 `#secret-box` 변경 0건) |
| 4.1.2 Name, Role, Value | A | 키 표의 Revoke 버튼이 전부 접근명 `"Revoke"` 하나였습니다(실측: 버튼 2개, distinct 1개) | 버튼마다 `aria-label="key 폐기: <kid>"` — 보이는 글자 「폐기」를 포함합니다(2.5.3) |
| 1.4.10 Reflow | AA | 320px에서 페이지 전체가 가로 스크롤됐습니다(`scrollWidth` 690). 6열 표는 2차원 레이아웃 예외에 해당하지만 **페이지는 예외가 아닙니다** | 표를 `overflow-x` 컨테이너에 담고 `fieldset { min-width: 0 }`. `overflow-x`만으로는 부족합니다 — fieldset 기본값 `min-inline-size: min-content`가 표의 고유 너비까지 늘어나 스크롤 컨테이너가 내용보다 좁아지지 않습니다. 수정 후 `scrollWidth` 320 |
| 3.3.4 Error Prevention | AA | 키 폐기가 확인 없이 즉시 실행됐습니다. 되돌릴 수 없고, 그 키를 쓰던 모든 소비자를 다시 발급해야 합니다 | 실행 전 확인 절차(SC가 허용하는 reversible / checked / **confirmed** 중 confirmed). 네이티브 `<dialog>`(`showModal()`)가 kid와 결과(되돌릴 수 없음, 그 key를 쓰는 모든 곳이 즉시 인증 실패)를 보여 주고, 결과로 이름 붙인 두 버튼 「유지」(처음 포커스)와 「key 폐기」 중 「key 폐기」만 폐기합니다. **Esc는 취소**이며 포커스는 그 행의 「폐기」 버튼으로 돌아갑니다(실측: Esc 뒤 `POST …/revoke` 0건) |

2026-12-05 재평가에서는 **2건이 실패**하고 **1건의 결함**이 나왔으며, 모두 고친 뒤 다시 쟀습니다.

| SC | 등급 | 실패·결함 내용 | 수정 |
|---|---|---|---|
| 1.4.10 Reflow | AA | 실패. 로그인 후 320px에서 페이지가 다시 가로 스크롤됐습니다(`scrollWidth` 513). 만료 칸의 날짜와 남은 일수 사이에 둔 화면 밖 텍스트(`.visually-hidden`, `position: absolute`)는 기준이 될 위치 지정 조상이 없어 페이지 기준으로 놓였고, 그래서 표 스크롤 컨테이너의 clip을 벗어나 페이지 폭을 늘렸습니다 | `.table-scroll`에 `position: relative` — 그 텍스트의 containing block이 되어 clip 안으로 들어옵니다. 수정 후 네 상태 모두 `scrollWidth` 320 |
| 1.4.3 Contrast (Minimum) | AA | 실패. 입력란 placeholder가 브라우저 기본 회색 한 색(`#757575`)이라 어두운 테마의 당시 배경 `#0E141D`에서 4.01:1이었습니다 | `input::placeholder`에 두 테마 모두 `.note`와 같은 색과 `opacity: 1`. 지금 값은 아래 표에 있습니다 |
| 1.4.4 Resize Text | AA | 결함(브라우저 확대로는 충족). 글자 크기만 키우는 확대(루트 `font-size: 200%`)에서 본문·버튼·입력란이 15px 그대로였고 표 칸만 커졌습니다 — 본문 글꼴 크기가 `15px`로 고정돼 있었습니다 | 본문을 `.9375rem`(기본 크기에서는 그대로 15px)으로 바꾸고, 모든 글꼴 크기를 rem/em으로 고정(`test_every_font_size_follows_the_readers_text_size`). 수정 후 같은 확대에서 본문·버튼·입력란 15→30px |

2026-12-16에 색과 글꼴을 바꾸면서(#99) 아래 항목을 모두 같은 방법으로 다시 쟀습니다. 실패한 항목은 없습니다.

통과한 항목의 실측값입니다. 이 페이지는 `color-scheme: light dark`를 선언하므로 **두 렌더링 모두**가 선언 범위에 들어갑니다 — 둘 다 쟀습니다. 대비는 각 항목에서 잰 값 중 가장 낮은 값입니다.

| 항목 | 밝은 테마 | 어두운 테마 | 요구 |
|---|---|---|---|
| 1.4.3 본문(label·legend·표 칸·「비밀번호 변경」·오류 문구) | 18.57:1 | 14.45:1 | 4.5:1 |
| 1.4.3 상태 줄(카드가 아니라 페이지 배경 위의 글자) | 16.36:1 | 15.72:1 | 4.5:1 |
| 1.4.3 `.note`·표 머리글·「N일 남음」 (13.6px) | 8.26:1 | 7.04:1 | 4.5:1 |
| 1.4.3 placeholder | 8.26:1 | 7.65:1 | 4.5:1 |
| 1.4.3 badge 「활성」 글자/바탕 | 5.25:1 | 5.79:1 | 4.5:1 |
| 1.4.3 badge 「만료 임박」 | 5.79:1 | 4.91:1 | 4.5:1 |
| 1.4.3 badge 「교체됨」·「폐기됨」·「만료됨」 | 6.76:1 | 6.35:1 | 4.5:1 |
| 1.4.3 주 버튼(로그인·발급·비밀번호 바꾸기) | 4.76:1 | 4.76:1 | 4.5:1 |
| 1.4.3 행 「폐기」(파괴적, 테두리형) | 5.74:1 | 6.16:1 | 4.5:1 |
| 1.4.3 dialog 「key 폐기」(파괴적, 채움) | 5.74:1 | 6.87:1 | 4.5:1 |
| 1.4.3 dialog 제목·본문·「유지」 | 18.57:1 | 14.45:1 | 4.5:1 |
| 1.4.3 상단 바(카드와 같은 면): 「로그인 계정」 / 제목·계정 이름·「로그아웃」 | 8.26:1 / 18.57:1 | 7.04:1 / 14.45:1 | 4.5:1 |
| 1.4.3 secret 패널(`#1D262C`, 두 테마 같은 어두운 면): 경고 / secret 값 / 「복사」 / 「다 저장했어요, 닫기」 / 복사 결과 | 5.54 / 15.72 / 4.76 / 13.04 / 6.35 :1 | 5.54 / 15.72 / 4.76 / 13.04 / 6.35 :1 | 4.5:1 |
| 1.4.11 input 테두리(바깥 / 안쪽 배경) | 3.78:1 / 3.78:1 | 3.39:1 / 3.68:1 | 3:1 |
| 1.4.11 「비밀번호 표시」 체크박스 경계 — 픽셀 측정(해제 / 선택) | 4.54:1 / 4.76:1 | 4.62:1 / 3.58:1 | 3:1 |
| 1.4.11 포커스 표시 대 인접 배경 — 계산값 최소(밝은 테마는 페이지 배경 위의 「비밀번호 변경」과 상태 줄, 어두운 테마는 secret 패널 위) | 4.19:1 | 4.28:1 | 3:1 |
| 1.4.11 포커스 표시 — 픽셀 측정(포커스 전후 테두리 밖 1–5px 띠, 바뀐 픽셀 대비의 중앙값) 최소 | 4.12:1 | 4.28:1 | 3:1 |
| 페이지 배경 / 카드 | `#EDF1F5` / `#FFFFFF` | `#0F1418` / `#161D22` | — |

배치·조작 항목은 두 테마에서 같은 결과였습니다.

| 항목 | 결과 | 요구 |
|---|---|---|
| 2.5.8 타깃 크기 | 최소 24×24(「비밀번호 표시」 체크박스). 그 밖의 컨트롤: 「비밀번호 변경」 `<summary>` 594×46.5, 「복사」 56.8×37.3, 「다 저장했어요, 닫기」 146.8×37.3, 「유지」 56.8×37.3, 「key 폐기」 83.8×37.3, 행 「폐기」 46.8×36, 「로그아웃」 82.8×37.3 | 24×24 |
| 2.4.7 포커스 표시 | 네 상태의 Tab 정지점 전부 — 두 테마 각각 32/32(계산값과 픽셀 측정 모두) | 전부 |
| 2.4.3 포커스 순서 | Tab 순서 = DOM 순서 = 읽는 순서, 네 상태 모두 일치. 1280px 이상 두 열에서도 왼쪽 열(「내 API key」 → 「비밀번호 변경」) 다음 오른쪽 열(「새 API key 발급」 → secret 패널)이며 CSS로 순서를 바꾸지 않습니다. 로그인 후: 「로그아웃」 → key 표(스크롤 영역) → 행 「폐기」들 → 「비밀번호 변경」(펼치면 세 입력란 → 「비밀번호 표시」 → 「비밀번호 바꾸기」) → project → label → 「발급」. secret 패널이 떠 있으면 「발급」은 disabled라 Tab이 건너뛰어 label → 「복사」 → 「다 저장했어요, 닫기」이고(#107), 발급 직후 포커스는 「복사」에(발급 form이나 `<body>`에 있었을 때), 닫은 뒤에는 「발급」에 있습니다. dialog가 열리면 Tab은 「유지」와 「key 폐기」만 돕니다(한 바퀴에 한 번 `<body>`를 지남 — 포커스가 브라우저 UI로 나가는 자리이며 JS focus trap은 두지 않았습니다) | 예상 순서 |
| 2.4.11 Focus Not Obscured | 포커스된 요소의 중심을 hit-test하면 그 요소 자신 — 두 테마 각각 32/32. 상단 바는 sticky/fixed가 아닙니다 | 전부 |
| 1.4.10 Reflow | 320px: 네 상태 모두 `scrollWidth` 320. 900px·1280px: 가로 스크롤 없음 | 320 |
| 1.4.4 (i) 640px 뷰포트·기본 글자 크기(1280px 화면의 200% 확대와 같음) | 잘린 글자 0, 겹친 글자 0, 잃은 컨트롤 0, `scrollWidth` 640(네 상태) | 0 |
| 1.4.4 (ii) 1280px·루트 `font-size: 200%`(글자만 확대) | 잘림 0, 겹침 0, 잃은 컨트롤 0. 본문·버튼·입력란 15→30px, 표 칸 12.8→25.6px | 0 |
| 1.4.12 Text Spacing(줄 간격 1.5, 문단 뒤 2em, 자간 .12em, 어간 .16em; 320px·1280px) | `overflow: hidden`/`clip`인 요소(`.visually-hidden` 제외) 중 내용이 넘친 것 0, 잘림·겹침·잃은 컨트롤 0. 입력란보다 긴 값은 예외입니다 — 320px에서 32자 사용자 이름은 칸을 넘으며, 입력란이 원래 그러듯 칸 안에서 스크롤됩니다 | 0 |
| 숨은 영역 도달 | 로그인 전 0, 로그아웃되어 로그인 폼으로 돌아온 뒤 0 | 0 |

#107(2026-12-23)은 form, 「발급」의 disabled 상태, 안내 블록, 700px 미만의 카드 배치를 더했습니다. 그 변경이 닿는 항목만 같은 게이트웨이·Chromium으로 다시 쟀고, 위 표의 다른 값은 2026-12-16 측정 그대로입니다. 실패한 항목은 없습니다.

| 항목 | #107 뒤 실측 | 요구 |
|---|---|---|
| 1.4.3 새 글자 | 「발급」 옆 안내·안내 블록 본문·카드의 열 이름(`.note`·표 머리글과 같은 색) 8.26:1 / 7.04:1, 안내 제목(본문 색) 18.57:1 / 14.45:1, 환경 변수 두 줄(페이지 배경 위 본문 색, 상태 줄과 같은 쌍) 16.36:1 / 15.72:1 — 밝은 / 어두운 테마. disabled 「발급」은 비활성 컨트롤이라 요구 대상이 아닙니다 | 4.5:1 |
| 1.3.1 700px 미만의 표 | Chromium 접근성 트리(CDP)에서 table 1, columnheader 6, row 2, cell 6. 칸 이름은 내용뿐이고 CSS가 그린 열 이름이 붙지 않습니다(390px) | 표 구조 유지 |
| 1.4.10 Reflow | 320px·640px: 네 상태 모두 `scrollWidth`가 뷰포트와 같음. 390px·320px 카드 배치에서 표 `scrollWidth` = 영역 너비(324 / 254) | 320 |
| 1.4.12 Text Spacing | 카드 배치의 열 이름과 값이 겹친 칸 0(320·390·640px) | 0 |
| 1.4.4 글자만 200% | 카드 배치의 열 이름과 값이 겹친 칸 0(320·390·640px), 페이지 `scrollWidth`는 뷰포트와 같음. 700px 미만에서는 한 줄로 두는 kid가 길어져 표가 자기 영역 안에서 가로로 스크롤됩니다(320px에서 422 / 190) — 페이지는 스크롤되지 않고 내용은 영역 안에 남습니다 | 잃은 내용 0 |
| 2.5.8 타깃 크기 | 카드 배치의 행 「폐기」 46.8×36 | 24×24 |
| 2.4.7 포커스 표시 | 네 상태의 Tab 정지점 전부에 계산값 outline(2px solid, `:focus-visible`) — 두 테마 각각. 픽셀 측정은 다시 하지 않았습니다 | 전부 |
| 2.4.3 포커스 순서 | secret 패널이 떠 있는 상태에서 「발급」이 Tab 정지점에서 빠집니다(그 상태의 정지점이 하나 줄어듦). 나머지 순서는 위 표와 같습니다. 발급 응답은 포커스가 발급 form이나 `<body>`에 있을 때만 「복사」로 옮깁니다 | 예상 순서 |
| 4.1.2·4.1.3 설명 | Chromium 접근성 트리(CDP)에서 secret이 떠 있는 동안 「발급」(disabled)의 description은 안내 문구, 「복사」는 패널 경고. 패널을 닫으면 「발급」의 description은 비어 있음 | 연결 |

2026-12-26에 글꼴을 IBM Plex Sans KR에서 Pretendard로 바꿨습니다. 색과 마크업은 그대로라 글자 폭이 바꾸는 항목만 같은 Chromium으로 다시 쟀고(320·390·640·900·1280px, 위의 네 상태), 이전 글꼴도 같은 스크립트로 재서 비교했습니다. 실패한 항목은 없습니다.

| 항목 | Pretendard로 바꾼 뒤 실측 | 요구 |
|---|---|---|
| 2.5.8 타깃 크기 | 최소 24×24 그대로. 위 표의 컨트롤 가운데 「key 폐기」만 83.8×37.3 → 85.8×37.3 | 24×24 |
| 1.4.10 Reflow | 네 상태 모두 `scrollWidth`가 뷰포트와 같음 | 320 |
| 1.4.4 글자만 200%(320·390·640·1280px) | 잘림 0(카드 배치에서 일부러 숨기는 표 머리글 행 제외), 겹침 0, 잃은 컨트롤 0, 페이지 가로 스크롤 없음 | 0 |
| 1.4.12 Text Spacing(320·390·640·1280px) | 잘림 0(같은 행 제외), 겹침 0, 잃은 컨트롤 0. 카드 배치의 열 이름과 값 사이는 최소 21.6px(이전 글꼴 25.6px) | 0 |

2026-12-29에 「내 사용량」을 더했습니다(#129): 기간 버튼 둘, 문장 셋, 다섯 열의 표입니다. 같은 게이트웨이·Chromium으로 로그인한 상태에서 새 부분과 페이지의 폭을 쟀고, 위 표의 다른 값은 그대로입니다. 실패한 항목은 없습니다.

| 항목 | 「내 사용량」 실측 | 요구 |
|---|---|---|
| 1.4.3 글자 | 제목·표 칸·금액·kid·누르지 않은 기간 버튼 18.57:1 / 14.45:1, 안내 문장·표 머리글·칸의 둘째 줄(project와 label, 「N건 제외」) 8.26:1 / 7.04:1, 누른 기간 버튼 4.76:1 / 4.76:1 — 밝은 / 어두운 테마 | 4.5:1 |
| 1.4.11 기간 버튼 | 누르지 않은 버튼의 테두리 3.78:1 / 3.39:1, 누른 버튼의 채움 4.76:1 / 3.58:1. 고른 기간은 색 말고도 굵기와 `aria-pressed`로 나타납니다 | 3:1 |
| 1.4.10 Reflow | 320·640·900·1280px에서 페이지 `scrollWidth`가 뷰포트와 같음. 700px 미만에서도 카드로 바뀌지 않는 표이고, 320px에서는 자기 영역 안에서 가로로 스크롤됩니다(504 / 254) | 320 |
| 1.4.4 글자만 200%(320·640·1280px) | 잘림 0, 겹침 0, 페이지 가로 스크롤 없음. 표 칸 13.6→27.2px, 표는 자기 영역 안에서 스크롤 | 0 |
| 1.4.12 Text Spacing(320·1280px) | 잘림 0, 겹침 0. 표는 자기 영역 안에서 스크롤(571 / 254, 571 / 562) | 0 |
| 2.5.8 타깃 크기 | 「최근 7일」 82.8×37.3, 「최근 30일」 92.8×37.3 | 24×24 |
| 2.4.3 포커스 순서 | key 표와 그 「폐기」들 → 「최근 7일」 → 「최근 30일」 → 사용량 표(스크롤 영역) → 「비밀번호 변경」. 읽는 순서와 같습니다. 사용이 없으면 표가 숨어 정지점이 아닙니다 | 예상 순서 |
| 2.4.7 포커스 표시 | 로그인한 화면의 Tab 정지점 전부에 계산값 outline(2px solid) — 두 테마 각각. 픽셀 측정은 하지 않았습니다 | 전부 |
| 1.3.1·4.1.2 | Chromium 접근성 트리에서 표 이름 「내 사용량」, 스크롤 영역 이름 「내 사용량 표, 가로로 스크롤할 수 있음」, 기간 묶음 이름 「기간」, 고른 기간은 `pressed` | 연결 |

**언어(3.1.1·3.1.2)**: 페이지는 `<html lang="ko">`입니다. 화면에 섞인 영어 낱말(key, kid, project, label, session, secret, API key, base URL, client, streaming)과 코드(`OPENAI_BASE_URL`, `ChatOpenAI(…)`)는 3.1.2가 예외로 두는 *technical terms*라 `lang`을 따로 달지 않습니다.

`#who`(로그인 사용자 표시)에는 live region을 두지 않았습니다. 로그인 성공은 화면 전체가 바뀌는 **컨텍스트 변경**이지 그 자리에서 일어나는 상태 변경이 아니라, 4.1.3이 겨냥하는 대상이 아닙니다.

## Admin audit 한계

- **lifecycle 이벤트의 audit append가 실패하면 요청은 성공하고 그 이벤트는 유실됩니다**(`#1`이 그 반대를 결함으로 판정). 유실은 프로세스 내에서 세어지고, 다음으로 성공한 append 직후 `ledger_gap` 행으로 원장에 신고됩니다 — **재시도는 하지 않습니다**. 정책 전문과 남는 구멍(복구 전 프로세스 사망)은 [stream 계약](docs/operations/usage-stream-contract.md)의 「append 실패 시 무슨 일이 벌어지는가」 절에 있습니다. `/v1/*`의 proxy usage 이벤트는 이 정책 밖이라, append가 실패하면 그 요청이 실패합니다. 모델 표의 변경(`model_lifecycle`)도 예외입니다 — 변경과 이벤트를 한 트랜잭션으로 저장하므로 둘 다 남거나 둘 다 남지 않습니다.
- **콘솔 계정 수명주기**(`console_lifecycle`)도 `/admin/*`로 수행하면 actor가 같은 공유 bootstrap admin principal입니다 — 그 경로로는 「누가 이 계정을 지웠는가」가 "어떤 bootstrap admin이" 수준까지만 답합니다. 관리 앱으로 수행하면 운영자 이름까지 답합니다(아래).
- **`/admin/*` 경로**의 admin lifecycle event actor는 공유 bootstrap admin principal(`bootstrap_admin_bearer` / `bootstrap_admin`)만 기록합니다. 따라서 그 경로의 운영 추적성은 "어떤 secret이 언제 어떤 bootstrap admin 행위로 발급/폐기/재발급됐는가" 수준까지 보장합니다.
- **개발자 셀프서비스 콘솔 경로**는 다릅니다. 콘솔에서 발급/폐기한 key의 lifecycle event actor는 `console_user` + 실제 username을 기록하므로, 그 경로에 한해 **사람 단위 추적**이 성립합니다. `AuditActor.kind`는 `bootstrap_admin_bearer` | `console_user` | `admin_ui`(관리 앱 운영자 — #62) | `gateway_start`(시작할 때 `LAG_MODELS`로 모델 표를 채운 게이트웨이 자신 — #127)이며 기본값은 그대로라 기존 `/admin/*` 기록은 바뀌지 않습니다.
- **[관리 앱](#관리-앱) 경로**도 사람 단위입니다. 키 발급·재발급·폐기, 콘솔 계정 생성·리셋·삭제·오프보딩, 모델 표의 변경 모두 actor `{"kind": "admin_ui", "id": <운영자 이름>}`과 관리 앱 자신의 route(`/api/...`)를 기록합니다.
- 따라서 `/admin/usage`는 네 종류의 actor가 섞인 피드입니다. `actor.kind`로 구분하세요.
- `/admin/*` 경로의 사람 단위 관리자 식별, stronger actor attribution, SSO/OAuth/RBAC는 여전히 후속 보안 작업입니다.
- usage stream은 `wmah-data`의 sink가 커밋 후 7일 마진 `XTRIM`으로 캡합니다([stream 계약](docs/operations/usage-stream-contract.md)). `/admin/usage`는 stream에 남은 entry만 읽으므로(#4) 조회 창도 최근 retention 창(기본 7일)으로 물리적으로 줄어들며, 그 이전 이력은 PG `lag_audit.usage_events`에 있으며 [관리 앱](#관리-앱)의 감사 검색이나 Grafana로 조회합니다.

## 운영 및 협업 문서

| 문서 | 설명 |
|---|---|
| [`docs/operations/secret-boundary-and-e2e.md`](docs/operations/secret-boundary-and-e2e.md) | Provider secret, gateway-issued secret, Redis registry, external runtime-vault bootstrap 경계 |
| [`docs/operations/usage-stream-contract.md`](docs/operations/usage-stream-contract.md) | usage 이벤트 Redis Stream 포맷 계약 — 필드 30종 전수, alias·직렬화 규칙, 호환성 등급, retention/trim 소유권(wmah-data sink) |
| [`wmah-key-vault`](https://github.com/wm-agent-harn/wmah-key-vault) | shared runtime-vault owner와 `wmah-secret` / `wmah-secret-run` bootstrap 경계 |
| [`CONTRIBUTING.md`](CONTRIBUTING.md) | 이 저장소의 공통 이슈/브랜치/PR 규칙 |
