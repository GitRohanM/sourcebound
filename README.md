# Sourcebound

Sourcebound is a planned documentation assistant for FastAPI. Readers select the pages an answer may use. Each claim links to the saved passage that supports it. If those pages leave a gap, the assistant should explain what it could not verify.

**Status** — Repository initialized. Application code and benchmark results are pending.

## The first acceptance test

1. Select the pages on server-sent events and error handling. Ask which response class streams a POST chat response and which exception handles invalid request data.
2. Verify that the answer cites separate passages for `EventSourceResponse` and `RequestValidationError`.
3. Remove the error-handling page and repeat the question in the same conversation with a warm cache.
4. Verify that the assistant identifies the missing validation evidence and declines the combined answer. The earlier answer should still open its original sources.

## Implementation phases

1. Index a pinned revision of the English FastAPI documentation in PostgreSQL with pgvector, full-text search and exact identifier matching.
2. Establish a retrieval baseline using reviewed cases and provider-free regression tests.
3. Build the FastAPI and LangGraph workflow with scoped retrieval, one optional corrective search and validated citations.
4. Measure whether grading and corrective search improve supported answers, and report their cost and latency.
5. Build a Next.js interface for live questions, saved replays, source inspection and benchmark results.
6. Verify deployment, reproduce the evaluation and test rollback.
