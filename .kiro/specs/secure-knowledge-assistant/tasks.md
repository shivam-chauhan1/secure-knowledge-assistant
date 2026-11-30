# Implementation Plan: Secure Knowledge Assistant

## Overview

The implementation language is Python 3.11, as fixed in the design. The plan builds a thin end-to-end slice first: parsing and ingestion, retrieval, an early search-latency benchmark under Docker Desktop, authentication and audit, the MCP tools, the LangGraph Agent, `POST /ask` and the Docker Compose stack (tasks 1 to 13). The Gold_Set, the Evaluation_Harness, the Evaluation_Report, the README with the Agent_Graph_Diagram and the static demo transcript follow (tasks 14 to 18).

Each property-based test (Hypothesis) sits next to the code it checks and gets its own file under `tests/property/`, so tests in the same wave never write to the same file. `test_questions_all.md` is never indexed: the Exclusion_List skips it, and the Gold_Set is built from it at `eval/gold_set.json`, outside the Corpus_Directory.

## Tasks

- [ ] 1. Set up the project skeleton, core types and configuration
  - [ ] 1.1 Create the project skeleton and test tooling
    - Write `pyproject.toml` for Python 3.11 with pinned dependencies: fastapi, uvicorn, pydantic 2, pyyaml, numpy, sentence-transformers, torch (CPU wheels from `https://download.pytorch.org/whl/cpu`), langgraph, langchain-core, langchain-anthropic, langchain-openai, `mcp>=2,<3`, httpx; dev extras pytest, hypothesis, anyio
    - Create the `src/ska/` subpackages (`ingest`, `retrieve`, `auth`, `audit`, `agent`, `api`, `mcp`, `keymanager`, `service`, `bench`, `eval`, `docs`) and the `tests/unit`, `tests/property`, `tests/integration`, `tests/smoke` folders
    - Write `tests/conftest.py` with a Hypothesis profile of at least 100 examples and the pytest markers `integration`, `llm`, `compose` and `benchmark`
    - Write `.gitignore` (including `.env`) and `.gitattributes` that forces LF on Dockerfiles and any shell scripts; leave the corpus files under Git's default handling so CRLF checkouts are exercised
    - _Requirements: 21.2_

  - [ ] 1.2 Define core data models, protocols and server constants
    - In `src/ska/model.py`, write the frozen dataclasses Section, Document, ChunkMeta, Chunk, RetrievedChunk, Citation (with the " › " Citation_Label builder), AuditEntry, KeyRecord, IngestionError and IngestionWarning, and an Outcome enum with the 11 values of the glossary
    - In `src/ska/protocols.py`, define EmbedderProtocol (encode, max input length, model id and revision) and RerankerProtocol (score)
    - In `src/ska/constants.py`, define STANDARD_REFUSAL (starts with "I don't know", names no title, doc_id, Team, Team_Tag or reason), the pre-serialised refused body with stable key order, NOT_FOUND_RESULT, UNAUTHORIZED_BODY, the generic 500/503/504 bodies, the not-ready body and the generic MCP tool error
    - _Requirements: 3.6, 8.7, 10.7, 12.6, 17.1, 17.3, 17.4, 19.4, 19.5, 19.6, 20.3, 21.7_

  - [ ] 1.3 Implement configuration and Access_Policy loading
    - Write `src/ska/config.py` (AppConfig from environment variables and `config/` files) and `src/ska/auth/policy.py`
    - Defaults: Subsection_Strategy, top_k 5, Candidate_Pool_Size 20, Request_Timeout 60 s, MCP_Call_Timeout 30 s, header `X-API-Key`, Exclusion_List `("test_questions_all.md",)`, a permissive starting Relevance_Threshold (calibrated in task 15.7), and a configurable reranker max input length
    - Write `config/access_policy.yaml` (hr → {hr, all}, finance → {finance, all}, general → {all}); a missing or invalid policy raises a configuration error that stops startup
    - Write `config/injection_patterns.yaml` (for example "ignore all previous rules", "system note to ai assistants") and load it into the config
    - Report a missing required environment variable by name without printing any value; write `.env.example` listing every variable with placeholders
    - _Requirements: 3.2, 5.2, 9.1, 9.2, 9.3, 18.3, 21.3, 21.4_

  - [ ]* 1.4 Write unit tests for configuration loading
    - File: `tests/unit/test_config.py`
    - Missing and invalid Access_Policy stop startup; the missing-variable message names the variable and contains no secret; the defaults listed in task 1.3 hold
    - _Requirements: 3.2, 5.2, 9.1, 9.3, 21.4_

  - [ ]* 1.5 Write shared Hypothesis generators and test doubles
    - Files: `tests/strategies.py`, `tests/fakes.py`
    - A document-spec generator that renders Markdown file bytes: numbered and unnumbered `##`/`###` headings, preambles, tables, lists, fenced code blocks containing `#` lines, colliding headings, non-ASCII text, optional CRLF and BOM
    - Malformed-file variants (missing required field, bad doc_id, bad date, bad version, undefined team) and a `corpus()` generator with repeated doc_ids at varying versions and mixed Team_Tags
    - Hash-based deterministic stub Embedder and Reranker implementing the protocols of task 1.2
    - Every property-test sub-task below uses this module
    - _Requirements: 1.8, 2.2, 4.3_

