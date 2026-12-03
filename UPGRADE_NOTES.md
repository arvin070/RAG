# RAGBalance upgrade delivery

Implemented bounded conversation-aware retrieval using original user questions, conservative semantic-cache equivalence, a separate authorized keyword index, reciprocal-rank fusion and local candidate BM25 ranking, structure-aware chunks with repeated DOCX headings/table headers, generation bypass for missing evidence, citation-label diagnostics, assembled-context routing, and offline evaluation metrics.

Validation: 23 unittest regression tests passed (0.293 seconds in the final run), TypeScript --noEmit passed, Vite production build passed, Python compilation passed. Vite reports an existing-size-class bundle warning (757 kB main bundle). Tests include in-memory Qdrant and mocked application/database/provider paths; live PostgreSQL/Redis/Qdrant-server ingestion and hosted-provider quality were not exercised. No production quality, cost savings, or end-to-end latency gains are asserted.

New local retrieval/resolution adds zero provider calls by construction. Optional retrieval time and unknown local compute cost are persisted per turn. Cache reuse is deliberately narrower. Keyword retrieval adds index storage and query work. Follow-up handling is bounded context expansion, not a learned language rewrite. Byte-bounded chunking is conservative and can underfill multilingual chunks. Offline metrics need actual application predictions; citation support uses independently supplied judgments.

Setup: merge appended .env.example settings into .env, then run `docker compose up --build -d api worker frontend`. No SQL migration. Use Documents → Replace with the same original files to reindex; old ready versions remain active until successful replacement. Detailed settings, checks and evaluation commands are in README.md.
