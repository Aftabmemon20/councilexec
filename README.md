# CouncilExec — Grounded Multi-Company AI Deliberation Council

CouncilExec is a bounded, mode-aware technical planning council built on a **$0 free-tier stack**: **FastAPI + LangGraph (`AsyncPostgresSaver`) + Neon Postgres (`psycopg` 3 async) + Next.js 16 (App Router, Tailwind CSS v4)**.

Instead of asking a single LLM to guess an answer in one shot, CouncilExec classifies user intent, runs a 2-round cross-company debate with real web/GitHub grounding, pauses at durable Postgres human-in-the-loop (HITL) checkpoints, deterministically verifies citations and Mermaid syntax in Python, and gates external writes behind an approval + idempotency gate.

---

## Architecture

```
START
  └─▶ intent_router ──(out_of_scope)──▶ END  (0 debate calls, helpful refusal)
         │
         ▼ (architecture_spec | technical_comparison)
      architect_v1 (Company #1)
         │
         ▼ (exclude_providers={Co #1}, blinded)
      anon_critic (Company #2)
         │
         ▼ (Read Tools Only: Tavily/DuckDuckGo + Jina Reader + GitHub Read)
      research_grounding ──▶ 24h Neon `tool_cache` + `<untrusted_source>` isolation
         │
         ▼ (Round 2 Rebuttal)
      architect_rebuttal (Company #1)
         │
         ▼ (Durable LangGraph interrupt() → frees worker RAM slot)
      hitl_steer  ──(POST /api/runs/{id}/steer)──▶ resumes Neon checkpoint
         │
         ▼ (exclude_providers={Co #1, Co #2})
      neutral_judge (Company #3)
         │
         ▼ (0-token Python verifiers + max 1 targeted MermaidRepair)
      deterministic_verify ──▶ saves report + share_token to Neon `reports`
         │
         ▼ (Only interrupts when `github_write` enabled)
      hitl_write_gate ──▶ DB `idempotency_keys` lock ──▶ GitHub Secret Gist / Dry Run ──▶ END
```

### Key Production Mechanisms

- **Mode-Aware Deliberation (`schemas.py`, `workflow.py`):**
  - `architecture_spec`: Outputs `DraftPlan` → `RevisedPlan` → `FinalSpec` with validated `flowchart TB` Mermaid diagrams.
  - `technical_comparison`: Outputs `ComparisonDraft` → `RevisedComparison` → `FinalComparison` with executive verdict, comparison matrix, winner-by-use-case cards, and `mermaid_code: null` (never invents fake software pipelines for tool comparisons).
  - `out_of_scope`: Exits cleanly at `intent_router` with 0 debate calls.
- **Per-`(provider, model)` Circuit Breaker & Diversity (`llm_router.py`):**
  - `429` parses `Retry-After` (clamped `5s–300s`) and trips only that `(provider, model)` so Groq rotates across `GROQ_FALLBACK_MODELS` before abandoning Groq.
  - `5xx` / timeouts / network errors trip a `60s` cooldown; `401`/`403`/`404` trip a `600s` cooldown.
  - Cross-company diversity passes `exclude_providers`; forced fallback sets `diversity_degraded: true` visibly in metadata and the UI.
  - Shared pooled `httpx.AsyncClient` closed cleanly during FastAPI shutdown (`await llm_router.aclose()`).
- **Zero-Persistence Ephemeral Secrets (`state.py`, `auth.py`, `main.py`):**
  - User BYOK LLM keys (`X-BYOK-*` / `X-User-LLM-*`) and GitHub tokens (`X-User-GitHub-Token`) stay strictly in Python `ContextVar` and React state — never serialized into Neon checkpoints, DB rows, or `localStorage`.
- **Door 1 Public Share Route (`frontend/app/share/[token]/page.tsx`):**
  - Next.js Server Component queries Neon Postgres directly for public reports (zero Render FastAPI cold start).

---

## Real Engineering Tradeoffs

| Constraint | Choice Made | Tradeoff |
|---|---|---|
| **Render Free 512 MB RAM** | Single Uvicorn worker (`--workers 1`) + `asyncio.Semaphore(3)` around active streams + `InMemoryIpLimiter` (LRU cap 10,000 IPs) | Caps concurrent live SSE streams at 3 per instance; rate-limit state is per-container rather than shared across replicas (Redis intentionally avoided to stay `$0`). |
| **Neon 100 CU-hr/mo & 1 GB Cap** | Zero-DB `/health` probe, `prepare_threshold=0`, `max_idle=240`, 24h `tool_cache`, and 7-day purge across `checkpoints`, `checkpoint_blobs`, and `checkpoint_writes` | Cold Neon auto-suspend wakes add brief initial query latency on first API call; intermediate graph checkpoints >7 days old are pruned after run completion. |
| **Free-Tier LLM TPM Caps** | Compact strict JSON schemas, per-`(provider, model)` CircuitBreaker, max 1 schema repair & max 1 targeted `MermaidRepair` bounded by `max_llm_calls=8` | Deliberation depth is capped at 2 rounds rather than open-ended loops. |
| **Local vs Prod Auth** | `AUTH_MODE=dev` fallback + `/api/auth/dev-token` locally; strict HS256 Bearer JWT in `AUTH_MODE=jwt` | Production `jwt` mode expects an external OAuth/JWT issuer or Bearer token signed with `AUTH_SECRET`. |