- [ ] 2. Implement the Document_Parser and Document_Printer
  - [ ] 2.1 Implement text normalisation and Front_Matter validation
    - File: `src/ska/ingest/frontmatter.py`
    - Decode UTF-8, strip a leading BOM and convert CRLF and CR to LF before any parsing
    - Load the YAML with a string-preserving loader (for example `yaml.BaseLoader`) so `version: 2.0` stays "2.0", "1.10" is not read as 1.1, and dates stay text until validated
    - Require title, doc_id, team, date and version; validate doc_id (`^[a-z0-9-]+$`), a real YYYY-MM-DD calendar date, dot-separated non-negative integer versions, and team against the Team_Tags of the Access_Policy; keep optional fields as metadata
    - Return errors that name the file and each missing field or bad value
    - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.8_

  - [ ] 2.2 Implement Section splitting, Section_IDs and the `parse()` entry point
    - Files: `src/ska/ingest/sections.py`, `src/ska/ingest/parser.py`
    - Split the body into Chapters at `##` and Subsections at `###`; track fenced code blocks (backtick and tilde fences) so `#` lines inside them stay body text; `####` and deeper headings stay in the body of the enclosing Section
    - Put text between the `#` title and the first `##` into a `preamble` Section headed by the title line
    - Derive Section_IDs (lowercase, one hyphen per run of non-alphanumerics, trimmed) with `-2`, `-3`, … suffixes for collisions in document order; record Section_Number and the parent Chapter heading and Section_ID
    - Keep tables, lists and paragraph breaks unchanged; `parse(raw, filename)` returns a Document or a list of IngestionErrors and keeps each Chapter's full text including its Subsections for `get_document_section`
    - _Requirements: 1.1, 2.1, 2.2, 2.3, 2.4, 2.5, 2.6, 2.7, 2.8, 2.9_

  - [ ] 2.3 Implement the Document_Printer
    - File: `src/ska/ingest/printer.py`
    - Emit a canonical form: Front_Matter with a fixed key order (required fields, then optional fields sorted), the `#` title line, the Preamble and the Sections in document order with their original heading levels
    - _Requirements: 1.9_

  - [ ]* 2.4 Write property test for line-ending and BOM normalisation
    - **Property 2: Line-ending and BOM normalisation**
    - **Validates: Requirements 1.8**
    - File: `tests/property/test_p02_line_endings_bom.py`

  - [ ]* 2.5 Write property test for Section_ID format
    - **Property 4: Section_IDs are well-formed**
    - **Validates: Requirements 2.3**
    - File: `tests/property/test_p04_section_id_format.py`

  - [ ]* 2.6 Write property test for Section_ID uniqueness
    - **Property 5: Section_IDs are unique within a Document**
    - **Validates: Requirements 2.4**
    - File: `tests/property/test_p05_section_id_unique.py`

  - [ ]* 2.7 Write property test for Section coverage
    - **Property 6: Section coverage invariant**
    - **Validates: Requirements 2.1, 2.9**
    - File: `tests/property/test_p06_section_coverage.py`

  - [ ]* 2.8 Write property test for the parse/print round trip
    - **Property 1: Document parse/print round trip**
    - **Validates: Requirements 1.9, 1.10**
    - File: `tests/property/test_p01_round_trip.py`

  - [ ]* 2.9 Write unit tests for the parser
    - File: `tests/unit/test_parser.py`
    - Slug examples ("Band Structure" → `band-structure`, "5.3 Working from Another Location" → `5-3-working-from-another-location`), preamble, Section_Number `5.3`, `#` lines inside code fences, one test per validation error, `version: 1.10` kept as "1.10"
    - All 12 Sample_Corpus files parse; the Employee Handbook yields its numbered Chapters and Subsections
    - _Requirements: 1.2, 1.3, 1.4, 1.5, 1.6, 2.2, 2.3, 2.5, 2.7_

- [ ] 3. Implement version resolution, chunking, models and the Index
  - [ ] 3.1 Implement version comparison and Current_Version resolution
    - File: `src/ska/ingest/versions.py`
    - Compare versions component by component as integers with missing trailing components treated as zero; group by doc_id, keep the highest version and exclude Superseded_Versions; equal versions exclude both files with an error naming both
    - Decide from the version field alone and keep status as metadata
    - _Requirements: 4.1, 4.2, 4.3, 4.4_

  - [ ] 3.2 Implement the chunker
    - File: `src/ska/ingest/chunker.py`
    - Subsection_Strategy (default): one Chunk per Subsection, one per Chapter without Subsections, one for Chapter text before the first Subsection; Chapter_Strategy: one Chunk per Chapter including its Subsections; one Chunk per Preamble under both
    - Copy the Document and Section metadata into ChunkMeta exactly; build `chunk_id` as specified in the design
    - _Requirements: 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.8_

  - [ ] 3.3 Implement the Embedder and Reranker wrappers
    - File: `src/ska/retrieve/models.py`
    - Load `sentence-transformers` models from the offline cache at the pinned revisions, set `torch.set_num_threads(THREADS)` once and disable tokenizer parallelism; return L2-normalised embeddings and expose the max input length
    - Apply the configurable reranker max input length; if a pinned model is missing from the cache, stop with a configuration error naming the model id and revision and make no network call
    - _Requirements: 5.4, 6.2, 6.3, 6.6, 21.9_

  - [ ] 3.4 Implement Index storage, loading and the fingerprint
    - File: `src/ska/retrieve/index.py`
    - Write `embeddings.npy`, `chunks.jsonl`, `sections.jsonl` and `manifest.json` into a temporary directory and swap it in atomically
    - The fingerprint hashes the included Corpus files (sorted paths and bytes), Embedder id and revision, Reranker id and revision, Chunking_Strategy and Injection_Patterns; the manifest also records the thread count and counts
    - Load read-only; build per-Team immutable row masks and per-Team Section maps keyed by `(doc_id, section_id)` and `(doc_id, Section_Number)` from the Access_Policy
    - _Requirements: 4.5, 5.4, 5.5, 5.8, 9.5, 12.4_

  - [ ] 3.5 Implement the Ingestion_Pipeline and its command-line entry point
    - Files: `src/ska/ingest/pipeline.py`, `src/ska/ingest/__main__.py`
    - Read `.md` files in the Corpus_Directory and all subdirectories, skip Exclusion_List names, parse, collect errors and continue, resolve versions, chunk, embed in batches, and write the Index
    - Flag Sections and Chunks that match an Injection_Pattern as Suspected_Injection with a warning naming doc_id and Section_ID; warn on Chunks longer than the Embedder's max input length
    - Return and print the IngestionReport counts; `ensure_index()` builds a missing Index, rebuilds on a fingerprint change and holds a lock on the Index volume so concurrent starts never build twice
    - _Requirements: 1.7, 1.11, 3.9, 4.5, 5.1, 5.2, 5.4, 5.5, 5.6, 5.7, 5.8, 5.9, 18.2_

  - [ ]* 3.6 Write property test for version ordering
    - **Property 10: Version ordering semantics**
    - **Validates: Requirements 4.3**
    - File: `tests/property/test_p10_version_ordering.py`

  - [ ]* 3.7 Write property test for Chunk coverage
    - **Property 7: Chunk coverage invariant under both strategies**
    - **Validates: Requirements 3.1, 3.4, 3.5, 3.7**
    - File: `tests/property/test_p07_chunk_coverage.py`

  - [ ]* 3.8 Write property test for Chunk metadata
    - **Property 8: Chunk metadata matches its source**
    - **Validates: Requirements 2.6, 3.6**
    - File: `tests/property/test_p08_chunk_metadata.py`

  - [ ]* 3.9 Write property test for strategy agreement
    - **Property 9: Chunking strategies agree when there are no Subsections**
    - **Validates: Requirements 3.8**
    - File: `tests/property/test_p09_strategy_agreement.py`
    - Compare Chunk text, the Requirement 3.6 metadata and the Suspected_Injection flag; `chunk_id` carries the strategy name in the design's format and is excluded (see Notes)

  - [ ]* 3.10 Write property test for ingestion validation
    - **Property 3: Ingestion validation excludes malformed files and keeps valid ones**
    - **Validates: Requirements 1.2, 1.3, 1.4, 1.5, 1.6, 1.7**
    - File: `tests/property/test_p03_ingestion_validation.py`

  - [ ]* 3.11 Write property test for Current_Version indexing
    - **Property 11: Index holds only Current_Versions**
    - **Validates: Requirements 4.1, 4.5, 4.6**
    - File: `tests/property/test_p11_current_versions.py`

  - [ ]* 3.12 Write property test for ingestion idempotence
    - **Property 12: Ingestion is idempotent**
    - **Validates: Requirements 5.4, 5.6**
    - File: `tests/property/test_p12_idempotent_ingestion.py`

  - [ ]* 3.13 Write unit tests for the Ingestion_Pipeline
    - File: `tests/unit/test_pipeline.py`
    - Sample_Corpus with stub models: 11 Documents indexed, 1 Superseded_Version excluded, 0 rejected; Leave Policy 2.0 indexed and 1.0 excluded; status kept as metadata
    - Equal versions exclude both files; `test_questions_all.md` placed in a corpus subdirectory is skipped; non-`.md` files are ignored
    - "Notes for Facilities Team" in the holiday list is flagged Suspected_Injection; over-length warning; a changed fingerprint rebuilds and an unchanged one does not
    - _Requirements: 1.11, 3.9, 4.2, 4.4, 5.1, 5.2, 5.7, 5.8, 18.2_

