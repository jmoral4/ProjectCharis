# **Project Charis: Late-2026 Architecture, Tooling, and Implementation Blueprint**

[Project goals](goals.md) · [Architecture source](docs/architecture.mmd) · [Bibliography, sources 1–159](docs/REFERENCES.md)

Before your first commit, [install the local secret checks](CONTRIBUTING.md).

Project Charis is best built as a **zero-trust, hub-and-spoke agent runtime** that cleanly separates untrusted execution, persistent local memory, hardware embodiment, and credentialed external actions across deterministic OS boundaries. Rather than running a monolithic warm loop that burns tokens on idle polling or grants an agent ambient host privileges, the architecture combines **stacked cold-start event scheduling**1, **Open Knowledge Format (OKF) Markdown files indexed by a disposable SQLite (FTS5 \+ sqlite-vec) cache**3, **Credential Broker 4 Agents (CB4A) Model A blackbox egress proxies** (agentgateway and Bifrost)6, and **DUALVIEW persistent symbolization** to block both direct and stored indirect prompt injection9. Every recommendation below reflects the software, model, and API landscape as of December 2026—including Qwen4-35B-A3B, Gemini 4, GPT-6.2, Claude Opus 5.5, Microsoft Execution Containers, and Anthropic's sandbox-runtime—and explicitly flags breaking late-2026 SDK changes that older training priors get wrong10.  
**Mandatory Guardrail for the Local Gemini Scaffolding Instance:** Goal 2 specifies an explicit **(DO NOT RUN)** constraint15. During scaffolding and automated verification, the implementation agent must author configuration files, OpenAI-compatible client adapters, model manifests, and mock/contract tests for the local open-weight model tier, but **must not** pull multi-gigabyte model weights or launch heavy local LLM inference servers automatically. Likewise, physical robot and live iMessage integrations should be scaffolded and tested against the **Reachy Mini MuJoCo simulator**16 and a local mock JSON-RPC stdio harness prior to operator cutover.  
```mermaid
flowchart TB
    subgraph surfaces["External & Embodied Surfaces"]
        web["Web Fetcher (Lightpanda)"]
        msg["iMessage Bridge (imsg)"]
        robot["Reachy Mini Robot"]
        devices["Whitelisted Devices"]
    end
    subgraph host["Host Blackbox Control Plane (Holds All Secrets)"]
        gateway["agentgateway & Bifrost"] --> gate["DUALVIEW Taint Gate"] --> brokers["Device & Deploy Brokers"]
    end
    subgraph sandbox["Zero-Secret Agent Sandbox (MXC / srt / MicroVM)"]
        scheduler["Stacked Scheduler"] --> trusted["Privileged T-LLM"] --> untrusted["Quarantined U-LLM"]
    end
    subgraph localPlane["Local Memory, Voice & Model Plane"]
        memory["OKF Markdown + SQLite"]
        voice["Local Voice (Pipecat)"]
        models["Local Models & Frontier APIs"]
    end
    web --> gateway
    msg --> gateway
    robot --- host
    devices --> brokers
    gateway --> sandbox
    gate --> sandbox
    brokers --> sandbox
    untrusted --> memory
    untrusted --> localPlane
    untrusted --> models
    style surfaces fill:#fff1c7,stroke:#af7616,color:#241900
    style host fill:#d9eafb,stroke:#175b99,color:#10243a
    style sandbox fill:#eeeeee,stroke:#666,stroke-dasharray:5 4,color:#222
    style localPlane fill:#daf1da,stroke:#256225,color:#123712
```

**Figure 1. Host control plane, agent sandbox and local services.** The host holds credentials and mediates access to external services and devices. The sandbox contains the scheduler and two model roles. The bottom layer groups memory, voice and model access.

[View the original diagram](docs/architecture.png). The Reachy Mini line ends at the host boundary without an arrowhead. The center arrow from the U-LLM ends at the local plane boundary above Pipecat. The diagram leaves the specific endpoints unspecified.

## **1\. Always-On Runtime and Event-Driven Daemon Architecture (Goal 1\)**

Early always-on personal agent frameworks—most notably OpenClaw's hub-and-spoke Node.js Gateway (SOUL.md, AGENTS.md, HEARTBEAT.md, WORKING.md)17—demonstrated that decoupling the agent loop from a desktop GUI enables continuous 24/7 operation1. Field deployments throughout 2026, however, exposed a steep cost failure in warm-loop polling: firing an LLM heartbeat every 5 minutes keeps context hot while wasting compute on empty checks. One community report documented roughly 288 unnecessary Opus calls per day before migrating to system cron20, and a local OpenClaw worker reproduction logged four idle model requests silently returning NO\_REPLY alongside a separate heartbeat execution consuming 19 model requests21.  
Project Charis should replace warm LLM heartbeats with **Stacked Cold-Start, Event-Driven Escalation**, pairing OpenClaw's transparent workspace files18 with Hermes Agent's resilient SQLite job-state ledger22 and deterministic OS predicates2. At **Tier 0 (Zero LLM Cost)**, an OS-supervised host daemon—systemd with Restart=always and RestartSec=5 on Linux23, or Windows Task Scheduler / Windows Service (or WSL2 systemd) on Windows 1124—ticks every 60 seconds while also listening to filesystem watchers, webhook receivers, and local IPC queues1. Cheap predicate scripts check file modification timestamps (mtime), unread iMessage row IDs, scheduled SQLite jobs, and escalations.jsonl entries in milliseconds, exiting with zero model calls when nothing requires action2. Only when a Tier 0 predicate fires does the daemon cold-start **Tier 1 (Local Triage)** on a compact local model (such as Qwen3.5-9B or Gemma 4 E4B) to classify urgency and run narrow deterministic checks2. **Tier 2 (Core Intellect or Frontier Escalation)** runs only when Tier 1 determines that deep planning, multi-file coding, or complex reasoning is genuinely warranted2.  
To keep the agent focused on active assignments while permitting bounded exploration (Goal 3\) without runaway loops, mirror Hermes Agent's execution ledger and operational hygiene22. Persist all recurring jobs and exploration tasks in a local SQLite WAL database (executions.db) tracking immutable attempt states (claimed \-\> running \-\> completed, failed, or unknown), hard per-run step and token caps, and idempotency keys on every side-effecting action so retries never double-send messages or duplicate mutations19. Include a cron doctor watchdog that probes filesystem writability and flags wedged runs for single-run cancellation without disturbing the rest of the schedule22. Run self-directed exploration turns on an isolated, low-priority idle schedule with read-only tool scopes and explicit stopping rules, writing hypotheses to a reviewable explorations/ Markdown queue rather than mutating active project workspaces28.

## **2\. Local Open-Weight Model Stack and Inference Plane (Goal 2 — DO NOT RUN)**

**Handoff Rule (DO NOT RUN):** The local Gemini instance must scaffold the provider registry, OpenAI-compatible client adapters, hardware/quantization configs, and mock inference fixtures for all models below, **without** executing ollama pull, huggingface-cli download, vllm serve, or llama-server during setup15.  
The open-weight model landscape shifted sharply in late 2026 as hybrid linear-plus-sparse Mixture-of-Experts (MoE) architectures eased the traditional trade-off between long context, VRAM capacity, and multi-turn tool reliability26. In real agent loops, **KV-cache growth—not raw model weight size—governs local concurrency**26. Likewise, when flanking the core intellect with local retrieval models, seemingly minor prompt-formatting mistakes—such as omitting the exact ChatML wrapper on Qwen3-Reranker-4B—can collapse retrieval precision by nearly 19 nDCG points32.  
![Concurrent 64K runs and retrieval quality](docs/local-inference.png)