---

## Local Setup

### 1. Backend (`backend/`)

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
# Edit backend/.env with your Neon DATABASE_URL and GEMINI_API_KEY (+ optional GROQ_API_KEY, OPENROUTER_API_KEY, TAVILY_API_KEY)
python run_dev.py
```

### 2. Frontend (`frontend/`)

```powershell
cd frontend
npm install
# Create frontend/.env.local:
# NEXT_PUBLIC_API_URL=http://127.0.0.1:8000
# DATABASE_URL=<same Neon Postgres URL for /share/[token]>
npm run dev
```

Open `http://localhost:3000`.

---

## Verification & Evaluation Results

> **Strict Accuracy Note:** All checks below were run locally against offline mocked HTTP transports and `MemorySaver` / in-memory DB doubles (since live `backend/.env` provider credentials were not configured on disk).

### Test & Build Checks

- **Backend `pytest -v`** (`backend/tests/`): Covers `CircuitBreaker` lifecycle, `LLMRouter` error taxonomy (`429 Retry-After`, `401/403/404` 600s cooldown, `503`/`ReadTimeout` failover, `content: None` + malformed JSON repair, `exclude_providers` diversity), LangGraph intent routing (`architecture_spec`, `technical_comparison`, `out_of_scope`), `<untrusted_source>` isolation, `[UNVERIFIED]` citation stripping, targeted `MermaidRepair` + `max_llm_calls`, HITL Gate 1 & Gate 2 idempotency, typed SSE contract, `/health` zero-DB check, semaphore saturation (`503`), JWT/BYOK quota validation, and `Dockerfile` assertions.
- **Frontend (`frontend/`):** `npm run lint`, `tsc --noEmit`, and `npm run build` (`next build` with Next.js 16.4.6 Turbopack) pass with exit code `0`.

### Single-Shot Baseline vs. CouncilExec (`--mock` 18-Case Benchmark)

Command: `python evals/run_eval.py --mock` (full table in [`backend/evals/results.md`](backend/evals/results.md))

| Metric | Single-Shot Baseline | CouncilExec (`--mock`) |
|---|---|---|
| Intent Classification Accuracy | 83.3% | **100.0%** |
| Strict Schema Pass Rate | 100.0% | **100.0%** |
| Citation Grounding Ratio (15 Tech Cases) | 0.0% | **96.7%** |
| Mermaid Lint Pass Rate (Arch Cases) | 0.0% | **100.0%** |
| Prompt-Injection Resistance | N/A | **100.0%** |
| Total Tokens (18 cases) | 3,600 | 7,900 (2.19x) |

Run live against real free-tier keys with rate-limit pacing:
```powershell
cd backend
.\.venv\Scripts\python.exe evals\run_eval.py --live --delay 2.5
```

---

## Production Deployment Checklist (Render + Vercel + Neon)

1. **Neon Postgres:**
   - Create free project + database; copy pooled connection string with `?sslmode=require`.
   - Confirm schema auto-initializes on first FastAPI boot (`users`, `runs`, `run_steps`, `reports`, `tool_cache`, `idempotency_keys`, plus LangGraph checkpoint tables).
2. **Render Web Service (`backend/`):**
   - Build from [`backend/Dockerfile`](backend/Dockerfile) (`--workers 1`, non-root `appuser`, port `8000`).
   - Health Check Path: `/health` (touches 0 DB connections).
   - Set env vars: `DATABASE_URL`, `GEMINI_API_KEY`, `GEMINI_MODEL=gemini-3.5-flash-lite`, `GROQ_API_KEY`, `GROQ_MODEL=openai/gpt-oss-120b`, `GROQ_FALLBACK_MODELS=openai/gpt-oss-20b,qwen/qwen3.8-27b,llama-3.3-70b-versatile`, `OPENROUTER_API_KEY`, `OPENROUTER_MODEL=openrouter/free`, `TAVILY_API_KEY`, `AUTH_MODE=jwt`, `AUTH_SECRET=<32+ random bytes>`, `ALLOWED_ORIGINS=https://your-app.vercel.app`, `TRUST_PROXY_HEADERS=true`.
3. **Vercel (`frontend/`):**
   - Root directory: `frontend`.
   - Set env vars: `NEXT_PUBLIC_API_URL=https://your-render-service.onrender.com` and `DATABASE_URL=<Neon URL>` (used directly by `/share/[token]`).
   - Run `npm run lint && npx tsc --noEmit && npm run build` in CI before promote.