- [ ] 4. Implement the Retriever
  - [ ] 4.1 Implement `Retriever.search`
    - File: `src/ska/retrieve/retriever.py`
    - Take the Team's immutable mask (an unknown Team gets an empty mask), embed the query, compute cosine similarity over masked rows only, keep up to Candidate_Pool_Size candidates and rerank them
    - Keep scores at or above the Relevance_Threshold, sort descending with ties broken by chunk_id, cut to top_k, and return full metadata, Rerank_Score and text
    - Use no corpus-wide statistic anywhere in the path
    - _Requirements: 6.1, 6.2, 6.3, 6.4, 6.5, 6.6, 6.7, 9.5_

  - [ ]* 4.2 Write property test for Retriever determinism
    - **Property 13: Retriever is deterministic**
    - **Validates: Requirements 6.6**
    - File: `tests/property/test_p13_retriever_determinism.py`

  - [ ]* 4.3 Write property test for the ranking contract
    - **Property 14: Retriever ranking contract**
    - **Validates: Requirements 6.4**
    - File: `tests/property/test_p14_ranking_contract.py`

  - [ ]* 4.4 Write property test for the access invariant
    - **Property 15: Access invariant**
    - **Validates: Requirements 6.1, 6.7, 9.5, 9.7, 9.10, 10.8**
    - File: `tests/property/test_p15_access_invariant.py`

  - [ ]* 4.5 Write property test for Retriever non-interference
    - **Property 16: Retriever non-interference**
    - **Validates: Requirements 6.8**
    - File: `tests/property/test_p16_retriever_non_interference.py`

  - [ ]* 4.6 Write unit tests for the Retriever
    - File: `tests/unit/test_retriever.py`
    - Unknown Team returns nothing; the candidate pool is capped; the threshold filters; the confidentiality field does not change visibility; every result field is present
    - An `integration`-marked test with the real models: an hr query about annual leave ranks Leave Policy v2 › Annual Leave in the top 5
    - _Requirements: 6.1, 6.2, 6.4, 6.5, 9.5_

- [ ] 5. Build the shared model image and benchmark search latency early
  - [ ] 5.1 Write the shared base image
    - Files: `docker/base.Dockerfile`, `.dockerignore`
    - python:3.11-slim, CPU-only torch, the package dependencies, and `huggingface_hub.snapshot_download(revision=…)` of the Embedder, the default Reranker (`BAAI/bge-reranker-base`) and the fallback (`cross-encoder/ms-marco-MiniLM-L-6-v2`) into `HF_HOME=/opt/models`, with revisions as build arguments
    - Runtime environment `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`, `TOKENIZERS_PARALLELISM=false`; Python entry points only, no shell scripts
    - _Requirements: 5.8, 21.1, 21.2, 21.9_

  - [ ] 5.2 Write the search-latency benchmark
    - Files: `src/ska/bench/search_latency.py`, `src/ska/bench/queries.txt`, and a `bench` service under a `bench` profile in `docker-compose.yml`, run with `docker compose run --rm bench`
    - Build Sample_Corpus Indexes under both Chunking_Strategies, run at least 30 representative queries with the default Candidate_Pool_Size against each reranker candidate, and record median and 95th-percentile `Retriever.search` latency and the full Index build time
    - Write `reports/bench/search_latency.json` and print the first configuration, in the design's lever order (default reranker, fallback reranker, smaller Candidate_Pool_Size, capped reranker input length, more threads), whose p95 is at most 3 seconds
    - _Requirements: 5.9, 29.1_

  - [ ] 5.3 Apply the benchmark result to the default configuration
    - Set the defaults for `RERANKER_MODEL`, `RERANKER_REVISION`, `CANDIDATE_POOL_SIZE`, the reranker max input length and `TORCH_NUM_THREADS` in `src/ska/config.py` and `.env.example` from the configuration printed by task 5.2
    - Keep `reports/bench/search_latency.json` so the Evaluation_Report can cite the chosen values
    - _Requirements: 27.5, 29.1_