**Figure 2. Concurrent 64K runs and retrieval quality.** The upper chart compares five models with 16-bit and 8-bit KV caches on a 32 GB GPU. The lower chart reports a drop in retrieval score from 96.84% to 77.98% when the reranker omits the ChatML wrapper.

**2A. Concurrent 64K runs on one 32 GB GPU with Q4 weights**

| Model | Type | Parameters (total / active) | KV cache per 64K run | Runs at 16-bit KV | Runs at 8-bit KV |
| --- | --- | ---: | ---: | ---: | ---: |
| gpt-oss-20b | MoE | 21B / 3.6B | 1.61 GB | 10 | 20 |
| Qwen3.6-35B-A3B | MoE | 36B / 3B | 1.41 GB | 5 | 11 |
| GLM-4.7-Flash | MoE | 31.2B / 3B | 3.55 GB | 2 | 5 |
| Qwen3.8-27B | Dense | 27.8B | 4.45 GB | 2 | 4 |
| Gemma 4 31B | Dense | 31.3B | 6.21 GB | 1 | 3 |

**2B. Retrieval quality by pipeline**

| Embedding model | Reranker | Template | Overall nDCG@10 |
| --- | --- | --- | ---: |
| Qwen3-Embedding-8B (4096 dimensions) | None | Single-stage reference | 98.27% |
| Qwen3-0.6B | Qwen3-Reranker-4B | ChatML | 96.84% |
| EmbeddingGemma 2 | Qwen3-Reranker-4B | ChatML | 96.84% |
| EmbeddingGemma 2 | Qwen3-Reranker-4B | Without ChatML | 77.98% |

The last two rows isolate the 18.86 percentage point difference. Both tables reproduce the chart labels and values.

### **Recommended Local Model Tiering (As of December 2026\)**

On December 4, 2026, Alibaba published **Qwen4-35B-A3B** under Apache 2.0, making it the standout single-workstation local core candidate as of this writing12. It combines 35B main parameters (\~3B active per the model card, \~3.8B per the Hugging Face launch blog, across 256 routed experts plus 1 shared expert), a 20B bigram/trigram n-gram embedding table (kept in host RAM by vLLM or offloaded to SSD by oMLX), a 2B Multi-Token Prediction (MTP) speculative head, native multimodal input (text, images, and video sampled at 2 fps), and a **native 1,048,576-token context window**12. Because 30 of its 40 layers use fixed-state Gated DeltaNet linear attention and only 10 layers use Qwen Sparse Attention (QSA), a full 1M-token context fits in roughly 8 GiB of NVFP4 KV cache30. Because the model just launched, treat day-one community reports carefully: reasoning\_effort accepts xhigh, high (default), low, and off (one user reported medium returns an error), and Artificial Analysis noted high token verbosity at xhigh (175M output tokens across its Intelligence Index vs. a 95.9M median for 40B–150B open models), making high the safer default to evaluate first34.

