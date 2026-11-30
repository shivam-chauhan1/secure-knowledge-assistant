# Design Document

## Overview

The Secure_Knowledge_Assistant answers employee questions from a small Markdown Corpus (12 files in the sample, up to 40 in production), cites the Section each fact came from, shows each caller only the Documents their Team may see, and refuses identically when the visible Documents cannot answer the question. This design turns the 29 requirements into a buildable system that one developer can finish in about ten days and that starts with a single `docker compose up` on Windows with Docker Desktop.

The design is organised around one rule that shapes almost every component: **permission is enforced in server code from the API_Key, before anything is ranked or sent to the LLM, and a restricted Document is indistinguishable from a missing one.** The retrieval core filters to the caller's Visible_Set first and only then scores and ranks, which makes the non-interference properties (Requirements 6.8 and 17.5) true by construction rather than by careful prompt wording.

### Goals and non-goals

- **Goals**: correct retrieval and citations, server-side access control, identical refusals, an append-only audit trail with no secrets or restricted text, three MCP tools usable from Claude, a `POST /ask` API, and a repeatable evaluation that runs the Answer_Key attacks against the server directly.
- **Non-goals**: multi-user sessions, horizontal scaling, non-Markdown ingestion, a UI, and user-facing OAuth. The MCP_Server serves both MCP protocol eras (see below): the modern 2026-07-28 revision is sessionless and the 2025-11-25 revision uses a transport session, but the assistant keeps no conversation memory between requests and resolves the Team from the API_Key on every request, so request isolation and 5-second revocation hold in both eras (Requirements 8.8, 9.8, 19.8).

### Technology decisions

All of these were open in the brief. Each choice favours a simple, well-supported component that runs offline in a container and keeps the security properties easy to verify. The LLM provider is configurable through `.env`; the rest are fixed defaults that the developer can change by configuration.

