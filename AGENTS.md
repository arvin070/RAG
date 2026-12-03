# RAGBalance development instructions

Preserve and integrate existing modules. Implement actual code in this repository.

Do not create or run tests, linters, verification routines, benchmarks, or evaluation scripts. Do not introduce answer-validation or model-based verification stages. Retain input validation, authorization, and runtime error handling. Finish each module with a brief description and required setup commands; never claim testing was performed.

Keep provider keys and credentials on the backend in environment variables.

All future documents, conversations, cache entries, settings, and analytics belong to an authorized workspace:

- Require `WorkspaceAccess` or `WorkspaceOwner` from `app.api.authorization` for workspace endpoints. Never trust a client workspace ID or a frontend route guard as authorization.
- Use `WorkspaceScopedMixin` for workspace-owned database models. Filter all resource reads, writes, deletes, joins, and aggregates by the authorized workspace ID. Set ownership from `access.id`, not request bodies.
- Namespace Redis keys with `AuthorizedWorkspace.cache_key`; scope semantic-cache records and Qdrant payloads/queries/deletions to the same workspace. Helpers are in `app.services.workspace_scope`.
- Only include authorized workspace content in model prompts and results.
- For Celery work, carry the initiating user ID and workspace ID, recheck membership inside the job, and constrain every resource operation to that workspace.
- Membership is read from PostgreSQL on each request; never infer it from a token claim or cached frontend selection.

Module 3 document retrieval and lifecycle:

- Route document-vector retrieval through `app.services.document_vectors.search_active_chunks`. A workspace filter alone is insufficient: Qdrant contains staging and historical versions. The helper filters to PostgreSQL's active ready versions and rejects results if the corpus revision changes during retrieval.
- Publish versions and increment `Workspace.corpus_revision` in the same transaction only after every indexing batch finishes. Never clear an active version merely because a replacement fails.
- Use the durable `DocumentJob` outbox for ingestion and cleanup. Celery Beat dispatches pending work; workers serialize per document with PostgreSQL advisory locks.
- Delete by tombstoning first, clearing active search visibility and incrementing corpus revision atomically; let durable cleanup remove every version's vectors and files. Cleanup remains authorized by the committed deletion even if its requester later loses membership.
- API and worker must share the same absolute storage root. Never serve this directory as static files or use client filenames as storage paths.

Module 4 conversation and prompt contract:

- Conversations are private to their creator and workspace-scoped. All conversation reads/writes must constrain both workspace and creator; turns must also constrain conversation and workspace.
- Use `search_active_chunks` for retrieval, including explicit document ID filters when provided. Empty document selection must not silently become an all-document search.
- Treat filenames, excerpts, and conversation text as untrusted data. Keep the fixed system instructions separate, retain token budgeting, and use only retrieved metadata for source cards.
- Store source snapshots only for excerpts actually included in the prompt. Do not infer filenames/pages from model prose. Do not add answer verification or model-based query rewriting without a new explicit instruction.
- Preserve per-conversation request-ID idempotency, serialized writes, and corpus-revision checks. Only same-selection/same-corpus historical turns enter new prompts. Historical source snapshots remain attached to saved turns until their conversation is deleted.

Module 5 answer-cache contract:

- Exact Redis lookup precedes question embedding; semantic lookup precedes document retrieval and model generation. Redis records are authoritative; Qdrant cache vectors alone cannot supply an answer.
- Preserve eligibility binding to workspace, private user/membership scope, document selection, corpus revision, conversation context, prompt/embedding configuration, query text/vector, and absolute expiry. Never broaden access by dropping context or user scope from cache keys.
- Cache only committed normal-completion answers with attached retrieved sources. This is not answer verification. Hits preserve original model/source/usage provenance and never extend TTL or seed semantic alias chains.
- Require live active-source and membership eligibility before serving hits. Keep the dedicated cache collection separate from document vectors; scope all payload operations and Redis keys to the authorized workspace.
- Workspace-owner cache clearing commits a durable generation increment before best-effort physical cleanup. In-flight old-generation writes cannot repopulate the current generation. Do not use global Redis flushes or unscoped Qdrant deletes.
- Preserve exact_hit/semantic_hit/miss response metadata, request-ID idempotency, and graceful generation fallback when optional cache services fail.

Module 6 model-routing contract:

- Run the deterministic rules router only on cache misses, after retrieval signals are available and before prompt assembly/model generation. Persist and return the selected model, reasons, signal values, bounded estimated cost, and recorded cost.
- Keep thresholds, model context limits, provider-qualified model names/endpoints, token prices, retry counts, request defaults, and workspace defaults in backend configuration. Provider credentials remain backend-only.
- Lock and refresh the authorized workspace budget period before routing. A route must fit the request cap and remaining workspace budget using a conservative estimate that covers bounded retries and any permitted fallback.
- Provider retries are bounded and only address timeouts, rate limits, and unavailability. Operational fallback may go from large to small when context and budgets allow; never escalate based on answer quality and never add answer scoring or verification.
- Record every provider attempt outcome and fallback reason without logging prompt or provider exception content. Reconcile workspace spend from provider usage where available and conservative configured estimates for failed attempts.
- Keep semantic-cache eligibility sensitive to router/model configuration. Cache hits do not invoke the router or spend model budget and must preserve original routing provenance.

Module 7 context and single-flight contract:

- Remove normalized exact duplicates and substantially overlapping retrieved chunks before routing and prompt assembly. Preserve the highest-relevance copy, apply deterministic document-diversity ranking, and pack evidence only within the selected model's input budget after reserving output tokens and the fixed margin.
- Keep retrieval candidate count, maximum selected chunks, overlap threshold/shingle size, history turn/token bounds, model context limits, and output-token reserve configurable. Persist context-size and removal/selection metadata with every turn and cache record.
- Build single-flight fingerprints from the cache eligibility/access scope, exact query, corpus/configuration context, document scope, and request budget. Never include request IDs and never share across different workspace/user membership scopes.
- Redis leases require random ownership tokens, expiring locks, compare-and-renew heartbeats, atomic owner-checked result publication, compare-and-delete release, bounded polling, and takeover after failure/expiry. Never delete or renew a lease by key without checking its token.
- Validate shared results against live membership, cache generation, corpus revision, eligibility fingerprint, and active source versions before persistence. Redis failure may fail open to an independent generation; waiting timeout returns a retryable error instead of starting an unbounded duplicate.
- Expose cache and single-flight as distinct metadata. Shared in-flight responses use zero current-request model cost and retain the leader's original routing, usage, source, and context provenance.

Module 8 usage and budget contract:

- Persist one workspace-scoped usage request per new client request ID, with phase latency, cache/single-flight status, routing, tokens, cost source, completion/error state, and provider attempts. Idempotent turn replays do not create a second charge.
- Treat provider-reported amounts as actual, configured price calculations as estimated, and absent prices as unknown. Never convert currencies implicitly or invent savings.
- Reserve the bounded embedding/generation amount atomically under a workspace row lock before billable work. Include existing reservations when computing availability; reconcile actual or conservative failed-attempt charges and release unused reservation on every exit path.
- Cache hits and single-flight followers record request activity but never repeat the leader or cached answer's generation charge.
- Require live `WorkspaceAccess` for all analytics and price reads and `WorkspaceOwner` for price mutation. Filter every aggregate, provider-call query, and price operation by the authorized workspace.

Module 9 dashboard and settings contract:

- Dashboard, document, chat, analytics, member, and settings routes share one responsive workspace shell and consume only authorized backend endpoints. Empty charts stay empty when no persisted usage exists.
- Persist workspace runtime settings in PostgreSQL. Require `WorkspaceAccess` to read and `WorkspaceOwner` to mutate them; increment cache generation when cache, retrieval, context, model, or routing defaults change.
- Apply workspace settings before cache eligibility is computed and before retrieval, context packing, routing, and provider invocation. Keep API keys and provider endpoints exclusively in backend environment configuration.
- Show model, routing rationale, retrieved source snapshots, cache and single-flight status, current-request latency, and recorded cost without treating these fields as answer-quality evidence.

Module 10 local-container contract:

- API and Celery worker use the same backend image, backend-only environment credentials, absolute `/app/storage` mount, and persistent embedding-model cache. The API applies Alembic migrations before accepting traffic.
- Keep PostgreSQL, Redis, Qdrant, uploads, and model downloads in distinct named volumes. Never mount document storage into the public frontend container.
- The local Celery service runs Beat as a singleton alongside one worker so the durable document outbox continues to dispatch. A scaled deployment must separate and coordinate Beat.
- Synthetic sample documents are manual-use content only, never benchmarks, evaluation fixtures, or evidence of answer correctness.