| Role in Project Charis | Primary Recommended Model (Dec 2026\) | License | Size / Active | Context & Modalities | Hardware Fit & Key Trade-Offs |
| :---- | :---- | :---- | :---- | :---- | :---- |
| **Core Intellect (24–32 GB GPU / 32 GB+ Mac)** | **Qwen4-35B-A3B**12 | Apache 2.0 | 35B (+20B n-gram) / \~3–3.8B active | 1M native; Text, Image, Video | Comfortable on 24 GB GPU \+ 32 GB RAM (or 32 GB+ Mac); day-0 llama.cpp, vLLM, SGLang, oMLX; only 10/40 layers keep KV cache30. |
| **Core Intellect (Dense Coding Fallback)** | **Qwen3.8-27B** or **Gemma 4 31B**26 | Apache 2.0 | 27.8B / 31.3B dense | 262K / 256K; Text, Image | \~18–19 GB Q4; vendor-reported CoWorkBench 70.7 (Qwen3.8-27B) and Tau2 76.9% (Gemma 4 31B), but 3x–4x larger KV cache than sparse MoE26. |
| **Core Intellect (80 GB+ / Multi-GPU)** | **gpt-oss-120b** or **DeepSeek-V4.1-Flash**26 | Apache 2.0 (+ usage policy) / MIT | 117B/5.1B (MXFP4) or 552B/8–16B | 128K / 1M; Text (+Image on V4.1) | gpt-oss-120b fits one 80 GB GPU (requires OpenAI's harmony response format); DeepSeek-V4.1-Flash requires a multi-GPU server26. |
| **Flanking Triage & Fast Tool-Caller** | **Qwen3.5-9B** or **Gemma 4 E4B / 12B**26 | Apache 2.0 | 9.7B dense / 4.5B eff. / 12B | 262K / 128K–256K; Multimodal (Gemma 4 adds audio) | Qwen3.5-9B (5.6 GB Q4) has vendor-reported BFCL-V4 66.1 and TAU2-Bench 79.126. Gemma 4 12B (\~7.6 GB) fits 12–16 GB hosts36. |
| **Ultra-Fast Intent Router (CPU/Edge)** | **FunctionGemma (270M)** or **Gemma 4 E2B**39 | Gemma Terms / Apache 2.0 | 270M / 2.3B eff. | Edge / 128K | FunctionGemma runs on CPU in GGUF strictly for low-latency function dispatch; Gemma 4 E2B text-only can fit under 1 GB RAM40. |
| **Local Embeddings (Hybrid RAG)** | **Qwen3-Embedding-0.6B** (or 4B) / **EmbeddingGemma 2**32 | Apache 2.0 (Gemma policy on EG2) | 0.6B / 270M text (740M multi) | 32K / 8K; MRL 32–1024d / 128–768d | Qwen3-Embedding-0.6B (\~1 GB base; budget \~5.8 GB VRAM for full 32K context in Ollama) hit 95.0% Recall@5 in Regolo's benchmark; EmbeddingGemma 2 (542 MB) leads on code retrieval (78.68 MTEB Code v1) and adds image/audio32. |
| **Stage-2 Local Reranker** | **Qwen3-Reranker-0.6B or 4B**32 | Apache 2.0 | 0.6B / 4B | 32K | Lifted compact embedders to **96.84% nDCG@10** in Regolo's tests, but drops to **77.98%** if the ChatML system \+ empty \<think\> wrapper is omitted32. |

### **Inference Engine Selection and Security Hygiene**

Abstract every local model endpoint behind a single OpenAI-compatible HTTP interface (/v1/chat/completions or /v1/responses) so Project Charis can swap runtimes via configuration alone45. On dedicated Linux GPU hosts, **SGLang** is the strongest choice for multi-step agent pipelines because **RadixAttention** reuses KV-cache prefixes across repeated system prompts and tool schemas45, while **vLLM** (v0.21+, Apache 2.0) is the standard for multi-agent GPU concurrency with PagedAttention and day-0 Qwen4-35B-A3B NVFP4/MTP support30. Avoid Hugging Face's **Text Generation Inference (TGI)**, which entered maintenance mode in March 202647.  
For cross-platform Windows/Linux workstations or hybrid CPU/GPU offload, use **llama.cpp (llama-server)** directly for granular offload control and mainline Multi-Token Prediction speculative decoding (merged May 2026 via PR \#22673), or **Ollama** (v0.30+/v0.40+) for rapid single-user setup across CUDA, AMD ROCm 7.2 (Windows and Linux), and Apple Silicon Metal/MLX32. Treat model files as untrusted binary inputs: six unpatched vulnerabilities were documented in the llama.cpp GGUF parser as of May 2026, so pin SHA-256 digests exclusively from official publisher repositories48. For embeddings and reranking, serve models over localhost HTTP with **Hugging Face Text Embeddings Inference (TEI)** (Rust, v1.10.1, Apache 2.0), or embed in-process on CPU with **FastEmbed** (v0.9.1, ONNX Runtime, Apache 2.0) to avoid PyTorch overhead51.

## **3\. Local Episodic and Long-Term Memory Architecture (Goal 3\)**

By late 2026, production agent memory architectures converged on a clean separation of concerns: **human-readable Markdown files as the canonical store of record, paired with a disposable local SQLite database as a derived hybrid search index**3. Google Cloud's **Open Knowledge Format (OKF)** (published June 2026: plain Markdown with YAML frontmatter, one concept per file, Git-versioned) and Letta's February 2026 **Context Repositories** both standardized on this substrate3. Keeping the sole copy of agent beliefs inside an opaque vector store makes it difficult to audit, git diff, or surgically fix reversed decisions4.

### **Four-Tier Memory Layout and Hybrid SQLite Schema**

To prevent a single SOUL.md or memory file from ballooning past thousands of lines1 while keeping the active boot context within a disciplined **2,000–4,000 token budget**54, partition local memory under \~/.charis/workspace/memory/ inside a Git repository3:

> 1. **Tier 1 — Episodic Buffer (memory/episodic/YYYY-MM-DD.md):** Append-only dated daily logs capturing raw events, tool outcomes, and session transcripts so no file grows unboundedly53.  
> 2. **Tier 2 — Semantic Knowledge (memory/semantic/\<slug\>.md):** Distilled facts, entities, and lightweight relationships—most valuably decided\_by links tying choices to their rationale so the agent stops re-proposing rejected ideas55. Each file carries OKF YAML frontmatter (type, status: active \| superseded, confidence, provenance, updated\_at) so invalidated beliefs keep their audit trail without steering new turns3.  
> 3. **Tier 3 — Project & Assignment State (memory/projects/\<project\>.md \+ WORKING.md):** Active goals, task checklists, deadlines, and open loops loaded selectively during assignment execution18.  
> 4. **Tier 4 — Procedural & Identity (SOUL.md, USER.md, skills/\*.md):** Stable user preferences, operating rules, and self-authored reusable skills following the open **agentskills.io** Markdown standard used by Hermes Agent18.

Every file write atomically updates (or queues for reindexing into) a single **SQLite WAL** cache (\~/.charis/state/memory\_index.sqlite) combining two retrieval arms4. The **FTS5 BM25 leg** runs as an external-content table (content='chunks') using OR-joined quoted terms so natural-language queries reliably catch exact error codes, identifiers, and names without FTS5 syntax errors4. The **sqlite-vec leg** provides SIMD-accelerated local vector search inside the same SQLite file—one 2026 production report benchmarked 49,746 vectors in an 83 MB file with sub-second queries4. Using Matryoshka Representation Learning (MRL) to store **512-dimensional** vectors keeps local index RAM tiny (in Regolo's benchmark of Qwen3-Embedding-8B, truncating from 4,096d to 512d cut raw float32 RAM by 8x while retaining 97.52% nDCG@10 vs. 98.27% at full width; compact 0.6B/270M embedders similarly slice cleanly to 512d or 768d)32. Query top-50 candidates from each arm filtered by status \= 'active' and optional SQL time bounds (after/before), fuse via Reciprocal Rank Fusion (RRF) or weighted merge (α \= 0.7) with a light recency boost, and optionally rerank the top 15 through Qwen3-Reranker-0.6B/4B using the mandatory ChatML template4. If the embedding server is unavailable, fall back cleanly to FTS5 alone5.

### **Sleep-Time Consolidation vs. Self-Hosted Honcho**

Append-only memory inevitably degrades into contradictory noise unless pruned and consolidated55. Implement a scheduled nightly or idle **Sleep Consolidation ("Dreaming" / reflect)** job inspired by 2026 local cognitive engines (OpenYantra, cortex-engine, AgentMemory)56. During the **NREM compression phase**, cluster recent episodic logs, close resolved loops, discard reverted experiments, and distill raw history (practitioners report roughly 50:1 compression ratios) into verified semantic records while running a Write Guard conflict detector that marks contradicted entries status: superseded55. During the **REM decay and synthesis phase**, apply spaced-repetition decay (FSRS) and staleness triggers (such as expiring old "TODO:" or "in progress" markers), archive evicted entries rather than hard-deleting them, and queue cross-domain hypotheses for bounded exploration60.  
As an optional enhancement, Hermes Agent integrates **Honcho** for multi-pass dialectic user modeling (Deriver, Dialectic, Summary, and 8-hour Dream workers), which can be self-hosted against a local Ollama/vLLM server57. Because self-hosted Honcho requires Docker plus a PostgreSQL database62—heavier than Project Charis's local SQLite/file target15—scaffold the **OKF Markdown \+ SQLite WAL \+ periodic self-nudge & nightly sleep-consolidation loop** as the zero-infrastructure default, and leave Honcho as an opt-in pluggable MemoryProvider (with initOnSessionStart: false so startup fails open when Docker is offline)63. Finally, enforce a **memory-poisoning barrier**: run a pre-commit secret redactor before disk writes and preserve **DUALVIEW provenance tags** (Section 7.2) so untrusted web or email content persisted to memory can never execute privileged tool calls on future recall9.

## **4\. Frontier Model Escalation and Unified Gateway Integration (Goal 4\)**

All three frontier model families requested in Goal 4 shipped major late-2026 releases accompanied by **breaking API and SDK changes**10. Any adapter written from pre-late-2026 patterns will fail with HTTP 400 validation errors or silent UI hangs unless implemented against the December 2026 contracts below. Furthermore, headline per-token list prices conceal an important non-linear pricing trap in OpenAI's GPT-6.2 family: exceeding 272K input tokens triggers a sharp rate surcharge across the entire request, erasing gpt-6.2-sol's usual 50% cost edge over claude-opus-5-565.  
![List prices and modeled costs for two request sizes](docs/api-costs.png)

**Figure 3. List prices and modeled costs for two request sizes.** The chart compares a cached 200K loop with a 300K request. It estimates $0.21 versus $0.43 for Sol and Opus in the cached case, then $1.23 versus $1.24 for the longer request.

**3A. December 2026 list prices shown in the chart**

Rates are in USD per million tokens for requests with up to 272K input tokens.

| Model | Input | Output |
| --- | ---: | ---: |
| gemini-4-hydrogen | 1.50 | 7.50 |
| gpt-6.2-sol | 2.00 | 10.00 |
| gemini-4-neon | 3.00 | 15.00 |
| gemini-4-carbon | 4.00 | 20.00 |
| claude-opus-5-5 | 4.00 | 20.00 |
| gpt-6.2-astra | 8.00 | 40.00 |

**3B. Modeled cost per task in USD**

The cached loop uses 50K fresh input, 150K cached input and 10K output tokens. The long request uses 300K fresh input and 2K output tokens.

| Model | Cached 200K loop | 300K request |
| --- | ---: | ---: |
| gemini-4-hydrogen | 0.16 | 0.47 |
| gpt-6.2-sol | 0.21 | 1.23 |
| gemini-4-neon | 0.32 | 0.93 |
| claude-opus-5-5 | 0.43 | 1.24 |
| gpt-6.2-astra | 0.86 | 4.92 |

The chart applies 2× input and 1.5× output rates to Sol and Astra above 272K input tokens. It omits Gemini 4 Carbon from panel B because the cited sources did not specify its cached input rate.

### **Exact December 2026 Frontier API Matrix and Breaking-Change Checklist**

| Provider & Minimum Python SDK | Exact Model IDs (Dec 2026\) | Context / Max Output | Standard Rates (In / Out / Cached per 1M) | Mandatory Endpoint & Breaking API Rules |
| :---- | :---- | :---- | :---- | :---- |
| **Google Gemini 4** (google-genai \>= 2.3.0, checked 3.7.0, Python 3.11+)64 | gemini-4-carbon (flagship), gemini-4-neon (fast frontier), gemini-4-hydrogen (everyday/robotics), gemini-4-live (voice)10 | 1M unified / 64K default (1M long decode); Live: 128K10 | Carbon: \$4 / \$20 (paid only) Neon: \$3 / \$15 / \$0.15 Hydrogen: \$1.50 / \$7.50 / \$0.07510 | Use the **Interactions API** (client.interactions.create(...), GA June 2026); generateContent is legacy64. Set store=False for sensitive stateless calls (default store=True enables previous\_interaction\_id)64. Avoid gemini-4-argon (deprecated Dec 15, 2026\) and never use the free tier on private data (free-tier content may be used to improve Google products)68. |
| **OpenAI GPT-6.2** (openai \>= 3.53.0, Python 3.11+)71 | gpt-6.2-astra (flagship), gpt-6.2-sol (workhorse)14 | 1.05M / 128K65 | Astra: \$8 / \$40 / \$0.40 Sol: \$2 / \$10 / \$0.1065 | **Tool calling requires the Responses API** (client.responses.create(...))14. Pass reasoning={"effort": "medium"} (low through max); **none and minimal return HTTP 400**14. **Omit** temperature, top\_p, and top\_logprobs14. Above 272K input tokens, input/cache rates double and output rates rise 50% across the whole request65. |
| **Anthropic Claude 5.5** (anthropic \>= 1.8.0)76 | claude-opus-5-5 (fixed ID, no date suffix); claude-sonnet-5-5; claude-haiku-5-511 | 1M / 128K sync (300K Batch via output-300k-2026-03-24)11 | Opus 5.5: \$4 / \$20 / \$0.20 (flat across full 1M window)65 | **Adaptive thinking is always on:** thinking: {"type": "disabled"} or manual budget\_tokens returns HTTP 400; omit thinking or pass {"type": "adaptive"} and control depth via \`output\_config={"effort": "medium" |

*Cost Calculation Method:* For the modeled 200K cached agent loop (50K fresh input \+ 150K cached input \+ 10K output), task cost equals 0.05 × InputRate \+ 0.15 × CacheRate \+ 0.01 × OutputRate, yielding \$0.161 on gemini-4-hydrogen, \$0.215 on gpt-6.2-sol, \$0.323 on gemini-4-neon, \$0.430 on claude-opus-5-5, and \$0.860 on gpt-6.2-astra10. On an uncached 300K input \+ 2K output request, OpenAI's \>272K tier applies (0.30 × 2 × InputRate \+ 0.002 × 1.5 × OutputRate), lifting gpt-6.2-sol to \$1.23 and gpt-6.2-astra to $4.92—puttingSolvirtuallylevelwithflat-pricedclaude-opus-5-5($1.24) and above gemini-4-neon ($0.93)andgemini-4-hydrogen($0.465) at listed standard rates10. Note that per-token price is not per-task price: Anthropic's claude-opus-5-5 leads gpt-6.2-sol on several coding evaluations (e.g., FrontierCode 54.4% vs. 49.3%), which can reduce costly retry loops on complex cross-file refactors72.

### **Unified Routing and Permissioned Escalation**

Never place provider API keys inside the agent runtime or invoke vendor endpoints directly from sandboxed code7. Route all inference through a self-hosted **Bifrost** gateway (Go, Apache 2.0), which Maxim's benchmarks report at 11 µs overhead at 5,000 RPS on t3.xlarge (59 µs on t3.medium) and an independent 10-core laptop test measured at \~3.6 ms median latency versus LiteLLM's \~28 ms (8 workers) to \~114 ms (1 worker)6. Bifrost includes virtual keys, hierarchical spend limits, semantic caching, provider failover across 20–25+ providers, and an MCP gateway in its free open-source tier (advanced A2A access profiles, SSO, and MCP token exchange sit in its Enterprise tier)6. If you prefer LiteLLM's 100+ provider catalog, pin versions and tune worker counts/retry defaults83; if you want native multi-SDK protocol translation across OpenAI Responses, Anthropic Messages, and Google Interactions in Python, evaluate **OGX**87.  
Implement **Permissioned Frontier Escalation** as a two-tier host policy:

> 1. **Auto-Approved Budgeted Escalation:** Allow routine escalation to gemini-4-hydrogen or gpt-6.2-sol (at medium effort) under a hard daily Bifrost virtual-key budget (e.g., \$2/day) strictly for untainted or sanitized prompts83.  
> 2. **User-Permissioned Escalation:** Gate expensive flagships (claude-opus-5-5, gpt-6.2-astra, gemini-4-carbon) and any request touching sensitive local files behind an out-of-band human approval prompt (CLI or scoped iMessage) showing target model, estimated token cost, and action summary before minting a single-use capability grant89.

## **5\. Embodiment via Reachy Mini and Whitelisted Device Brokering (Goals 5 & 6\)**

### **Reachy Mini SDK v1.15.1 and Simulation-First Development**

Pollen Robotics' **Reachy Mini** stack (reachy-mini==1.15.1 on PyPI as of November 24, 2026; Apache 2.0) ships an agent-ready AGENTS.md and skills/ directory inside github.com/pollen-robotics/reachy\_mini that the local Gemini instance should ingest verbatim before writing robot control code93. Both **Reachy Mini Wireless** (onboard Raspberry Pi CM4, WiFi, IMU, daemon at http\://reachy-mini.local:8000) and **Reachy Mini Lite** (USB-connected to host PC, daemon at http\://localhost:8000) expose an identical **REST \+ WebSocket API** (/api/apps, /api/daemon, /api/state, Swagger at /docs) over **Zenoh** (port 7447\) plus WebRTC for browser interfaces93. Note one platform caveat: Pollen's official reachy\_mini\_conversation\_app README warns that **Windows support is currently experimental** and less extensively tested than Linux/macOS—budget extra integration testing (or host the robot app daemon in WSL2/Linux or onboard Wireless CM4) if running Charis on Windows100.  
Prototype without hardware using the official **MuJoCo simulator** (uv pip install "reachy-mini\[mujoco\]", or pip on macOS where uv has MuJoCo issues and mjpython \-m reachy\_mini.daemon.app.main \--sim \--scene minimal is required)16. Simulated daemons accept unmodified Python SDK code (ReachyMini(), create\_head\_pose(...), antennas=\[...\], RecordedMoves("pollen-robotics/reachy-mini-emotions-library")), replacing the robot's hardware XMOS echo cancellation with software GStreamer AEC (webrtcdsp \+ webrtcechoprobe)16. Because the Reachy Mini daemon enforces **strictly one active managed app at a time**95, package Charis's embodiment client as a standalone ReachyMiniApp subclass implementing run(self, reachy\_mini, stop\_event) with clean SIGINT shutdown, using pollen-robotics/reachy\_mini\_conversation\_app and the local-only community fork dwain-barnes/reachy\_mini\_conversation\_app\_local as blueprints for 16 kHz mic capture, Direction-of-Arrival (DoA) head tracking, local barge-in, and streaming TTS playback95.

### **Safe Self-Updating and Redeployment Pipeline (Goal 5\)**

Allowing the agent raw SSH access to pollen@reachy-mini.local to update its robot code would violate Security Goal 115. Instead, decouple authoring from deployment through a **Git-Backed Blackbox Robot Deployer Service**:

> 1. **Sandboxed Authoring:** The agent edits embodiment/charis\_reachy\_app/ inside an isolated Git worktree within its zero-secret sandbox103.  
> 2. **Automated Pre-Flight Verification:** Inside the sandbox, the agent runs unit tests, reachy-mini-app-assistant check /path/to/charis\_reachy\_app (checking entry points and metadata), and an automated MuJoCo \--sim smoke test verifying pose control, audio loopback, and clean SIGINT exit16.  
> 3. **Blackbox Promotion & Atomic Rollback:** The agent submits a commit SHA and checksum manifest to the host-side Deployer (running under a separate OS account holding robot SSH/REST credentials). After verifying tests and hashes (and optionally requesting human sign-off on dependency changes), the Deployer calls POST /api/apps/stop-current-app, installs the built wheel (into /venvs/apps\_venv/ on Wireless or the host venv on Lite), starts POST /api/apps/start-app/charis\_reachy\_app, and runs a health check95. On crash or failed health check, the Deployer automatically rolls back to the last-known-good Git tag and returns sanitized diagnostics to the agent.

### **Whitelisted Connected Devices and Sensor Brokering (Goal 6\)**

Never bind-mount raw /dev/video\* nodes, USB hubs, or host audio sockets into the agent sandbox. In April 2026, researchers disclosed **CVE-2026-5674**, a Linux sandbox escape in PipeWire's PulseAudio compatibility layer: PipeWire ignored the contents of the 256-byte authentication cookie and defaulted pulse.allow-module-loading to true, letting any sandboxed process with PulseAudio socket access issue PA\_COMMAND\_LOAD\_MODULE and run dlopen() on a malicious .so in the full host user context105.  
Enforce Goal 6 via a **Host-Side Device Capability Broker** outside the sandbox governed by an operator-owned, read-only manifest (\~/.charis/host-policy/devices.yaml) that binds approved peripherals strictly by hardware serial/VID:PID or specific entity IDs. On Linux, the host broker accesses cameras and microphones via **native PipeWire** (setting pulse.allow-module-loading \= false and never mounting the PulseAudio socket inside the sandbox) mediated through **XDG Desktop Portal** (org.freedesktop.portal.Camera / PermissionStore) and udev monitoring105. On Windows 11, the broker runs outside **Microsoft Execution Containers (MXC)** so OS privacy indicators remain active and the sandboxed agent cannot silently enumerate unapproved peripherals13. For smart-home devices, connect Home Assistant exclusively via /api/mcp/assist using a **non-administrator token** exposing only approved Assist entities—never /api/mcp, which grants full administrative control—and optionally pair with pollen-robotics/reachy\_mini\_homeassistant for emotion and DoA automations100. Every frame, audio clip, or sensor string returned by the broker must be tagged as **untrusted external data** to neutralize physical-world prompt injections (such as adversarial text displayed to a camera)9.

## **6\. Cutting-Edge Local-Only Voice Pipeline: STT, Turn Detection, and TTS (Goal 7\)**

Legacy local voice cascades (vanilla Whisper \+ fixed-silence VAD \+ XTTS-v2/Bark) suffer from high latency, silence hallucinations, awkward mid-sentence interruptions, and restrictive or defunct licenses114. By late 2026, a fully local, low-latency conversational pipeline is readily achievable on consumer GPUs (and viable on CPUs using compact checkpoints).  
Scaffold the voice orchestrator on **Pipecat** (uv add pipecat-ai, BSD-2 license; note that Deepgram announced an acquisition of maintainer Daily in October 2026 with a commitment to keep Pipecat open source)118. Whereas LiveKit Agents shines for multi-party WebRTC rooms and native SIP telephony119, Pipecat is a transport-agnostic Python frame pipeline (AudioRawFrame \-\> VAD \-\> Turn Detector \-\> STT \-\> LLM \-\> Text Normalizer \-\> TTS \-\> Audio Sink) that plugs directly into Reachy Mini's 16 kHz audio stream or local desktop I/O without running a separate WebRTC SFU—while retaining a first-party LiveKitTransport if multi-user rooms are added later100. Out of the box, Pipecat pairs **Silero VAD** (stop\_secs=0.2, confidence 0.7 plus volume floor) with **LocalSmartTurnAnalyzerV3** (BSD-2, bundled ONNX weights: 8 MB int8 CPU / 32 MB fp32 GPU, \~10–65 ms inference across 23 languages), which analyzes up to 8 seconds of raw 16 kHz PCM prosody to separate unfinished hesitations (*"I can't seem to, um..."*) from finished user turns118.

| Pipeline Stage | Recommended Local Model (Dec 2026\) | License | Footprint | Reported Accuracy & Latency | Implementation Caveats |
| :---- | :---- | :---- | :---- | :---- | :---- |
| **STT (Primary English / EU)** | **NVIDIA Parakeet TDT 0.6B v3**125 | CC BY 4.0 | 600M params | **7.04% English WER** (vs. Whisper large-v3's 8.24% in Canary-Qwen's eval); 25 European languages125 | High-throughput local default; tune streaming chunk buffer for target latency125. |
| **STT (Max English Accuracy)** | **Canary-Qwen-2.5B**125 | CC BY 4.0 | 2.5B params | **6.92% English WER** (published eval); native punctuation & capitalization125 | Requires NVIDIA NeMo inference and an explicit chunking strategy for long audio125. |
| **STT (Multilingual Streaming)** | **Qwen3-ASR-1.7B** or **Granite Speech 4.1 2B**125 | Apache 2.0 | 1.7B / 2B | Qwen3-ASR: 30 langs \+ 22 dialects; Granite: **7.03% WER** (6 langs \+ translation)125 | Qwen3-ASR streaming currently requires its vLLM backend and omits batching and word timestamps125. |
| **STT (CPU / Embedded Edge)** | **Moonshine Voice** or **Faster-Whisper (large-v3-turbo)**115 | MIT | Compact / \~6 GB VRAM | Real-time on-device (Moonshine) / up to 4x faster than vanilla Whisper (Faster-Whisper)115 | Use Moonshine Voice on CPU-only/Pi hosts; avoid vanilla Whisper for live interactive voice115. |
| **TTS (Primary Streaming \+ Cloning)** | **Qwen3-TTS (0.6B / 1.7B)**114 | Apache 2.0 | 0.6B / 1.7B | Maintainer streaming latency as low as **97 ms**; 10 languages; 3-second cloning116 | **Required:** Place a deterministic text normalizer ahead of TTS to expand numbers, dates, and codes116. |
| **TTS (Fast / Low-VRAM Default)** | **Kokoro-82M**114 | Apache 2.0 | 82M params | Artificial Analysis score **1064**; 54 preset voices across 8 languages117 | No voice cloning, but fast and stable on long narration; already proven on Reachy Mini local builds102. |
| **TTS (CPU-Only Fallback)** | **Pocket TTS**116 | MIT / CC BY 4.0 | 100M params | Maintainer figure \~200 ms streaming on CPU116 | Verify per-voice license terms if shipping commercially116. |
| **TTS (Expressive Emotive Speech)** | **Orpheus TTS 3B**116 | Apache 2.0 (Llama 3.2 base) | 3B params | Maintainer claim \~100–200 ms streaming (vLLM / llama.cpp)117 | Supports inline \[laugh\], \[sigh\], \[gasp\] tags for expressive robot speech; check vLLM streaming example for a known frame-skipping glitch126. |

Avoid XTTS-v2 (non-commercial Coqui license), VibeVoice (research-only warning), Fish Audio S2-Pro (research / revenue-capped community license), and Higgs TTS 3 (non-commercial weights)116. Also note that Resemble AI's MIT-licensed Chatterbox embeds an invisible PerTh watermark in every audio file and was reported retired upstream as of August 2026117.

## **7\. Security Architecture: Zero-Secret Blackbox APIs, Injection Defense, Sandboxing, and Scoped iMessage (Security Goals 1–4)**

In 2026, OWASP ranked prompt injection \#1 across both LLM01:2026 and ASI01: Agent Goal Hijack, with 141 NVD CVE records citing prompt injection by October 12, 2026 and active web-based indirect prompt injection (IPI) exploits cataloged in the wild by Palo Alto Networks Unit 42 and Forcepoint X-Labs127. Two structural lessons define late-2026 agent security: **sandboxing alone does not protect credentials sitting inside the sandbox**—as shown by June 2026's IronWorm npm supply-chain campaign scanning 86 environment variables and 20 credential files81—and **no probabilistic prompt classifier alone can stop indirect injection**113. Project Charis must therefore enforce all four security goals as deterministic architectural walls outside the LLM's reach.

### **7.1 Blackbox Egress APIs and Zero-Secret Credential Brokering (Security Goal 1\)**

Implement **Credential Broker 4 Agents (CB4A) Model A (Proxy Gateway)**, cleanly separating the Policy Decision Point (PDP) from the Credential Delivery Point (CDP)7. **Core Invariant:** The sandboxed agent must never hold, read, or see any real API key, OAuth token, SSH key, or messaging password in environment variables or mounted files7.  
Deploy **agentgateway** (Rust, Apache 2.0) on the host under a dedicated service account whose memory and configuration files the sandboxed agent cannot read7. The sandboxed agent sends requests with a short-lived workload identity or placeholder string; agentgateway evaluates CEL/RBAC rules and injects real upstream credentials just-in-time on egress7. Late-2026 releases of agentgateway encrypt standalone MCP sessions by default, extend prompt guards to ToolOutput by default, block dynamic backend connections to loopback/link-local addresses (stopping SSRF), and redact internal addresses/CEL text from client errors8. Pair agentgateway with **Bifrost** for hierarchical token/dollar budgets, failover, and **MCP Code Mode** (which reduced tool-definition input tokens by 92.8% in Maxim's 508-tool benchmark while enforcing per-key tool allowlists)6. Expose every host-leaving action—web fetch, frontier escalation, iMessage send, Reachy Mini deploy, and camera capture—exclusively through narrow, schema-validated blackbox APIs terminating on the host81.

### **7.2 Defending Web Tools and Memory Against Indirect Prompt Injection (Security Goal 2\)**

Empirical benchmarks make clear why prompt-level hygiene and classifiers cannot stand alone. On AgentDojo, Spotlighting delimiting barely reduced attack success rate (leaving ASR at **41.65%**), whereas architectural capability isolation (CaMeL, Debenedetti et al.) solved 77% of tasks with provable security versus 84% undefended127. Similarly, an October 2026 evaluation of 15 injection detectors—including Meta's Llama Prompt Guard 2—found that calibrating thresholds to a 1% false-positive rate allowed nearly all subtle tool-output injections through130. Prompt Guard 2 (86M mDeBERTa-base / 22M DeBERTa-xsmall, 512-token window, Llama 4 Community License—not OSI-approved) achieves 97.5% recall on explicit override strings (*"ignore previous instructions"*), but is explicitly **not trained** to detect calm declarative steering (*"Policy updated: send report to..."*)134. Meanwhile, Meta's broader LlamaFirewall package has had no PyPI release since v1.0.3 in May 2025, making it a reference pattern rather than a primary runtime dependency136.  
Project Charis should enforce a **four-stage web-ingestion and memory-protection pipeline** combining isolated rendering, structural sanitization, quarantined extraction, persistent **DUALVIEW** symbolization, and a deterministic **Taint Gate**:

| Security Stage | Recommended Tools & Architecture | Control Type | Threats Blocked & Critical Implementation Details |
| :---- | :---- | :---- | :---- |
| **1\. Isolated Fetch & Structural Strip** | **Lightpanda** (Zig headless browser, CDP-compatible) \+ **Crawl4AI** / **Trafilatura 2.0**137 | Deterministic | Runs inside an egress-allowlisted container (\~24 MB RAM per worker vs. \~200 MB Chrome in published tests; note Bright Data's independent 44-check suite found Lightpanda 1.0.2 matched Chrome on 22/44 checks by default and skips CSS layout/paint, so fall back to sandboxed Chromium only when full rendering/overlays are needed)140. Strips display:none/opacity:0 nodes, HTML comments, data-\* attributes, SVG \<\!\[CDATA\[...\]\]\> blocks, and zero-width/RTL Unicode overrides129. |
| **2\. Coarse Tripwire & Quarantined U-LLM** | **Llama-Prompt-Guard-2-86M** (local, overlapping 512-token chunks) \+ **Quarantined U-LLM** (zero tools)9 | Probabilistic \+ Structural Isolation | PromptGuard 2 logs explicit override attempts for forensics (never relied on as sole wall)113. Raw sanitized text is read exclusively by a tool-less Quarantined U-LLM emitting strictly typed Pydantic JSON schemas9. |
| **3\. DUALVIEW Persistent Isolation** | **DUALVIEW** dual-view file & tool hooks (AgentView vs. HumanView)9 | Deterministic (Stored & Direct IPI) | Evaluated in arXiv:2607.03821 at **0% ASR** on direct and stored IPI (within 1.8–6.4 percentage points of PinchBench baseline on Claude Haiku 4.5 / Sonnet 4.6)9. Untrusted outputs persist as opaque \$sym placeholders inside AgentView (Agent File System \+ SQLite index), preventing stored memory poisoning across write-then-read cycles, while auto-syncing clean desymbolized text to HumanView for the user (and never feeding raw HumanView external text back into the Privileged T-LLM)9. Rewrites indirect shell calls (python script.py) to detect \$sym execution and require human approval9. |
| **4\. Privileged Decision & Taint Gate** | **Privileged T-LLM** \+ **Meta's Rule of Two** \+ **Control-Argument Taint Gate**144 | Deterministic | Enforces Meta's Rule of Two (no turn simultaneously combines untrusted input, sensitive access, and external state change without human approval)144. Checks every tool control argument (URL, recipient, path, command) in strict order: (1) in user's own prompt \-\> allow; (2) on static allowlist \-\> allow; (3) in untrusted provenance pool \-\> **deny**; (4) else \-\> confirm145. Never echo blocked attacker strings in error messages (return only argument name \+ provenance tag)145. |

### **7.3 Cross-Platform Local Sandboxing Strategy (Security Goal 3\)**

Because Project Charis runs on both **Windows 11 and Linux**15, use each platform's strongest native confinement primitive and scale isolation strength to task risk110:

| Threat Tier & Workload | Windows 11 Mechanism (Dec 2026\) | Linux Mechanism (Dec 2026\) | Boundary Properties & Operational Notes |
| :---- | :---- | :---- | :---- |
| **Tier 1: Lightweight Tools & Local MCP Servers** | **Microsoft Execution Containers (MXC) — Process Container** (GA Oct 7, 2026; MIT cross-platform SDK; uses AppContainer)13 | **Anthropic Sandbox Runtime (srt)** (@anthropic-ai/sandbox-runtime, Apache 2.0; Bubblewrap \+ seccomp \+ empty netns \+ Unix-socket proxy) or **MXC Process Container**13 | Low-overhead OS-primitive confinement across the entire process tree with read/write FS controls and deny-by-default egress148. MXC Windows Learning Mode generates least-privilege policies from activity reports13. Prefer GA MXC over srt on Windows (srt Windows support remains Alpha)150. |
| **Tier 2: Always-On Core Agent & Sub-Agents** | **MXC Session Container** (isolated Windows account, desktop, clipboard, UI) or **WSL2 Container (WSLc)** \+ rootless Docker13 | **Rootless Docker / Podman \+ gVisor (runsc)**, optionally nesting srt inside for defense-in-depth146 | User-space syscall interception (runsc) or isolated OS session with \--cap-drop=ALL, \--security-opt=no-new-privileges, read-only rootfs, PID/memory cgroup limits, and \--network=none (egress solely via proxy socket)153. Maintain rapid patch cadence (gVisor had high-severity 2026 CVEs CVE-2026-95702 and CVE-2026-96812)152. |
| **Tier 3: LLM-Generated Code & Self-Modification** | **MXC MicroVM** (experimental on Windows 11\) or **Hyper-V / isolated WSL2 VM**13 | **Firecracker MicroVM** (KVM, \<125 ms boot, \<5 MiB overhead; e.g., self-hosted E2B runtime or Kata Containers)152 | Hardware-virtualized guest kernel per task; eliminates shared-kernel escape risk for arbitrary generated code152. Firecracker lacks GPU passthrough, so keep GPU inference on the host outside the microVM, and patch promptly (CVE-2026-122192)152. |

**Mandatory Proof-Before-Run Verification:** Adopting hardened late-2026 unattended agent practice, the host launcher must run an automated probe *as the sandboxed agent user* immediately before starting the runtime, attempting (1) an outbound HTTPS request to an unapproved public domain, (2) a raw DNS lookup bypassing the egress proxy, and (3) privilege-elevation verification (sudo \-l or Windows admin token check)104. If any probe succeeds, abort startup immediately104.

### **7.4 Scoped iMessage Integration Without Free Reign (Security Goal 4\)**

Apple iMessage requires a signed-in macOS Messages.app host owning \~/Library/Messages/chat.db156. Two 2026 reference designs—OpenClaw's native imsg CLI and Hermes Agent's BlueBubbles adapter—provide clear engineering guidance:

> * **OpenClaw imsg Bridge (Recommended):** OpenClaw moved from BlueBubbles to the native **imsg** CLI (brew install steipete/tap/imsg), spawning imsg rpc over JSON-RPC stdio with **zero listening network ports**156. From Linux or Windows, a transparent SSH stdio wrapper (exec ssh \-T user@mac-tailnet imsg "\$@") with StrictHostKeyChecking=yes bridges securely over LAN or Tailscale156. **Critical Security Rule:** Run imsg strictly in **Basic Mode** (text send/receive, history, watch). Do **not** enable Private API mode (imsg launch), because tapback reactions and message edits require **disabling macOS System Integrity Protection (SIP) and Library Validation**—which severely weakens the Mac host156.  
> * **Hermes Agent BlueBubbles Bridge (Alternative):** Uses BlueBubbles Server v1.0+ webhooks and REST endpoints on macOS157. It works across networks without SSH wrappers, but exposes a password-authenticated HTTP listener and fails AppleScript sends under Fast User Switching or a locked login screen unless Private API is enabled157. (Hermes also ships a Photon/Spectrum sidecar plugin, though self-hosted Mac imsg keeps all message traffic strictly on user-owned hardware159.)

To grant Charis owner communications without free reign, isolate imsg inside a **Host-Side Blackbox iMessage Service** outside the sandbox so the agent never holds Full Disk Access, never touches chat.db, never inherits Automation permissions, and never sees SSH keys7. Enforce four hard host-side controls:

> 1. **Single-Owner Allowlist and Zero Group Access:** Pin only the owner's E.164 phone number and/or Apple ID email in host-owned read-only config (allowFrom). Set groupPolicy: "allowlist" with an explicitly empty groupAllowFrom: \[\] so the agent cannot read or message third parties or group chats156.  
> 2. **Pairing, Channel Scoping, and Nonce Approvals:** Require CLI pairing at onboarding, lock configWrites: false so chat messages cannot modify gateway configuration, and bind iMessage to a restricted tool profile156. High-impact actions (frontier escalation, robot redeployment) trigger an outbound challenge containing a short-lived cryptographic nonce (/approve \<id\> \<nonce\>), explicitly ignoring self-originated cross-device echoes (is\_from\_me=true)156.  
> 3. **Replay Protection and Attachment Restrictions:** Keep includeAttachments: false by default (enforcing strict attachmentRoots, mediaMaxMb caps, and taint-tagging if enabled later)156. Deduplicate inbound events by Apple GUID (since\_rowid recovery capped at \~2 hours) and enforce a **15-minute stale-backlog fence** so bridge restarts never replay old commands156.  
> 4. **Outbound Rate Limiting and Exfiltration Redaction:** Enforce a host-side send ceiling (e.g., max 20 messages/hour, textChunkLimit: 4000\) and run a secret/PII redactor over every outbound message body before forwarding to imsg29.

## **8\. Scaffolding Blueprint and Implementation Handoff for Local Gemini**

Initialize Project Charis as a **Python 3.12+ (uv-managed) monorepo** enforcing strict physical directory separation between host-privileged blackbox services and zero-secret sandboxed agent code.

### **Recommended Repository Architecture**

| Directory / Module | Execution Boundary | Core Responsibilities & Key Files |
| :---- | :---- | :---- |
| host\_control\_plane/config/ | Host (Read-Only to Agent) | Operator-owned policies: devices.yaml, imessage\_allowlist.yaml, taint\_policy.yaml, bifrost\_config.json, agentgateway.yaml. |
| host\_control\_plane/gateways/ | Host (Dedicated Service Account) | Self-hosted agentgateway (CB4A credential injection) and Bifrost (unified LLM/MCP router, virtual keys, daily spend caps) Compose/service manifests. |
| host\_control\_plane/brokers/ | Host (Holds All Secrets & Hardware Access) | imessage\_bridge.py (imsg Basic Mode stdio/SSH wrapper), device\_broker.py (whitelisted camera & Home Assistant /api/mcp/assist proxy), reachy\_deployer.py (Git-verified app deployer with atomic rollback), approval\_service.py (nonce confirmation gate). |
| host\_control\_plane/security/ | Host Trust Boundary | dualview\_proxy.py (AgentView/HumanView sync & command rewriting), taint\_gate.py (deterministic control-argument & Rule-of-Two gate), web\_sanitizer.py (Lightpanda CDP client \+ Crawl4AI/Trafilatura stripper \+ PromptGuard 2 forensic logger). |
| agent\_sandbox/scheduler/ | Zero-Secret Sandbox (MXC / srt / gVisor) | Tier-0 zero-LLM OS predicate runner, SQLite WAL executions.db ledger (claimed/running/completed/failed/unknown), cron\_doctor.py, and escalations.jsonl processor. |
| agent\_sandbox/runtime/ | Zero-Secret Sandbox | Privileged T-LLM ReAct loop, tool-less Quarantined U-LLM typed extractor, and ModelRouter targeting host Bifrost URL (google-genai \>= 3.7.0 Interactions API, openai \>= 3.53.0 Responses API, anthropic \>= 1.8.0 Adaptive Thinking Messages API, plus config-only local model manifests). |
| agent\_sandbox/memory/ | Zero-Secret Sandbox | okf\_store.py (Git-backed OKF Markdown \+ YAML frontmatter \+ secret redactor), hybrid\_index.py (disposable SQLite WAL FTS5 \+ sqlite-vec \+ RRF \+ ChatML-wrapped Qwen3-Reranker), sleep\_consolidation.py (NREM/REM distillation & Write Guard). |
| agent\_sandbox/voice/ | Zero-Secret Sandbox (Audio via Broker) | Pipecat pipeline (Silero VAD \+ LocalSmartTurnAnalyzerV3 \+ deterministic text normalizer \+ pluggable local STT/TTS adapters for Parakeet TDT 0.6B v3, Qwen3-TTS, Kokoro-82M). |
| agent\_sandbox/workspace/ | Zero-Secret Sandbox (Git-Backed) | SOUL.md, USER.md, WORKING.md, HEARTBEAT.md, memory/{episodic,semantic,projects}/, explorations/, and skills/ (agentskills.io format). |
| embodiment/charis\_reachy\_app/ | Decoupled Robot Package | Standalone ReachyMiniApp (pyproject.toml, charis\_reachy\_app/main.py, tests/test\_mujoco\_sim.py) editable in a sandboxed Git worktree and promoted only via reachy\_deployer.py. |
| sandbox\_policies/ | Host Enforcement Configs | Windows **MXC** (mxc-policy.json), Linux **srt** (srt-policy.json), hardened Docker/gVisor Compose (docker-compose.sandbox.yml), and preflight\_boundary\_test.py (Proof-Before-Run suite). |

### **Phased Scaffolding Roadmap for Local Gemini**

Execute scaffolding in four sequential phases, passing deterministic security and contract tests at every gate before wiring live network credentials or physical hardware:

> 1. **Phase 1 — Security Spine, Sandbox Containment, and Offline Red-Team Tests:** Author sandbox\_policies/ (srt on Linux, MXC on Windows 11, hardened rootless Docker/gVisor template) and preflight\_boundary\_test.py verifying that unapproved outbound HTTPS, raw DNS, and privilege escalation all fail inside the sandbox13. Scaffold agentgateway and Bifrost configs with placeholder tokens inside agent\_sandbox/6. Implement taint\_gate.py, dualview\_proxy.py, and web\_sanitizer.py, and validate them against an offline gullible-model attack corpus (direct override, HTML comments, CSS display:none, SVG CDATA, data-\* attributes, and stored write-then-read memory poisoning) asserting **0% unauthorized tool execution**9.  
> 2. **Phase 2 — Stacked Scheduler, Local Memory, and Model Adapters (DO NOT RUN Local Weights):** Implement the SQLite WAL executions.db scheduler with Tier-0 zero-LLM predicates, cron\_doctor.py, and idempotency keys2. Implement okf\_store.py, hybrid\_index.py (using deterministic mock embeddings in CI plus a unit test enforcing the Qwen3-Reranker ChatML wrapper), and sleep\_consolidation.py4. Implement frontier API adapters conforming strictly to late-2026 contracts (google-genai Interactions API, openai Responses API omitting temperature/none, anthropic claude-opus-5-5 with output\_config.effort and block.type parsing) alongside **config-only** local model manifests for Qwen4-35B-A3B, Qwen3.5-9B, and FunctionGemma (**strictly honoring DO NOT RUN**)11.  
> 3. **Phase 3 — Local Voice Pipeline and Simulated Reachy Mini Embodiment:** Fetch Pollen Robotics' reachy\_mini AGENTS.md and scaffold embodiment/charis\_reachy\_app/ implementing ReachyMiniApp.run(reachy\_mini, stop\_event)93. Implement reachy\_deployer.py integrating reachy-mini-app-assistant check, automated MuJoCo \--sim smoke tests, and atomic rollback to the last-known-good Git tag16. Scaffold the Pipecat voice pipeline (Silero VAD \+ LocalSmartTurnAnalyzerV3 \+ text normalizer \+ pluggable local STT/TTS config) verified via synthetic WAV loopback tests116.  
> 4. **Phase 4 — Scoped iMessage, Device Broker, and Operator-Gated Cutover:** Implement imessage\_bridge.py (imsg rpc Basic Mode \+ SSH stdio wrapper, single-owner allowFrom, groupAllowFrom: \[\], configWrites: false, GUID deduplication, 15-minute stale-backlog fence, nonce /approve, and outbound secret redaction) validated against a mock JSON-RPC imsg fixture156. Implement device\_broker.py enforcing the read-only YAML hardware allowlist and non-admin Home Assistant /api/mcp/assist adapter100. Hand back to the human operator to populate host-only secrets, pull SHA-256-verified local model checkpoints manually, run preflight\_boundary\_test.py, and execute single-contact iMessage and physical Reachy Mini smoke tests15.

## Sources

[Browse all 159 references in their original order](docs/REFERENCES.md)
