# HTTP API

## API 요약

| API | 인증 | 설명 |
|---|---|---|
| `POST /admin/secrets` | `Authorization: Bearer <admin-token>` | `owner`, `team` 필수와 `project`, `label`, `ttl_days` 선택 필드로 gateway secret을 발급합니다. raw secret은 이 응답에서 한 번만 반환됩니다. |
| `POST /admin/secrets/{kid}/reissue` | admin bearer | 명시적 재발급입니다. 기존 key를 atomically **supersede** 하고 새 raw secret을 한 번만 반환합니다. 선택 body `{"ttl_days": N}`으로 새 key의 기간을 정하며, 생략하면 기존 key의 기간을 물려받습니다. `{"keep_old_key": true}`이면 기존 key를 바로 막지 않고 최대 24시간 더 유지합니다(아래 「교체 유예」). 응답의 `replaced_key`는 기존 key의 metadata입니다. |
| `GET /admin/secrets` | admin bearer | secret metadata 조회. raw secret/verifier hash는 반환하지 않고 lifecycle metadata를 유지합니다. |
| `POST /admin/secrets/{kid}/revoke` | admin bearer | 해당 `kid`만 폐기합니다. |
| `GET /admin/usage` | admin bearer | proxy usage, admin lifecycle audit, 콘솔 계정 수명주기(`console_lifecycle`) audit, 모델 표의 변경(`model_lifecycle`), 그리고 원장 자신의 결손 신고(`ledger_gap`)를 함께 읽는 운영 조회면입니다. 각 row는 `event_kind` discriminator를 가지며 `limit`, `event_kind`, `action`, `kid`, `owner`, `team`, `project`, `correlation_id`([요청 번호](client-guide.md#x-request-id와-재시도)) exact-match AND filter를 지원합니다. 조건에 맞는 이벤트 가운데 **가장 최근 `limit`개**(기본 100, 최대 1000)를 **오래된 순**으로 돌려줍니다. usage stream이 7일 마진으로 트림되므로 **최근 retention 창(기본 7일) 실시간 조회면**이며, 전체 이력은 PG `lag_audit`([관리 앱](admin-app.md#관리-앱)의 감사 검색, Grafana)가 담당합니다([stream 계약](operations/usage-stream-contract.md)). |
| `GET`·`POST /admin/models`, `POST /admin/models/edit`·`/stop`·`/resume`, `GET /admin/models/export`, `POST /admin/models/import` | admin bearer | 호출자에게 제공할 모델의 목록, 추가, 수정, 중지, 다시 제공, 내보내기, 가져오기입니다. [모델 관리](models.md#모델-관리) 참조 |
| `POST /v1/chat/completions` | `Authorization: Bearer <gateway-issued-secret>` | OpenAI 호환 비스트리밍 chat completions 프록시입니다. 요청은 body의 `model`에 적힌 모델의 Provider 한 곳으로만 가고, 제공하지 않는 모델이면 어디에도 보내지 않고 `404 model_not_found`로 답합니다. OpenAI 호환 Provider에는 body를 그대로 보냅니다. 바꾸는 것은 `model`(그 Provider가 아는 이름으로)과, 대화에 Claude의 답이 있을 때 거기 붙은 게이트웨이의 `reasoning_details` 항목을 빼는 것뿐입니다. Claude 모델이면 요청과 답을 Claude API의 형식과 서로 바꿉니다([Claude 모델을 부를 때](client-guide.md#claude-모델을-부를-때)). Provider의 상태 코드와 body, 그리고 `retry-after`·`retry-after-ms` 헤더만 전달합니다. body의 문자열 값과 JSON 객체의 필드 이름에 게이트웨이 자신의 비밀값(연결된 모든 Provider의 key, admin token, pepper, `lag_sk_`·`lag_cs_`·`lag_tp_` 모양의 값)이 들어 있으면 그 부분만 `[REDACTED]`로 가리고, 나머지는 바꾸지 않습니다. 단, Provider의 401·402·403은 게이트웨이의 자격 증명, 결제, 접근이 거부된 것이므로 전달하지 않고 `502 upstream_auth_error`로 답합니다. |
| `POST /v1/responses` | `Authorization: Bearer <gateway-issued-secret>` | OpenAI 호환 비스트리밍 Responses API 프록시입니다. chat completions와 동일한 인증/감사/오류 계약을 따르며, usage 이벤트는 `action=responses`로 기록됩니다. Claude 모델은 이 경로로 부를 수 없습니다(`400 responses_unsupported`). |
| `GET /v1/models` | `Authorization: Bearer <gateway-issued-secret>` | 지금 제공하는 모델을 이름순으로, OpenAI list 형식으로 반환합니다. Provider의 목록을 프록시하지 않습니다. 인증 실패는 usage에 `action=models`로 기록되고 성공은 기록되지 않습니다. |
| `/v1/*` 공통 | — | 모든 응답에 `x-request-id` 헤더, 모든 오류가 OpenAI 형식 envelope(`message`·`type`·`param`·`code` + `correlation_id`)입니다. 등록되지 않은 `/v1/*` 경로도 같은 envelope의 `404 not_found`입니다. [클라이언트 빠른 시작](client-guide.md#클라이언트-빠른-시작) 참조 |
| `POST /admin/console/users` | admin bearer | 콘솔 계정을 만듭니다(`username`, `team` 필수). 임시 비밀번호(`temporary_password`)는 이 응답에서 한 번만 반환됩니다. |
| `GET /admin/console/users`, `GET /admin/console/users/{username}` | admin bearer | 콘솔 계정 목록과 단건 조회. 비밀번호 hash와 salt는 반환하지 않습니다. |
| `POST /admin/console/users/{username}/reset` | admin bearer | 새 임시 비밀번호를 한 번만 반환합니다. 그 계정의 기존 세션은 모두 무효가 되고, 그 세션이 보내 처리 중이던 비밀번호 변경도 `401`로 끝납니다. |
| `DELETE /admin/console/users/{username}` | admin bearer | 계정만 삭제합니다. 그 사람의 활성 key는 폐기하지 않으므로, 따로 폐기하거나 만료될 때까지 유효합니다. key까지 폐기하려면 아래 offboard를 씁니다. |
| `POST /admin/console/users/{username}/offboard` | admin bearer | 그 사람의 활성 key를 모두 폐기하고 계정을 삭제한 뒤 폐기한 `kid` 목록을 반환합니다. 폐기하지 못한 key가 있으면 `500 offboard_incomplete`로 남은 `kid`와 계정 삭제 여부를 알립니다. |
| `GET /console`, `/console/*` | 콘솔 세션 쿠키(페이지·글꼴·로그인·로그아웃 제외) | 개발자 콘솔 페이지와 그 API(로그인·로그아웃·세션 확인·자기 key 목록·발급·폐기·[자기 사용량](models.md#콘솔의-내-사용량)·비밀번호 변경). 상태 변경 요청은 `LAG_CONSOLE_ALLOWED_ORIGINS`에 있는 `Origin`이 필요합니다. [페이지 전달](security-boundary.md#개발자-콘솔-페이지-전달) 참조 |
| `GET /healthz` | 없음 | `{"status": "ok"}`를 반환합니다. Redis와 Provider 상태는 확인하지 않습니다. |

- `POST /admin/secrets` payload는 `owner`, `team` 필수와 `project`, `label`, `ttl_days` 선택 필드만 사용합니다.
- **key 기간(`ttl_days`)**: 정수 일수 1~365, 생략하면 30일입니다. 범위를 벗어나면 `422`이고 key는 만들어지지 않습니다. 환경변수로 들고 다니는 서비스 key처럼 30일마다 교체하기 어려운 경우를 위한 것이며, 정해진 기간은 응답과 `GET /admin/secrets`의 `expires_at`으로 확인합니다(교체 유예 중인 key의 `expires_at`은 앞당겨진 시각입니다). 재발급은 `ttl_days`를 주지 않으면 **기존 key의 기간(`expires_at − created_at`)을 그대로** 씁니다 — 90일 key를 재발급했는데 30일로 줄어드는 일이 없도록 하기 위함입니다. **개발자 콘솔(`POST /console/keys`)에서 직접 발급하는 key는 30일 고정**이며, 콘솔 요청에 `ttl_days`를 넣으면 `422`입니다. 기간은 관리자가 정합니다.
- 기본 no-overlap 범위는 `(owner, team, project)`입니다. 동일 scope의 활성 key가 이미 있으면 revoke, expiry, explicit reissue 전까지 중복 발급하지 않습니다. 교체 유예를 고른 재발급만 예외이며, 한 scope에서 동작하는 key는 최대 둘입니다.
- **교체 유예(`keep_old_key`)**: 재발급은 옛 key를 바로 막습니다. `{"keep_old_key": true}`를 보내면 옛 key가 24시간 더 동작하고 그 뒤 저절로 막히므로(`401`), 그동안 서비스에 새 key를 넣습니다. 옛 key의 원래 만료가 24시간보다 먼저면 그때 막힙니다. **key가 유출됐다면 쓰지 마세요.** 유예 중에도 두 key를 따로 폐기할 수 있고, 새 key를 폐기해도 옛 key는 정해진 시각까지 동작합니다. 오프보딩은 둘 다 폐기합니다.
- 교체 유예 중에는 그 scope에서 동작하는 어느 key도 재발급할 수 없습니다. `409 previous_key_still_valid`와 함께 아직 동작하는 옛 key의 `kid`와 막히는 시각 `grace_until`을 돌려줍니다. 새 key가 유출됐거나 raw secret을 잃었다면 길은 둘입니다.
  - 서비스가 아직 옛 key를 쓰면: 새 key를 폐기하고 같은 scope로 새로 발급합니다. 서비스는 끊기지 않습니다. 재발급이 아니라 발급이므로 `ttl_days`와 `label`을 다시 적어야 합니다(`ttl_days`를 생략하면 30일).
  - 서비스가 이미 새 key를 쓰면: 옛 key를 폐기하고 새 key를 재발급합니다. 기간과 `label`은 이어지지만, 옛 key를 쓰는 곳이 남아 있으면 그곳은 바로 끊깁니다.
- Secret metadata에는 `status`, `created_at`, `expires_at`, `revoked_at`, `superseded_at`, `supersedes_kid`, `superseded_by_kid`, `grace_until`이 포함되어 lifecycle 상태가 durable admin 기록으로 남습니다. `grace_until`은 교체 유예 중인 key에만 있고 그 key가 막히는 시각입니다. 그동안 `status`는 `active`이며, 지나면 `expired`가 되고 `grace_until`은 `null`입니다. `superseded_by_kid`가 있어도 유예 중이면 아직 동작합니다.
- 위 `/admin/*`(bearer) 경로의 admin lifecycle audit `actor`는 공유 bootstrap admin principal(`bootstrap_admin_bearer` / `bootstrap_admin`)만 기록합니다. 사람 단위 관리자 식별은 [관리 앱](admin-app.md#관리-앱)을 거친 조작에서 성립합니다 — 그 경로는 `admin_ui` + 운영자 이름을 기록합니다.
- `/admin/usage` admin lifecycle event는 issue / revoke / supersede 행위를 같은 피드에서 노출하고, reissue는 old key의 supersede event와 new key의 issue event를 한 correlation으로 남깁니다. 교체 유예를 고른 재발급이면 supersede event에 옛 key가 막히는 시각 `grace_until`이 있습니다. 이때도 `status_after`는 `superseded`입니다([stream 계약](operations/usage-stream-contract.md)).
- `console_lifecycle` event는 콘솔 **계정**의 create / reset / delete / offboard를 남깁니다. 계정에는 키가 없으므로 `kid`가 비고 `status_after`가 발행되지 않습니다 — 키 이벤트와 형태가 다른 것이 의도이며 근거는 [stream 계약](operations/usage-stream-contract.md)에 있습니다. 오프보딩은 계정 event 1건과 폐기된 키마다의 revoke event를 한 correlation으로 남기므로, **키를 0개 들고 있던 계정의 오프보딩도 원장에 남습니다**.