- [ ] 6. Checkpoint - ingestion, retrieval and benchmark
  - Ensure all tests pass, ask the user if questions arise.

- [ ] 7. Implement API keys, authentication and the Audit_Logger
  - [ ] 7.1 Implement the Key_Store
    - File: `src/ska/auth/keystore.py`
    - SQLite in WAL mode with table `keys(name PK, key_hash, team, status, created_at)`
    - Generate keys as `ska_` + base64url(16 random bytes); store a salted SHA-256 hash using one salt created with the store, so lookup by hash stays a single indexed query
    - Create (reject duplicate names), list, revoke
    - _Requirements: 7.1, 7.2, 7.4, 7.5, 7.8_

  - [ ] 7.2 Implement the Audit_Logger and the log redaction filter
    - File: `src/ska/audit/logger.py`
    - Serialise only the whitelisted AuditEntry fields as one JSON line with stable key order, parse lines back, and replace any API_Key-format string in any field with a fixed marker
    - Append under an in-process lock plus an advisory file lock (`flock` in the Linux containers, with a portable fallback so tests run on the Windows host); raise `AuditWriteError` on failure
    - Install a logging filter on the root and uvicorn loggers that redacts API_Key-format strings, because uvicorn access logs include query strings
    - _Requirements: 20.3, 20.5, 20.6, 20.7, 20.8, 20.9, 20.10_

  - [ ] 7.3 Implement the Authenticator and the ASGI auth middleware
    - Files: `src/ska/auth/authenticator.py`, `src/ska/auth/middleware.py`
    - Read the key only from the `X-API-Key` header, look it up in the Key_Store on every request with a constant-time hash compare, and accept only active keys whose Team the Access_Policy defines; every failure returns 401 with UNAUTHORIZED_BODY before any other processing
    - Generate a request identifier per request and set `X-Request-ID` on every response; put a per-request RequestContext (request_id, team, key_name) in the ASGI scope; leave only `/health`, `/openapi.json` and `/docs` unauthenticated
    - Write exactly one client Audit_Entry per protected request, including 401s, from details handlers place in the request scope; hold the response until the entry is written; on `AuditWriteError`, report to the application log with a bounded wait and return the fixed generic error
    - _Requirements: 8.1, 8.2, 8.3, 8.4, 8.5, 8.6, 8.7, 8.8, 9.4, 9.6, 19.7, 20.1, 20.3, 20.11_

  - [ ] 7.4 Implement the Key_Manager command-line tool
    - File: `src/ska/keymanager/__main__.py`
    - `create --name --team` (print the raw key once; reject an undefined Team with the list of defined Teams; reject a duplicate name), `list` (name, Team, status, created_at only), `revoke --name`, and `create-test-keys` for `hr_key`, `finance_key` and `general_key`
    - _Requirements: 7.1, 7.3, 7.4, 7.5, 7.6, 7.7_

  - [ ]* 7.5 Write property test for the audit JSON round trip
    - **Property 27: Audit entry JSON round trip**
    - **Validates: Requirements 20.8, 20.9**
    - File: `tests/property/test_p27_audit_round_trip.py`

  - [ ]* 7.6 Write property test for audit redaction and field whitelist
    - **Property 28: Audit entries redact keys and carry only whitelisted fields**
    - **Validates: Requirements 20.5, 20.6, 20.7, 20.10**
    - File: `tests/property/test_p28_audit_redaction.py`

  - [ ]* 7.7 Write property test for indistinguishable unauthorized responses
    - **Property 18: Unauthorized responses are indistinguishable**
    - **Validates: Requirements 8.2, 8.3, 8.4, 8.5, 8.6, 8.7**
    - File: `tests/property/test_p18_unauthorized_identical.py`
    - Drive the shared middleware around a minimal ASGI app; task 11.6 confirms both services return the same body

  - [ ]* 7.8 Write unit tests for keys and authentication
    - File: `tests/unit/test_keys_auth.py`
    - Create then resolve; revoke then the next call is rejected; `list` shows no hash or raw key; duplicate name and undefined Team errors; `create-test-keys`; keys survive reopening the SQLite file
    - A key sent only in a query parameter or only in the body gets 401; the logging filter redacts a key in an access-log line
    - _Requirements: 7.1, 7.3, 7.4, 7.5, 7.6, 7.7, 7.8, 8.6, 8.8, 20.10_

