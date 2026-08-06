# openProustian Agent Memory — AgentMemories Code Track

This repository is packaged for the AgentMemories **“submit code, platform deploys”**
route. It provides a public Docker build, synchronous Add/Search wrappers, a health
endpoint, and complete local run instructions. It does not use or expect an Eval Key.

## What the platform evaluates

The public evaluator first performs a smoke test, ingests message chunks through Add,
then calls Search for ranked memory evidence. The published benchmark families cover:

- long-context and multi-session factual, temporal, update, and multi-hop recall;
- user preferences and persona consistency;
- scripts, procedures, and rule memory;
- coding-agent and repository-context memory.

The public runner uses up to 64 Add workers and 32 Search workers, sends at most 20
messages per Add request, requests up to `top_k=100`, and allows long HTTP timeouts.
The adapter preserves the original threaded HTTP concurrency model. Each Add returns
`200` only after every message in that request is stored and searchable.

## Docker startup

Requirements: Docker 24+ (or another recent Docker Engine). No API key, model download,
database, or external service is required.

```bash
docker build -t openproustian-agent-memory .
docker run --rm --name openproustian-agent-memory -p 8000:8000 openproustian-agent-memory
```

Equivalent Compose startup:

```bash
docker compose up --build
```

Service endpoints:

| Purpose | Method | Path |
| --- | --- | --- |
| Health | `GET` | `/healthz` |
| Add | `POST` | `/add` (also `/v1/add`) |
| Search | `POST` | `/search` (also `/v1/search`) |

The container listens on port `8000`. Set the host-side Compose port with `PORT`, for
example `PORT=8137 docker compose up --build`. The default maximum JSON request body is
64 MiB and can be changed with `MAX_BODY_BYTES`.

## Add contract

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

Successful response (sent only after both messages are searchable):

```json
{"success":true,"request_id":"eval:run-1:sample-0:chunk-0","user_id":"eval:run-1:sample-0:conv-0","session_id":"eval:run-1:sample-0:session-0"}
```

`request_id` is idempotent within the running process. Repeating the same request returns
the same success response without duplicating memories; reusing it with a different body
returns `409`.

## Search contract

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
{"data":[{"id":"<stable-memory-id>","content":"The launch codename is Proust.","score":1.0}]}
```

Results are ordered from more relevant to less relevant. With no match, `data` is an
empty array. `options` is accepted for protocol compatibility but is deliberately not
used as retrieval text: Search returns stored memory evidence, not a final answer.

## Isolation and runtime behavior

- `user_id` is mapped to the kernel's exact user scope. Search cannot read another
  `user_id`'s memory.
- `session_id`, role, source timestamp, request ID, and message position are retained as
  metadata. Sessions group events but do not weaken user isolation.
- Add and Search are synchronous and dispatch directly to the original memory kernel;
  different evaluator requests can run concurrently.
- The submitted zero-secret profile uses encrypted, in-process truth storage plus
  deterministic keyword/vector retrieval. Run exactly one container replica. State is
  intentionally fresh for an evaluation run and is lost if that container is restarted.

Recommended platform allocation: Python 3.11 container, one replica, 2 CPU cores, 4 GiB
RAM, port 8000, and a 72-hour task lifetime. No environment secrets are required.

## Verification

Run the contract tests outside Docker with Python 3.11 and `cryptography==42.0.8`:

```bash
python -m unittest tests.unit.competition.test_contract
```

Then run the two `curl` examples above against the built container. `GET /healthz` must
return HTTP 200 before evaluation starts.

### LoCoMo over HTTP

`locomo_http_eval.py` evaluates the deployed path exclusively through `/add` and
`/search`. Download `locomo10.json` from the
[LoCoMo repository](https://github.com/snap-research/LoCoMo), start this service, then run:

```bash
python locomo_http_eval.py --data /path/to/locomo10.json --samples 0 --max-questions 20
```

Use `--output locomo-results.json` to retain per-question results. This retrieval test
needs no model API. It reports evidence recall, hit rate, MRR, latency, and a simple
answer-in-retrieved-context diagnostic. A real generated-answer accuracy score would
require a separate answer model or LLM judge.

## Original method, authors, technical report, and submission changes

- **Original method and implementation:** openJiuwen Agent Memory project contributors.
- **Original public source:** [openJiuwen/agent-memory, branch `mem2.0`](https://gitcode.com/openJiuwen/agent-memory/tree/mem2.0), imported from source revision `b810f7f61abc12791f80cffe4f5157221a25b9bf`.
- **Technical report:** [`docs/design/architecture.md`](docs/design/architecture.md), with
  interface specifications under [`docs/specs/`](docs/specs/) and feature design notes
  under [`docs/features/`](docs/features/).
- **This submission's changes:** added only the AgentMemories wire adapter, root Docker
  packaging, contract tests, and these run instructions; removed non-evaluation agent
  plugins, alternate protocol surfaces, examples, internal evaluation tooling, and old
  deployment profiles. The memory algorithm under `src/` is otherwise unchanged.

This disclosure is organizational: the submission commit identity is a competition
account, while authorship of the original method remains attributed to the source project.
