# 클라이언트 안내서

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
중지된 이름(또는 [읽을 수 없는 항목](models.md#백업과-복구))이고, `provider_not_connected`면 제공 중인 모델이지만 그 Provider가 이 게이트웨이에 연결되어 있지 않은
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
- **운영자가 이 값으로 요청 찾기**: [관리 앱](admin-app.md#관리-앱)의 감사 화면에서 「요청 번호」로 거릅니다. 기간은 여기서도
  필수이고, 방금 보낸 요청은 1분쯤 뒤에 나옵니다. stream에 남은 최근 7일은 `/admin/usage`로 바로 찾습니다.
  한 요청의 이벤트는 `attempt`와 `outcome` 둘이라, `limit=2`면 둘을 찾은 자리에서 읽기를 멈춥니다.
  `LAG_URL`과 `LAG_ADMIN_TOKEN`은 [`curl`로 관리하기](models.md#curl로-관리하기)와 같습니다.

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
`data`가 빈 목록입니다. 목록은 운영자가 [모델 표](models.md#모델-관리)를 바꾸는 즉시 바뀝니다.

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
