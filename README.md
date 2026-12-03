# RAGBalance

RAGBalance is a workspace-scoped retrieval-augmented generation application designed to reduce avoidable model spend. It combines exact and semantic answer caching, deterministic small/large model routing, context optimization, distributed single-flight request sharing, persistent usage accounting, and atomic workspace budgets.

Generated and cached answers do **not** undergo a separate answer-verification or model-review stage. Retrieved sources help users inspect the supplied evidence, but an answer may still omit context, misinterpret evidence, or contain mistakes.

## Architecture

```text
Browser → React/Vite frontend → FastAPI API → PostgreSQL
                                  │    ├── Redis (cache, leases, Celery broker)
                                  │    ├── Qdrant (document and semantic-cache vectors)
                                  │    ├── Sentence Transformers (embeddings)
                                  │    └── LiteLLM → hosted provider or Ollama
                                  │
                                  └── shared document storage ← Celery worker + Beat
```

- **PostgreSQL** is authoritative for users, memberships, workspaces, active document versions, conversations, settings, usage, prices, reservations, and durable document jobs.
- **Qdrant** stores document embeddings and semantic-cache query vectors in separate collections. PostgreSQL still determines which document versions are searchable.
- **Redis** stores authoritative cached answer records, Celery messages, single-flight leases, and short-lived shared generation results.
- **Celery** extracts PDF, DOCX, and TXT content, chunks it, embeds it, and publishes indexed versions. Beat dispatches the durable PostgreSQL outbox.
- **LiteLLM** provides a backend-only adapter for provider-qualified small and large models, including Ollama models.

All documents, conversations, cache entries, settings, analytics, and budgets are scoped to a current authorized workspace membership. Conversations are private to their creator. Provider credentials never enter the frontend bundle.

## Prerequisites

- Docker Engine with Docker Compose v2
- At least 8 GB RAM available to Docker; more may be needed for larger local embedding or Ollama models
- A hosted provider API key, or an Ollama server with the configured models already pulled

The first document or semantic-cache request downloads the configured Sentence Transformers model into a persistent Docker volume. This can take time and requires network access unless the model is already present.

## Quick start with Docker Compose

Create the local environment file:

```bash
cd /home/aravinds/Downloads/RAG
cp .env.example .env
```

Edit `.env`. Replace the PostgreSQL password and configure either hosted model credentials or Ollama. Then build and start the complete application:

```bash
docker compose up --build -d
docker compose logs -f api worker
```

Open <http://localhost:5173>. The API is exposed at <http://localhost:8000>.

The API container runs `alembic upgrade head` before starting Uvicorn. To apply migrations explicitly without starting the API:

```bash
docker compose run --rm api alembic upgrade head
```

Stop containers while preserving data:

```bash
docker compose down
```

Stop containers and delete all named volumes, including PostgreSQL data, Qdrant vectors, Redis data, uploaded documents, and downloaded embedding models:

```bash
docker compose down --volumes
```

That second command is destructive and cannot be undone from this project.

## Environment configuration

The root [`.env.example`](.env.example) contains every normal local Compose setting and safe placeholders. Copy it to `.env`; `.env` is ignored by Git.

| Variable | Purpose |
| --- | --- |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | Local PostgreSQL database and credentials |
| `VITE_API_BASE_URL` | Public browser-visible API address; never put secrets in `VITE_*` variables |
| `CORS_ORIGINS` | JSON list of allowed browser origins |
| `SMALL_MODEL`, `LARGE_MODEL` | Provider-qualified LiteLLM model names |
| `SMALL_MODEL_API_KEY`, `LARGE_MODEL_API_KEY` | Backend-only provider credentials |
| `SMALL_MODEL_API_BASE`, `LARGE_MODEL_API_BASE` | Optional provider or Ollama endpoints |
| `*_MODEL_CONTEXT_TOKENS` | Configured model context capacities |
| `*_MODEL_*_COST_PER_MILLION` | Default USD input/output token prices |
| `EMBEDDING_MODEL`, `EMBEDDING_DEVICE` | Sentence Transformers model and execution device |
| `EMBEDDING_COST_PER_MILLION` | Optional configured embedding estimate; omission means unknown cost |
| `ANSWER_CACHE_*` | Cache enablement, TTL, semantic threshold, candidates, and collection |
| `CHAT_*`, `CONTEXT_*` | Retrieval, conversation-history, overlap removal, ranking, and context limits |
| `ROUTER_*` | Deterministic routing thresholds and default request budget |
| `PROVIDER_*` | Bounded retry and large-to-small operational fallback settings |
| `SINGLEFLIGHT_*` | Redis lease, wait, polling, and result handoff limits |
| `WORKSPACE_MONTHLY_BUDGET_USD` | Default budget for newly created workspaces |
| `UPLOAD_*`, `DOCUMENT_*`, `CHUNK_*` | File, extraction, and chunking limits |

