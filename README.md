# wmah-llm-auth-gateway

MorniGent LLM 게이트웨이 레포지토리

## Table of Contents

- [Overview](#overview)
- [Key Features](#key-features)
- [Screens](#screens)
- [Architecture & Workflow](#architecture)
- [Tech Stack](#tech-stack)
- [Getting Started](#getting-started)
- [Documentation](#documentation)

<a id="overview"></a>
## Overview

> 여러 LLM Provider를 주소 하나로 묶고, 개발자와 서비스마다 전용 키를 발급하는 팀 내부용 게이트웨이

- Provider의 원본 키는 게이트웨이에만 두고, 호출하는 쪽에는 기간이 정해진 키 발급
- OpenAI SDK를 쓰던 코드는 주소, 키, 모델 이름만 바꿔 호출
- 누가 어떤 모델을 얼마나 썼는지 기록하고 금액으로 환산

![관리 앱에서 본 7일간의 요청 수, 오류율, 토큰과 키별 추정 금액](docs/images/admin-usage.png)

<a id="key-features"></a>
## Key Features

- **키 발급**
  - 소유자, 팀, 프로젝트마다 1일에서 365일까지 기간을 정해 발급
  - 원문은 발급할 때 한 번만 보여 주고 검증값만 저장
  - 키를 교체하는 동안 이전 키를 최대 24시간 함께 사용 가능
- **모델 연결**
  - OpenAI 호환 서비스와 Claude API를 여러 곳 동시에 연결
  - 운영자가 화면에서 추가한 모델은 재시작 없이 바로 제공
  - Claude 모델도 OpenAI Chat Completions 형식으로 호출
  - 스트리밍, Provider 자동 전환, Claude 모델의 Responses API 호출은 미지원
- **사용량과 금액**
  - 키, 소유자, 팀, 프로젝트, 모델별 요청 수와 토큰, 추정 금액 집계
  - 단가를 모르는 요청은 0원으로 적지 않고 건수를 따로 표시
- **감사 기록**
  - 관리 앱에서 바꾼 키, 계정, 모델과 콘솔에서 발급하거나 폐기한 키를 사용자 이름과 함께 기록
  - 로그 문구와 모델의 답에 섞인 게이트웨이 비밀값은 가려서 출력
- **개발자 콘솔**
  - 개발자가 직접 30일짜리 키를 발급하고 폐기
  - 자기 키의 최근 30일 사용량과 금액 확인

<a id="screens"></a>
## Screens

화면 속 이름, 모델, 단가는 모두 지어낸 데모 데이터

**모델 추가 후 바로 호출**

거절되던 요청이 모델을 추가한 뒤 재시작 없이 성공

![거절된 호출, 관리 앱에서 모델 추가, 같은 호출의 성공](docs/images/model-flow.gif)

**모델 관리**

![모델마다 연결된 Provider와 지금 적용 중인 단가](docs/images/admin-models.png)

**감사**

![운영자가 한 일만 고른 7일간의 감사 기록과 6시간 단위 건수](docs/images/admin-audit.png)

**개발자 콘솔**

![개발자가 발급한 키 목록과 자기 사용량](docs/images/console.png)

<a id="architecture"></a>
## Architecture & Workflow

### Request Flow

```mermaid
flowchart LR
    app[서비스와 개발자] -->|발급받은 키| gateway[게이트웨이]
    gateway -->|원본 키| openai[OpenAI 호환 서비스]
    gateway -->|원본 키| claude[Claude API]
    gateway <-->|키, 모델, 사용 기록| redis[(Redis)]
    admin[관리 앱] <-->|키, 모델 변경| redis
    redis -->|사용 기록 복제| pg[(PostgreSQL)]
    pg -->|사용량과 감사 조회| admin
```

- 발급받은 키를 검증하고 요청한 모델의 Provider 한 곳으로 전달
- Claude API로 가는 요청과 답은 OpenAI 형식과 서로 변환
- 모델을 호출할 때마다 시작과 결과, 토큰 수 기록
- 사용 기록을 PostgreSQL로 복제하는 일은 별도 레포지토리가 담당

### Project Structure

```text
wmah-llm-auth-gateway/
├── src/llm_auth_gateway/   # 게이트웨이, 개발자 콘솔
│   └── admin_app/          # 관리 앱 API
├── admin-ui/               # 관리 앱 화면, 브라우저 테스트
├── tests/                  # 단위, 통합, 보안, E2E 테스트
└── docs/                   # 상세 문서, 운영 문서
```

<a id="tech-stack"></a>
## Tech Stack

| 기술 | 역할 |
|---|---|
| ![Python](https://img.shields.io/badge/Python_3.12%2B-3776AB?style=flat-square&logo=python&logoColor=white) ![uv](https://img.shields.io/badge/uv-DE5FE9?style=flat-square&logo=uv&logoColor=white) | 게이트웨이와 관리 앱, 의존성 관리 |
| ![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white) ![Pydantic](https://img.shields.io/badge/Pydantic_2-E92063?style=flat-square&logo=pydantic&logoColor=white) ![HTTPX](https://img.shields.io/badge/HTTPX-4B5563?style=flat-square) | API 서버, 입력 검증, Provider 호출 |
| ![Redis](https://img.shields.io/badge/Redis_7-DC382D?style=flat-square&logo=redis&logoColor=white) | 키 검증값, 모델 목록, 계정, 사용 기록 저장 |
| ![PostgreSQL](https://img.shields.io/badge/PostgreSQL_17-4169E1?style=flat-square&logo=postgresql&logoColor=white) | 사용량 집계와 감사 검색 |
| ![React](https://img.shields.io/badge/React_19-20232A?style=flat-square&logo=react&logoColor=61DAFB) ![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?style=flat-square&logo=typescript&logoColor=white) ![Vite](https://img.shields.io/badge/Vite-646CFF?style=flat-square&logo=vite&logoColor=white) ![Tailwind CSS](https://img.shields.io/badge/Tailwind_CSS_4-06B6D4?style=flat-square&logo=tailwindcss&logoColor=white) | 관리 앱 화면 |
| ![pytest](https://img.shields.io/badge/pytest-0A9EDC?style=flat-square&logo=pytest&logoColor=white) ![Playwright](https://img.shields.io/badge/Playwright-2EAD33?style=flat-square) ![Docker](https://img.shields.io/badge/Docker-2496ED?style=flat-square&logo=docker&logoColor=white) | 테스트, 테스트용 Redis와 DB 구동 |

<a id="getting-started"></a>
## Getting Started

### 주요 실행 환경

- Python 3.12+
- uv
- Redis 7.0+
- Docker
- 비어 있는 6379, 8000 포트

### 환경변수 설정 방법

설정은 환경변수에서만 읽고 `.env` 파일은 읽지 않음

```bash
# 연결할 LLM Provider, 이름은 my_llm
export LAG_PROVIDERS__MY_LLM__BASE_URL="https://PROVIDER_HOST/v1"
export LAG_PROVIDERS__MY_LLM__API_KEY="your-provider-api-key"

# 키 검증과 관리 API에 쓰는 비밀값
export LAG_SECRET_PEPPER="$(openssl rand -hex 32)"
export LAG_ADMIN_TOKEN="$(openssl rand -hex 32)"

# 저장소, 콘솔 주소, Provider 응답 대기 시간(초)
export LAG_REDIS_URL="redis://127.0.0.1:6379/0"
export LAG_CONSOLE_ALLOWED_ORIGINS="http://localhost:8000"
export LAG_UPSTREAM_TIMEOUT_SECONDS=30
```

- `LAG_SECRET_PEPPER`를 바꾸면 이미 발급한 키는 모두 사용 불가
- Claude API 연결과 선택 변수는 [실행 환경 변수](docs/configuration.md#실행-환경-변수) 참고

### 설치 및 실행 명령어

위 환경변수를 설정한 셸에서 실행

```bash
uv sync
REDIS_ID=$(docker run -d --rm -p 127.0.0.1:6379:6379 redis:7-alpine) \
  && { uv run python main.py & GATEWAY_PID=$!; }
```

모델 추가와 키 발급

```bash
curl -sS http://127.0.0.1:8000/admin/models \
  -H "Authorization: Bearer $LAG_ADMIN_TOKEN" \
  -d '{"name": "demo-small", "provider": "my_llm", "provider_model": "your-provider-model"}'

curl -sS http://127.0.0.1:8000/admin/secrets \
  -H "Authorization: Bearer $LAG_ADMIN_TOKEN" -H "Content-Type: application/json" \
  -d '{"owner": "alice", "team": "demo"}'
```

답에 한 번만 나오는 `secret` 값으로 호출

```bash
export OPENAI_BASE_URL="http://127.0.0.1:8000/v1"
export OPENAI_API_KEY="lag_sk_..."

curl -sS "$OPENAI_BASE_URL/chat/completions" \
  -H "Authorization: Bearer $OPENAI_API_KEY" -H "Content-Type: application/json" \
  -d '{"model": "demo-small", "messages": [{"role": "user", "content": "hello"}]}'
```

OpenAI SDK는 위 두 환경변수를 그대로 사용

```python
from openai import OpenAI

completion = OpenAI().chat.completions.create(
    model="demo-small",
    messages=[{"role": "user", "content": "hello"}],
)
print(completion.choices[0].message.content)
```

콘솔 계정을 만들고 답에 나온 임시 비밀번호로 Chrome에서 `http://localhost:8000/console`에 로그인

```bash
curl -sS http://127.0.0.1:8000/admin/console/users \
  -H "Authorization: Bearer $LAG_ADMIN_TOKEN" -H "Content-Type: application/json" \
  -d '{"username": "alice", "team": "demo"}'
```

종료

```bash
kill "$GATEWAY_PID"
docker stop "$REDIS_ID"
```

관리 앱은 PostgreSQL이 필요한 별도 프로세스이며 실행 방법은 [관리 앱 안내서](docs/admin-app.md) 참고

### 테스트 방법

위 환경변수를 설정하지 않은 새 셸에서 실행

```bash
uv run pytest tests/unit -q                                                    # 단위 테스트
LAG_TEST_REQUIRE_REDIS=1 uv run pytest tests/integration tests/security -q     # 통합, 보안 테스트 (Docker 필요)
(cd admin-ui && npm ci && npm run build && npm test)                           # 관리 앱 화면 테스트 (Node.js 22.12+ 필요)
```

<a id="documentation"></a>
## Documentation

| 문서 | 내용 |
|---|---|
| [실행과 설정](docs/configuration.md) | 환경변수 전체, Provider와 Claude API 연결, 시크릿 볼트와의 경계 |
| [HTTP API](docs/api.md) | 경로와 인증, 키 기간과 교체 규칙 |
| [클라이언트 안내서](docs/client-guide.md) | SDK별 예제, 오류 형식, Claude 모델을 부를 때, Redis failover |
| [모델 운영](docs/models.md) | 모델 관리, 가격, 금액 계산, [백업과 복구](docs/models.md#백업과-복구) |
| [관리 앱 안내서](docs/admin-app.md) | [관리 앱](docs/admin-app.md#관리-앱), [관리 앱 환경 변수](docs/admin-app.md#관리-앱-환경-변수), [관리 앱 운영](docs/admin-app.md#관리-앱-운영), 감사 기록의 한계 |
| [보안 설계](docs/security-boundary.md) | 보안 경계, 콘솔 비밀번호 정책, [알고 받아들인 위험](docs/security-boundary.md#개발자-콘솔의-의도적-트레이드오프) |
| [접근성 측정 기록](docs/console-accessibility.md) | 개발자 콘솔의 WCAG 2.2 측정값 |
| [테스트 안내](docs/testing.md) | 전체 테스트 명령과 건너뛰는 조건 |
| [비밀값 경계와 E2E](docs/operations/secret-boundary-and-e2e.md) | 비밀값별 보관 위치, 실제 Provider로 시험하는 방법 |
| [사용 기록 형식](docs/operations/usage-stream-contract.md) | 사용 기록의 필드와 호환성, 보관 기간 |
| [관리 앱 화면 개발](admin-ui/README.md) | 화면 빌드와 브라우저 테스트 |
| [협업 규칙](CONTRIBUTING.md) | 이슈, 브랜치, PR 규칙 |
