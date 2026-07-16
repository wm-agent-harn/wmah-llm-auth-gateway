# Usage 이벤트 Redis Stream 계약 (`{prefix}:usage:stream`)

이 문서는 gateway가 발행하는 usage/lifecycle 이벤트 stream의 **포맷 계약**이다. 발행자는 이 레포(`src/llm_auth_gateway/usage.py`의 `UsageEvent.to_redis_fields()`), 1차 소비자는 `wmah-data`의 micro-batch sink(`wmah-data` `src/lag_usage_sink.py` → PG `lag_audit` 스키마, wmah-data#111)다. 필드를 바꾸기 전에 반드시 아래 [호환성 계약](#호환성-계약)을 따른다.

## Stream key

- 패턴: `{redis_key_prefix}:usage:stream` (`usage.py:146-147`)
- `redis_key_prefix`는 env `LAG_REDIS_KEY_PREFIX` (`config.py:21`, 기본값 `lag`) → 실키 **`lag:usage:stream`**
- **prefix 구분 주의**: systemd 유닛(`wmah-lag.service`)의 `wm-secret-run … --redis-key-prefix wmah`는 **vault 부트스트랩**(runtime_vault) 네임스페이스 인자로 이 prefix와 무관하다. `LAG_REDIS_KEY_PREFIX`는 현재 어떤 배포 표면에도 바인딩되어 있지 않아(manifest는 비밀 4종만 바인딩, 유닛 `Environment=`에도 없음) 기본값 `lag`가 적용 중이다.

## 필드 전수 (25종)

값은 전부 **문자열**로 XADD된다. dict 값(`provider_usage`, `actor`)은 `json.dumps(value, sort_keys=True, separators=(",", ":"))`로 직렬화된다(`usage.py:135-136`) — 소비자는 JSON 파싱으로 복원한다.

### base 9 — 모든 이벤트에 항상 존재 (`usage.py:101-111`)

| 필드 | 설명 |
|---|---|
| `event_kind` | discriminator: `proxy_usage` \| `admin_lifecycle` |
| `correlation_id` | 요청 상관관계 id (reissue는 old/new 이벤트가 한 correlation 공유) |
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
| `phase` | proxy 처리 단계 (proxy 이벤트는 phase 필수 — `usage.py:74-75`) |
| `event_type` | **legacy alias** — `phase`와 동일 값 복제 |

### optional 14 — 값이 있을 때만 존재 (`usage.py:116-131`)

| 필드 | 주 사용 kind | 설명 |
|---|---|---|
| `model` | proxy | 요청 모델 |
| `result` | proxy | 처리 결과 (`success`/`auth_failure`/…) |
| `http_status` | proxy | gateway 응답 상태 코드 (숫자의 str) |
| `error_category` | proxy | 실패 분류 |
| `provider_status_code` | proxy | provider 응답 상태 코드 |
| `provider_usage` | proxy(성공) | provider 토큰 사용량 dict의 JSON 문자열 |
| `actor` | lifecycle | 수행 주체 dict의 JSON 문자열 (lifecycle 필수 — `usage.py:76-89`) |
| `action` | lifecycle·proxy | 행위 (`issue`/`revoke`/`supersede`/`responses` 등; lifecycle 필수) |
| `status_after` | lifecycle | 행위 이후 키 상태 (lifecycle 필수) |
| `label` | lifecycle | 키 라벨 |
| `revoked_at` | lifecycle | 폐기 시각 |
| `superseded_at` | lifecycle | supersede 시각 |
| `superseded_by_kid` | lifecycle | 대체한 새 키 kid |
| `replaces_kid` | lifecycle | 대체된 옛 키 kid |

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

집행 근거 테스트(사실상의 계약 테스트): `tests/unit/test_usage_events.py:29-48`(proxy 필드 전수), `:70-84`(lifecycle 필드 전수) — 필드를 바꾸면 여기가 먼저 깨진다.

## retention / trim 소유권

- stream은 **wmah-data sink가 커밋 후 `XTRIM MINID min(checkpoint, now − 7d)`** 로 캡한다(7일은 sink 설정값 `LAG_SINK_RETENTION_DAYS`). 오래된 entry의 소멸은 정상 동작이며, 전체 이력은 PG `lag_audit.usage_events`(무기한)와 Grafana에서 조회한다.
- 트림 기준은 **entry-id(= XADD 시각, Redis 서버 시계)**이지 `occurred_at`(gateway 호스트 시계)이 아니다.
- 미복제 entry는 절대 트림되지 않는다(threshold의 checkpoint 하한). gateway는 트림 로직을 갖지 않는다 — 이 레포에 XTRIM 추가 금지.
- 결과적으로 `/admin/usage`는 **최근 retention 창(기본 7일) 실시간 조회면**으로 격하된다 (전체 스캔 구현이므로 창이 물리적으로 줄어든다 — #4 참조).