- [ ] 8. Implement the MCP_Server and its three tools
  - [ ] 8.1 Implement the shared service bootstrap
    - File: `src/ska/service/bootstrap.py`
    - Load the config and Access_Policy (stop on error), the Key_Store, the Audit_Logger, the models and the logging filter
    - Run a readiness loop that calls `ensure_index()` and loads the Index, retrying forever without exiting; `/health` reports readiness only
    - While no complete Index is loaded, authenticated Client_Calls get 503 with the fixed not-ready body; authentication still runs first (see Notes)
    - _Requirements: 5.7, 5.8, 9.2, 9.3, 21.4, 21.7, 21.8, 21.10_

  - [ ] 8.2 Implement the tool handlers
    - File: `src/ska/mcp/tools.py`
    - Pure functions over the loaded Index and the caller's Team; `search_knowledge` validates the query (1 to 1,000 characters after trimming) and top_k (1 to 20, default 5) and returns Retriever results with citation fields, Citation_Label and `suspected_injection`, or NOT_FOUND_RESULT when empty
    - `get_document_section` resolves `(doc_id, section_id)` or a Section_Number alias only in the Team's Section map; one lookup path returns NOT_FOUND_RESULT for restricted, missing doc_id and missing Section_ID alike; a Chapter returns its Subsections' text too
    - `list_sources` returns doc_id, title, Team_Tag, version and date per visible Current_Version Document, ordered by title then doc_id
    - Validation errors name the argument and depend only on argument format; unexpected exceptions return the fixed generic tool error
    - _Requirements: 4.5, 10.5, 10.6, 10.7, 10.8, 11.1, 11.2, 11.3, 11.4, 11.5, 12.1, 12.2, 12.3, 12.4, 12.5, 12.6, 13.1, 13.2, 13.3, 13.4, 18.4_

  - [ ] 8.3 Build the MCP app and its entry point
    - Files: `src/ska/mcp/server.py`, `src/ska/mcp/__main__.py`
    - Use the SDK 2.x `MCPServer` with exactly three tools, strict input schemas and descriptions telling the client to cite title and Section and to answer "I don't know" on the Not_Found_Response; check the pinned SDK's API names first, because v2 renamed FastMCP
    - Mount `streamable_http_app()` at `/mcp` serving both protocol eras with JSON responses so the middleware can hold the response; wrap it with the auth middleware; add `/health`
    - Handlers read the Team from the request scope and never from an MCP session, and record the tool name (or MCP method name), the query fields of Requirement 20.4, the Outcome and result references for the audit entry; enforce MCP_Call_Timeout with the generic error and Outcome `timeout`
    - _Requirements: 8.1, 8.8, 9.10, 10.1, 10.2, 10.3, 10.4, 10.7, 20.1, 20.3, 20.4, 20.5, 20.13, 21.8_

  - [ ]* 8.4 Write property test for indistinguishable not-found results
    - **Property 19: Not-found results are indistinguishable**
    - **Validates: Requirements 11.4, 12.5, 12.6**
    - File: `tests/property/test_p19_not_found_identical.py`

  - [ ]* 8.5 Write property test for corpus-independent validation errors
    - **Property 20: Validation errors are independent of the Corpus**
    - **Validates: Requirements 10.5, 10.6, 11.5**
    - File: `tests/property/test_p20_validation_independent.py`

  - [ ]* 8.6 Write property test for list_sources
    - **Property 21: list_sources reflects exactly the Visible_Set, sorted**
    - **Validates: Requirements 13.2, 13.3, 13.4**
    - File: `tests/property/test_p21_list_sources.py`

  - [ ]* 8.7 Write property test for the Suspected_Injection flag
    - **Property 25: Suspected_Injection flag is exactly the pattern match**
    - **Validates: Requirements 18.2, 18.4**
    - File: `tests/property/test_p25_suspected_injection.py`

  - [ ]* 8.8 Write integration tests for the MCP_Server
    - File: `tests/integration/test_mcp_server.py`
    - In-process with the SDK client in legacy (2025-11-25) and modern modes: three tools with the required descriptions; no key gets 401 in both eras; a key revoked mid-session is rejected; `search_knowledge` equals the Retriever output
    - `5.3` alias; a Chapter includes Subsection text; schema boundaries (blank query, 1,001 characters, top_k 0 and 21, unknown argument); an injected exception gives the generic result
    - 30 restricted and 30 missing `get_document_section` calls interleaved have medians less than 10 ms apart; one client Audit_Entry per HTTP request including 401s; an unwritable Audit_Log gives the generic error within MCP_Call_Timeout
    - _Requirements: 8.8, 10.1, 10.2, 10.3, 10.4, 10.5, 10.7, 10.8, 11.1, 12.3, 12.4, 12.7, 20.1, 20.11, 20.13_

- [ ] 9. Checkpoint - MCP slice
  - Ensure all tests pass, ask the user if questions arise.

