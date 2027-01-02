# 실행과 설정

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
| `LAG_CONSOLE_HASH_SLOTS` | 선택 | `4` | 동시에 실행 가능한 scrypt 해시 수 상한. 초과 요청은 대기 없이 `503 console_busy`입니다 — 동시성 한계는 [의도적 트레이드오프](security-boundary.md#개발자-콘솔의-의도적-트레이드오프) 표를 보세요 |
| `LAG_CONSOLE_SESSION_TTL_SECONDS` | 선택 | `28800`(8시간) | 개발자 콘솔 세션 TTL |
| `LAG_CONSOLE_LOCKOUT_THRESHOLD` | 선택 | `5` | 1차 락아웃 카운터(`username` + IP 해시) 임계 실패 횟수. 로그인 성공 시 초기화됩니다 |
| `LAG_CONSOLE_LOCKOUT_GLOBAL_THRESHOLD` | 선택 | `50` | 2차 락아웃 카운터(`username` 단위) 임계 실패 횟수. 분산 시도에 예산을 새로 주지 않기 위해 **성공해도 초기화하지 않습니다** |
| `LAG_CONSOLE_LOCKOUT_WINDOW_SECONDS` | 선택 | `900`(15분) | 락아웃 window 길이. 첫 실패 시점에 고정되며(`EXPIRE ... NX`) 슬라이딩하지 않습니다 |
| `LAG_MODELS` | 선택 | (빈 값) | **이전 버전에서 옮길 때만** 씁니다. 모델 표가 비어 있고 Provider가 정확히 하나 연결되어 있으면, 시작할 때 이 이름들(공백 구분)로 표를 한 번 채웁니다. 이름 규칙에 어긋나는 것이 있으면 기동이 실패합니다. 채운 뒤에는 지우세요 — [Provider가 하나이던 버전에서 옮기기](models.md#provider가-하나이던-버전에서-옮기기) |

Redis 대상은 **`LAG_REDIS_CANDIDATES`와 `LAG_REDIS_URL` 중 최소 하나**가 필요합니다. 둘 다
비어 있으면 설정 검증이 실패합니다. 게이트웨이는 시작할 때 Redis에 씁니다(연결된 Provider의 이름). 그래서
`LAG_REDIS_URL` 하나만 주었는데 그것이 읽기 전용 복제본이면 `ReadOnlyError`로 기동이 실패합니다.
**Redis 7.0 이상**이어야 합니다. 그보다 낮으면 호출은 되지만 콘솔의 [내 사용량](models.md#콘솔의-내-사용량)이
답하지 못하고, 로그에 `lag_daily_usage_failed: KeyError`가 남습니다.

설정은 환경 변수에서만 로드합니다. `.env`, `*.key`, `id_rsa`, `credentials.json` 파일은
사용하지 않습니다.

### Provider 연결

Provider마다 변수 두 개를 둡니다. OpenAI 호환 서비스면 무엇이든, 몇 곳이든 됩니다. Claude API는 변수가 하나 더
있습니다([Claude API 연결](#claude-api-연결)). Provider를 더하거나 바꾸면 재시작해야 하고, 모델은 재시작 없이
더합니다([모델 관리](models.md#모델-관리)).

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
- **모델**: [모델 표](models.md#모델-관리)에 더할 때 `max_output_tokens`를 적습니다. 요청에 최대 출력이 없으면 이 값(21,333까지)을
  보냅니다. 이미지 입력은 받지 않으므로 `features`에 `vision`은 적지 않습니다.
- **되돌릴 때**: Claude를 모르는 이전 버전은 `KIND`가 있으면 기동하지 않습니다. 이 변수 셋을 먼저 지웁니다.

자세한 secret 경계, 로컬 E2E 주입 절차, 운영 secret store 기준은
[`docs/operations/secret-boundary-and-e2e.md`](operations/secret-boundary-and-e2e.md)에
문서화되어 있습니다.

## Shared runtime-vault boundary

Runtime-vault는 별도 shared component인 [`wmah-key-vault`](https://github.com/wm-agent-harn/wmah-key-vault)가
external bootstrap only로 담당하며, LAG 프로세스는 계속 env-only consumer로 유지합니다.

- Phase 1 runtime-vault owner는 [`wmah-key-vault`](https://github.com/wm-agent-harn/wmah-key-vault) shared component입니다.
- `wmah-secret` / `wmah-secret-run`은 그 shared component가 제공하며, LAG가 제공하지 않습니다.
- LAG는 `/runtime-vault/*` route family, runtime-vault UI, runtime-vault auth surface, startup bootstrap을 호스팅하지 않습니다.
- gateway deployment가 runtime-vault-managed secret을 쓰더라도, secret 주입은 `wmah-secret-run -- <gateway command>` 형태의 external bootstrap으로만 일어납니다.