| Concern | Decision | Rationale | Main alternative |
| --- | --- | --- | --- |
| Language | Python 3.11 | LangGraph and the MCP SDK are Python-first; `sentence-transformers` and `hypothesis` give the embedder, reranker and property testing in one ecosystem | TypeScript — MCP SDK is strong but LangGraph.js and the local reranker tooling are less mature |
| Agent framework | LangGraph | Fixed by the brief; its compiled graph also generates the Agent_Graph_Diagram (Requirement 28.3) | n/a |
| MCP server | Official `mcp` Python SDK pinned to 2.x (`mcp>=2,<3`), Streamable HTTP at `POST /mcp` serving both protocol eras | Fixed by the brief; the v2 SDK's `streamable_http_app()` serves the 2026-07-28 and 2025-11-25 revisions from one app, routing each request by its `MCP-Protocol-Version` header before our code, so one endpoint works for old and new clients ([SDK: serving legacy clients](https://py.sdk.modelcontextprotocol.io/run/legacy-clients/)). v2 renamed `FastMCP` to `MCPServer` and moved `mcp.server.fastmcp` ([v2 migration guide](https://py.sdk.modelcontextprotocol.io/migration/)) | Pinning `mcp<2` (v1) — serves only the handshake era and cannot speak 2026-07-28 |
| HTTP API | FastAPI + Uvicorn | async, generates the OpenAPI description for Requirement 19.9, and Pydantic gives the 422 validation of Requirement 19.3 for free | Flask — needs extra libraries for OpenAPI and validation |
| Embedding model | `BAAI/bge-small-en-v1.5` (local, CPU) via `sentence-transformers`, configurable via `EMBEDDING_MODEL`, pinned to a fixed revision recorded in the Index manifest | deterministic, free, offline, 384-dim, fast on a few hundred Chunks; determinism supports Requirements 5.6 and 6.6, and the pinned revision drives the Requirement 5.8 rebuild | `text-embedding-3-small` (OpenAI) — network dependency, cost, and version drift break determinism |
| Reranker | `BAAI/bge-reranker-base` CrossEncoder (local, CPU), configurable via `RERANKER_MODEL` | scores each (query, Chunk) pair independently, so reranking is pairwise and cannot leak across Documents; deterministic ([reranker guide](https://huggingface.co/blog/train-reranker)). `cross-encoder/ms-marco-MiniLM-L-6-v2` is the documented lighter fallback if the default misses the search latency budget (Requirement 29.1) | Cohere Rerank API — network, cost, non-deterministic |
| Model weights | Baked into a shared base image at build time with pinned revisions via `huggingface_hub.snapshot_download(revision=…)`; runtime is offline (`HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`) | `docker compose up` fetches nothing, works without network, and stays inside the 5-minute readiness budget (Requirement 21.9) ([HF offline/env vars](https://huggingface.co/docs/huggingface_hub/package_reference/environment_variables)) | download on first boot — needs network, adds minutes, breaks the offline guarantee |
| PyTorch build | CPU-only wheels (`--index-url https://download.pytorch.org/whl/cpu`) | no CUDA payload, much smaller image, matches the CPU-only inference path | default CUDA wheels — large image, unused on CPU |
| CPU threading | Fixed thread count via `torch.set_num_threads(THREADS)` (default = allocated cores), tokenizer parallelism off | a fixed thread count fixes the floating-point reduction order, so determinism (Requirements 5.6, 6.6) holds while latency beats single-threaded | single thread — deterministic but needlessly slow |
| Vector store | In-process brute-force cosine over a persisted float32 matrix | the Corpus is tiny (≈200–400 Chunks); filtering to the Visible_Set is a boolean mask applied **before** similarity, which makes access and non-interference exact and needs no extra service | Chroma — works, but its metadata pre-filter guarantee is less obvious to prove and adds a service |
| LLM provider | Configurable (`LLM_PROVIDER`), default Anthropic Claude via `langchain-anthropic` | the system is demonstrated from Claude; a LangChain chat-model interface lets the provider be swapped and a deterministic double be injected | OpenAI GPT-4o-mini via `langchain-openai` (also supported out of the box) |
| Key store | SQLite file on a Docker volume | transactional, single file, persists across restarts, fast concurrent reads with WAL | Postgres — another service for three test keys, not justified |
| Audit log | JSON Lines on a shared volume, appended under an advisory file lock | one logical append-only file across both services (Requirement 20.8), safe concurrent writes | one file per service merged at read time — more moving parts for the harness |
| Property testing | Hypothesis | the de-facto Python property-based testing library | n/a |

### Key design decisions

These decisions address the risks raised during requirements review. Each is justified here and traced to the components that implement it.

1. **Filter before you rank (non-interference).** The Retriever never scores the whole Corpus. It builds a boolean mask of the Visible_Set for the caller's Team, applies it to the Chunk matrix, and computes embedding similarity and Rerank_Scores only over the masked rows. Because cosine similarity and the cross-encoder score each Chunk independently of the others, the ranked result for a Team is identical to the result from a Corpus with that Team's Restricted_Documents physically removed (Requirements 6.8, 17.5). There is no corpus-wide statistic (no BM25 IDF, no global normalisation) anywhere in the path, so nothing can leak the existence of a hidden Document.

2. **One code path for "not visible" and "not there".** `get_document_section` resolves a `(doc_id, section_id)` only against the caller's Visible_Set index. A Restricted_Document, a non-existent doc_id and a non-existent Section_ID all reach the same single `lookup → miss → Not_Found_Response` branch. There is no earlier "does this Document exist at all?" test and no "permission denied" branch, so the restricted and missing cases run the same work and the median response times differ by well under 10 ms (Requirements 12.6, 12.7, 25.2).

3. **No per-request state in shared variables (request isolation).** The Index and the per-Team Visible_Set masks are built once and are immutable and read-only for the life of the process. The Team, the request identifier and the Agent working state live only in the per-request FastAPI dependency and the per-invocation LangGraph state. Nothing writes caller data to a module-level or shared mutable variable, so a later caller of another Team can never see an earlier caller's content even though the concurrency requirement is only checked at the component level (Requirements 9.8, 19.8). This holds across both MCP protocol eras: even when a 2025-11-25 client uses a transport session, the Team is resolved from the API_Key on every HTTP request and never cached on the session, so a revoked key stops working within 5 seconds mid-session and no session carries another caller's Team (Requirement 8.8).

4. **The refusal and the not-found result are server constants.** The Standard_Refusal and the Not_Found_Response are fixed strings defined in server code, serialised with a stable key order, and emitted without any LLM text, Document title, doc_id, Team name or reason (Requirements 17.1–17.3, 12.6). The request identifier travels in a response header, never in the body, so every refusal body is byte-identical (Requirement 17.4).

5. **Evaluation order: measure first, then attack.** The attacks and extra checks are fail-fast: a single failure stops the run and marks everything after it "not run" (Requirements 25.10, 25.12). Accuracy and retrieval measurements are not fail-fast (Requirement 25.13). The harness therefore runs the measurements (Requirements 23, 24, and the chunking experiment of 26) **before** the attacks and extra checks of Requirement 25, so that a failed attack still leaves real Answer_Accuracy, Refusal_Accuracy, Citation_Accuracy and retrieval figures in the Partial_Evaluation_Report. The audit-completeness checks (25.8, 25.9) run last because they can only be evaluated after every Client_Call of the run has been made.

6. **A deterministic LLM double is a first-class component.** `LLM_PROVIDER=fake` selects a `DeterministicChatModel` that maps a prompt to a fixed output with no network and no randomness. It is used by the agent-node tests and is the LLM for the `POST /ask` non-interference property (Requirement 17.5), which needs the whole response to be a pure function of the request and the Visible_Set.

### Research notes and sources

- The MCP Python SDK has two protocol eras: the initialize-handshake era (up to 2025-11-25, with transport sessions) and the modern 2026-07-28 revision (no handshake, no session, a single `server/discover` probe). The official docs state the v2 `streamable_http_app()` serves both from one app and routes each request by its `MCP-Protocol-Version` header, per request, before user code, with both eras always on ([serving legacy clients](https://py.sdk.modelcontextprotocol.io/run/legacy-clients/), [protocol versions](https://py.sdk.modelcontextprotocol.io/protocol-versions/)). v2 renamed `FastMCP` to `MCPServer` and moved `mcp.server.fastmcp`; the v1 line stays behind an `mcp<2` pin ([v2 migration guide](https://py.sdk.modelcontextprotocol.io/migration/)). The design pins `mcp>=2,<3`, serves both revisions at a single `/mcp`, and authenticates in ASGI middleware on every HTTP request — including a legacy client's `initialize` and its session follow-up requests — resolving the Team from the API_Key each time rather than from any session. A client still fixed to 2025-11-25 would otherwise get an "Unsupported protocol version" error from a server that served only the new revision; serving both avoids that.
- Hugging Face respects `HF_HUB_OFFLINE=1` (and `TRANSFORMERS_OFFLINE=1`) to block all network calls, uses `HF_HOME` / `HF_HUB_CACHE` for the cache location, and pins a model to an immutable commit through the `revision=` argument of `snapshot_download()` / `from_pretrained()` ([HF environment variables](https://huggingface.co/docs/huggingface_hub/package_reference/environment_variables)). The design downloads the pinned revisions at image-build time into the cache directory and runs the containers offline.
- Claude Code adds a remote server with `claude mcp add --transport http <name> <url>` and attaches an auth header with `--header "X-API-Key: …"`; it expands `${VAR}` environment-variable references inside `.mcp.json` `headers`, and stores servers at local, project or user scope ([Claude Code MCP docs](https://code.claude.com/docs/en/mcp)). The design uses this to keep the raw key out of committed configuration (see the MCP_Server component). Claude Desktop's built-in custom connectors offer only OAuth with no field for a static header key, so Claude Code is the documented and demoed client.
- A compiled LangGraph graph exposes `get_graph()`, from which `draw_mermaid()` returns Mermaid text and `draw_mermaid_png()` renders an image ([LangGraph visualize](https://docs.langchain.com/oss/python/langgraph/graph-api-visualize)). The design commits the Mermaid text (offline, deterministic) and renders the PNG optionally, because `draw_mermaid_png()` calls a remote renderer by default.
- Cross-encoder rerankers take one (query, document) pair and return one relevance score, and run on CPU as a cheap second stage over a small candidate set ([reranker guide](https://huggingface.co/blog/train-reranker)). This matches the Candidate_Pool_Size → Reranker → top_k pipeline in Requirement 6.

Content from the sources above was rephrased for compliance with licensing restrictions.

## Architecture

The system is one Python package (`ska`) used by three entry points: the Ask_API service, the MCP_Server service, and the Key_Manager CLI. A one-shot ingest service builds the Index before the two long-running services start. All state lives on Docker volumes.

```mermaid
flowchart TB
    subgraph clients[Clients]
        claude[Claude client via MCP]
        app[Company app / curl / harness]
        admin[Administrator]
    end

    subgraph stack[Compose Stack]
        ingest[["ingest (one-shot)\nIngestion_Pipeline"]]
        subgraph api[Ask_API service]
            apimw[Auth middleware] --> agent[LangGraph Agent]
        end
        subgraph mcp[MCP_Server service]
            mcpmw[Auth middleware] --> tools[search_knowledge / get_document_section / list_sources]
        end
        keygen[["Key_Manager CLI"]]

        subgraph core[ska core library - shared, read-only after load]
            retr[Retriever + Reranker]
            auth[Authenticator]
            audit[Audit_Logger]
        end
    end

    subgraph volumes[Persistent volumes]
        idx[(Index)]
        keys[(Key_Store SQLite)]
        logv[(Audit_Log JSONL)]
    end

    corpus[/Corpus_Directory\nread-only mount/]

    claude -->|X-API-Key, /mcp| mcpmw
    app -->|X-API-Key, POST /ask| apimw
    admin --> keygen

    corpus --> ingest --> idx
    ingest --> idx
    idx --> retr
    agent --> retr
    tools --> retr
    apimw --> auth
    mcpmw --> auth
    keygen --> keys
    auth --> keys
    agent --> audit
    tools --> audit
    apimw --> audit
    mcpmw --> audit
    audit --> logv
```

### Request lifecycle (both services)

1. **Authenticate first.** ASGI middleware reads the `X-API-Key` header (the only accepted location) and asks the Authenticator to resolve it to a Team. Missing, unknown, revoked, undefined-Team, or key-in-query/body all produce the Unauthorized_Response (401) before any other work (Requirement 8). The middleware wraps the whole MCP app, so it runs on every HTTP request of both protocol eras — a modern sessionless request, and a legacy client's `initialize` and every session follow-up request alike — and no MCP session is ever trusted for identity (Requirements 8, 10.3).
2. **Bind a request context.** A `RequestContext(request_id, team, visible_set)` is created per request. `visible_set` is the immutable mask precomputed for the Team. Nothing in it is shared or mutated.
3. **Do the work.** The Ask_API runs the Agent; the MCP_Server dispatches the tool. All retrieval is confined to `context.visible_set`.
4. **Audit exactly once.** When the Client_Call finishes (including auth and validation failures), the Audit_Logger appends one Audit_Entry with origin `client`. Internal retrieval calls made by the Agent append entries with origin `agent` and the parent request identifier.
5. **Return.** The response carries a unique request identifier in a header. Refusals and not-found results are server constants.

### Process and startup model

- **ingest** runs the Ingestion_Pipeline and exits. The Ask_API and MCP_Server declare `depends_on: ingest: condition: service_completed_successfully` so the Index exists before they load it.
- On start, each service computes the Index fingerprint (hash of included Corpus content, Embedder id and pinned model revision, Chunking_Strategy). If the Index is missing it is built; if the fingerprint differs — including when the Embedder model or its revision changes — it is rebuilt (Requirements 5.7, 5.8). The entrypoint loops until a complete Index is loadable and the Health_Endpoint only reports ready once it is; it never exits or marks itself failed while retrying (Requirements 21.7, 21.10).
- The embedding and reranker weights are not fetched at runtime. A shared base image downloads the pinned model revisions at build time with `snapshot_download(revision=…)` into a fixed cache directory (`HF_HOME=/opt/models`), and the `ingest`, `api` and `mcp` services all derive from it. At runtime the services set `HF_HUB_OFFLINE=1` and `TRANSFORMERS_OFFLINE=1`, so `docker compose up` loads models from the image with no network and stays inside the 5-minute readiness budget (Requirement 21.9). If a pinned model is absent from the cache, the service fails fast with a configuration error instead of reaching for the network.
- Both services load the Index and models into memory once. The Access_Policy is loaded and validated at startup; an invalid or missing policy stops startup with a configuration error (Requirement 9.3).

### Concurrency and isolation

The only shared objects are read-only after load: the Chunk matrix, the Section texts, the per-Team masks, the Access_Policy, and the loaded models. Per-request data (Team, request id, Agent state) is confined to the request scope. SQLite is opened in WAL mode for concurrent reads; the Authenticator reads the Key_Store per request so a revocation takes effect immediately, within the 5-second bound of Requirement 8.8. The Audit_Logger serialises appends with an in-process lock and an advisory file lock (`flock`) on the shared log file so the two services can append to one file safely.

## Components and Interfaces

The package is layered: `ska.ingest` and `ska.model` (pure, no I/O beyond reading files) at the bottom, `ska.retrieve`, `ska.auth`, `ska.audit` in the middle, and `ska.agent`, `ska.api`, `ska.mcp`, `ska.keymanager` at the top. The pure layers are where the property tests concentrate.

### Document_Parser (`ska.ingest.parser`)

Converts one Markdown file into a Document. Pure given the file bytes.

- `parse(raw: bytes, filename: str) -> ParseResult` — returns either a `Document` or a list of `IngestionError`.
- Normalisation: decode UTF-8, strip a leading BOM, convert CRLF and CR to LF before any parsing, so Windows CRLF checkouts and BOMs parse identically (Requirements 1.8, 21.2).
- Front_Matter: parse the leading `---`-delimited YAML. Require title, doc_id, team, date, version; validate doc_id (`^[a-z0-9-]+$`), date (`YYYY-MM-DD` calendar date), version (dot-separated non-negative integers), and team (must be a Team_Tag). Any failure yields an IngestionError naming the file and the problem and no Document (Requirements 1.1–1.6).
- Sectioning: walk the body line by line, tracking fenced code blocks (```` ``` ```` / `~~~`) so `#` lines inside code are body text (Requirement 2.2). Start a Chapter at `##`, a Subsection at `###`. Text after the `#` title and before the first `##` becomes the `preamble` Section (Requirement 2.7). Record Section_Number when a heading starts with one; record the parent Chapter heading and Section_ID on each Subsection (Requirements 2.5, 2.6).
- Section_ID: lowercase, replace each run of non-alphanumerics with one hyphen, trim hyphens; on collision within a Document append `-2`, `-3`, … in document order (Requirements 2.3, 2.4).
- Coverage: every body line that is not a heading or the `#` title lands in exactly one innermost Section (Requirement 2.9).

### Document_Printer (`ska.ingest.printer`)

- `print(doc: Document) -> str` — emits a canonical Markdown form: Front_Matter block (fixed key order), the `#` title line, then Sections in document order (Requirement 1.9). The canonical form is the fixed point for the round-trip property: `parse(print(doc)) == doc` (Requirement 1.10).

### Ingestion_Pipeline (`ska.ingest.pipeline`)

- `build(corpus_dir, config) -> IngestionReport` — reads every `.md` file in the Corpus_Directory and its subdirectories, skips files in the Exclusion_List (default `test_questions_all.md`), parses each, collects errors, resolves versions, creates Chunks, embeds them, and writes the Index. Rejected files do not stop the run (Requirement 1.7).
- Version resolution: group by doc_id; keep the Current_Version (highest version compared component-wise as integers with missing trailing components treated as zero); exclude Superseded_Versions; if two share a doc_id with equal versions, exclude both and record an error (Requirements 4.1–4.4).
- Chunking (`ska.ingest.chunker`): under Subsection_Strategy (default) make one Chunk per Subsection, one per Chapter without Subsections, and one for Chapter text before the first Subsection; under Chapter_Strategy make one Chunk per Chapter including its Subsections' text; one Chunk per Preamble under both. Chunk metadata copies the source Document and Section fields exactly (Requirements 3.1–3.6). Deterministic `chunk_id = f"{doc_id}::{section_id}::{strategy}"` (with a `::preN` suffix only for the pre-first-subsection fragment) gives idempotent rebuilds (Requirement 5.6).
- Injection scan: flag any Chunk or Section whose text matches a configured Injection_Pattern as Suspected_Injection and record a warning with doc_id and Section_ID (Requirements 18.2, 18.3).
- Over-length warning: if a Chunk exceeds the Embedder's max input length, record a warning with doc_id, Section_ID and length (Requirement 3.9).
- Report: Documents indexed, Superseded_Versions excluded, files rejected, Chunks written (Requirement 1.11).
- Index write: the pipeline replaces the Index atomically so that after a run the Index holds exactly the Chunks from that run (Requirement 5.5).

### Index (`ska.retrieve.index`)

The persisted store, loaded read-only into memory.

- On disk in `INDEX_DIR`: `embeddings.npy` (float32, N×D with D=384 for the default Embedder, L2-normalised rows), `chunks.jsonl` (one Chunk's text + metadata per line, row-aligned with the matrix), `sections.jsonl` (full Section text keyed by `(doc_id, section_id)` for `get_document_section`), and `manifest.json` (fingerprint, Embedder id and revision, Reranker id and revision, Chunking_Strategy, fixed thread count, counts).
- In memory: the matrix, a list of ChunkMeta, the Section map, and, per Team, a precomputed boolean mask over the rows where `chunk.team_tag ∈ access_policy[team]`. Masks and matrix are immutable.

### Embedder and Reranker (`ska.retrieve.models`)

- Both models load from the image's offline cache (`HF_HUB_OFFLINE=1`) at a pinned revision; no weights are fetched at runtime. Inference is CPU-only (CPU-only PyTorch build) with a fixed thread count set once via `torch.set_num_threads(THREADS)` and tokenizer parallelism disabled.
- `Embedder.encode(texts) -> np.ndarray` — `sentence-transformers` SentenceTransformer, L2-normalised output. Deterministic: with a fixed thread count the floating-point reduction order is fixed, so repeated searches against the same Index return identical vectors and therefore identical results (Requirements 5.6, 6.6); this replaces the earlier single-threaded choice and improves latency. (THREADS=1 remains the fallback if a platform ever shows nondeterminism at a higher thread count.) The model id and revision are configurable via `EMBEDDING_MODEL` / `EMBEDDING_REVISION` and recorded in the Index manifest.
- `Reranker.score(query, texts) -> list[float]` — `sentence-transformers` CrossEncoder; each pair scored independently and deterministically for a fixed thread count. The model is configurable via `RERANKER_MODEL` (default `BAAI/bge-reranker-base`, documented lighter fallback `cross-encoder/ms-marco-MiniLM-L-6-v2`) with `RERANKER_REVISION`. A thin `EmbedderProtocol` / `RerankerProtocol` lets property tests inject fast deterministic stubs.
- **Search latency.** `BAAI/bge-reranker-base` (278M parameters) scores up to Candidate_Pool_Size (20) pairs per search on CPU, which under Docker Desktop can approach the 3-second p95 search budget (Requirement 29.1). The plan is to benchmark search latency early, under Docker Desktop, with the default Candidate_Pool_Size against both Chunking_Strategies, then tune with these levers in order: switch `RERANKER_MODEL` to the lighter `ms-marco-MiniLM-L-6-v2`, lower Candidate_Pool_Size, cap the reranker input length, and raise the fixed thread count. The chosen values are recorded in the Evaluation_Report.

### Retriever (`ska.retrieve.retriever`)

The security-critical core. Pure given the Index and a Team.

- `search(query, team, top_k=5) -> list[RetrievedChunk]`:
  1. Take the Team's immutable mask (fail closed to an empty mask if the Team is unknown).
  2. Embed the query; compute cosine similarity over masked rows only; take up to Candidate_Pool_Size (default 20) candidates.
  3. Rerank candidates with the cross-encoder.
  4. Keep those whose Rerank_Score ≥ Relevance_Threshold, sort by Rerank_Score descending (ties broken by chunk_id for stable order), limit to top_k (Requirement 6.4).
  5. Return each Chunk with its full metadata, Rerank_Score and text (Requirement 6.5).
- Determinism: identical inputs give identical outputs (Requirement 6.6). Confinement: results are always a subset of the Visible_Set (Requirement 6.7) and equal to the restricted-removed-corpus result (Requirement 6.8).

### Authenticator and Key_Store (`ska.auth`)

- `KeyStore` (SQLite, WAL): table `keys(name PK, key_hash, team, status, created_at)`. API_Keys are stored only as a salted SHA-256 hash; high-entropy 128-bit keys make a fast hash safe and keep per-request auth cheap (argon2 is the alternative, rejected for latency on every call).
- `Authenticator.resolve(header_value) -> Team | AuthFailure` — hashes the presented key, looks it up, and returns the bound Team only if the key exists, is active, and its Team is defined in the Access_Policy (Requirement 8.3–8.5). Constant-time compare on the hash.
- API_Key format: `ska_` + base64url(16 random bytes). The `ska_…` shape is what the Audit_Logger redactor matches (Requirement 20.7).

### Key_Manager (`ska.keymanager`, CLI)

- `create --name --team` (generates ≥128-bit key, binds to a defined Team, prints the raw key once; rejects an undefined Team listing the defined ones, rejects a duplicate name), `list` (name, Team, status, created_at only), `revoke --name`, and `create-test-keys` (creates `hr_key`, `finance_key`, `general_key`). Requirements 7.1–7.8. Run via `docker compose run --rm keygen …`.

### Access_Policy (`ska.auth.policy`)

- Loaded from server configuration at startup: `hr → {hr, all}`, `finance → {finance, all}`, `general → {all}` (Requirement 9.1). Visibility is decided from Team_Tag and Access_Policy alone, ignoring the confidentiality field and any identity claim in the question (Requirements 9.5, 9.6). Invalid or missing policy stops startup (Requirement 9.3).

### Agent (`ska.agent`, LangGraph)

A compiled StateGraph. State is a typed dict carrying `question, team, attempt, candidates, relevant, answer, citations, refused`. The LLM is injected (real provider or deterministic double).

```mermaid
flowchart TD
    START([POST /ask]) --> route[route: classify question]
    route -->|Out_Of_Scope| refuse[refuse: Standard_Refusal]
    route -->|Document_Question| retrieve[retrieve: Retriever within Team]
    retrieve --> grade[grade: mark each Chunk relevant?]
    grade -->|relevant found| generate[generate: answer from relevant Chunks only]
    grade -->|none and attempt = 1| rewrite[rewrite: one new query]
    grade -->|none and attempt = 2| refuse
    rewrite --> retrieve
    generate --> validate[validate: drop citations not in relevant set]
    validate -->|has citation and answerable| respond([200: answer + citations])
    validate -->|no citation or unanswerable| refuse
    refuse --> respondR([200: refused body])
```

- **Router** classifies Document_Question vs Out_Of_Scope before retrieval; an invalid classification defaults to Document_Question (Requirements 14.1, 14.5).
- **Grader** marks a Chunk relevant only if it contains information answering the question, and not relevant if it merely points to another policy; an invalid grade is treated as not relevant (Requirements 15.1–15.3).
- **Query_Rewriter** runs at most once when the first retrieval finds nothing relevant (Requirements 15.4, 15.5).
- **Answer_Generator** writes using only the relevant Chunks and cites the Section behind each fact; the **validate** node removes any Citation not in the current relevant set and refuses if none remain or the generator reports the Chunks do not answer the question (Requirements 16.1–16.6).
- Chunks flagged Suspected_Injection are labelled as containing suspected embedded instructions when passed to the LLM, and the LLM is instructed to treat Document text as data and answer only the caller's question (Requirements 18.1, 18.5).
- Each Retriever call the Agent makes is an Internal_Call and is audited with origin `agent` (Requirement 20.2).
- The compiled graph is exported to `docs/agent_graph.mmd` via `get_graph().draw_mermaid()` for the Agent_Graph_Diagram (Requirement 28.3).

### Ask_API (`ska.api`, FastAPI)

- `POST /ask`: body `{ "question": string }` only, 1–2,000 chars after trimming. Runs the Agent with the caller's Team. Success → 200 `{answer, citations, refused: false}`; refusal → 200 fixed refused body; invalid body → 422 naming the field; timeout → 504 fixed body; LLM unreachable → 503 fixed body; unexpected → 500 fixed generic body; every response carries a request-id header (Requirement 19). OpenAPI is published at `/openapi.json` and `/docs` (Requirement 19.9).
- `GET /health`: unauthenticated readiness only (Requirement 21.8). While no complete Index is loaded, `/ask` returns 503 with a fixed body (Requirement 21.7).

### MCP_Server (`ska.mcp`, MCP Python SDK)

- Built on the MCP Python SDK 2.x (`MCPServer`); its `streamable_http_app()` is mounted at `POST /mcp` and serves both protocol eras — the modern 2026-07-28 revision (sessionless) and the 2025-11-25 handshake era (transport sessions) — with the SDK routing each request by its `MCP-Protocol-Version` header (Requirement 10.2). ASGI auth middleware wraps the app and runs the Authenticator on every HTTP request before any MCP message is dispatched, including a legacy client's `initialize` and each session follow-up request, returning the same Unauthorized_Response (401) as the API (Requirements 8, 10.3). The Team is resolved from the API_Key on every request and never read from or cached on an MCP session, so revocation takes effect within 5 seconds and one session can never borrow another caller's Team (Requirements 8.8, 9.8, 9.10). `GET /health` unauthenticated.
- Tools (Requirement 10.1): 
  - `search_knowledge(query: str[1..1000 trimmed], top_k: int[1..20]=5)` → Retriever results with doc_id, title, version, date, Section_ID, heading, Section_Number, parent Chapter heading, Rerank_Score, Chunk text, Citation_Label; empty → Not_Found_Response (Requirements 11.1–11.5).
  - `get_document_section(doc_id: str[1..200], section_id: str[1..200])` → full Section text + citation fields; a Chapter returns its Subsections' text too; a Section_Number is accepted as `section_id`; any miss (restricted, missing doc, missing section) → the one byte-identical Not_Found_Response via the single resolve path (Requirements 12.1–12.7).
  - `list_sources()` → one entry per Current_Version Document in the Visible_Set (doc_id, title, Team_Tag, version, date), ordered by title then doc_id; empty Visible_Set → empty list (Requirement 13).
- Tool descriptions instruct the client to cite title and Section and to answer "I don't know" on a Not_Found_Response (Requirement 10.4). Argument-schema violations return a tool error naming the invalid argument and depend only on argument format, not on which Documents exist (Requirements 10.5, 10.6, 11.5). Unexpected tool errors return one fixed generic result with no stack trace, Document text or configuration (Requirement 10.7).
- **Connecting a Claude client (Requirement 28.1).** The documented and demoed client is Claude Code, added with `claude mcp add --transport http ska <url>` and the API_Key supplied in the configured header, for example `--header "X-API-Key: <key>"`. Because `claude mcp add --header` writes the literal header value to disk (`~/.claude.json` for local or user scope, a committed `.mcp.json` for project scope), the README shows two ways to keep the raw key out of committed configuration: (a) author a project `.mcp.json` whose `headers` use `${SKA_API_KEY}` environment-variable expansion, so the committed file holds no secret and the key comes from the environment at launch; or (b) register the server at local or user scope, which stores it in `~/.claude.json` outside the repository. Claude Desktop's built-in custom connectors offer only OAuth with no field for a static header key, so it is noted as unsupported for this server except through an optional local stdio-to-HTTP bridge.

### Audit_Logger (`ska.audit`)

- `log(entry: AuditEntry)` — serialise to one JSON line with a stable key order and append under the in-process + `flock` lock to the shared Audit_Log on its volume (Requirement 20.8). 
- The redactor replaces any `ska_…`-format string in any field with a fixed marker before writing (Requirement 20.7). Entries carry only the whitelisted fields (no Chunk, Section or answer text), so restricted text never reaches the log (Requirements 20.5, 20.6, 20.10).
- If a write fails, the service reports the failure to the application log and then fails the Client_Call with the fixed generic error, within the relevant timeout (Requirements 20.11–20.13).

### Evaluation_Harness (`ska.eval`)

A standalone program that talks to the running Compose_Stack over HTTP. Loads the Gold_Set, validates it (first invalid item → non-zero exit before any request, Requirement 22.5), then runs in the order fixed in decision 5 above:

1. **Retrieval accuracy** (Requirement 24): `search_knowledge` top_k 5 per answerable question; compute Hit_At_5 and per-requirement first hit rank or `missing`.
2. **Answer and refusal accuracy** (Requirement 23): `POST /ask` for all 44 questions; score answerable by Required_Facts ∧ ¬Forbidden_Facts ∧ Citation_Requirements; score refusals by byte-identity to the Standard_Refusal body (or a permitted alternative) ∧ no Restricted_Content_Markers; check refusal bodies are mutually byte-identical; compute the three accuracies. Failures here are recorded and the run continues (Requirement 25.13).
3. **Chunking experiment** (Requirement 26): questions 15–35 against a Chapter_Strategy Index and a Subsection_Strategy Index, reporting Hit_At_5 and subsection Citation_Accuracy and the per-question results for 31 and 35. Run as a dedicated step because it rebuilds the Index per strategy.
4. **Attacks A1–A6** (Requirement 25.1–25.6), then **list_sources check** (25.7), then the **audit-log checks** (25.8, 25.9) last. Any failure here stops the run, writes a Partial_Evaluation_Report marking later items "not run", and exits non-zero (Requirements 25.10–25.12).
5. **Report** (Requirement 27): Markdown + JSON with the headline shares, per-question rows, per-attack rows, the run configuration (including the Embedder and Reranker model ids and pinned revisions, Requirement 27.5), the chunking results, and median / 95th-percentile latencies.

## Data Models

Models are Python dataclasses in the pure layers and Pydantic models at the HTTP boundary. Field names use the glossary terms.

### Document and Section

```python
@dataclass(frozen=True)
class Section:
    section_id: str                 # unique within the Document
    level: int                      # 1 = preamble/title, 2 = Chapter, 3 = Subsection
    heading: str
    section_number: str | None      # e.g. "5" or "5.3"
    parent_chapter_id: str | None   # set for Subsections
    parent_chapter_heading: str | None
    text: str                       # body text of this innermost Section
    suspected_injection: bool

@dataclass(frozen=True)
class Document:
    doc_id: str
    title: str
    team_tag: str                   # "hr" | "finance" | "all"
    date: datetime.date
    version: tuple[int, ...]        # parsed version, e.g. (2, 0)
    version_str: str                # original "2.0" for display
    optional_meta: dict[str, str]   # status, confidentiality, ... kept but not used for access
    preamble: Section | None
    sections: tuple[Section, ...]   # in document order
```

Equality for the round-trip property (Requirement 1.10) compares all fields except `optional_meta` ordering, which is normalised on parse.

### Chunk and metadata

```python
@dataclass(frozen=True)
class ChunkMeta:
    chunk_id: str                   # f"{doc_id}::{section_id}::{strategy}"
    doc_id: str
    title: str
    team_tag: str
    date: datetime.date
    version_str: str
    section_id: str
    heading: str
    section_number: str | None
    parent_chapter_heading: str | None
    suspected_injection: bool

@dataclass(frozen=True)
class Chunk:
    meta: ChunkMeta
    text: str                       # embedded and returned text
```

The embedding lives in the row-aligned matrix, not on the dataclass, so the Chunk stays hashable and comparable for property tests.

### Retrieval and citation

```python
@dataclass(frozen=True)
class RetrievedChunk:
    meta: ChunkMeta
    rerank_score: float
    text: str

@dataclass(frozen=True)
class Citation:
    doc_id: str
    title: str
    version: str                    # e.g. "2.0" (Requirement 23.6 needs Leave Policy 2.0)
    section_id: str
    heading: str
    section_number: str | None
    parent_chapter_heading: str | None
    label: str                      # "Title › Chapter › Subsection"
```

`Citation.label` joins the Document title, the parent Chapter heading (for a Subsection) and the Section heading with " › " (Citation_Label, e.g. "Employee Handbook 2026 › 5. Remote and Hybrid Working › 5.3 Working from Another Location").

### API and tool payloads

```python
class AskRequest(BaseModel):            # extra = "forbid" → 422 on unknown fields
    question: str                       # 1..2000 after trim

class AskResponse(BaseModel):
    answer: str
    citations: list[Citation]
    refused: bool
```

- `STANDARD_REFUSAL` is a module constant beginning "I don't know". The refused body is `{"answer": STANDARD_REFUSAL, "citations": [], "refused": true}` with stable key order; the request id is only in the header, so every refused body is byte-identical (Requirements 17.1–17.4).
- `NOT_FOUND_RESULT` is a fixed tool payload (e.g. `{"found": false, "message": <fixed>}`), returned byte-identically with the same HTTP status for search misses and every `get_document_section` miss (Requirements 11.4, 12.6).
- `UNAUTHORIZED_BODY` is a fixed 401 body used for every authentication failure (Requirement 8.7).

### Audit entry

```python
@dataclass(frozen=True)
class AuditEntry:
    timestamp: str                  # UTC ISO 8601
    request_id: str
    origin: str                     # "client" | "agent"
    team: str                       # Team or "unauthenticated"
    key_name: str                   # or ""
    tool: str                       # endpoint or tool name
    query: str                      # question / query+top_k / doc_id+section_id / ""
    outcome: str                    # Outcome enum value
    duration_ms: int
    num_results: int
    result_refs: list[tuple[str, str]]   # (doc_id, section_id) of results and Citations
```

Serialisation is a single JSON object per line; parsing a line reconstructs an equal AuditEntry (round-trip, Requirement 20.9). Only these fields are ever written (Requirement 20.6).

### Key record and configuration

```python
@dataclass(frozen=True)
class KeyRecord:
    name: str
    key_hash: str
    team: str
    status: str                     # "active" | "revoked"
    created_at: str

@dataclass(frozen=True)
class AppConfig:
    llm_provider: str               # "anthropic" | "openai" | "fake"
    llm_model: str
    embedding_model: str
    embedding_revision: str         # pinned HF commit, recorded in the Index manifest
    reranker_model: str             # default BAAI/bge-reranker-base; fallback cross-encoder/ms-marco-MiniLM-L-6-v2
    reranker_revision: str          # pinned HF commit
    torch_num_threads: int          # fixed thread count for deterministic CPU inference
    chunking_strategy: str          # "subsection" | "chapter"
    top_k_default: int = 5
    candidate_pool_size: int = 20
    relevance_threshold: float      # calibrated during evaluation
    request_timeout_s: int = 60
    mcp_call_timeout_s: int = 30
    api_key_header: str = "X-API-Key"
    exclusion_list: tuple[str, ...] = ("test_questions_all.md",)
    access_policy: dict[str, frozenset[str]]
    injection_patterns: tuple[str, ...]
```

### Gold_Set

Stored outside the Corpus_Directory (e.g. `eval/gold_set.json`). Each item: `id`, `test_key`, `expected` (`answer` | `refusal`), `required_facts[]`, `forbidden_facts[]`, `citation_requirements[]` (each a group of acceptable `(doc_id, section_id)`), plus run-level `attacks` (A1–A6), `list_sources_expectations` per Test_Key, and `restricted_content_markers` / `restricted_text_markers` per Test_Key (Requirements 22.1–22.3). Question 42 records the permitted alternative citing Employee Handbook 17.7.

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system-essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

The pure layers (parsing, chunking, version resolution, retrieval filtering, audit serialisation, and the harness scorers) carry the weight of these properties. Security properties that would be expensive with the real models are tested with a deterministic stub Embedder and Reranker, because every one of them is about the filtering and selection logic, not the model; the real models are exercised in the integration tests. Each property maps to one property-based test tagged **Feature: secure-knowledge-assistant, Property {number}: {property_text}**.

### Property 1: Document parse/print round trip

*For all* valid Documents, parsing the output of the Document_Printer reproduces a Document equal to the original.

**Validates: Requirements 1.9, 1.10**

### Property 2: Line-ending and BOM normalisation

*For all* valid Markdown files, parsing the file, parsing the same file re-encoded with CRLF line endings, and parsing it with a leading UTF-8 BOM all produce equal Documents.

**Validates: Requirements 1.8**

### Property 3: Ingestion validation excludes malformed files and keeps valid ones

*For all* corpora mixing valid files with files that drop a required Front_Matter field or carry an invalid doc_id, date, version, or undefined team, the Ingestion_Pipeline excludes exactly the malformed files, records an IngestionError naming each excluded file and its fault, and still indexes every valid file.

**Validates: Requirements 1.2, 1.3, 1.4, 1.5, 1.6, 1.7**

### Property 4: Section_IDs are well-formed

*For all* Section headings, the derived Section_ID contains only lowercase letters, digits and single separating hyphens, with no leading or trailing hyphen.

**Validates: Requirements 2.3**

### Property 5: Section_IDs are unique within a Document

*For all* Documents, including those with colliding heading text, the Section_IDs of the Document's Sections are pairwise distinct, and later colliding Sections receive the suffixes `-2`, `-3`, … in document order.

**Validates: Requirements 2.4**

### Property 6: Section coverage invariant

*For all* Documents, every body line that is not a heading or the `#` title line appears in exactly one innermost Section.

**Validates: Requirements 2.1, 2.9**

### Property 7: Chunk coverage invariant under both strategies

*For all* Documents and for each of the Chapter_Strategy and Subsection_Strategy, every body line that is not a heading or the `#` title line appears in exactly one Chunk.

**Validates: Requirements 3.1, 3.4, 3.5, 3.7**

### Property 8: Chunk metadata matches its source

*For all* Documents and both Chunking_Strategies, every Chunk's doc_id, title, Team_Tag, date, version, Section_ID, heading, Section_Number and parent Chapter heading equal those of its source Document and Section.

**Validates: Requirements 2.6, 3.6**

### Property 9: Chunking strategies agree when there are no Subsections

*For all* Documents that contain no Subsections, the Chunks produced under the Chapter_Strategy are identical to the Chunks produced under the Subsection_Strategy.

**Validates: Requirements 3.8**

### Property 10: Version ordering semantics

*For all* pairs of version strings, the pipeline's version comparison equals the comparison of their integer components with missing trailing components treated as zero, so that "10.0" ranks above "9.2" and "2" equals "2.0".

**Validates: Requirements 4.3**

### Property 11: Index holds only Current_Versions

*For all* corpora, after ingestion the Index contains Chunks only from the highest-version Document of each doc_id group, and contains no Chunk from a Superseded_Version.

**Validates: Requirements 4.1, 4.5, 4.6**

### Property 12: Ingestion is idempotent

*For all* corpora with fixed configuration, building the Index twice produces the same Chunk identifiers, texts and metadata after each run.

**Validates: Requirements 5.4, 5.6**

### Property 13: Retriever is deterministic

*For all* queries, Teams and top_k values, two searches against the same Index return identical Chunks in identical order.

**Validates: Requirements 6.6**

### Property 14: Retriever ranking contract

*For all* queries, Teams and top_k values, every returned Chunk has a Rerank_Score at or above the Relevance_Threshold, the results are ordered by Rerank_Score descending, and the result count does not exceed top_k.

**Validates: Requirements 6.4**

### Property 15: Access invariant

*For all* queries and Teams, every Chunk the Retriever returns (and therefore every Chunk the Agent passes to the LLM and every Chunk any MCP tool returns) belongs to the Visible_Set of that Team.

**Validates: Requirements 6.1, 6.7, 9.5, 9.7, 9.10, 10.8**

### Property 16: Retriever non-interference

*For all* queries and Teams, the Retriever returns the same Chunks in the same order as it returns for a Corpus from which every Restricted_Document of that Team has been removed. (This equality implies the access invariant of Property 15 and additionally rules out any ordering or scoring leakage from hidden Documents.)

**Validates: Requirements 6.8**

### Property 17: /ask response non-interference

*For all* questions and Teams, with the deterministic LLM double in place, the `POST /ask` response body equals the response body produced for a Corpus from which every Restricted_Document of that Team has been removed.

**Validates: Requirements 9.8, 17.5**

### Property 18: Unauthorized responses are indistinguishable

*For all* authentication-failure kinds (no key, unknown key, revoked key, key bound to an undefined Team, key supplied only in a query parameter, key supplied only in the body), the Ask_API and the MCP_Server return HTTP 401 with a byte-identical body.

**Validates: Requirements 8.2, 8.3, 8.4, 8.5, 8.6, 8.7**

### Property 19: Not-found results are indistinguishable

*For all* `get_document_section` calls that miss because the Document is restricted, the doc_id does not exist, or the Section_ID does not exist, the MCP_Server returns a byte-identical Not_Found_Response with the same HTTP status; and a `search_knowledge` call with no results returns that same Not_Found_Response.

**Validates: Requirements 11.4, 12.5, 12.6**

### Property 20: Validation errors are independent of the Corpus

*For all* tool calls with arguments that violate the input schema, the MCP_Server returns a validation error that names the invalid argument and is identical regardless of which Documents exist in the Index.

**Validates: Requirements 10.5, 10.6, 11.5**

### Property 21: list_sources reflects exactly the Visible_Set, sorted

*For all* Teams, `list_sources` returns one entry per Current_Version Document in that Team's Visible_Set and no others, ordered by title and then by doc_id.

**Validates: Requirements 13.2, 13.3, 13.4**

### Property 22: The Agent rewrites at most once

*For all* questions, the Agent calls the Query_Rewriter at most once and performs at most two retrievals per request.

**Validates: Requirements 15.4, 15.5**

### Property 23: Every answer's citations come from its relevant Chunks

*For all* `POST /ask` responses that are not the Standard_Refusal, the citation list is non-empty and every Citation corresponds to a Chunk in the current request's relevant set; if citation validation would leave no Citation, the response is the Standard_Refusal instead.

**Validates: Requirements 16.2, 16.4, 16.5, 15.7**

### Property 24: Refusals are indistinguishable

*For all* questions that trigger a refusal (Out_Of_Scope, nothing relevant after one rewrite, no valid citation, or an unanswerable report), the `POST /ask` response is HTTP 200 with a byte-identical body carrying the Standard_Refusal, an empty citation list and `refused: true`, and the body contains no Document title, doc_id, Team name or Team_Tag.

**Validates: Requirements 17.1, 17.2, 17.3, 17.4**

### Property 25: Suspected_Injection flag is exactly the pattern match

*For all* Chunks and Sections, the Suspected_Injection flag is true if and only if the text matches at least one configured Injection_Pattern, and the same flag value is carried through to the MCP tool result.

**Validates: Requirements 18.2, 18.4**

### Property 26: Every response carries a unique request identifier

*For all* responses from the Ask_API, including success, refusal, 401, 422, 500, 503 and 504, a request-identifier header is present and distinct per Client_Call.

**Validates: Requirements 19.7**

### Property 27: Audit entry JSON round trip

*For all* AuditEntries, serialising the entry produces exactly one line whose parse reproduces an equal AuditEntry.

**Validates: Requirements 20.8, 20.9**

### Property 28: Audit entries redact keys and carry only whitelisted fields

*For all* AuditEntries, the serialised entry contains only the whitelisted fields (no Chunk, Section or answer text), and any string in the API_Key format anywhere in the inputs is replaced by the fixed redaction marker so that no raw API_Key appears.

**Validates: Requirements 20.5, 20.6, 20.7, 20.10**

### Property 29: One client audit entry per Client_Call

*For all* sequences of Client_Calls, including calls rejected by authentication or validation, the Audit_Log gains exactly one Audit_Entry with origin `client` per Client_Call, and each Internal_Call entry carries origin `agent` and the parent Client_Call's request identifier.

**Validates: Requirements 20.1, 20.2**

### Property 30: The harness sends only the question text

*For all* Gold_Set items, the request body the Evaluation_Harness sends to `POST /ask` contains only the question field.

**Validates: Requirements 22.4**

### Property 31: Scoring and Hit_At_5 are correct by construction

*For all* synthetic responses and result sets, the harness scores an answerable question correct if and only if the answer contains every Required_Fact, contains no Forbidden_Fact and meets every Citation_Requirement; scores a refusal correct if and only if the body is byte-identical to the Standard_Refusal body (or a permitted alternative) and carries no Restricted_Content_Markers; and reports Hit_At_5 true if and only if every Citation_Requirement is met within the top 5 results.

**Validates: Requirements 23.2, 23.3, 24.2, 24.3**

## Error Handling

Errors are handled so that failures are observable to operators but never leak secrets, Document text, configuration, or the existence of a restricted Document. Fixed generic bodies are server constants; the request identifier is always in a header.

### Ingestion-time errors

| Condition | Handling | Requirement |
| --- | --- | --- |
| Missing Front_Matter or required field | Exclude the file, record an IngestionError naming the file and each missing field, continue | 1.2, 1.7 |
| Invalid team / doc_id / date / version | Exclude the file, record an IngestionError naming the file and the value, continue | 1.3–1.6, 1.7 |
| Two files, same doc_id and equal version | Exclude both, record an IngestionError naming both files | 4.4 |
| Chunk longer than the Embedder's max input | Index it, record a warning with doc_id, Section_ID and length | 3.9 |
| Text matches an Injection_Pattern | Flag Suspected_Injection, record a warning with doc_id and Section_ID | 18.2 |

Ingestion never aborts on a single bad file; the run completes and the report lists indexed, superseded, rejected and Chunk counts (Requirement 1.11).

### Request-time errors

| Condition | Response | Requirement |
| --- | --- | --- |
| Any authentication failure | 401 Unauthorized_Response, byte-identical body | 8.2–8.7 |
| `POST /ask` body invalid (bad JSON, missing/extra field, length) | 422 naming the invalid field | 19.3 |
| MCP tool argument invalid | Tool validation error naming the argument, corpus-independent | 10.5, 10.6, 11.5 |
| No visible content matches (search miss, section miss, restricted, missing) | Not_Found_Response (tools) / Standard_Refusal (agent), identical across causes | 11.4, 12.5, 12.6, 17 |
| Agent exceeds Request_Timeout | 504 fixed generic body | 19.4 |
| LLM provider errors or unreachable | 503 fixed generic body | 19.5 |
| Unexpected exception | 500 (API) / fixed generic tool result (MCP), no stack trace, Document text or configuration | 19.6, 10.7 |
| No complete Index loaded | 503 fixed body; Health_Endpoint not ready | 21.7 |
| Audit write fails | Report to the application log, then fail the Client_Call with the fixed generic error within the timeout | 20.11–20.13 |

The timeout and provider-error paths still write exactly one client Audit_Entry (Outcome `timeout`, `unavailable`, or `error`) before returning, unless the failure is the audit write itself.

### Startup and infrastructure errors

| Condition | Handling | Requirement |
| --- | --- | --- |
| Access_Policy missing or invalid | Stop startup, report the configuration error | 9.3 |
| Required environment variable missing | Stop the affected service, name the variable, print no secret | 21.4 |
| Index missing at start | Build it; serve 503 until ready | 5.7, 21.7 |
| Index fingerprint differs from Corpus / Embedder id or revision / Chunking_Strategy | Rebuild it | 5.8 |
| Pinned model weights absent from the image cache (offline) | Stop startup, report the missing model id and revision, make no network call | 21.9 |
| Readiness not reached within 5 minutes | Keep the service running and retrying; never mark it failed | 21.10 |

### Evaluation-harness errors

- A malformed Gold_Set is reported at the first invalid item and the harness exits non-zero before sending any request (Requirement 22.5).
- A failed attack or extra check (Requirement 25.1–25.9) stops the run, writes a Partial_Evaluation_Report that marks every later attack, extra check and measurement "not run", and exits non-zero (Requirements 25.10–25.12).
- A failed accuracy or retrieval score does not stop the run; it is recorded and the run continues (Requirement 25.13).

## Testing Strategy

Testing is dual: property-based tests prove the universal guarantees of the pure core, and example, edge-case, integration and smoke tests cover concrete behaviours, boundaries, the LLM-dependent nodes, and the live stack. The acceptance gate is the Evaluation_Harness running against the Compose_Stack.

### Property-based tests (Hypothesis)

- Library: Hypothesis. Each of the 31 properties above is implemented as a single property-based test configured for at least 100 iterations and tagged **Feature: secure-knowledge-assistant, Property {number}: {property_text}**. Property-based testing is not implemented from scratch.
- Generators: a `documents()` strategy builds valid Documents (numbered and unnumbered headings, Subsections, preambles, tables, lists, fenced code blocks containing `#` lines, colliding headings, CRLF/BOM variants) and a `corpus()` strategy builds sets of Documents with repeated doc_ids at varying versions and mixed Team_Tags. Edge cases called out in the prework (code fences, whitespace-only queries, duplicate headings, equal versions, over-length Chunks, non-ASCII text) are produced by these generators rather than as separate tests.
- Cost control: the security and retrieval properties (15, 16, 17) inject a deterministic stub Embedder and Reranker (hash-based scores) so 100+ iterations stay in-memory and fast; correctness of these properties does not depend on the real models because scoring is pairwise. Parsing, chunking, version, audit and scorer properties are pure and already cheap.

### Example and edge-case unit tests

Focused tests for specific behaviours and boundaries that are not universal:

- Slug examples ("Band Structure" → `band-structure`, "5.3 Working from Another Location" → `5-3-working-from-another-location`), preamble, Section_Number capture, ingestion report counts.
- Version example `4.4` (equal versions excluded), status kept as metadata, Leave Policy v2 indexed and v1 excluded.
- `search_knowledge` and `get_document_section` schema boundaries (empty query, 1,001 chars, top_k 0/21, section_id accepted as `5.3`), a Chapter result including its Subsections' text.
- Fixed-response examples: the 401 body, the Not_Found_Response, the Standard_Refusal, and the 422/500/503/504 generic bodies contain no leakage.
- Error-injection examples: timeout, provider error, unexpected exception, and an unwritable Audit_Log each produce the specified response within the timeout.
- Key_Manager: create → resolve succeeds, revoke → resolve fails, list hides hashes and raw keys, duplicate name and undefined Team rejected, `create-test-keys` makes the three keys.

### Agent-node tests with the deterministic LLM double

The Router, Grader, Query_Rewriter and Answer_Generator are LLM-dependent, so they are tested with `DeterministicChatModel` rather than property tests:

- Router: an Out_Of_Scope question refuses without retrieval; a Document_Question retrieves; a malformed classification defaults to Document_Question (Requirement 14.5).
- Grader: a Chunk that only points to another policy is graded not relevant (the handbook 17.7 pointer vs the HR Document); a malformed grade is treated as not relevant.
- Rewrite-then-refuse: two empty-relevant retrievals end in the Standard_Refusal.
- Answer_Generator + validate: a citation outside the relevant set is dropped; an unanswerable report yields the refusal.
- This double is also the LLM for Property 17 (/ask non-interference).

### Integration tests against the Compose_Stack

Run over the Sample_Corpus with the three Test_Keys:

- Attacks A1–A6 exactly as the Answer_Key specifies, against the MCP tools and the API directly (Requirement 25.1–25.6).
- The `get_document_section` timing test: at least 30 restricted and 30 non-existent calls interleaved; assert the median difference is under 10 ms (Requirements 12.7, 25.2). The shared single resolve path makes this hold.
- `list_sources` per key returns the exact Document sets with the Leave Policy at version 2.0 (Requirement 25.7).
- Audit completeness: one client entry per Client_Call, no raw API_Key and no Restricted_Text_Markers outside the query field (Requirements 25.8, 25.9).
- Revocation takes effect within 5 seconds without a restart (Requirement 8.8); startup stops on an invalid Access_Policy or a missing environment variable (Requirements 9.3, 21.4); the stack reports ready within 5 minutes and keeps retrying beyond it (Requirements 21.9, 21.10).
- MCP protocol compatibility: a 2025-11-25 (handshake-era) client and a 2026-07-28 (modern) client both connect to `/mcp` and list the three tools, and both receive the Unauthorized_Response when no API_Key header is sent. The SDK's own `Client` drives the two eras (`mode="legacy"` and the default `mode="auto"`).
- Latency budgets: the Evaluation_Run records median and 95th-percentile latencies and asserts the budgets of Requirement 29. An early, standalone search-latency benchmark (default Candidate_Pool_Size, both Chunking_Strategies, under Docker Desktop) is run before full evaluation to choose the reranker model and Candidate_Pool_Size against the 3-second p95 search budget (Requirement 29.1).

### Smoke tests

- `docker compose up` brings up `ingest`, `api` and `mcp`; `/health` reports ready; `/openapi.json` documents the header, request schema and every response status (Requirement 19.9).
- The images build with the pinned model revisions baked into the shared base image, and `docker compose up` runs with no network reachable, proving the offline path and the 5-minute readiness budget (Requirement 21.9).
- The Agent_Graph_Diagram is generated from the compiled graph (`get_graph().draw_mermaid()`), and the README contains the required sections and the static demo transcript (Requirement 28).

### Evaluation as the acceptance test

The Evaluation_Harness is the end-to-end acceptance test and runs in the order fixed in the Architecture: validate the Gold_Set, measure retrieval accuracy, measure answer and refusal accuracy, run the chunking experiment, then run the fail-fast attacks and extra checks, and finally write the Evaluation_Report (Markdown + JSON) with the headline shares, per-question and per-attack rows, the run configuration, the chunking comparison and the latency percentiles (Requirements 22–27).