Compose overrides database, Redis, Qdrant, and storage URLs with internal service addresses. API and worker mount the same absolute `/app/storage` path. Never serve this storage directory as static content.

### Hosted model configuration

The default example uses OpenAI-qualified names:

```dotenv
SMALL_MODEL=openai/gpt-4o-mini
LARGE_MODEL=openai/gpt-4o
SMALL_MODEL_API_KEY=replace-with-provider-key
LARGE_MODEL_API_KEY=replace-with-provider-key
SMALL_MODEL_API_BASE=
LARGE_MODEL_API_BASE=
```

LiteLLM supports other provider-qualified names. Use the corresponding backend key and optional API base. Update configured context limits and prices to match the selected models. Workspace owners can later select different provider-qualified model names in Settings, but keys and endpoints remain environment-only.

### Ollama configuration

Install Ollama on the host, pull both configured models, and keep its server running. For example:

```bash
ollama pull llama3.2:3b
ollama pull llama3.1:8b
```

Then use:

```dotenv
SMALL_MODEL=ollama/llama3.2:3b
LARGE_MODEL=ollama/llama3.1:8b
SMALL_MODEL_API_KEY=
LARGE_MODEL_API_KEY=
SMALL_MODEL_API_BASE=http://host.docker.internal:11434
LARGE_MODEL_API_BASE=http://host.docker.internal:11434
SMALL_MODEL_INPUT_COST_PER_MILLION=0
SMALL_MODEL_OUTPUT_COST_PER_MILLION=0
LARGE_MODEL_INPUT_COST_PER_MILLION=0
LARGE_MODEL_OUTPUT_COST_PER_MILLION=0
```

Compose maps `host.docker.internal` to the host gateway. Ollama must listen on an address reachable from Docker, and local firewall rules must allow it. Zero configured price means no monetary provider charge is recorded; local compute and infrastructure costs are not estimated.

## Local development without application containers

Infrastructure can run in Docker while the application runs on the host:

