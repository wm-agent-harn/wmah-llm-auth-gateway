# Usage 이벤트 Redis Stream 계약 (`{prefix}:usage:stream`)

이 문서는 gateway가 발행하는 usage/lifecycle 이벤트 stream의 **포맷 계약**이다. 발행자는 이 레포(`src/llm_auth_gateway/usage.py`의 `UsageEvent.to_redis_fields()`), 1차 소비자는 `wmah-data`의 micro-batch sink(`wmah-data` `src/lag_usage_sink.py` → PG `lag_audit` 스키마, wmah-data#111)다. gateway 자신도 읽는다(아래 [gateway도 이 stream의 소비자다](#gateway도-이-stream의-소비자다-129)). 필드를 바꾸기 전에 반드시 아래 [호환성 계약](#호환성-계약)을 따른다.

## Stream key

- 패턴: `{redis_key_prefix}:usage:stream` (`usage.py:146-147`)
- `redis_key_prefix`는 env `LAG_REDIS_KEY_PREFIX` (`config.py:21`, 기본값 `lag`) → 실키 **`lag:usage:stream`**
- **prefix 구분 주의**: systemd 유닛(`wmah-lag.service`)의 `wmah-secret-run … --redis-key-prefix wmah`는 **vault 부트스트랩**(runtime_vault) 네임스페이스 인자로 이 prefix와 무관하다. `LAG_REDIS_KEY_PREFIX`는 현재 어떤 배포 표면에도 바인딩되어 있지 않아(manifest는 비밀 4종만 바인딩, 유닛 `Environment=`에도 없음) 기본값 `lag`가 적용 중이다.

## 필드 전수 (30종)

값은 전부 **문자열**로 XADD된다. dict 값(`provider_usage`, `actor`, `changes`)은 `json.dumps(value, sort_keys=True, separators=(",", ":"))`로 직렬화된다(`usage.py:135-136`) — 소비자는 JSON 파싱으로 복원한다.

### base 9 — 모든 이벤트에 항상 존재 (`usage.py:101-111`)

| 필드 | 설명 |
|---|---|
| `event_kind` | discriminator: `proxy_usage` \| `admin_lifecycle` \| `console_lifecycle` \| `ledger_gap` \| `model_lifecycle` |
| `correlation_id` | 요청 상관관계 id (reissue는 old/new 이벤트가, 모델 import는 그 모델 전부의 이벤트가 한 correlation 공유) |
| `route` | 호출 경로 (예: `/v1/chat/completions`) |
| `kid` | 대상 키 id (없으면 빈 문자열) |
| `owner` | 키 소유자 (빈 문자열 가능) |
| `team` | 소유 팀 (빈 문자열 가능) |
| `project` | canonical project key (`canonical_project_key`) |
| `occurred_at` | 발생 시각 ISO-8601 (gateway 호스트 시계) |
| `created_at` | **legacy alias** — `occurred_at`과 동일 값 복제 (`usage.py:110`) |

### proxy 전용 phase 쌍 2 — `event_kind=proxy_usage`일 때만 (`usage.py:112-114`)

| 필드 | 설명 |
|---|---|
| `phase` | proxy 처리 단계 (proxy 이벤트는 phase 필수 — `usage.py:74-75`). 한 요청의 `attempt`와 `outcome`은 `correlation_id`와 `model`이 같고, 관리 앱의 응답 시간은 둘의 `occurred_at` 차이다(#129) |
| `event_type` | **legacy alias** — `phase`와 동일 값 복제 |

### optional 19 — 값이 있을 때만 존재

| 필드 | 주 사용 kind | 설명 |
|---|---|---|
| `model` | proxy·model_lifecycle | 요청 모델. 200자를 넘거나 NUL 문자가 든 값은 모델 이름일 수 없으므로 싣지 않는다. `model_lifecycle`에서는 바뀐 모델의 이름 |
| `result` | proxy | 처리 결과: `success` \| `provider_error` \| `auth_failure` \| `unsupported_stream` \| `model_not_found` \| `upstream_timeout` \| `upstream_network_error`, 그리고 provider의 API가 받을 수 없어 보내지 않은 요청(#128)의 `unsupported_parameter` \| `reasoning_details_rejected` \| `responses_unsupported`. `success`는 답을 받았다는 뜻이고, 그 답이 완성됐다는 뜻은 아니다(`error_category`) |
| `http_status` | proxy | gateway 응답 상태 코드 (숫자의 str) |
| `error_category` | proxy | 실패의 분류, 또는 **성공한 이벤트에서 답이 완성되지 않은 까닭**(#128, 아래 「`error_category`의 뜻이 넓어짐」). 까닭은 Claude 모델의 답에만 있다: `max_tokens` \| `model_context_window_exceeded` \| `schema_enforcement_failed` \| `refusal`(종류를 알면 `refusal:<종류>`) \| provider가 새로 만든 값 \| `unknown_stop_reason`(값이 소문자, 숫자, `_`로 된 64자 이내가 아님). 보내지 않은 요청에서는 `result`와 같은 `unsupported_parameter` \| `reasoning_details_rejected` \| `responses_unsupported`. `result=provider_error`에서는 `upstream_auth_error`, `invalid_provider_json`(Claude의 답을 읽을 수 없음), `reasoning_details_rejected`(대화의 앞이 바뀌었다고 Claude가 거절함)이고, 그 밖의 Claude 오류에는 provider가 준 `error_code`가 있으면(소문자, 숫자, `_`로 된 64자 이내) 그 값이다. 같은 429라도 `enforced_spend_limit_reached`는 월 지출 한도라 운영자가 풀어야 하고, 값이 없는 것은 대개 기다리면 된다. OpenAI 호환 provider의 오류에는 401·402·403 말고는 싣지 않는다. `result=model_not_found`(404)에서는 `model_not_found`(표에 없거나, 중지됐거나, 읽을 수 없는 이름) \| `provider_not_connected`(제공 중인 모델이지만 그 provider가 이 게이트웨이에 연결되어 있지 않음). 호출자는 둘을 구분할 수 없다 |
| `provider_status_code` | proxy | provider 응답 상태 코드. 호출자가 다른 코드를 받았으면 `http_status`와 다르다: provider의 401·402·403과 Claude의 읽을 수 없는 답은 `http_status`가 502다 |
| `provider_usage` | proxy(성공) | provider 토큰 사용량 dict의 JSON 문자열. Claude 모델이면 provider의 원본이 아니라 호출자가 받은 OpenAI 모양이다(#128): `prompt_tokens`(캐시에서 읽고 쓴 것 포함), `completion_tokens`, `total_tokens`, `prompt_tokens_details`의 `cached_tokens`·`cache_write_tokens`, `completion_tokens_details`의 `reasoning_tokens`. 거절된 답에도 있으나, 과금되었다는 뜻은 아니다. 관리 앱과 콘솔의 금액(#129)은 이 가운데 `total_tokens`와 `reasoning_tokens`를 뺀 이름과, `/v1/responses`의 `input_tokens`·`output_tokens`·`input_tokens_details`를 읽는다 |
| `actor` | lifecycle | 수행 주체 dict `{kind, id}`의 JSON 문자열 (lifecycle 필수 — `usage.py:76-89`). `kind`: `bootstrap_admin_bearer`(`/admin/*` bearer, id 고정 `bootstrap_admin`) \| `console_user`(개발자 콘솔, id=username) \| `admin_ui`(관리 앱 운영자, id=운영자명 — #62) \| `gateway_start`(게이트웨이 시작 때 빈 모델 표를 채움, id 고정 `LAG_MODELS` — #127). 값 추가 근거는 아래 「actor.kind 값 추가」 |
| `action` | lifecycle·proxy | 행위 (`issue`/`revoke`/`supersede`/`responses`/`models` 등; lifecycle 필수) |
| `status_after` | lifecycle | 행위 이후 키 상태 (lifecycle 필수). **예외: `supersede`는 언제나 `superseded`이고, `grace_until`이 있으면 그 키는 그 시각까지 인증된다**(#130, 아래 「`grace_until` 추가와 `status_after`의 예외」) |
| `label` | lifecycle | 키 라벨 |
| `revoked_at` | lifecycle | 폐기 시각 |
| `superseded_at` | lifecycle | 재발급이 옛 키를 바로 막은 시각. `grace_until`이 있는 이벤트에는 없다 |
| `superseded_by_kid` | lifecycle | 대체한 새 키 kid |
| `replaces_kid` | lifecycle | 대체된 옛 키 kid |
| `lost_event_count` | ledger_gap | 그 창에서 유실된 **lifecycle** 이벤트 수 (숫자의 str). proxy usage 는 포함하지 않는다 — 아래 표 참조. **승격 컬럼이 아니다**, 소비자는 `raw->>'lost_event_count'`로 읽는다 |
| `lost_window_start` | ledger_gap | 그 결손이 시작된 시각 ISO-8601. 역시 `raw` 전용 |
| `provider` | proxy(outcome) | 요청을 받은 provider의 이름. provider에 넘긴 요청의 outcome에만 있으므로, **있으면 「그 provider로 보냈다」는 뜻이다**(`usage.py`가 다른 이벤트에 실리는 것을 거부한다). 승격 컬럼이 아니다: `raw->>'provider'` |
| `changes` | model_lifecycle | 바뀐 필드 전부를 담은 `{필드: [이전, 이후]}` dict의 JSON 문자열. 가격은 `prices` 목록 전체가 이전·이후로 들어간다. 승격 컬럼이 아니다: `raw`에는 문자열로 있으므로 `(raw->>'changes')::jsonb` |
| `grace_until` | lifecycle(supersede) | 옛 키가 막히는 시각 ISO-8601. **있으면 옛 키를 바로 막지 않고 유지하기로 고른 재발급이다**(#130). 재발급할 때 정한 시각이고, 그 전에 옛 키를 폐기하면 그 키의 `revoke` 이벤트가 따로 온다. 이 이벤트에는 `superseded_at`이 없다. 승격 컬럼이 아니다: `raw->>'grace_until'` |

### `console_lifecycle` — 콘솔 **계정** 사건 (필드 추가 0)

콘솔 계정(`:28000` `/console` 로그인 계정)의 생성·리셋·삭제·오프보딩을 기록한다. **새 필드를 하나도 도입하지 않는다** — 위 base 9 + optional 중 `actor`·`action` 둘만 쓴다.

| 필드 | 값 |
|---|---|
| `event_kind` | `console_lifecycle` |
| `action` | `create` \| `reset` \| `delete` \| `offboard` (`usage.py` `ConsoleLifecycleAction`) |
| `owner` | **콘솔 계정 username.** 그 계정이 발급한 키도 같은 값을 `owner`로 갖으므로(`console.py`의 `owner=account.username`), `owner` 필터 하나가 계정과 그 키를 함께 답한다 |
| `team` | 계정의 team. `delete`에서 계정이 조회와 삭제 사이에 사라졌으면 빈 문자열 |
| `kid` | **항상 빈 문자열.** 계정 사건에는 키가 없다 |
| `status_after` | **발행되지 않는다.** 계정 사건에는 키 상태의 대응물이 없다 |
| `phase`/`event_type` | 발행되지 않는다 (proxy 전용) |

오프보딩은 **계정 이벤트 1건 + 폐기된 키마다 `admin_lifecycle` `revoke` 1건**을 같은 `correlation_id`로 남긴다. 키를 0개 들고 있던 계정의 오프보딩은 계정 이벤트 1건만 남으며, 그 경우가 이 종류를 만든 이유다(`#57`).

### `model_lifecycle` — 모델 표의 변경 (#127)

운영자가 모델을 더하거나 고치거나 멈추거나 되돌리거나, 표 전체를 import 한 사건이다. 모델마다 한 건이다.

| 필드 | 값 |
|---|---|
| `event_kind` | `model_lifecycle` |
| `action` | `add` \| `update` \| `stop` \| `resume` \| `import` (`usage.py` `ModelLifecycleAction`) |
| `model` | 모델의 이름 |
| `changes` | 바뀐 필드마다 `[이전, 이후]`. 새 모델이면 이전은 `null`이다. 표가 스스로 세는 `revision`은 싣지 않는다 |
| `actor` | 키 이벤트와 같다. 시작 때 `LAG_MODELS`로 빈 표를 채운 것이면 `{"kind": "gateway_start", "id": "LAG_MODELS"}`이고 `route`도 `LAG_MODELS`다 |
| `kid`·`owner`·`team`·`project` | **항상 빈 문자열.** 모델 사건에는 키가 없다 |
| `status_after`·`phase`/`event_type` | 발행되지 않는다 |

`actor`·`action`·`model`·`changes`는 필수다. 아무것도 바꾸지 않은 요청(이미 멈춘 모델을 다시 멈춤)은 이벤트를 남기지 않는다.

### `ledger_gap` — 원장이 자기 결손을 신고하는 이벤트

append 가 실패한 이벤트는 stream 에 없으므로 PG 에도 없다. 그 **부재를 부재로 남기지 않기 위해** 원장이 스스로 발행하는 행이다.

| 필드 | 값 |
|---|---|
| `event_kind` | `ledger_gap` |
| `action` | 항상 `gap` |
| `route` | **stream key 자체**(예: `lag:usage:stream`). 결손의 장소는 HTTP 경로가 아니라 stream 이다 |
| `lost_event_count` | 그 창에서 유실된 **lifecycle** 이벤트 수 (`admin_lifecycle`·`console_lifecycle`). **proxy usage 는 세지 않는다** |
| `lost_window_start` | 창이 열린 시각. 창이 닫힌 시각은 이 행의 `occurred_at` 이다 |
| `actor` | **발행되지 않는다.** 아무도 수행한 행위가 아니다 |
| `kid`·`status_after`·`phase` | 발행되지 않는다 |

## append 실패 시 무슨 일이 벌어지는가 (`#1` → `#54` option B)

이 절이 계약이다. 코드를 읽어 추론하지 말고 여기를 읽어라.

| 단계 | 동작 |
|---|---|
| 1. mutation | vault 변경이 **먼저** 커밋된다 |
| 2. audit append | 실패해도 **요청은 성공한다**(2xx). `#1`이 그 반대를 결함으로 판정했다 — 이미 커밋된 변경을 5xx 뒤에 방치하기 때문 |
| 3. 유실 계수 | 실패한 이벤트를 **프로세스 내에서 센다**(`RedisUsageStore.record_loss`). 구조화 ERROR 로그도 남고, 그 로그는 이제 `lag_lost_event_count`를 포함한다 |
| 4. 신고 | **다음으로 성공한 append 직후** `ledger_gap` 행을 **정확히 하나** 발행한다. 카운터는 그 행이 stream 에 들어간 뒤에 **신고한 만큼만 차감**된다 |

**이 정책이 덮는 범위는 lifecycle 이벤트뿐이다.** proxy usage 이벤트(`routers/openai.py`)는 append 를 try/except 로 감싸지 않으므로 실패가 **클라이언트에게 전파**된다(Redis 불통이면 failover 응답). 즉 그쪽 유실은 조용하지 않고, 그래서 `lost_event_count` 에 들어가지 않는다. 이 비대칭은 `#1` 이 lifecycle 만 다뤘기 때문이며 의도된 것이다.

**예외 — `model_lifecycle`은 변경과 이벤트가 한 트랜잭션이다 (`#127`).** 모델 표의 쓰기는 항목과 이벤트를 같은 `MULTI`에 넣어 커밋한다(`RedisUsageStore.commit`, `model_table.py`; import는 모델 전부와 그 이벤트 전부). 그래서 위 1~3단계가 해당하지 않는다: 커밋이 거부되면 변경도 이벤트도 없고 **요청이 실패하며**, 셀 유실이 없다.

- **왜 다른가:** 위 정책은 「이미 커밋된 변경을 5xx 뒤에 방치하지 않는다」를 위한 것인데, 둘이 함께 커밋되면 그런 상태가 생기지 않는다. 그리고 이미 적용된 가격을 바로잡으면 **이전 값은 그 이벤트에만 남는다** — `ledger_gap`은 개수를 남길 뿐 내용을 남기지 않는다. sink는 복제하지 않은 entry를 트림하지 않으므로(아래 「retention / trim 소유권」) 이력 전부가 PG에 이른다.
- **Redis가 보장하는 범위:** 명령이 큐에 들어갈 때 거부되면(메모리 부족, ACL) `EXEC`가 트랜잭션 전체를 버린다. 실행 도중 실패한 명령은 되돌리지 않는데, 두 키의 자료형이 이 계약대로면 `HSET`·`XADD`가 그렇게 실패할 일은 없다.
- 성공한 커밋도 「성공한 append」다: 밀린 결손이 있으면 그 직후 `ledger_gap`이 발행된다.

**「정확히 하나」가 공짜가 아닌 이유 (`#59` 리뷰 B1):** 신고가 도는 순간은 **Redis 가 복구되어 밀려 있던 append 가 한꺼번에 성공하는 순간**이다. 카운트를 `await` 앞에서 읽고 뒤에서 정산하므로, 락이 없으면 동시에 끝난 append 각각이 **backlog 전부를 신고**한다(실측: 3 유실 → 마커 3행 × 3 = 9). 그리고 정산을 `= 0` 으로 하면 **마커가 날아가는 동안 들어온 유실이 조용히 지워진다** — 프로세스가 살아 있는 채로, `#54` 가 없애려던 바로 그 형태로. 그래서 읽기~정산을 `asyncio.Lock` 으로 감싸고 **차감(`-= reported`)** 한다. 결손이 없을 때는 락을 잡지 않는다(빠른 경로).

**재시도/멱등성 의미 (`#1` AC-2):** **재시도하지 않는다.** 따라서 중복이 발생할 수 없고 멱등 키가 필요하지 않다. 그렇게 정한 근거는 둘이다.

- 전송 계층 멱등(`XADD … IDMP`)은 **Redis 8.6+** 기능이고 이 환경의 Redis 는 **7.4.1**이다(2026-09-08 dev 2노드 실측). 즉 「보냈는지 모르는」 창을 Redis 가 닫아 줄 수 없다.
- 애플리케이션 레벨 중복 제거는 하류에서 해야 하는데, sink 의 멱등 축은 `stream_entry_id`(PK)다 — 재시도는 **새 entry-id** 를 만들므로 그 PK 로는 걸러지지 않는다. `correlation_id` 로 바꾸려면 reissue 가 한 correlation 에 이벤트 2건을 남기므로 키가 `(correlation_id, action, kid)` 가 되어야 하고, 그건 **`wmah-data` 의 변경**이다.

**남는 구멍 (숨기지 않고 적는다):** 카운터는 프로세스 내에 있다. Redis 가 복구되기 **전에** 게이트웨이가 죽으면 그 창의 개수는 함께 사라지고, 남는 흔적은 구조화 ERROR 로그뿐이다. 이 한계를 감수한 이유: append 가 실패하는 국면에서는 `/admin/usage` 도 같은 Redis 를 읽으므로 **관측 표면 자체가 없다.** B 안의 일은 결손을 실시간으로 알리는 것이 아니라 **사후에 보이지 않게 되지 않도록** 하는 것이다.

**하류 후속 (`#59` 리뷰):** `wmah-ops-console` 의 로그 피드 쿼리(`vite.config.ts` `gatewayReadModel`)가 `lost_event_count`·`lost_window_start` 를 select 하지 않아, `ledger_gap` 행이 그 화면에서는 거의 전 컬럼 NULL 로 뜬다 — **결손을 보러 온 사람이 개수를 못 본다.** ops-console 이슈로 별건 처리.

**아직 없는 것:** `lag_audit.usage_events` 를 읽는 sql_exporter 컬렉터가 0건이므로 `ledger_gap` 행에 걸린 **경보는 아직 없다**. 행은 남고 조회는 되지만, 사람이 보러 가야 한다. 컬렉터·규칙 추가는 후속이다.

### alias 규칙 (`usage.py:64-97`)

- 입력 fallback: `owner`가 없으면 `subject_id`, `team`이 없으면 `subject_type`을 승계한다. **stream에는 `owner`/`team`만 발행된다** — `subject_id`/`subject_type`이라는 필드는 stream에 존재하지 않는다.
- `phase` ↔ `event_type`은 상호 유도되며 stream에는 둘 다 같은 값으로 실린다.
- `created_at`은 `occurred_at`의 복제다. 신규 소비자는 `occurred_at`을 쓴다.
- 참고: `secret-boundary-and-e2e.md`의 이벤트 요약 행이 쓰는 비공식 표기 `subject`/`status`/`usage`는 이 문서의 정식 필드명 `owner`·`team`/`status_after`/`provider_usage`로 읽는다(그 문서는 경계 설명용 요약이며 필드명 권위는 본 문서다).

## 호환성 계약

| 변경 | 등급 | 규칙 |
|---|---|---|
| 필드 **추가** | 비파괴 | 소비자는 미지 필드를 허용할 의무가 있다 (wmah-data sink는 전체 dict를 `raw` jsonb로 무손실 보존하므로 신규 필드는 sink 무수정으로 흡수된다) |
| 필드 **rename / 삭제 / 의미 변경** | **파괴적** | 사전에 wmah-data sink 연동 확인 필수 — sink의 승격 컬럼이 조용히 NULL로 드리프트한다 (wmah-data#111 / 소비자 문서 `wmah-data/docs/lag-usage-sink.md`) |
| `event_kind` **값 추가** | 비파괴 (실측) | 아래 「discriminator 값 추가가 비파괴인 근거」의 4개 축을 **재측정한 뒤** 추가한다. 값을 추가하면 이 레포의 응답 모델은 **반드시** 같이 넓혀야 한다 — 넓히지 않으면 그 행 하나가 `/admin/usage` **응답 전체**를 `union_tag_invalid`로 깨뜨린다 |

집행 근거 테스트(사실상의 계약 테스트): `tests/unit/test_usage_events.py:29-48`(proxy 필드 전수), `:70-84`(lifecycle 필드 전수) — 필드를 바꾸면 여기가 먼저 깨진다.

### discriminator 값 추가가 비파괴인 근거 (2026-09-08 실측, `#57`·`#54`)

`console_lifecycle`(3번째)·`ledger_gap`(4번째)을 도입할 때 「하류가 그 값을 견디는가」를 축별로 실측했다. 두 값은 같은 날 같은 하류 상태에서 측정됐다. 다음에 네 번째 값을 넣을 사람은 이 네 줄을 **다시 재라** — 하류는 이 레포 밖에서 바뀐다.

| 축 | 결과 | 근거 |
|---|---|---|
| wmah-data sink | 무영향 | `event_kind`는 화이트리스트 없는 승격 텍스트 필드다 (`src/lag_usage_sink.py` `_PROMOTED_TEXT_FIELDS`, `parse_stream_entry`) |
| PG `lag_audit.usage_events` | 무영향 | `event_kind text NOT NULL` + not-blank CHECK뿐, enum·값 CHECK 없음 (`migration/V003__lag_audit_schema.sql`) |
| ops-console read-model | 집계 숫자 불변 | 모든 집계가 `event_kind = '…'` 또는 `kid is not null` 게이트이고 계정 사건은 `kid`가 없다. 필터 없는 로그 피드 쿼리에만 행이 늘고, 그 쿼리는 이미 `event_kind`를 select해 라벨링한다 (`wmah-ops-console/vite.config.ts` `gatewayReadModel`) |
| Grafana / sql_exporter | 무영향 | `lag_audit.usage_events`를 읽는 커밋된 대시보드·컬렉터가 0건 |
| **`raw` 전용 신규 필드** | 무영향 | 승격 컬럼이 아니므로 sink 의 INSERT 목록이 바뀌지 않고, `raw` jsonb 가 그대로 담는다. 소비자는 `raw->>'…'` 로 읽는다 |
| **이 레포** | **깨진다 → 같이 넓힐 것** | `schemas.py`의 `UsageEventKind` Literal·`UsageEventResponse` union, `usage.py`의 `UsageEventKind` StrEnum (`routers/admin.py`의 쿼리 필터는 `schemas.py`의 그 Literal을 그대로 쓴다). `_normalize_event`는 새 kind 가 **lifecycle 필드의 부분집합일 때만** 안 고쳐도 된다(`console_lifecycle`이 그 경우). 자기 필드를 가진 kind 는 자기 분기가 필요하다(`ledger_gap`·`model_lifecycle`이 그 경우). 🔴 **그 면제는 이벤트 응답 모델이 pydantic 기본 `extra="ignore"` 라서 성립한다** — 정규화가 얹어 보내는 남는 키를 모델이 무시해 주기 때문이다. 지금 `extra="forbid"` 는 콘솔 **요청** 모델 4곳(`schemas.py`)에만 걸려 있는데, 누가 이벤트 응답 모델에도 걸면 면제가 사라지고 `console_lifecycle` 이 `/admin/usage` **응답 전체**를 깨뜨린다 |

### `model_lifecycle`·`provider`·`changes`·`gateway_start` 추가 (2026-12-27 재측정, #127)

위 축과 아래 `actor.kind` 축을 origin/dev(wmah-data `6d0acce` · wmah-ops-console `dde8c86` · wmah-infra `2c874cc`)에서 다시 쟀다. **`wmah-data`에 먼저 들어가야 할 변경은 없다.**

| 축 | 결과 | 근거 |
|---|---|---|
| wmah-data sink | 무영향 | `event_kind`·`model`은 화이트리스트 없는 승격 텍스트(`src/lag_usage_sink.py:78-93`), `actor`는 dict 그대로 승격(`:95`), 새 필드 둘은 `raw`에만 남는다(`:284`) |
| PG `lag_audit.usage_events` | 무영향 | `event_kind`는 공백 금지 CHECK뿐(`migration/V003__lag_audit_schema.sql:41`), `actor`·`raw`는 jsonb(`:35,38`) |
| ops-console read-model | 무영향 | 두 질의가 `event_kind = 'admin_lifecycle'`(+`kid`)과 `'proxy_usage'`(+outcome)만 읽고 `actor`는 읽지 않는다(`server/overview.ts:46-55`) |
| Grafana / sql_exporter | 무영향 | `wmah-infra/observability`에 `lag_audit`·`usage_events` 참조 0건 |
| **이 레포** | **같이 넓혔다** | `usage.py`(`UsageEventKind`·`_normalize_event` 분기), `schemas.py`(`UsageEventKind`·`AuditActor.kind`·응답 union). 관리 앱의 감사 조회는 `provider`와 `changes`를 `raw`에서 읽는다(`admin_app/audit_pg.py` `RAW_EVENT_COLUMNS`) |

**코드를 되돌릴 때**: 이전 코드의 `/admin/usage`는 모르는 kind가 하나라도 응답에 들면 전체가 실패한다. 되돌린 뒤 `model_lifecycle` 이벤트가 stream에서 트림될 때까지(기본 7일)는 `event_kind=proxy_usage`나 `admin_lifecycle`로 조회한다.

### `error_category`의 뜻이 넓어짐 (2026-12-28 재측정, #128)

Claude 모델이 들어오면서 필드는 그대로(29종)이고 값의 뜻이 바뀐다. 의미 변경이므로 읽는 쪽을 모두 origin/dev(wmah-data `faf4863` · wmah-ops-console `3c68089` · wmah-infra `441ee17`)에서 다시 쟀다. **`wmah-data`에 먼저 들어가야 할 변경은 없다.**

- `error_category`가 처음으로 `result=success`인 이벤트에 실린다. **「`error_category`가 있으면 실패」로 읽으면 안 된다.** 실패는 `result`로 가린다.
- Claude의 오류에 provider가 준 `error_code`가 실린다. **값의 목록은 닫혀 있지 않다**: provider가 언제든 새 값을 더한다.
- `result`에 값 셋이 는다. 보내지 않은 요청이라 `provider`와 `provider_status_code`가 없다.
- `provider_status_code`가 200인데 `result=provider_error`, `http_status=502`인 이벤트가 생긴다.

| 축 | 결과 | 근거 |
|---|---|---|
| wmah-data sink | 무영향 | `result`·`error_category`는 화이트리스트 없는 승격 텍스트(`src/lag_usage_sink.py:88-89`, 공백만 아니면 그대로 `:273-275`), `provider_usage`는 dict 그대로 승격(`:95`) |
| PG `lag_audit.usage_events` | 무영향 | `result text`·`error_category text`(`migration/V003__lag_audit_schema.sql:29,31`), `provider_usage jsonb`(`:33`). 값 CHECK 없음 |
| ops-console read-model | 집계 불변, 이름은 원문 | `error_category`를 읽는 질의는 **마지막 성공 뒤의** outcome만 센다(`server/overview.ts:51-57`). 그래서 까닭이 실린 성공은 들어가지 않는다. 새 `result`는 한국어 이름이 없어 값 그대로 나온다(`:82`) |
| Grafana / sql_exporter | 무영향 | `wmah-infra/observability`에 `lag_audit`·`usage_events`·`error_category` 참조 0건 |
| **이 레포** | 무영향 | `schemas.py`의 `result`·`error_category`는 열린 문자열이다. 관리 화면은 `result`만 보고 실패를 표시하고(`admin-ui/src/lib/audit.ts` `isFailedProxyOutcome`), 토큰 합계는 `provider_usage`의 `total_tokens`를 더하므로(`admin_app/audit_pg.py`) Claude의 답도 든다 |

### `grace_until` 추가와 `status_after`의 예외 (2026-12-29 재측정, #130)

재발급할 때 옛 키를 최대 24시간 유지할 수 있게 되면서 필드가 하나 늘고(30종), `status_after`가 실제와 다를 수 있는 경우가 하나 생긴다. 읽는 쪽을 origin/dev(wmah-data `5c39593` · wmah-ops-console `af79bfb` · wmah-infra `441ee17`)에서 다시 쟀다. **`wmah-data`에 먼저 들어가야 할 변경은 없다.**

- 유예 중인 옛 키는 인증되지만 그 `supersede` 이벤트의 `status_after`는 `superseded`다. 유예가 끝날 때는 이벤트가 오지 않으므로, `active`로 적으면 키마다 마지막 이벤트를 보는 소비자가 그 키를 영영 활성으로 센다.
- **대가**: 유예 동안 원장은 살아 있는 키를 `superseded`라고 말한다. 키가 지금 인증되는지 알려면 `grace_until`을 함께 읽는다. `grace_until`을 모르는 소비자에게는 그 키가 이미 막힌 것으로 보인다.
- `superseded_at`에 미래의 시각을 싣지 않는다. 그 필드의 뜻이 바뀌기 때문이다. 지금까지의 이벤트는 모두 새 정의에 맞는다.
- 유예가 끝난 뒤의 401은 `error_category`가 `superseded_secret`이 아니라 `expired_secret`이다. 교체된 키인지는 같은 `kid`의 `supersede` 이벤트로 안다.

| 축 | 결과 | 근거 |
|---|---|---|
| wmah-data sink | 무영향 | `status_after`는 화이트리스트 없는 승격 텍스트(`src/lag_usage_sink.py:91`), 새 필드는 `raw`에만 남는다(`:284`) |
| PG `lag_audit.usage_events` | 무영향 | `status_after text`(`migration/V003__lag_audit_schema.sql:36`), 값 CHECK 없음. `raw`는 jsonb(`:38`) |
| ops-console read-model | 유예 동안 활성 키를 그만큼 적게 센다 | 키마다 마지막 `admin_lifecycle` 이벤트의 `status_after`가 `active`인 것을 센다(`server/overview.ts:44-48`). `grace_until`은 읽지 않는다 |
| Grafana / sql_exporter | 무영향 | `wmah-infra/observability`에 `lag_audit`·`usage_events`·`status_after` 참조 0건 |
| **이 레포** | **같이 넓혔다** | `usage.py`(`_normalize_event`), `schemas.py`(`AdminLifecycleEvent`), 관리 앱의 감사 조회와 CSV(`admin_app/audit_pg.py` `RAW_EVENT_COLUMNS`, CSV의 마지막 열) |

### actor.kind 값 추가 (`admin_ui`, 2026-10-10 실측, #63)

`actor`는 승격 컬럼이지만 **값은 열어 둔 JSON**이라, kind 값 추가는 discriminator 값 추가보다 영향 면이 좁다. 아래 축을 origin/dev(wmah-data `3987cd3` · wmah-ops-console `bf25bb6` · wmah-infra `f936df2`)에서 쟀다. 다음 값을 넣을 사람은 다시 재라.

| 축 | 결과 | 근거 |
|---|---|---|
| wmah-data sink | 무영향 | `actor`는 `_PROMOTED_JSON_FIELDS`(`src/lag_usage_sink.py:95`)로 dict 그대로 승격, kind 화이트리스트 없음 |
| PG `lag_audit.usage_events` | 무영향 | `actor jsonb`(`migration/V003__lag_audit_schema.sql:35`), CHECK 는 `stream_entry_id`·`event_kind` 공백 금지뿐 |
| ops-console read-model | 표시만 | `actor->>'kind'` 를 그대로 라벨로 쓴다(`vite.config.ts:456,529`). 같은 철자 상수 `VA_ADMIN_PROVENANCE='admin_ui'`(`:643`)는 `vault_audit.audit_events` 질의에만 쓰여 이 표와 섞이지 않는다 |
| Grafana / sql_exporter | 무영향 | `wmah-infra/observability` 에 actor 참조 0건 |
| **이 레포** | **깨진다 → 같이 넓힐 것** | `schemas.py` `AuditActor.kind` Literal. 안 넓히면 그 행 하나가 `/admin/usage` 응답 전체를 검증 실패로 깨뜨린다 |

**`admin_lifecycle`을 넓히지 않은 이유**: 계정 사건을 그 종류에 넣으려면 `record`·`status_after`가 optional이 되어야 하는데, 그건 위 표에서 「의미 변경 = 파괴적」에 해당하고, 무엇보다 키 이벤트가 **언제나 키 상태를 명명한다**는 불변식(`usage.py`의 lifecycle 필수 필드 검사)을 잃는다. 계정 사건을 위해 키 원장의 완전성을 내주는 거래다.

## retention / trim 소유권

- stream은 **wmah-data sink가 커밋 후 `XTRIM MINID min(checkpoint, now − 7d)`** 로 캡한다(7일은 sink 설정값 `LAG_SINK_RETENTION_DAYS`). 오래된 entry의 소멸은 정상 동작이며, 전체 이력은 PG `lag_audit.usage_events`(무기한)와 Grafana에서 조회한다.
- 트림 기준은 **entry-id(= XADD 시각, Redis 서버 시계)**이지 `occurred_at`(gateway 호스트 시계)이 아니다.
- 미복제 entry는 절대 트림되지 않는다(threshold의 checkpoint 하한). gateway는 트림 로직을 갖지 않는다 — 이 레포에 XTRIM 추가 금지.
- 결과적으로 `/admin/usage`는 **최근 retention 창(기본 7일) 실시간 조회면**으로 격하된다 (stream에 남은 entry만 읽으므로 창이 물리적으로 줄어든다 — #4 참조). 조회는 stream 끝에서부터 거꾸로 읽어 조건에 맞는 최신 `limit`개를 모으면 멈추고, 응답은 오래된 순이다(#111).

## gateway도 이 stream의 소비자다 (#129)

콘솔의 「내 사용량」은 gateway가 이 stream을 읽어 만든 하루 합계다(`daily_usage.py`). sink와 서로 기대지 않는다. 어디까지 읽었는지는 `{prefix}:usage:daily:state`에 따로 적는다. **이 key만 지우면 남은 합계 위에 처음부터 다시 더해 두 번 센다.** 다시 세게 하려면 gateway를 모두 멈추고 `{prefix}:usage:daily:*`를 전부 지운다. stream에서 이미 잘린 날은 돌아오지 않는다.

- **읽는 때**: 콘솔이 사용량을 물을 때, gateway가 시작할 때, 한 시간마다. sink의 보존 기간을 한 시간 가까이로 줄이면 세기 전에 잘릴 수 있다. 지금 설정의 최소는 하루다.
- **읽는 것**: `event_kind=proxy_usage`이고 `phase=outcome`이며 `result`가 `auth_failure`가 아닌 이벤트의 `occurred_at`, `team`, `owner`, `kid`, `model`, `result`, `provider`(있는지만), `provider_status_code`, `provider_usage`. 읽을 수 없는 entry는 건너뛴다. UTF-8이 아닌 값만은 예외로 그 뒤를 모두 막지만, gateway는 그런 값을 쓰지 않는다.
- **`entries-added`를 쓴다**(`XINFO STREAM`, Redis 7.0 이상): 잘린 뒤에도 남는 이 수를 읽은 수와 비교해, 세기 전에 사라진 entry가 있는지 안다. 있으면 `lag_daily_usage_gap`을 남기고 합계의 시작을 남은 첫 entry로 옮긴다. `XTRIM`과 `XADD`는 이 비교를 어긋나게 하지 않는다. **`XSETID`로 이 수를 바꾸거나, 아직 세지 않은 entry를 `XDEL`로 지우면 어긋난다.** 비교하지 못하는 때가 하나 있다: 31일보다 오래된 entry가 남은 stream을 처음 세는 동안(도중에 멈췄다가 다시 세기까지를 포함해) 잘린 경우다. 건너뛴 수를 몰라 빠진 것을 말하지 못한다.
- **토큰을 읽는 규칙은 두 곳에 있다**: 관리 앱은 SQL(`admin_app/audit_pg.py`), 콘솔은 Python(`cost.py`의 `counted_tokens`와 `total_tokens`). `provider_usage`나 위 필드의 뜻을 바꾸면 두 화면의 금액이 함께 바뀐다. 같은 답을 내는지는 `tests/usage_tokens.py`의 표와 `tests/integration/test_console_usage.py`가 본다.
