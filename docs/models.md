# 모델 운영

## 모델 관리

호출자가 쓸 수 있는 모델은 Redis의 **모델 표**(`{prefix}:models`)에 있습니다. 호출자가 보낸 `model`을 요청마다 이
표에서 찾아, 그 모델의 Provider 한 곳에 그 Provider가 아는 이름으로 바꿔 보냅니다. 그래서 바꾼 내용은 재시작 없이
다음 요청부터 적용됩니다. 응답의 `model`은 Provider가 준 그대로입니다. 이 절의 이름과 가격은 모두 지어낸 것입니다.

| 필드 | 필수 | 내용 |
|---|---|---|
| `name` | 필수 | 호출자가 쓰는 이름. 공백 없는 출력 가능한 ASCII 1~200자이고 대소문자를 구분합니다. 나중에 바꿀 수 없습니다 |
| `provider` | 필수 | 연결된 Provider의 이름([Provider 연결](configuration.md#provider-연결)) |
| `provider_model` | 필수 | 그 Provider가 아는 이름. Azure면 deployment 이름입니다. 글자 규칙은 `name`과 같습니다 |
| `max_output_tokens`, `features` | 선택 | `GET /v1/models`로 호출자에게 알려 줄 내용. 1 이상 1,000,000,000 이하의 정수와, `tools`·`json_schema`·`vision`·`reasoning` 가운데 해당하는 것의 목록. Claude 모델은 요청에 최대 출력이 없으면 `max_output_tokens`(21,333까지)를 보냅니다 |
| `price` | 선택 | 가격 한 줄. 아래 [가격](#가격) |

모든 변경은 누가 무엇을 어떻게 바꿨는지(`changes`)와 함께 `model_lifecycle` 이벤트로 남습니다
(`GET /admin/usage?event_kind=model_lifecycle`). 삭제는 없습니다 — 잘못 더한 모델은 중지합니다.
[손으로 고치는 두 경우](#백업과-복구)의 `DEL`과 `HDEL`은 게이트웨이를 거치지 않아 이벤트를 남기지 않습니다.

### 관리 앱에서 관리하기

[관리 앱](admin-app.md#관리-앱)의 **모델** 화면에서 아래 `curl`의 일을 모두 합니다. 저장한 내용은 다음 요청부터 적용됩니다.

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
