# ADR 0003 — Knowledge base and hybrid retrieval

- **Status:** Accepted
- **Date:** 2026-12-02

## Context

The agent must ground its answers in Lumen's policies (shipping, returns, refunds,
invoices...), in the customer's language (English or French). Support tickets are short,
noisy (typos, slang) and often contain exact identifiers (order or invoice numbers,
carrier names) that pure semantic search handles poorly.

## Decision

1. **Knowledge base as code**: 14 policy documents per language in `data/kb/{en,fr}/`,
   Markdown with front matter (`id`, `title`, `intents`). The policies are consistent with
   the simulated back office (dispatch within 2 business days, 3–5 day standard transit,
   30-day returns, refund timings...). A unit test guards completeness: every document in
   both languages, every intent covered.
2. **Section-level chunking**: one chunk per `##` section, prefixed with its heading path
   ("Refunds > Tracking a refund"); long sections split on paragraph boundaries; tables and
   lists never cut. 116 chunks in total.
3. **Embeddings**: `gemini-embedding-2` via LiteLLM, 768 dimensions (pgvector HNSW indexes
   support at most 2,000), task types `RETRIEVAL_DOCUMENT` / `RETRIEVAL_QUERY`, vectors
   L2-normalised (Gemini only normalises full-size outputs).
4. **Storage**: `kb_chunks` with a `vector(768)` column (HNSW, cosine) and a generated
   `tsvector` column stemmed in the chunk's own language (`english` / `french`, GIN index).
5. **Hybrid search**: top-20 vector + top-20 full-text (words OR-ed, ranked by
   `ts_rank_cd`), fused with Reciprocal Rank Fusion (k = 60), restricted to the ticket's
   language.
6. **Incremental indexing**: a document is re-embedded only when its content hash or the
   index version (embedding model + chunker version) changes.
7. **Evaluation**: relevance = the documents that declare the ticket's intent; hit@1/3/5
   and MRR@10 at document level for the three modes, on the golden set. An offline
   `hashing` embedder runs the whole pipeline without an API key (tests, CI, baseline).

## Consequences

- Retrieval quality is measured, not assumed, and the three modes can be compared on the
  same tickets. With Gemini embeddings: hit@3 95.7% (EN) and 95.1% (FR), MRR@10 0.913 /
  0.918, vs. 77.2% hit@3 for the offline baseline ([report](../evaluation/retrieval.md)).
- **Amended after evaluation:** equal-weight fusion scored below vector search alone. The
  keyword weight was tuned on a dev split (never the golden set): every positive weight
  lowered MRR on these noisy tickets, so the default is 0 (full-text only breaks ties).
  The hybrid path remains for cleaner, agent-reformulated queries.
- Postgres full-text ranking has no IDF: in an OR query, a frequent word ("carrier") can
  outrank a rare decisive one ("Chronopost"). Hybrid fusion mitigates this; a dedicated
  BM25 engine would be the next step if keyword quality became the bottleneck.
- The relevance labels come from intent → document declarations, so they measure whether
  the right *policy* is found, not whether a specific paragraph answers the question.
  Answer-level grounding is evaluated later with the LLM judge (step 11).
- Queries are embedded raw for now; from step 5 the agent embeds the *anonymised* ticket.
