# Secret Boundary and Provider E2E

## 결론

Provider 원본 secret의 **raw 값**은 Redis, 로그, 응답, LAG gateway-issued secret registry 어디에도 저장하지 않습니다. **현재(Phase 1)** provider 원본 secret은 배포 런타임 환경 변수나 운영 secret store에서 gateway 프로세스에만 주입합니다(이 배치가 영구 불변은 아니며 단계별 변화는 아래 "Secret 배치의 단계별 궤적" 절 참조). Gateway-issued secret registry와 별도로, 같은 Redis deployment를 쓰더라도 shared runtime-vault는 `runtime_vault` namespace와 별도 ACL user를 사용합니다. 다만 Phase 1 runtime-vault owner는 [`wmah-key-vault`](https://github.com/wm-agent-harn/wmah-key-vault)이며, LAG는 그 API/UI/auth surface를 호스팅하지 않는 external bootstrap consumer입니다.

## Secret 종류와 저장 위치

| Secret 종류 | 예 | 저장 위치 | 이유 |
|---|---|---|---|
| Provider 원본 secret | OpenAI API key, OpenAI-compatible Provider key | env/deployment config 또는 운영 secret store에서 gateway runtime으로 주입 | gateway만 알아야 하며 Redis, README, client config, 로그에 저장하지 않음 |
| Gateway-issued secret | `lag_sk_...` | raw secret은 발급 응답에서 1회 반환. Redis에는 HMAC verifier와 metadata만 저장 | 사용자/앱별 발급, 폐기, 사용량 추적용 |
| Runtime-vault encrypted secret | `prod/wm-lag/DATABASE_URL` 같은 runtime secret | shared runtime-vault Redis namespace | `wm-secret` / `wm-secret-run` external bootstrap용 ciphertext와 metadata 저장 |
| Runtime-vault master key | 32-byte master key | inherited FD 또는 platform-managed ephemeral credential file | shared runtime-vault decrypt root-of-trust, Redis/LAG 내부에 저장하지 않음 |
| HMAC pepper | `LAG_SECRET_PEPPER` | env/deployment config 또는 운영 secret store | Redis dump만으로 raw gateway secret 검증을 어렵게 함 |
| Admin bootstrap token | `LAG_ADMIN_TOKEN` | env/deployment config 또는 운영 secret store | MVP admin API 보호용 |
| Usage event | subject, kid, route, model, result, status, usage | Redis stream | 사용량 attribution과 감사용. raw secret은 포함하지 않음 |

## Redis의 역할

Redis는 이 MVP에서 두 개의 분리된 plane을 같은 deployment 위에 둘 수 있습니다. 하나는 LAG의 gateway-issued secret verifier/metadata/usage registry이고, 다른 하나는 shared runtime-vault의 encrypted runtime secret namespace입니다. 둘 다 provider 원본 secret 저장소는 아닙니다.

| 역할 | Redis 사용 여부 | 설명 |
|---|---:|---|
| Gateway-issued secret metadata 저장 | 예 | `kid`, subject, label, status, created/revoked metadata |
| Gateway-issued secret verifier 저장 | 예 | `HMAC-SHA256(LAG_SECRET_PEPPER, raw_secret)`만 저장 |
| Gateway-issued secret revoke 상태 저장 | 예 | per-`kid` 폐기 |
| Runtime-vault ciphertext / activation / audit 저장 | 예 | shared `wmah-key-vault` component가 `runtime_vault` namespace와 별도 ACL user로 관리 |
| Usage event 저장 | 예 | immutable attempt/outcome event |
| Provider 원본 API key 저장 | 아니오 | env/deployment config 전용 |
| HMAC pepper 저장 | 아니오 | env/deployment config 전용 |


## Secret 배치의 단계별 궤적 (Phase 1 → Phase 2a)

위 "Secret 종류와 저장 위치" · "Redis의 역할" 표는 **현재(Phase 1)** 기준입니다. 크라운주얼 3종(`LAG_PROVIDER_API_KEY`, `LAG_SECRET_PEPPER`, `LAG_ADMIN_TOKEN`)을 runtime-vault 밖에 두고 platform(예: systemd)으로만 주입하는 것은 영구 불변량이 아니라 단계적 배치의 첫 단계입니다. 이 배치는 `wmah-key-vault` 쪽 `manifest.py`의 `RUNTIME_VAULT_FORBIDDEN_ENV_VARS`가 강제합니다.

`wmah-key-vault`의 설계 결정([wmah-key-vault#1](https://github.com/wm-agent-harn/wmah-key-vault/issues/1) · [#3](https://github.com/wm-agent-harn/wmah-key-vault/issues/3), 2026-07-06):

- 크라운주얼은 **별도 계층이 아니다.** same-host platform 주입은 얇은 격리에 불과하고(master key + Redis read를 얻을 만큼 호스트를 장악한 공격자는 `/run/credentials/`도 읽음), 현실 위협(앱 프로세스 탈취, 스코프 제한 운영자)은 경로-스코프 RBAC이 담당한다. 진짜 별개-도메인 격리(외부 KMS/HSM)는 현재 과함.
- **master key만 영구 vault-외 예외**다 — 자기를 자기로 암호화할 수 없는 부트스트랩 예외이며, "크라운주얼 계층"이 아니다.
- key-vault **Phase 2a(경로-스코프 read 인가)**가 서면 크라운주얼은 **RBAC-스코프 vault 테넌트로 편입**되고, `manifest.py`의 `LAG_*` 주입 배제는 해제된다(보편 `PATH`/`LD_*`/`PYTHONPATH`/inherited-FD 실행환경 보호는 유지).

**LAG 관점에서 이때 바뀌는 것은 한 가지다:** provider key·pepper·admin token의 **raw 값은 여전히** Redis·로그·응답·LAG registry에 저장되지 않지만, 그 **AEAD 암호문**이 shared runtime-vault Redis namespace에 존재하게 되고 복호는 vault-외 master key로만 가능해진다. LAG는 전 단계에서 **env-only consumer**로 유지된다 — 주입 출처가 platform(Phase 1)에서 `wm-secret-run`(Phase 2a)으로 바뀔 뿐, 게이트웨이는 항상 secret을 환경 변수로 받는다. 결정 원본은 `wmah-key-vault`가 소유하며, 이 문서는 그 궤적을 참조·정합만 한다.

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
- `wm-secret`과 `wm-secret-run`은 그 component가 제공하며, `wmah-llm-auth-gateway`가 제공하지 않습니다.
- LAG는 `/runtime-vault/*` route family, runtime-vault UI, runtime-vault auth surface, startup bootstrap을 호스팅하지 않습니다.
- gateway runtime이 runtime-vault-managed secret을 쓰더라도 주입은 `wm-secret-run -- <gateway command>` 형태의 external bootstrap으로만 일어납니다.
- `wm-secret-run` provenance는 manifest/path가 아니라 host-owned `WM_RUNTIME_VAULT_RUNNER_PROVENANCE`로 고정하며 값은 `gateway_bootstrap` 또는 `batch_bootstrap`만 허용합니다.
- `wm-secret-run`은 manifest load와 secret resolution 전에 `ACL WHOAMI`로 Redis principal을 검증하고, provenance/principal mismatch면 fail-closed 합니다.


## AC-7 Provider E2E 실행

AC-7은 실제 OpenAI-compatible Provider credential이 있어야만 통과할 수 있습니다. credential이 없으면 `BLOCKED`이며 `PASSED`가 아닙니다.

로컬 shell에서만 다음 값을 주입합니다. 파일로 저장하지 않습니다.

```bash
export LAG_E2E_PROVIDER_BASE_URL="https://api.openai.com"
export LAG_E2E_PROVIDER_API_KEY="<provider-original-api-key>"
export LAG_E2E_MODEL="<provider-supported-model>"

uv run pytest tests/e2e -q -rs
```

OpenAI 외 Provider를 쓰는 경우 `LAG_E2E_PROVIDER_BASE_URL`과 `LAG_E2E_MODEL`은 해당 Provider의 OpenAI-compatible API 문서에 맞춥니다.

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
| Provider 원본 API key를 Redis에 넣나? | 아니오. env/deployment config 전용 |
