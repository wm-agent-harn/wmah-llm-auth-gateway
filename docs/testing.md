# 테스트 안내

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
[`admin-ui/README.md`](../admin-ui/README.md)에 있습니다.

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
key가 없으면 BLOCKED입니다([실행 방법](operations/secret-boundary-and-e2e.md#claude-api-실제-호출)).
BLOCKED는 PASSED가 아니며, 이 문서는 streaming, 운영 dashboard,
in-app sentinel logic, AC-7 완료를 범위 안이라고 주장하지 않습니다.
