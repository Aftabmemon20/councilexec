# CouncilExec Design System (`DESIGN.md`)

A Linear / Claude Artifacts / Vercel-inspired **monochrome editorial engineering workspace** for multi-agent technical deliberation. Every surface, transition, and typographic hierarchy prioritizes legibility, structured argumentation, verifiable citations, and calm precision over decorative AI chrome.

---

## 1. Visual Philosophy & Guardrails

- **No generic AI chrome:** Zero neon cyan/blue/purple gradients, zero heavy drop-shadow glows, zero floating glassmorphism blobs.
- **Hairline architecture:** Depth comes from disciplined luminance stepping (`#09090B` -> `#111114` -> `#18181B`) separated by crisp `1px` structural borders (`rgba(255, 255, 255, 0.08)`).
- **Spoken craft:** Agents appear as distinct, blinded collaborators debating architecture or technical tradeoffs inside an editorial feed alongside a sticky specification document—not a raw JSON log viewer.
- **Hardware-accelerated restraint:** Motion powered by `motion/react` strictly animates composited transforms/opacity/paths (`scale`, `opacity`, `x`, `y`, `layoutId`, SVG stroke offset), signaling real state transitions (handoffs, waiting, HITL pause, verification completion).

---

## 2. Color System (Strict Monochrome Editorial)

| Token / Role | Value | Usage Rule |
|---|---|---|
| `--bg-canvas` | `#09090B` | Primary obsidian zinc viewport canvas |
| `--bg-surface` | `#111114` | Elevated cards, workspace panes, header bars, artifact sheet |
| `--bg-muted` | `#18181B` | Inset wells, collapsible composer chips, table headers, code frames |
| `--border-hairline` | `rgba(255, 255, 255, 0.08)` | Default `1px solid` hairline separator across panes & cards |
| `--border-strong` | `rgba(255, 255, 255, 0.14)` | Hover/focused interactive borders |
| `--text-primary` | `#FAFAFA` | Headlines, active values, editorial body headings |
| `--text-secondary` | `#A1A1AA` | Editorial body prose, argument bullets, descriptions |
| `--text-muted` | `#71717A` | Timestamps, secondary metadata, collapsed labels |
| `--cta-bg` / `--cta-fg` | `#FAFAFA` / `#09090B` | Primary buttons only (solid hover `#E4E4E7`, zero outer glow) |

### Semantic Accents (Micro-Dots, Hairlines & Micro-Badges Only)

Semantic colors must **never** flood full cards or render large saturated backgrounds. Restrict to `6px–8px` status dots, subtle `1px` border accents (`<= 25%` opacity), spinner arcs, or small monospace micro-badges:

| Role | Hex | Usage |
|---|---|---|
| **Architect** (Company 1) | `#10B981` (Emerald) | Round 1 Draft, Round 2 Accepted Fixes, Validated Checks |
| **Critic** (Company 2) | `#F59E0B` (Amber) | Anonymized Audit, Failover/Degraded Pill, HITL Paused Breathing Dot |
| **Judge** (Company 3) | `#8B5CF6` (Violet) | 3rd-Company Neutral Verdict Synthesis |
| **Research / Tools** | `#38BDF8` (Sky) | `web_search` / `fetch_url` grounding pills & source counts |
| **Error / Unverified** | `#F43F5E` (Rose) | Unverified `[UNVERIFIED]` citation flags, errors, rejected gates |

---

## 3. Typography

- **UI & Editorial Prose:** `Inter` / `Geist` (`--font-sans`) with tabular numbers (`font-variant-numeric: tabular-nums`) on counters, smooth anti-aliasing, `leading-relaxed` (`1.65`) line height, and comfortable `68ch`–`74ch` editorial measure inside Markdown specs.
- **Technical Metadata & Code:** `JetBrains Mono` / `Geist Mono` (`--font-mono`) strictly used for:
  - Provider & model IDs (`gemini-3.5-flash-lite`, `openai/gpt-oss-120b`)
  - Live elapsed timers (`1.4s`), latency pills (`2.1s`), and token counters (`640 tok`)
  - Citation badges (`[1]`), Mermaid syntax source, URLs/domains, and `Raw payload` drawers