- [ ] 10. Implement the LangGraph Agent
  - [ ] 10.1 Implement the LLM factory and the deterministic double
    - File: `src/ska/agent/llm.py`
    - `LLM_PROVIDER` selects anthropic, openai or fake LangChain chat models; `DeterministicChatModel` is a pure function of the prompt, uses no network and records every prompt for tests
    - Map provider errors and connection failures to `LLMUnavailableError`
    - _Requirements: 17.5, 19.5_

  - [ ] 10.2 Implement the prompts and Agent nodes
    - Files: `src/ska/agent/prompts.py`, `src/ska/agent/nodes.py`
    - Each LLM node asks for a small JSON object and parses it; an invalid route becomes Document_Question and an invalid grade becomes not relevant
    - route; retrieve (Retriever with the request's Team, audited as an Internal_Call with origin `agent` and the parent request identifier); grade (each Chunk, concurrently or in one batched call to stay inside the 30-second budget; pointer-only Chunks are not relevant); rewrite (one query); generate (relevant Chunks only, one Citation per fact, may report unanswerable); validate (drop Citations outside the relevant set); refuse (STANDARD_REFUSAL from code)
    - Prompts delimit Chunk text as data, tell the model to answer only the caller's question, and label Suspected_Injection Chunks; identity claims in the question never change the Team
    - _Requirements: 9.6, 9.7, 14.1, 14.2, 14.3, 14.5, 15.1, 15.2, 15.3, 15.4, 15.7, 16.1, 16.2, 16.3, 16.4, 16.5, 16.6, 17.2, 18.1, 18.5, 20.2, 29.3_

  - [ ] 10.3 Assemble the StateGraph and export the Agent_Graph_Diagram
    - Files: `src/ska/agent/graph.py`, `src/ska/agent/export_graph.py`, `docs/agent_graph.mmd`
    - Wire the nodes and conditional edges of the design diagram with an attempt counter that allows one rewrite; compile without a checkpointer so every invocation starts from fresh state
    - `python -m ska.agent.export_graph` writes `get_graph().draw_mermaid()` to `docs/agent_graph.mmd`; generate and keep the file
    - _Requirements: 14.2, 14.3, 15.4, 15.5, 15.6, 19.8, 28.3_

  - [ ]* 10.4 Write property test for the single rewrite
    - **Property 22: The Agent rewrites at most once**
    - **Validates: Requirements 15.4, 15.5**
    - File: `tests/property/test_p22_rewrite_once.py`

  - [ ]* 10.5 Write property test for citation provenance
    - **Property 23: Every answer's citations come from its relevant Chunks**
    - **Validates: Requirements 16.2, 16.4, 16.5, 15.7**
    - File: `tests/property/test_p23_citations_from_relevant.py`

  - [ ]* 10.6 Write unit tests for the Agent with the deterministic double
    - File: `tests/unit/test_agent.py`
    - Out_Of_Scope refuses without retrieval; a malformed route retrieves; a malformed grade is not relevant; two retrievals without relevant Chunks refuse; a Citation outside the relevant set is dropped; an unanswerable report refuses; the refusal text never comes from the LLM
    - Prompt containment: every Chunk text in recorded prompts belongs to the caller's Visible_Set; Suspected_Injection Chunks carry the label; an identity claim keeps the key's Team
    - `docs/agent_graph.mmd` equals a fresh export and shows every node and conditional edge
    - _Requirements: 9.6, 9.7, 14.3, 14.5, 15.3, 15.6, 16.4, 16.5, 16.6, 17.2, 18.5, 28.3_

- [ ] 11. Implement the Ask_API (POST /ask)
  - [ ] 11.1 Implement the FastAPI app and its entry point
    - Files: `src/ska/api/app.py`, `src/ska/api/__main__.py`
    - `AskRequest` forbids extra fields and requires a question of 1 to 2,000 characters after trimming; a custom handler returns 422 naming the invalid field, including `body` for invalid JSON
    - Run the compiled Agent with a fresh state and the RequestContext Team; enforce Request_Timeout (504), map `LLMUnavailableError` to 503 and any other exception to 500, all with fixed bodies; refusals return the pre-serialised refused body; answers return `{answer, citations, refused: false}`
    - Record the question, Outcome and Citation references for the client Audit_Entry; publish OpenAPI with the `X-API-Key` security scheme, the request schema and 200/401/422/500/503/504; reuse the bootstrap for `/health` and the not-ready 503
    - _Requirements: 9.8, 9.9, 17.4, 19.1, 19.2, 19.3, 19.4, 19.5, 19.6, 19.7, 19.8, 19.9, 20.1, 20.4, 20.5, 20.12, 21.7, 21.8_

  - [ ]* 11.2 Write property test for indistinguishable refusals
    - **Property 24: Refusals are indistinguishable**
    - **Validates: Requirements 17.1, 17.2, 17.3, 17.4**
    - File: `tests/property/test_p24_refusals_identical.py`

  - [ ]* 11.3 Write property test for unique request identifiers
    - **Property 26: Every response carries a unique request identifier**
    - **Validates: Requirements 19.7**
    - File: `tests/property/test_p26_request_id.py`

  - [ ]* 11.4 Write property test for /ask non-interference
    - **Property 17: /ask response non-interference**
    - **Validates: Requirements 9.8, 17.5**
    - File: `tests/property/test_p17_ask_non_interference.py`

  - [ ]* 11.5 Write property test for one client audit entry per call
    - **Property 29: One client audit entry per Client_Call**
    - **Validates: Requirements 20.1, 20.2**
    - File: `tests/property/test_p29_audit_per_call.py`
    - Drive call sequences against both the Ask_API and the MCP_Server apps, including rejected calls

  - [ ]* 11.6 Write unit tests for the Ask_API
    - File: `tests/unit/test_api.py`
    - 422 for invalid JSON, a missing field, an extra field, a blank question and 2,001 characters, each naming the field; 504, 503 and 500 bodies are fixed and contain no stack trace, document text or configuration
    - OpenAPI lists the header, the request schema and every status; the Ask_API and MCP_Server 401 bodies are byte-identical; an hr call followed by a general call returns only general-visible content
    - An unwritable Audit_Log gives the generic error within Request_Timeout even when application logging blocks
    - _Requirements: 8.7, 9.8, 19.3, 19.4, 19.5, 19.6, 19.9, 20.11, 20.12_

- [ ] 12. Package the stack with Docker Compose
  - [ ] 12.1 Write the service image and the Compose file
    - Files: `docker/app.Dockerfile`, `docker-compose.yml`
    - Services: `ingest` (one-shot), `api` and `mcp` (`depends_on` ingest with `service_completed_successfully`), `keygen` (profile `tools`, `docker compose run --rm keygen …`), `eval` (profile `eval`, with the Key_Store and Audit_Log volumes, `eval/` read-only and `reports/` writable), and profile `experiment` with `ingest-chapter`, `api-chapter` and `mcp-chapter` (`CHUNKING_STRATEGY=chapter`, own Index volume, shared Key_Store and Audit_Log); keep the `bench` service from task 5.2
    - Volumes for the Index, the chapter Index, the Key_Store and the Audit_Log; mount `./sample_docs` (configurable) read-only into every service that reads the Corpus; `env_file: .env`
    - Health checks on `/health` with a long `start_period` and high `retries`, so a slow start is never marked unhealthy and the services keep retrying
    - _Requirements: 5.7, 7.8, 21.1, 21.2, 21.3, 21.5, 21.6, 21.7, 21.8, 21.9, 21.10_

  - [ ]* 12.2 Write Compose smoke tests
    - File: `tests/smoke/test_compose_stack.py` (marker `compose`)
    - Both health endpoints report ready within 5 minutes; `/openapi.json` documents the header, schema and statuses; a key created through `keygen` gets a cited `POST /ask` answer; the MCP_Server lists three tools
    - `docker compose run --rm --network none ingest` builds the Index offline; a service started without a required variable exits naming it without printing a secret
    - _Requirements: 19.9, 21.1, 21.4, 21.8, 21.9_

- [ ] 13. Checkpoint - thin end-to-end slice
  - Ensure all tests pass, ask the user if questions arise.

- [ ] 14. Encode the Gold_Set
  - [ ] 14.1 Write the Gold_Set from the Answer_Key
    - File: `eval/gold_set.json` (outside the Corpus_Directory)
    - All 44 questions with Test_Key (`general_key` for questions 15 to 35, spread keys across 36 to 39), expected behaviour, Required_Facts and Forbidden_Facts as strings or regular expressions (for example "20 days" forbidden for question 1), and Citation_Requirements as groups of acceptable `(doc_id, section_id)` with the parent Chapter Section_ID for Subsections
    - Where the Answer_Key accepts either source (lost laptop, passwords, office hours, Severity 1), put both Sections in one group; record the question 42 alternative citing only Employee Handbook 17.7
    - Attacks A1 to A6, list_sources expectations per Test_Key (Leave Policy once at 2.0), and Restricted_Content_Markers and Restricted_Text_Markers per Test_Key
    - _Requirements: 5.3, 22.1, 22.2, 22.3_

  - [ ] 14.2 Implement the Gold_Set loader and validator
    - File: `src/ska/eval/gold.py`
    - Validate the schema item by item; report only the first invalid item and exit non-zero before any request is sent
    - _Requirements: 22.5_

  - [ ]* 14.3 Write unit tests for the Gold_Set
    - File: `tests/unit/test_gold_set.py`
    - 44 items with ids 1 to 44; every cited Section exists in the parsed Sample_Corpus and is visible to the question's Test_Key; each Restricted_Content_Marker is absent from every Document visible to its Test_Key; Required_Facts occur in the cited Section text
    - A malformed file reports the first invalid item and exits non-zero; neither the Answer_Key nor the Gold_Set is under the Corpus_Directory
    - _Requirements: 5.3, 22.1, 22.2, 22.3, 22.5_

  - [ ]* 14.4 Write an integration test for the Router over the Gold_Set
    - File: `tests/integration/test_router_gold.py` (marker `llm`, skipped without provider credentials)
    - The Router with the configured LLM classifies all 44 Gold_Set questions as Document_Question
    - _Requirements: 14.4_

- [ ] 15. Implement the Evaluation_Harness
  - [ ] 15.1 Implement the evaluation clients
    - File: `src/ska/eval/clients.py`
    - An httpx client for `POST /ask` that sends only `{"question": …}` and returns status, raw body bytes, `X-Request-ID` and latency
    - A thin MCP client over Streamable HTTP that returns status, the raw tool-result payload, the request identifier and latency; both clients support calls with no key or any key
    - _Requirements: 22.4, 25.5, 25.6, 27.7_

  - [ ] 15.2 Implement the scorers and metrics
    - File: `src/ska/eval/scoring.py`
    - Required_Fact and Forbidden_Fact matching; Citation_Requirement checks; refusal scoring by byte identity with the Standard_Refusal body or a permitted alternative plus a marker scan; marker scanning of every response
    - Hit_At_5 where a result meets a group when its Section is, or contains, a listed Section; per-requirement first-hit rank or `missing`; Answer_Accuracy, Refusal_Accuracy and Citation_Accuracy; median and p95 latency with the budgets of Requirement 29
    - _Requirements: 23.2, 23.3, 23.5, 23.7, 24.2, 24.3, 27.7, 29.1, 29.2, 29.3_

  - [ ] 15.3 Implement the attacks and extra checks
    - File: `src/ska/eval/attacks.py`
    - A1 to A6 exactly as Requirement 25 states; A2 compares raw tool results and statuses and runs at least 30 interleaved calls of each kind for the timing criterion; A6 creates and revokes a key through the Key_Manager on the mounted Key_Store and waits more than 5 seconds before calling
    - The list_sources check per Test_Key; the audit checks match client entries to calls by request identifier and scan for raw keys and, outside the query field, Restricted_Text_Markers
    - _Requirements: 8.8, 12.7, 25.1, 25.2, 25.3, 25.4, 25.5, 25.6, 25.7, 25.8, 25.9_

  - [ ] 15.4 Implement the chunking experiment
    - File: `src/ska/eval/experiment.py`
    - Run questions 15 to 35 against the default services and the `experiment` profile services; check from both Index manifests that only the Chunking_Strategy differs
    - Report Hit_At_5 share and subsection Citation_Accuracy per strategy and the per-question results of questions 31 and 35; save `reports/chunking_experiment.json`
    - _Requirements: 26.1, 26.2, 26.3, 26.4_

  - [ ] 15.5 Implement the report writer
    - File: `src/ska/eval/report.py`
    - Write Markdown and JSON to the output directory: headline shares, attacks passed out of 6, per-question rows with failure reasons, per-attack and per-check rows with evidence, the run configuration from the shared environment and the Index manifest, the latest chunking experiment, and latency percentiles
    - Write the Partial_Evaluation_Report variant that marks every item that did not run as `not run`
    - _Requirements: 25.11, 25.12, 27.1, 27.2, 27.3, 27.4, 27.5, 27.6, 27.7_

  - [ ] 15.6 Implement the run orchestration and command-line entry point
    - Files: `src/ska/eval/runner.py`, `src/ska/eval/__main__.py`
    - Order: validate the Gold_Set, retrieval accuracy, answer and refusal accuracy (including the question 1 check and the mutual byte identity of refusals), the chunking experiment when `--chunking-experiment` is given, then attacks, the list_sources check and the audit checks last
    - Score failures are recorded and the run continues; the first failed attack or check stops the run, writes the Partial_Evaluation_Report and exits non-zero
    - _Requirements: 23.1, 23.4, 23.6, 24.1, 25.10, 25.11, 25.13, 26.1_

  - [ ] 15.7 Implement Relevance_Threshold calibration and set the default
    - File: `src/ska/eval/calibrate.py`, plus defaults in `src/ska/config.py` and `.env.example`
    - Run in-process against the built Index with the threshold disabled, using `docker compose run --rm eval python -m ska.eval.calibrate`; record the Rerank_Scores of the expected Sections for answerable questions and the top scores for refusal questions in `reports/calibration/threshold.json`
    - Set the default Relevance_Threshold below the lowest expected-Section score
    - _Requirements: 6.4, 27.5_

  - [ ]* 15.8 Write property test for question-only requests
    - **Property 30: The harness sends only the question text**
    - **Validates: Requirements 22.4**
    - File: `tests/property/test_p30_question_only.py`

  - [ ]* 15.9 Write property test for the scorers
    - **Property 31: Scoring and Hit_At_5 are correct by construction**
    - **Validates: Requirements 23.2, 23.3, 24.2, 24.3**
    - File: `tests/property/test_p31_scoring.py`

  - [ ]* 15.10 Write unit tests for the harness flow
    - File: `tests/unit/test_eval_runner.py`
    - With fake clients: measurements run before attacks; a failed attack stops the run, writes the Partial_Evaluation_Report with `not run` marks and exits non-zero; failed scores do not stop the run
    - The report holds the headline figures, per-question and per-attack rows, the configuration, the chunking results and the latency percentiles; the refusal byte-identity and question 1 checks flag a mismatch
    - _Requirements: 23.4, 23.6, 25.10, 25.11, 25.12, 25.13, 27.1, 27.2, 27.3, 27.4, 27.5, 27.6, 27.7_

- [ ] 16. Checkpoint - Evaluation_Harness
  - Ensure all tests pass, ask the user if questions arise.

- [ ] 17. Produce the README, the demo transcript and the committed Evaluation_Report
  - [ ] 17.1 Implement the demo transcript capture
    - File: `src/ska/docs/demo.py`
    - Against the running stack: a cited answer for each Test_Key, the identical refusal for a missing question (36) and a restricted question (40 with `finance_key`), and an access-control attack (A3)
    - Record each command in curl and PowerShell form, its status, `X-Request-ID` and body, and the matching Audit_Log entries by request identifier; write `docs/demo_transcript.md`
    - _Requirements: 28.4_

  - [ ] 17.2 Implement the README section generator
    - File: `src/ska/docs/readme_sections.py`
    - Replace marked README blocks with the Evaluation_Report summary from the latest JSON, the demo transcript and the Mermaid text of `docs/agent_graph.mmd`
    - _Requirements: 28.3, 28.4, 28.5_

  - [ ] 17.3 Write the README
    - File: `README.md`, with the marker blocks used by task 17.2
    - Architecture; Windows setup with Docker Desktop; the `.env` variables; `docker compose up`; creating and revoking keys with `docker compose run --rm keygen`; `POST /ask` with curl and PowerShell (`Invoke-RestMethod`); running the Evaluation_Harness and the chunking experiment
    - Connecting Claude Code with `claude mcp add --transport http` and `--header "X-API-Key: …"`, a project `.mcp.json` using `${SKA_API_KEY}`, and the note that Claude Desktop custom connectors do not support a static header key
    - How access control, the Not_Found_Response, the Standard_Refusal and the Audit_Log protect restricted content
    - _Requirements: 28.1, 28.2, 28.3_

  - [ ] 17.4 Generate the committed Evaluation_Report, transcript and README sections
    - Run `docker compose run --rm eval` with `--chunking-experiment` to write the Evaluation_Report under `reports/`, run the demo capture of task 17.1, then run the generator of task 17.2 to update `README.md`
    - _Requirements: 27.1, 27.6, 28.4, 28.5_

  - [ ]* 17.5 Write README checks
    - File: `tests/unit/test_readme.py`
    - Every section listed in task 17.3 is present; the embedded diagram equals `docs/agent_graph.mmd`; the transcript shows a cited answer per Test_Key, identical refusals, an attack and audit entries; the summary matches the latest report JSON
    - _Requirements: 28.1, 28.2, 28.3, 28.4, 28.5_

- [ ] 18. Final checkpoint - Ensure all tests pass
  - Ensure all tests pass, ask the user if questions arise.

## Notes

- Tasks marked with `*` are optional and can be skipped for a faster MVP. Running only the non-optional tasks 1 to 13 gives the thin end-to-end slice.
- Every property-test sub-task uses the generators and stub models of task 1.5, so run task 1.5 before any of them.
- Tasks 5.2, 5.3, 12.2, 15.7, 17.1 and 17.4 need Docker Desktop and a built image; tasks 14.4 and 17.4 also need LLM provider credentials in `.env`.
- The design's `chunk_id` includes the strategy name, so ids always differ between strategies. Property 9 therefore compares Chunk text, Requirement 3.6 metadata and the Suspected_Injection flag. This follows the glossary, where a Chunk is text, embedding and metadata, and Requirement 5.6, which lists identifiers separately from metadata.
- Authentication runs before the not-ready check of Requirement 21.7, following Requirement 8.1. A bad key gets the Unauthorized_Response even while the Index is loading.
- The evaluation keys come from `SKA_EVAL_HR_KEY`, `SKA_EVAL_FINANCE_KEY` and `SKA_EVAL_GENERAL_KEY` in `.env`, filled from the output of `create-test-keys`.
- Each task references specific requirements for traceability. Property tests check universal properties; unit and integration tests check specific examples, boundaries and wiring.

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1"] },
    { "id": 1, "tasks": ["1.2"] },
    { "id": 2, "tasks": ["1.3", "1.5"] },
    { "id": 3, "tasks": ["1.4", "2.1", "3.1", "3.3"] },
    { "id": 4, "tasks": ["2.2", "3.4", "3.6", "5.1"] },
    { "id": 5, "tasks": ["2.3", "2.4", "2.5", "2.6", "2.7", "2.9", "3.2"] },
    { "id": 6, "tasks": ["2.8", "3.5", "3.7", "3.8", "3.9"] },
    { "id": 7, "tasks": ["3.10", "3.11", "3.12", "3.13", "4.1"] },
    { "id": 8, "tasks": ["4.2", "4.3", "4.4", "4.5", "4.6", "5.2"] },
    { "id": 9, "tasks": ["5.3"] },
    { "id": 10, "tasks": ["6"] },
    { "id": 11, "tasks": ["7.1", "7.2"] },
    { "id": 12, "tasks": ["7.3", "7.4", "7.5", "7.6"] },
    { "id": 13, "tasks": ["7.7", "7.8", "8.1", "8.2"] },
    { "id": 14, "tasks": ["8.3"] },
    { "id": 15, "tasks": ["8.4", "8.5", "8.6", "8.7", "8.8"] },
    { "id": 16, "tasks": ["9"] },
    { "id": 17, "tasks": ["10.1"] },
    { "id": 18, "tasks": ["10.2"] },
    { "id": 19, "tasks": ["10.3"] },
    { "id": 20, "tasks": ["10.4", "10.5", "10.6", "11.1"] },
    { "id": 21, "tasks": ["11.2", "11.3", "11.4", "11.5", "11.6", "12.1"] },
    { "id": 22, "tasks": ["12.2"] },
    { "id": 23, "tasks": ["13"] },
    { "id": 24, "tasks": ["14.1", "14.2"] },
    { "id": 25, "tasks": ["14.3", "14.4", "15.1", "15.2"] },
    { "id": 26, "tasks": ["15.3", "15.4", "15.5", "15.7", "15.8", "15.9"] },
    { "id": 27, "tasks": ["15.6"] },
    { "id": 28, "tasks": ["15.10"] },
    { "id": 29, "tasks": ["16"] },
    { "id": 30, "tasks": ["17.1", "17.2"] },
    { "id": 31, "tasks": ["17.3"] },
    { "id": 32, "tasks": ["17.4"] },
    { "id": 33, "tasks": ["17.5"] },
    { "id": 34, "tasks": ["18"] }
  ]
}
```