```bash
docker compose up -d postgres redis qdrant

cd backend
source .venv/bin/activate
alembic upgrade head
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

In another terminal:

```bash
cd backend
source .venv/bin/activate
celery -A app.workers.celery_app.celery_app worker --loglevel=INFO --beat --concurrency=1
```

And for the frontend:

```bash
cd frontend
npm install
npm run dev
```

For host development, use `backend/.env.example` as the backend template because its service URLs point to `localhost`. The API and worker must use the same absolute `STORAGE_ROOT`.

## Upload and chat workflow

1. Register and create or select a workspace.
2. Open **Documents** and upload a PDF, DOCX, or UTF-8 TXT file within the configured size limit.
3. The version moves through `queued`, `processing`, and `ready`, or displays a `failed` message. Scanned PDFs require external OCR before upload.
4. A replacement is searchable only after all vector batches finish. A failed replacement does not remove the previous ready version.
5. Open **Chat**, create a private conversation, and select all ready documents or an explicit nonempty subset.
6. Ask a question. Expand source cards to inspect the exact retrieved excerpts supplied to the model.
7. Review cache status, single-flight status, routed and executed model, routing reason, latency, context metadata, and recorded cost beside the answer.

The files in [`sample-documents/`](sample-documents) are clearly labeled synthetic material for manual upload. They are not tests, benchmarks, or verification data.

## Retrieval, semantic cache, and invalidation

Questions first attempt an exact Redis lookup. An exact miss is embedded and checked against the dedicated Qdrant semantic-cache collection using the configured threshold and the same eligibility metadata. A semantic miss proceeds to active-document retrieval and generation.

Eligibility binds the answer to workspace and private membership scope, selected documents, corpus revision, relevant conversation history, cache generation, exact configuration versions and settings, query text/vector, and absolute expiry. Redis answer records are authoritative; a Qdrant vector alone can never serve an answer.

Only normally completed answers with attached retrieved sources are cached. Their presence means the source excerpts were supplied to the model, not that the answer was verified. Cache hits retain original source, model, routing, usage, and context provenance and do not repeat the original generation charge or extend the entry TTL.

Publishing a replacement, deleting searchable content, clearing the workspace cache, or changing workspace runtime settings makes older entries ineligible. Owner cache clearing increments a durable generation before best-effort physical cleanup. No global Redis flush or unscoped Qdrant deletion is used.

## Context optimization and request sharing

Retrieved candidates are normalized, exact duplicates are removed, and substantially overlapping chunks are discarded in favor of the highest-relevance copy. Deterministic document-diversity ranking then selects and packs evidence within the routed model's input capacity after reserving configured output tokens and a fixed margin. Conversation history and retrieval candidates are bounded.

Identical concurrent cache misses use Redis single-flight leases. Fingerprints include workspace and private access scope, conversation context, documents, corpus revision, configuration, query, and request budget. Owners use random expiring tokens, owner-checked renewal/publication/release scripts, bounded waiting, and takeover after failure or expiry. Followers record zero generation cost for their request while retaining leader provenance.

## Routing and budget accounting

The deterministic router runs only on cache misses after retrieval signals are known. It considers question length and complexity terms, cross-document synthesis, conversation dependency, context length and relevance, model context limits, the request cap, and remaining workspace budget. Straightforward requests use the small model. Complex synthesis may use the large model when its conservative bounded estimate fits.

Provider retries are bounded and limited to timeout, rate-limit, and unavailable-model failures. An operational large-to-small fallback is allowed only when context and budgets still fit. There is no runtime answer-quality score, verification retry, or quality-based escalation.

Before billable work, PostgreSQL atomically reserves a conservative amount under a workspace row lock. Concurrent requests see settled spend plus active reservations. Completion reconciles provider-reported cost when available, otherwise configured estimates, records failed attempts conservatively, and releases unused reservation. Costs are labeled `actual`, `estimated`, or `unknown`. Cache hits and single-flight followers never repeat the original answer's generation cost.

Workspace owners can configure the monthly budget, default request budget, models, cache threshold/TTL, retrieval count, context limit, and output reserve. Effective-dated model price records include currency; the application does not invent currency conversion or hypothetical savings.

## API overview

All routes use the `/api/v1` prefix.

| Area | Endpoints |
| --- | --- |
| Application | `GET /info` |
| Authentication | `POST /auth/register`, `POST /auth/login`, `POST /auth/logout`, `GET /auth/me` |
| Workspaces | `GET/POST /workspaces`, `GET /workspaces/{workspace_id}` |
| Membership | `GET/POST /workspaces/{workspace_id}/members`, `DELETE /workspaces/{workspace_id}/members/{user_id}` |
| Settings and budget | `GET/PATCH /workspaces/{workspace_id}/settings`, `GET/PATCH /workspaces/{workspace_id}/budget` |
| Documents | upload/list/detail/status/replace/retry/delete under `/workspaces/{workspace_id}/documents` |
| Conversations | CRUD under `/workspaces/{workspace_id}/conversations` |
| Questions | `POST /workspaces/{workspace_id}/conversations/{conversation_id}/questions` |
| Cache | `DELETE /workspaces/{workspace_id}/cache` for owners |
| Analytics | summary, models, latency, daily trends, provider calls, and prices under `/workspaces/{workspace_id}/analytics` |

Swagger UI is available at <http://localhost:8000/docs> while the local API is running. Every workspace endpoint rechecks PostgreSQL membership; client route guards and workspace IDs are never treated as authorization.

## Persistent data and operations

Compose creates named volumes:

- `postgres_data` for application state and accounting
- `redis_data` for append-only Redis persistence
- `qdrant_data` for document and semantic-cache vectors
- `document_storage` shared by API and worker
- `model_cache` shared by API and worker for embedding weights

Useful operational commands:

```bash
docker compose ps
docker compose logs -f api worker
docker compose restart api worker frontend
docker compose run --rm api alembic upgrade head
```

## Known limitations

- Answers can be wrong. Sources and metadata support human inspection but do not constitute verification.
- Scanned PDFs are detected and rejected with an OCR message; OCR is not included.
- Sentence Transformers inference runs in-process and can be memory intensive. The API and worker may each load a model copy.
- The Compose worker combines Celery worker and Beat for a compact local topology. Larger deployments should run them separately and coordinate Beat as a singleton.
- Local Ollama latency and capacity depend on host hardware and model size. RAGBalance does not estimate electricity or infrastructure cost.
- Redis cache cleanup is best effort after durable invalidation. Expired inert Qdrant cache vectors may remain until later cleanup.
- Document ingestion and vector cleanup are asynchronous; shutting down during work delays completion until services restart.
- The frontend is built with `VITE_API_BASE_URL`; changing the public API address requires rebuilding the frontend image.
- Compose is intended for local use. It does not configure TLS, backups, secret management, horizontal scaling, or production monitoring.

No model-based answer-verification stage or fabricated savings calculation is included. The v2 upgrade adds offline evaluation and citation-label diagnostics, described below.

## Retrieval and reliability upgrade (v2)

Follow-ups use up to three recent user questions as bounded retrieval background;
previous assistant answers are never used as retrieval evidence. The original question
remains the saved question and the answering prompt. Resolution is deterministic,
adds no provider calls, and falls back to the original question when no bounded
background is available. This is contextual query expansion, not a learned pronoun
resolver; ambiguous referents can still require a more specific user question.
Embedding estimates include the expanded query. Cache and single-flight eligibility
include every retrieval setting and the retrieval policy version.

Semantic reuse now requires matching ordered content tokens, sensitive symbols and
uppercase acronyms, allowing only narrow politeness/punctuation variants. Changed
entities, dates, numbers, units, negation and uncertain paraphrases cause a miss.
Only acceptance/rejection reason codes are logged. This deliberately lowers semantic
cache hit rate to reduce false reuse; exact caching remains available.

Newly indexed versions receive a matching sparse keyword index in the separate
`<document collection>_lexical_v2` collection. This avoids changing existing dense
collection schemas and works with the pinned Qdrant 1.15.5 topology. Both paths use
identical workspace, active-ready-version and optional selected-document filters.
Keyword vectors use deterministic hashed term-frequency weights; this is keyword
retrieval, not corpus-wide BM25. Reciprocal-rank fusion combines candidates, followed
by local BM25 reranking over the bounded authorized candidate set. Hash collisions
are possible; reranking compares actual text tokens. No global IDF statistics are
used. Missing/failed keyword indexes time out and fall back to dense retrieval.
Optional-phase latency is persisted; local compute cost is unknown, not asserted zero.

`RETRIEVAL_CANDIDATES` bounds each search; workspace retrieval count bounds returned
candidates. `RETRIEVAL_RERANK_ENABLED`, `RETRIEVAL_LEXICAL_WEIGHT`,
`RETRIEVAL_HYBRID_ENABLED`, `RETRIEVAL_OPTIONAL_TIMEOUT_SECONDS`, and the follow-up
settings in `.env.example` control behavior. More candidates add query work; ranking
and cache tradeoffs need measurement on your corpus. Routing uses assembled prompt
size, and awards cross-document synthesis weight only when question intent supports it.

Chunking uses sentence/paragraph/word boundaries, retains original page and body offsets,
repeats DOCX headings and table headers, and never merges separate source sections.
`CHUNK_TOKEN_LIMIT` is conservatively enforced using UTF-8 byte length as a token
upper bound. It can underfill chunks, especially for multilingual text. PDF layout and
headings remain limited by text extraction. Very large table headers fail with a clear
message rather than silently losing their meaning. Vector payloads record
`INGESTION_CONFIG_VERSION=structure-v2`.

When no evidence fits the available prompt budget, generation is skipped and a
normal insufficient-evidence turn records zero generation calls/tokens/cost. Embedding
work is still accounted for. Evidence is previewed against the larger configured context capacity before routing.
Normal answers retain the evidence-only,
conflict-aware system prompt. Citation label checks record invalid labels, show a UI
notice, and prevent caching that answer; they do not verify factual support.

### Apply and reindex

No SQL migration is required. Merge the new `.env.example` settings into your `.env`,
then rebuild application containers:

```bash
docker compose up --build -d api worker frontend
```

Existing ready dense versions remain searchable. To adopt structure-aware chunks and
populate keyword vectors, use Documents → Replace for each document, uploading the
same source file. The durable ingestion outbox indexes both collections before atomic
publication. Previous ready versions remain active if replacement fails. Do not delete
existing documents or Qdrant collections to reindex. Version cleanup removes vectors
from both collections. Changing an ingestion-version label alone does not reindex data.

### Regression checks and offline evaluation

The explicit upgrade request authorizes the following tests and evaluation despite the
older blanket restriction in AGENTS.md. The starter set is new synthetic evaluation
data; existing `sample-documents/` remain manual-use material.

```bash
cd backend
LITELLM_LOCAL_MODEL_COST_MAP=True python -m unittest discover -s tests -v
python -m evaluation.run --predictions /absolute/path/predictions.jsonl --k 8
cd ../frontend
npx tsc --noEmit
npm run build
```

`backend/evaluation/starter.jsonl` covers facts, follow-ups, identifiers, cache changes,
conflicts, missing evidence, replacement, and workspace boundaries. Replace synthetic
IDs with matching evaluation corpus IDs before collecting real application results.
The offline runner accepts one JSON object per line with `id`, `retrieved_ids`, and
optional `answer`, `source_labels`, `cache_status`, `latency_ms`, and `cost_usd`.
It reports recall@k, MRR, nDCG, strict reference answer match, label validity, cache
false-hit rate among semantic hits, scope violations, and measured latency/cost.
Missing observations are null. Independent human/model citation-support judgments can
be supplied separately through `--judgments`; no grader or provider runs in this tool
or in the answering path. This starter dataset is not a production quality benchmark.
