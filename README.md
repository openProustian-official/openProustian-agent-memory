# openProustian Agent Memory — AgentMemories Code Track

This repository keeps the original mem2.0 memory kernel and adds only a thin
AgentMemories Add/Search HTTP adapter for the **submit code, platform deploys** track.
No Eval Key, model API, database, or external service is required.

## Adapter boundary

The adapter only translates the competition wire contract into the original kernel
verbs:

| Competition endpoint | Original mem2.0 verb |
| --- | --- |
| `POST /add` | `batch_add` |
| `POST /search` | `search` |
| `GET /health` | adapter health check |

Storage, indexing, keyword/vector recall, fusion, reranking, scope isolation, and
concurrency remain implemented by the original kernel under `src/`.

## Docker startup

```bash
docker build -t openproustian-agent-memory .
docker run --rm --name openproustian-agent-memory \
  -p 8000:8000 \
  openproustian-agent-memory
```

Equivalent Compose startup:

```bash
docker compose up --build
```

The container exposes:

| Purpose | Method | Path |
| --- | --- | --- |
| Health | `GET` | `/health` (also `/healthz`) |
| Add | `POST` | `/add` (also `/v1/add`) |
| Search | `POST` | `/search` (also `/v1/search`) |

The default port is `8000`. Set the host-side Compose port with `PORT`, for example
`PORT=8137 docker compose up --build`.

## Add

```bash
curl -sS http://localhost:8000/add \
  -H 'Content-Type: application/json' \
  -d '{
    "request_id":"eval:run-1:sample-0:chunk-0",
    "messages":[
      {"role":"user","timestamp":1704067200000,"content":"The launch codename is Proust."},
      {"role":"assistant","timestamp":1704067201000,"content":"I will remember that."}
    ],
    "user_id":"eval:run-1:sample-0:conv-0",
    "session_id":"eval:run-1:sample-0:session-0"
  }'
```

`timestamp` is optional. Each message is mapped to one original `batch_add` item. The
adapter returns success only after all items are searchable:

```json
{"success":true,"request_id":"eval:run-1:sample-0:chunk-0","user_id":"eval:run-1:sample-0:conv-0","session_id":"eval:run-1:sample-0:session-0"}
```

`request_id` is retry-safe within the running process. Reusing it with a different body
returns `409`.

## Search

```bash
curl -sS http://localhost:8000/search \
  -H 'Content-Type: application/json' \
  -d '{
    "query":"What is the launch codename?",
    "options":["Proust","Orwell"],
    "user_id":"eval:run-1:sample-0:conv-0",
    "top_k":100
  }'
```

Response:

```json
{"data":[{"id":"<memory-id>","content":"The launch codename is Proust.","score":1.0}]}
```

The mapping to the original search payload is direct:

```json
{
  "tenant_id": "agentmemories-evaluation",
  "scope": "<competition user_id>",
  "query": "<competition query>",
  "k": 100
}
```

`options` is validated for protocol compatibility but is not added to the query. Search
returns memory evidence, not a final answer.

## Runtime behavior

- `user_id` maps to the original exact user scope, preserving isolation.
- `session_id`, role, timestamp, request ID, and message position are retained as
  metadata.
- The adapter uses the original `ThreadingHTTPServer` concurrency behavior and adds no
  global lock.
- The submitted profile uses the original in-process stores and deterministic offline
  plugins. State is fresh for each container run and is lost after restart.
- Run one container replica because the in-process state is not shared across replicas.

## Verification

```bash
python -m unittest tests.unit.competition.test_contract
```

Then verify that `GET /health`, Add, and Search all return HTTP 200.

## Original method and submission changes

- Original implementation: openJiuwen Agent Memory project contributors.
- Original source: [openJiuwen/agent-memory, branch `mem2.0`](https://gitcode.com/openJiuwen/agent-memory/tree/mem2.0), imported from revision `b810f7f61abc12791f80cffe4f5157221a25b9bf`.
- Technical report: [`docs/design/architecture.md`](docs/design/architecture.md), with
  interface specifications under [`docs/specs/`](docs/specs/).
- Submission change: AgentMemories wire adapter, minimal Docker packaging, contract
  tests, and this run guide. The memory kernel under `src/` is unchanged.