---

## 4. Core Spatial Architecture & Components

### Top Header Bar (`h-13`, `#09090B` / `backdrop-blur`)
- Minimal horizontal chrome: Brand wordmark + subtle `/health` status dot, Run History slide-over drawer trigger, signed-in user badge + Sign Out (`auth_mode` aware), and `"Share Public Link"` action (`-> /share/[token]`).

### Split-Pane Desktop Workspace (`44% / 56%`, stacked `< lg`)
- **Left Pane (44%):**
  1. **Collapsible Run Composer:** Full goal/provider/tool/BYOK configuration before launch; collapses smoothly (`motion/react` `AnimatePresence`) once a run starts into a single compact status bar (`Goal excerpt + 3 Providers + Edit`). BYOK keys (`byok_key`, `github_token`) exist strictly in React state—never `localStorage`.
  2. **Live 3-Agent Council Stage (`CouncilStage.tsx`):**
     - Horizontal deliberation stage with **Architect**, **Anonymized Critic**, and **Neutral Judge** seats linked by directional connector tracks, plus a compact **Research Grounding** pill between Critic and Round 2.
     - Explicit animated states (`waiting`, `working` with orbital spinner ring + subtle border shimmer + live `0.0s` timer + current `action_label` + connector pulse, `paused` amber breathing dot, `done` checkmark + model/latency/token pills, `fallback` amber micro-pill with hover tooltip).
  3. **Live Deliberation Feed (`DeliberationFeed.tsx`):**
     - Real-time spring-entered conversational cards built from `discussion_card` SSE events and checkpoint history:
       - Round 1 Architect Proposal (headline + stance bullets)
       - Round 1 Anonymized Critic Challenge (indented left-accent counter-card + `"Blinded to Architect"` badge + exact flaws caught)
       - Grounding Evidence Strip (expandable `web_search` / `fetch_url` pills showing fetched domains + cache hits)
       - Round 2 Architect Rebuttal (split **Accepted Fixes** vs. **Pushbacks** + unresolved human tradeoffs)
       - Interactive Inline HITL Gate 1 (clickable tradeoff chips + custom guidance + `"Resume -> Neutral Judge"`) & Gate 2 (Gist preview + editable title + Dry Run toggle + `"Approve & Publish"` with `X-Idempotency-Key` / `"Idempotent Replay"` badge + `"Keep Local"`).
       - Collapsible `"Raw payload"` toggle per card (collapsed by default).
- **Right Pane (56%, sticky `lg:sticky lg:top-[52px]`):**
  - **Editorial Artifact Canvas (`ArtifactCanvas.tsx`):**
    - Animated `layoutId` underline tab bar: **Report** | **Diagram** (only when `mermaid_code` exists) | **Audit & Sources**.
    - **Report:** Editorial Markdown with clean bordered comparison tables, syntax-framed code blocks, and interactive `[1]` citation chips jumping to Audit sources.
    - **Diagram:** Monochrome dark Mermaid SVG renderer with zoom controls (`- / + / Reset`), `"Copy Mermaid"`, `"Raw Mermaid"` toggle, and clean syntax fallback.
    - **Audit & Sources:** Grounding ratio bar, verified source domain cards, rose-flagged `[UNVERIFIED]` items if present, and a per-agent token/latency breakdown table.

### Public Share View (`/share/[token]`) & Reload Recovery (`?run=<id>`)
- `/share/[token]` reuses `ArtifactCanvas` in read-only editorial mode.
- URL synchronization (`?run=<id>`) preserves reload recovery via `GET /api/runs/{run_id}` without consuming LLM tokens.
