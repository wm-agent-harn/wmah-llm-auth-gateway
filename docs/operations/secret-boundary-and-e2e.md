# Secret Boundary and Provider E2E

## 결론

Provider 원본 secret의 **raw 값**은 Redis, 로그, 응답, gateway-issued secret registry 어디에도 저장하지 않습니다. gateway 프로세스로의 주입은 배포 런타임 환경 변수나 운영 secret store에서 이뤄지며, 주입 출처는 platform 직접 주입 또는 `wmah-secret-run` bootstrap입니다(wmah-key-vault#31로 crown jewel이 여느 vault secret처럼 관리되면서 후자 경로가 열림 — LAG는 항상 secret을 env로 수령하는 env-only consumer로 유지). 그 결과 provider 원본 secret의 **AEAD 암호문**은 shared runtime-vault의 `runtime_vault` namespace에 존재할 수 있으나(raw 값은 여전히 미저장, 복호는 vault-외 master key 필요), gateway-issued secret registry와는 별도이고 같은 Redis deployment를 쓰더라도 shared runtime-vault는 별도 ACL user를 사용합니다. runtime-vault owner는 [`wmah-key-vault`](https://github.com/wm-agent-harn/wmah-key-vault)이며, LAG는 그 API/UI/auth surface를 호스팅하지 않는 external bootstrap consumer입니다.

## Secret 종류와 저장 위치

| Secret 종류 | 예 | 저장 위치 | 이유 |
|---|---|---|---|
| Provider 원본 secret(연결한 Provider마다 하나) | `LAG_PROVIDERS__<NAME>__API_KEY` | env/deployment config·운영 secret store, 또는 `wmah-secret-run` bootstrap(kv#31)으로 gateway runtime에 주입 | raw 값은 Redis·README·client config·로그·registry 미저장; kv#31 이후 AEAD 암호문은 `runtime_vault` namespace에 존재 가능(복호는 vault-외 master key) |
| Gateway-issued secret | `lag_sk_...` | raw secret은 발급 응답에서 1회 반환. Redis에는 HMAC verifier와 metadata만 저장 | 사용자/앱별 발급, 폐기, 사용량 추적용 |
| Runtime-vault encrypted secret | `prod/wm-lag/DATABASE_URL` 같은 runtime secret | shared runtime-vault Redis namespace | `wmah-secret` / `wmah-secret-run` external bootstrap용 ciphertext와 metadata 저장 |
| Runtime-vault master key | 32-byte master key | inherited FD 또는 platform-managed ephemeral credential file | shared runtime-vault decrypt root-of-trust, Redis/LAG 내부에 저장하지 않음 |
| HMAC pepper | `LAG_SECRET_PEPPER` | env/deployment config 또는 운영 secret store | Redis dump만으로 raw gateway secret 검증을 어렵게 함 |
| Admin bootstrap token | `LAG_ADMIN_TOKEN` | env/deployment config 또는 운영 secret store | MVP admin API 보호용 |
| Usage event | subject, kid, route, model, provider 이름, result, status, usage | Redis stream | 사용량 attribution과 감사용. raw secret은 포함하지 않음 |

## Redis의 역할

Redis는 이 MVP에서 두 개의 분리된 plane을 같은 deployment 위에 둘 수 있습니다. 하나는 LAG의 gateway-issued secret verifier/metadata/usage registry이고, 다른 하나는 shared runtime-vault의 encrypted runtime secret namespace입니다. gateway-issued secret verifier/metadata/usage registry는 provider 원본 secret을 저장하지 않고, runtime-vault namespace는 kv#31 이후 provider 원본 secret의 **AEAD 암호문**을 담을 수 있으나 raw 값은 아닙니다(복호는 vault-외 master key).

| 역할 | Redis 사용 여부 | 설명 |
|---|---:|---|
| Gateway-issued secret metadata 저장 | 예 | `kid`, subject, label, status, created/revoked metadata |
| Gateway-issued secret verifier 저장 | 예 | `HMAC-SHA256(LAG_SECRET_PEPPER, raw_secret)`만 저장 |
| Gateway-issued secret revoke 상태 저장 | 예 | per-`kid` 폐기 |
| Runtime-vault ciphertext / activation / audit 저장 | 예 | shared `wmah-key-vault` component가 `runtime_vault` namespace와 별도 ACL user로 관리 |
| Usage event 저장 | 예 | immutable attempt/outcome event |
| 모델 표와 연결된 Provider의 이름 저장 | 예 | `{prefix}:models`, `{prefix}:providers`. Provider의 URL과 key는 어느 쪽에도 없음 |
| Provider 원본 API key raw 값 저장 | 아니오 | 주입 출처 env/deployment 또는 `wmah-secret-run`; kv#31 이후 AEAD 암호문은 `runtime_vault` namespace 가능 |
| HMAC pepper(`LAG_SECRET_PEPPER`) raw 값 저장 | 아니오 | crown jewel — Provider key와 동일: raw 미저장, kv#31 이후 AEAD 암호문은 `runtime_vault` namespace 가능 |


## `.env`를 금지한 이유

`.env` 자체가 항상 나쁜 것은 아닙니다. 로컬 개발에서는 흔합니다. 하지만 이 프로젝트의 목표는 개인의 실수로 Provider secret이 코드베이스나 공유 파일에 노출되는 것을 줄이는 것이므로, MVP에서는 secret 파일을 아예 만들지 않습니다.

| 방식 | 장점 | 위험 | 이 프로젝트 기준 |
|---|---|---|---|
| `.env` | 편함, 로컬 개발에 익숙함 | 실수로 commit, 백업, 공유, 로그 노출 | 금지 |
| `export` | 파일이 남지 않음, 1회 테스트에 적합 | shell history와 프로세스 환경 노출 주의 | 로컬 1회 E2E에 허용 |
| 개인 password manager | 개인별 보관과 복사 주입이 쉬움 | 복사/붙여넣기 실수 주의 | 로컬 반복 개발에 권장 |
| CI secret store | CI 접근제어와 마스킹 제공 | CI 권한과 로그 정책 관리 필요 | CI에 권장 |
| Secret Manager/Vault | 접근제어, 감사, rotation 가능 | 설정 비용 증가 | 운영에 권장 |

[12-Factor Config](https://12factor.net/config)는 deploy마다 달라지는 credential/config를 코드와 분리하고 환경 변수에 저장하는 방식을 권장합니다. [OWASP Secrets Management Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Secrets_Management_Cheat_Sheet.html)는 장기적으로 secret을 중앙화하고 표준화된 secret management로 관리할 것을 권장합니다.

## 상황별 권장 방식

| 상황 | 권장 방식 |
|---|---|
| 지금 로컬에서 1회 AC-7 E2E 테스트 | 현재 shell에 `export LAG_E2E_...=...` |
| 로컬 개발 반복 | 1Password, Bitwarden 등 개인 password manager에서 복사해 shell에 주입 |
| CI | GitHub Actions Secrets, GitLab CI Variables 같은 CI secret store |
| 운영 | AWS Secrets Manager, GCP Secret Manager, Azure Key Vault, HashiCorp Vault, Kubernetes Secret 등 |
| 이 프로젝트 MVP | `.env` 금지, env-only 주입 |

운영 구조는 다음 경계를 유지해야 합니다.

```text
Secret Manager / CI Secret Store / Kubernetes Secret
        |
        v
배포 런타임 환경 변수
        |
        v
LAG gateway process
        |
        v
Provider outbound request
```

## Shared runtime-vault Phase 1 boundary

- runtime-vault owner는 [`wmah-key-vault`](https://github.com/wm-agent-harn/wmah-key-vault) shared component입니다.
- `wmah-secret`과 `wmah-secret-run`은 그 component가 제공하며, `wmah-llm-auth-gateway`가 제공하지 않습니다.
- LAG는 `/runtime-vault/*` route family, runtime-vault UI, runtime-vault auth surface, startup bootstrap을 호스팅하지 않습니다.
- gateway runtime이 runtime-vault-managed secret을 쓰더라도 주입은 `wmah-secret-run -- <gateway command>` 형태의 external bootstrap으로만 일어납니다.
- `wmah-secret-run` provenance는 manifest/path가 아니라 host-owned `WM_RUNTIME_VAULT_RUNNER_PROVENANCE`로 고정하며 값은 `gateway_bootstrap` 또는 `batch_bootstrap`만 허용합니다.
- `wmah-secret-run`은 manifest load와 secret resolution 전에 `ACL WHOAMI`로 Redis principal을 검증하고, provenance/principal mismatch면 fail-closed 합니다.


## AC-7 Provider E2E 실행

AC-7은 실제 OpenAI-compatible Provider credential이 있어야만 통과할 수 있습니다. credential이 없으면 `BLOCKED`이며 `PASSED`가 아닙니다. 시험은 이 Provider 하나를 연결한 게이트웨이를 띄우고, 모델을 모델 표에 더한 뒤 부릅니다. Provider가 여럿이면 Provider마다 값을 바꿔 한 번씩 실행합니다.

로컬 shell에서만 다음 값을 주입합니다. 파일로 저장하지 않습니다.

```bash
export LAG_E2E_PROVIDER_BASE_URL="https://api.openai.com"
export LAG_E2E_PROVIDER_API_KEY="<provider-original-api-key>"
export LAG_E2E_MODEL="<provider-supported-model>"

uv run pytest tests/e2e -q -rs
```

OpenAI 외 Provider를 쓰는 경우 `LAG_E2E_PROVIDER_BASE_URL`과 `LAG_E2E_MODEL`은 해당 Provider의 OpenAI-compatible API 문서에 맞춥니다. `LAG_E2E_MODEL`은 그 Provider가 아는 이름입니다(Azure면 deployment 이름). key에는 [같은 규칙](../configuration.md#provider-연결)이 적용됩니다.

## Claude API 실제 호출

`tests/e2e/test_claude_chat_completions.py`는 진짜 Claude API를 부릅니다. 비용이 듭니다. 아래 셋 중 하나라도 없으면 까닭을 말하고 건너뛰며, 이때도 `BLOCKED`이지 `PASSED`가 아닙니다.

```bash
export LAG_E2E_ANTHROPIC_BASE_URL="https://api.anthropic.com"
export LAG_E2E_ANTHROPIC_API_KEY="<provider-original-api-key>"
export LAG_E2E_ANTHROPIC_MODEL="<claude-model>"

uv run pytest tests/e2e/test_claude_chat_completions.py -q -rs
```

시험은 셋입니다: 글 하나, 도구를 두 번 이상 쓰고 새 질문으로 이어 가는 대화, `json_schema`. 도구 시험은 Claude가 추론을 한 번도 하지 않으면 확인한 것이 없으므로 실패합니다. 그때는 다시 돌리거나 스스로 추론하는 모델로 돌립니다.

나머지는 손으로 부릅니다. 공식 문서만으로 정할 수 없던 것들입니다. 결과가 다르면 이슈로 남깁니다.

| 호출 | 확인할 것 |
|---|---|
| 도구를 쓴 대화에서 system 한 글자를 바꿈 | `400 reasoning_details_rejected`. 추론을 검사하는 모델에서만 납니다 |
| Claude가 받지 않는 키워드(예: `minimum`)가 든 `json_schema` | 오류 문구만 보고 고칠 수 있는지 |
| `stop`에 답에 나올 말을 넣음 | 답이 그 말 앞에서 끝나는지 |
| 대화 중간의 system, 도구 결과 바로 뒤의 system | 200인지, 지시를 따르는지 |
| 긴 system으로 5분 안에 두 번 | 첫 번째의 `cache_write_tokens`와 두 번째의 `cached_tokens`가 0보다 큰지 |
| 공백뿐인 user 글과 도구 결과 | 오류가 나는지, 나면 그 모양 |
| 앞뒤 공백을 다듬어 돌려보낸 assistant 메시지. 글 뒤에 추론이 있는 답이어야 합니다 | 200인지 |

## 테스트 결과 공유 규칙

| 공유해도 되는 것 | 공유하면 안 되는 것 |
|---|---|
| pytest 통과/실패 출력 | Provider API key 원문 |
| HTTP status, sanitized error category | `Authorization` header 값 |
| 사용한 Provider 이름과 모델명 | `.env` 파일 내용 |
| AC-7이 BLOCKED인지 PASSED인지 | Redis URL에 credential이 포함된 경우 원문 URL |

## 현재 완료 상태 표현

실제 Provider credential이 없으면 다음처럼 보고합니다.

```text
Local Redis/auth/security/provider-boundary gates passed.
AC-7 is BLOCKED pending real OpenAI-compatible provider credentials.
Full MVP completion is not claimed.
```

Claude API의 key가 없으면 한 줄을 더합니다.

```text
Claude was checked against a fake Messages API only. Calls to the real one are BLOCKED.
```

다음 표현은 금지합니다.

```text
MVP complete.
AC-7 passed.
E2E verified.
```

## 핵심 구분

| 질문 | 답 |
|---|---|
| `.env`가 일반적인가? | 로컬 개발에서는 흔함 |
| `.env`가 안전한가? | 관리 실수에 취약함 |
| `export`가 일반적인가? | 로컬 1회 실행/테스트에는 흔함 |
| `export`가 운영 secret 관리 방식인가? | 단독으로는 부족함 |
| 실무 운영 권장 방식은? | Secret Manager, Vault, CI secret store에서 런타임 주입 |
| Redis를 Key Vault처럼 쓰기로 했나? | Gateway-issued secret registry와 shared runtime-vault namespace를 같은 deployment에 둘 수는 있다. 단 runtime-vault owner는 `wmah-key-vault`이고 LAG는 external bootstrap consumer다. |
| Provider 원본 API key raw 값을 Redis에 넣나? | 아니오(raw 값). kv#31 이후 그 AEAD 암호문은 `runtime_vault` namespace에 존재 가능; 주입은 env 또는 `wmah-secret-run` |
