# Project: Course Narrative Engine
### *(working name — from "From Coverage to Curiosity: Applying the Pyramid Principle to Course and Lecture Structuring to Maximize Engagement")*

> 🟣 *Purple indicates scope creep*
> 🔴 *Red indicates major points of debate/missing design*
> 🔵 *Blue indicates post-MVP decisions*

## Problem Statement

Lecturers use presentation slides both to guide the live lecture and, later, as the primary study material students return to repeatedly across a 4–5 month course. Students commonly report friction using them as that primary source, for two structural reasons:

**Disconnect.** Slides are typically structured as a collection of topics, largely because accreditation requirements (e.g. HEC) impose topic checklists that must be covered. This structure demands obligation from the student rather than appealing to curiosity, and studying a sequence of seemingly disparate topics induces repeated context-switching, raising cognitive load.

**Inconsistency.** Professors have limited time to build or collect slides and often assemble them from different sources, or generate them ad hoc with an LLM per lecture. This produces inconsistency in framing and terminology across a course.

Together these push students toward YouTube lectures, general-purpose LLMs, or coursebooks — none of which can be guaranteed sufficient on their own, and none of which are realistic to rely on for every course while also managing other priorities. A single source being fully sufficient can't be guaranteed either, but friction can be minimized and both engagement and completeness — content-wise and narrative-wise — can be maximized. This benefits students, faculty, and the institution.

🟣 *Target audience: originally the professor was framed as the system's sole actor (the one who uploads Requirements and Knowledge, and receives the restructured plan). Since the primary MVP ingestion source is now existing slide content (see Solution Angle, Course Knowledge Base), the system is realistically usable directly by students as well — a student can feed in a lecture's existing slides and get back a restructured, pyramid-narrative plan of the same content, without a professor needing to run it on their behalf. Both remain in scope: professor-run (course-wide, authoritative) and student-run (personal, study-tool) usage. This doesn't change the core pipeline — it changes who is allowed to be the actor triggering it, which is a Requirements Ingestion / access-model consideration, not a new module.*

---

## Solution Angle

Restructure course and lecture content using Barbara Minto's **Pyramid Principle** — MECE (Mutually Exclusive, Collectively Exhaustive) — a technique for framing communication to invite engagement through curiosity rather than assuming conformity, and which structurally echoes the AIDA (Attention, Interest, Desire, Action) marketing model and the informal techniques experienced teachers and speakers already converge on from experience.

This is a **narrative-restructuring system, not a content-authoring one.** It takes existing course requirements and existing knowledge sources and produces a slide-by-slide *plan* whose sequencing and framing follow the pyramid — it does not invent new subject matter. Applied to a Big Data Analytics example from the source material: rather than a flat sequence (Big Data → Map-Reduce → Association Rule Mining → Finding Similar Items → Recommendation Systems → Clustering → Community Detection), each layer is abstracted from the ideas connecting the items in the layer below it, and communication proceeds from the overarching question ("How do we efficiently extract patterns from millions of data items?") down into the specific techniques that answer it — the building direction (constructing the pyramid) works bottom-up, abstracting; the applying/communicating direction (presenting it) works top-down, from question into detail.

**MVP knowledge source: restructuring existing slides, not authoring from scratch.** Rather than the bottom-up pattern extraction drawing on general Course Knowledge (coursebooks, online resources, LLM background knowledge — see Course Knowledge Base), the MVP's primary input for that extraction is the professor's or student's *existing slide deck itself*. This is a closer, more literal reading of "restructuring": the system ingests the slides already in use, extracts what they actually contains via Slide Extraction, and rebuilds the same underlying content into a pyramid-narrative plan — rather than regenerating coverage from an independent knowledge source that might drift from what was actually taught. Generating from a broader Course Knowledge Base (the original framing) remains valid and is not abandoned — it's deprioritized to a parallel/later track rather than blocking MVP. See Slide Extraction and Course Knowledge Base, below, and Current MVP Implementation State for how this is being built and sequenced right now.

🔴 *These are two distinct directions through the same structure and the pipeline needs to be explicit about which one a given step is performing — see Decomposition Engine, below.*

The same principle is intended to apply at two independent **levels of implementation** — across lectures within a course, and across slides within a single lecture — via the same underlying pipeline instantiated with different parameters, not a forked implementation per level.

---

## Terminology

- **Layer** — one level of the pyramid hierarchy. The bottom layer holds the actual lecture (or slide) topics as currently taught; each layer above abstracts the ideas connecting the items in the layer directly below it, up to a single top-layer question or rule.
- **Node** — one conceptual unit within a layer (e.g. "Map-Reduce" at the bottom layer; "efficiently extracting patterns at scale" at a layer above it).
- **Slide Plan** — the system's committed output: a slide-by-slide specification, with each slide's content described in prompt form, realizing the pyramid's narrative at a given level. Distinct from a rendered slide deck — see Output Layer.
- **Level of Implementation** — which granularity the pipeline runs at: **Course-level** (nodes = lectures) or **Lecture-level** (nodes = slides within one lecture). Independently addable/removable; see Scope & Flexibility.
- **Algorithm–Wrapper spectrum** — how much of a given pipeline stage is deterministic/algorithmic logic versus an LLM call. A tunable axis per stage, not a fixed global setting.
- **Slide generation** (rendering an actual deck) is explicitly distinct from **slide plan generation** (this project's committed scope) — see Output Layer and Competition & Positioning for why the two were deliberately separated.

---

## Architecture / Pipeline

*(Course Requirements + Course Knowledge) → Decomposition Engine builds the layered pyramid (bottom-up abstraction) → Slide Plan Generator instantiates the slide-by-slide plan from the completed pyramid (top-down narrative) → Output Layer delivers the plan → on a requirements change, Update/Revision Handling regenerates the plan for non-immutable slides only, feeding back into the Slide Plan Generator without re-running the full pipeline from scratch.*

**MVP instantiation of Course Knowledge, in more detail:** Existing Slides → Slide Extraction (text extraction + image parsing — extracted content serves as both knowledge and requirements) → Decomposition Engine's bottom-up pattern-extraction LLM instance builds the pyramid → Decomposition Engine's top-down LLM instance parses the completed pyramid into a slide-by-slide plan → Output Layer. The two LLM instances inside the Decomposition-Engine-to-Slide-Plan-Generator span correspond to the two directions described in Solution Angle (bottom-up building, top-down applying) — see Pyramid/MECE Decomposition Engine and Slide Plan Generator, below, for what each instance actually receives.

The same pipeline is instantiated once per level of implementation (Course-level, Lecture-level) with different input granularity and parameters — see Module Dependency Chain for why this depends on both stages staying level-agnostic.

---

## Modules

### Requirements Ingestion

🟣 *Superseded by Slide Extraction for MVP.* In the full system, Course Requirements are uploaded by the professor: required-to-cover topics, accreditation requirements (e.g. HEC), Course Learning Outcomes (CLOs), etc. Kept as a distinct input from Course Knowledge rather than merged, because Requirements define *what must be covered* while Knowledge defines *what's available to draw from* — collapsing the two would make partial regeneration on a requirements change (see Update/Revision Handling) ambiguous about which changed. For MVP, the existing slide deck is the sole input, and Slide Extraction derives both knowledge and implicit requirements from it. This module returns when Course-level instantiation or Update/Revision Handling enters scope.

### Course Knowledge Base

🟣 *Superseded by Slide Extraction for MVP.* The content knowledge source(s) the Decomposition Engine and Slide Plan Generator draw on. Two source modes, not mutually exclusive long-term:

- **Slide-extraction mode (MVP).** Knowledge is derived directly from the existing slide deck being restructured, via the Slide Extraction module. This is the current MVP source — extracted content serves as both knowledge and requirements.
- **General-knowledge mode (deprioritized, not abandoned).** Coursebooks, online resources, the LLM's own knowledge, and/or professor-uploaded custom material, independent of any existing slides. This was the original framing and remains valid for a course that has no existing deck to restructure, or wants MVP coverage/gap-filling beyond what the existing slides contain — but it's not what MVP is being built against first.

🟣 *A dedicated custom-source-selection UI (beyond a simple upload) is flagged as feature creep in the original design and is out of MVP scope unless revisited.*

### Slide Extraction

MVP's primary input module. Replaces both Requirements Ingestion and Course Knowledge Base for the current pipeline — the existing slide deck is the sole input, and this module extracts everything the Decomposition Engine needs from it:

1. **Ingest existing slides** — accept the uploaded deck.
2. **Extract text** — pull the text content off each slide.
3. **Parse images** — extract information from non-text slide content (diagrams, charts, screenshots) via an image-parsing/vision step, so image-only content isn't silently dropped from what the Decomposition Engine sees.

🔴 *Which library/approach handles image parsing (a vision-capable LLM call per image/slide, a dedicated OCR/layout-parsing library, or both) is not yet decided — an implementation detail worth an explicit choice rather than defaulting into whatever's first tried, since it affects both cost and what kind of image content is actually recoverable.*

This module sits ahead of the Decomposition Engine in the pipeline and is level-scoped the same way Requirements Ingestion was — it doesn't itself do any abstraction or restructuring, it only turns an existing deck into the input the rest of the pipeline already expects. For MVP, extracted content serves as both knowledge (what the slides contain) and implicit requirements (what must be covered). When Course-level instantiation or Update/Revision Handling enters scope, Requirements Ingestion and Course Knowledge Base may return as separate modules with distinct inputs.

### Pyramid / MECE Decomposition Engine

The core module. Given Requirements and Knowledge for one level of implementation, builds the layered pyramid: clusters bottom-layer topics upward into progressively more abstract unifying questions (the bottom-up, building direction), validated against MECE — no major overlap between sibling nodes at a layer (mutually exclusive), and every required topic reachable from some bottom-layer node (collectively exhaustive).

Concretely, this is the module's **first LLM instance**: it receives a bottom-up pattern-extraction prompt over the extracted Knowledge and produces the layered pyramid. See Current MVP Implementation State for how constrained/unconstrained this instance currently is.

**Constraint enforcement, not suggestion.** The MECE/pyramid rules are enforced as an explicit, separate constraint-checking step — not folded into the same LLM prompt that also generates content. The reasoning (from the original design): when instructions and content enter a pipeline through the same channel, an LLM tends to treat the instructions as suggestions rather than constraints, so instruction-following degrades; the same rule entering as separate, algorithmically-enforced logic doesn't have that failure mode. This is the key distinction between this system and "just feed the framework and content into one LLM prompt," which was considered and rejected for that reason.

🔴 *The actual enforcement mechanism is not yet decided — post-hoc algorithmic validation with re-prompt on violation, schema/grammar-constrained generation, a separate rules-engine pass between layers, or something else. This is squarely an escalation-list decision (see `AGENTS.md`) once implementation on this module starts, not something to improvise mid-build.*

**Algorithm–Wrapper division** is set per pipeline stage, not globally — e.g. clustering bottom-layer topics may lean more algorithmic (embedding similarity, topic modeling), while phrasing the connecting overarching question likely leans more LLM.

🔴 *Where each stage actually sits on this spectrum is unresolved and is explicitly framed, in the original design, as a scope/flexibility lever rather than something to lock down at MVP — see Scope & Flexibility.*

### Slide Plan Generator

Takes a completed pyramid for one level of implementation and produces the actual slide-by-slide plan, with each slide aware of its position within its layer and that layer's position under the layer above. This is what produces:

- **Narrative and smooth transitions** — consecutive slides carry the same overarching question forward instead of resetting per topic, capturing explicitly (in the plan) the continuity a good instructor otherwise holds in their head.
- **Shared context and consistency** — the whole set of slides for a level is generated in one pass with visibility into the whole pyramid, rather than per-slide or per-lecture in isolation, which is what actually lets MECE hold across the full set rather than just within each isolated generation call.

The same underlying pipeline serves both Course-level and Lecture-level instantiation via different parameters, not a forked implementation.

Concretely, this is the pipeline's **second LLM instance**: it receives a top-down parsing prompt over the completed pyramid (produced by the Decomposition Engine's first LLM instance) and produces the slide-by-slide plan. See Current MVP Implementation State for how this instance is currently implemented.

🔴 *Decoupling point worth confirming before either level's implementation hardens assumptions the other can't reuse: do the Decomposition Engine and Slide Plan Generator actually take "a set of items + their requirements" without caring whether those items are lectures-within-a-course or slides-within-a-lecture? If not yet, that's worth fixing before, not after, one level's code exists.*

### Context & Token Management

Named directly in the original design as a real hurdle once realistic course scale is considered — a full course could mean planning 14+ lectures in one generation pass to preserve cross-lecture consistency, which runs into context-window and token-budget limits for a "feed everything in at once" approach.

🔴 *Not yet designed: chunked generation with a running carry-forward summary, a two-pass approach (cheap skeleton pyramid first, expensive detailed plan only per branch second), or another strategy. This is a mechanism gap, not just a rationale — the original design explains *why* a specialized pipeline should out-perform a generalist LLM wrapper here, but doesn't yet specify *how*.*

### Update / Revision Handling

When course requirements change mid-course, affected slides get restructured while preserving overall consistency. If the professor marks certain slides as already covered/taught, those are treated as **immutable**, and the system restructures the narrative and plan only for the remaining, unmarked slides.

🔵 *How common or urgent this needs to be for MVP is explicitly left, in the original design, to whatever a requirements-elicitation phase with real users finds — treat as post-MVP unless that phase indicates otherwise.*

### Output Layer

**MVP commitment:** a slide-by-slide plan with each slide's content fully specified in prompt form — text output, not a rendered deck.

🔵 *Stretch, contingent on tooling access: ready-made rendered slides, via a PPT-generation API or open-source tooling. This is deliberately not MVP scope — see Competition & Positioning for why the project already pivoted away from owning slide rendering once. Don't let MVP work quietly re-absorb it as an implicit dependency.*

---

## Competition & Positioning

The project's scope already shifted once: the original idea included slide generation itself, but that space (Gamma, Beautiful.ai, Copilot for PowerPoint, etc.) is both large and disjoint from the actual problem being solved here, so scope narrowed to slide *plan* generation instead.

The closest non-commercial comparable found is Arizona State University's "Module Sequencing Strategist" — institution-exclusive and labeled experimental — which also addresses cognitive load, but its complementary focus is scaffolding (guiding a student toward independence, then releasing support). That comparison surfaced an open trade-off:

🔴 *A top-down, conclusion-first framework (per the Pyramid Principle) may reduce the cognitive bandwidth spent on independent discovery, relative to a scaffolding/discovery-based approach — unresolved in the original design. One mitigation direction noted: phrase discovered themes as open questions rather than asserted conclusions (mirroring the BDA example), with conclusions still following later, since this system is a mutation of the Pyramid Principle rather than a direct application of it. That's a direction, not a validated resolution.*

---

## Scope & Flexibility

Two orthogonal levers, independent of any specific feature list, are the primary tool for keeping scope realistic under FYP timeline pressure:

1. **Levels of Implementation** — Course-level and/or Lecture-level, addable or removable independently to expand or shrink scope.
2. **Algorithm–Wrapper Division** — where each pipeline stage sits between "purely algorithmic" and "LLM wrapper"; the realistic operating point for any given stage sits somewhere in the middle, not at either extreme.

Cutting a level of implementation, or shifting a stage further toward "algorithmic" (cheaper, more deterministic, less flexible), are both legitimate scope-reduction moves that don't require cutting a whole feature outright.

---

## LLM Model Selection & Fallback

**MVP commitment: free-tier models only, behind a fallback chain — no paid API spend for MVP.** The pipeline's LLM calls (Slide Ingestion image parsing, the Decomposition Engine's bottom-up instance, the Slide Plan Generator's top-down instance) draw from a maintained list of free models across two sources:

- **Google AI Studio's free-tier models.**
- **OpenRouter's free-tier models.**

**Fallback pipeline:** on a rate-limit (or other availability failure) from the currently-selected model, the system switches to the next model on the list and retries, rather than failing the request outright. The goal is keeping the pipeline's flow uninterrupted for a user mid-session, not optimal model selection.

🔵 *Fallback ordering/selection strategy (e.g. plain round-robin, capability-aware ordering, cost-of-quality tiering even within "free") is explicitly left simple for MVP and can be optimized later once there's a concrete need — not a decision to over-design before the basic switch-on-rate-limit behavior is working.*

🔴 *Not yet decided: whether the free-model list is a static hardcoded set the team maintains manually, or something that gets checked/refreshed against each provider's current offerings — free-tier model availability on both platforms changes over time, so a hardcoded list risks silently going stale.*

---

## Tech Stack & Implementation Phase

**Status:** Decided — FastAPI (Python) backend + Next.js (React/TypeScript) frontend.

- **Backend — FastAPI (Python).** Owns all business logic: Decomposition Engine, Slide Plan Generator, constraint enforcement, LLM orchestration. Proxies the LLM API key server-side only, never exposed client-side.
- **Frontend — Next.js (React/TypeScript).** Thin presentation/application-shell layer only. No business logic, no direct database access, no Route Handlers or Server Actions containing orchestration. Next is chosen for routing/layout conventions and Vercel deployment, not for server rendering business data.
- **Data — Supabase.** Postgres + Auth only, no PostgREST/edge functions.

Constraints this stack satisfies (per the architecture's requirements):

- Business logic lives in one server-side place (FastAPI) — not duplicated between frontend and backend.
- The LLM API key is proxied server-side only, never exposed client-side.
- Boring/mainstream enough that any teammate can onboard without adopting one contributor's personal tooling.
- Course-level and Lecture-level pipelines are the same deployed FastAPI service parameterized differently, not two separate instantiations.

**Trade-off note:** the Decomposition Engine's likely reliance on embedding/similarity logic and numerical MECE validation is worth weighing when the language/runtime choice comes up — not a constraint that rules anything out at this stage, just a consideration for whoever picks the stack.

---

## Module Dependency Chain

*Layer 1, standalone: Slide Extraction (MVP: replaces both Requirements Ingestion and Course Knowledge Base — extracted slide content serves as both knowledge and requirements).*
*Layer 2, depends on Layer 1: Pyramid/MECE Decomposition Engine.*
*Layer 3, depends on Layer 2: Slide Plan Generator.*
*Layer 4, depends on Layer 3: Output Layer, Update/Revision Handling.*

### MVP Critical Path

🟣 *Revised from the original design: MVP now targets Lecture-level (nodes = slides within one lecture) first, not Course-level, since the MVP knowledge source is an existing single lecture's slide deck (see Solution Angle, Slide Ingestion & Extraction) — there's no course-wide deck to restructure until multiple lectures' worth of slides and cross-lecture consistency are in scope, which is deferred. Course-level remains the eventual target, not abandoned; see below.*

Slide Extraction (single lecture's existing deck — extracted content serves as both knowledge and requirements, replacing separate Requirements Ingestion and Course Knowledge Base modules for MVP) → Decomposition Engine (Lecture-level/slide-granularity only, one point on the algorithm–wrapper spectrum picked and fixed rather than tuned) → Slide Plan Generator (same level) → Output Layer (plan text only, no rendering). Course-level instantiation, Update/Revision Handling, and rendered output are explicitly Phase 2+, not part of the current critical path.

Each module is built against a defined interface (expected inputs/outputs), not shared internal assumptions, so Course-level and Lecture-level can reuse the Decomposition Engine and Slide Plan Generator without forking them, and so one teammate can build against a stubbed upstream module before the real one exists.

---

## Phased Build Order (MVP / First Draft)

🔵 *Proposed order — mine to propose, the team's to confirm or reorder:*

1. **Non-adaptive, Lecture-level-only (slide-granularity) pipeline.** Existing slide deck → Slide Extraction → Decomposition Engine (one fixed algorithm–wrapper point, not tuned) → Slide Plan Generator → plan output. Validate end-to-end against a single worked example (e.g. the Big Data Analytics case already worked out in the original design, treated as one lecture's slides) before generalizing to arbitrary lectures.
2. **Add Course-level instantiation**, once Lecture-level validates that the Decomposition Engine / Slide Plan Generator interfaces are actually level-agnostic — this is a reordering of the original plan, which built Course-level first; see MVP Critical Path.
3. **Add Update/Revision Handling** (requirement changes + immutable/covered-slide marking).
4. 🔵 *Post-MVP stretch: rendered slide output, contingent on tooling access — not committed scope.*

---

## Current MVP Implementation State

The team is running two tracks in parallel against a deliberately extreme version of the MVP above, rather than a single linear build:

**Prototype track.** Builds the full module chain — Slide Extraction → Decomposition Engine → Slide Plan Generator → Output Layer — wired together behind their defined interfaces, Lecture-level (slide-granularity) only. Only the ends are real; the middle is deliberately degenerate so the team has a decoupled, runnable skeleton with real input and real output to react to, with the degenerate middle explicitly swappable behind its interface:

| Module | Current implementation state |
|---|---|
| Slide Extraction | Real |
| Pyramid/MECE Decomposition Engine | **Degenerate** — first LLM instance is a single unconstrained bottom-up pattern-extraction call producing a pyramid; no enforced MECE check, no tuned algorithm–wrapper split |
| Slide Plan Generator | **Degenerate** — second LLM instance is a naive per-node top-down prompt, no cross-node consistency pass |
| Context & Token Management | Not implemented — prototype runs at a scale too small to need it |
| Update / Revision Handling | Not in scope this phase (already post-MVP, above) |
| Output Layer | Real |

The degenerate middle, in the current granular form: **Ingest Existing Slides → Extract Text (+ parse images) → First LLM instance (bottom-up pattern-extraction prompt) → Pyramid/tree structure → Second LLM instance (top-down parsing prompt) → Slide Plan.** The first two steps correspond to Slide Extraction; the middle two correspond to the Decomposition Engine's first instance; the last two correspond to the Slide Plan Generator's second instance.

**Research track.** Works the open questions flagged 🔴 above through research and experimentation, decoupled from the prototype's code — primarily the Decomposition Engine's constraint-enforcement mechanism and where each stage sits on the algorithm–wrapper spectrum, secondarily the Context & Token Management strategy. Its output is meant to eventually replace the prototype's degenerate placeholders behind the same fixed interfaces, not get bolted on ad hoc. A research finding that would require changing an interface itself (rather than what sits behind it) is a design change and belongs in the relevant section above, not a silent edit here.

**Why this split:** a rough, runnable end-to-end skeleton sharpens real requirements faster than a spec alone, surfaces whether the problem framing holds up before investing in a properly engineered Decomposition Engine, and gives the research track's eventual replacement something naive to benchmark against.

🔴 *Open item: what "benchmarking against the degenerate baseline" concretely measures is not yet decided. Needed before the research track's first replacement candidate is ready, or there's no agreed way to tell whether it's actually better than the pure-wrapper version.*

**Definition of done for this phase:** the prototype runs end-to-end on at least one real lecture's existing slide deck (e.g. the Big Data Analytics case above), a genuinely inspectable Slide Plan output, with the degenerate middle swappable the moment the research track has something to swap in.

🔵 *Placeholder next-phase ordering, not a commitment — revisit once the tracks converge and there's real benchmarking data to reorder against: (1) replace the degenerate Decomposition Engine and Slide Plan Generator with the research track's output behind the same interfaces; (2) add Course-level instantiation; (3) add Update/Revision Handling; (4) stretch: rendered slide output.*

---

## Open Threads / Next Steps

- Decide the constraint-enforcement mechanism for MECE validation (Decomposition Engine, above) — this blocks meaningful implementation start on the core module and belongs on the `AGENTS.md` escalation list.
- Decide the context/token-management approach for multi-lecture, single-pass consistency (above) — same escalation-list status.
- Run a requirements-elicitation pass (with actual prospective users — students/professors) to determine how urgent Update/Revision Handling really is, per the original design's own deferral of that question.
- ~~Confirm tech stack as a team~~ — decided: FastAPI + Next.js + Supabase (see Tech Stack section above).
- Decide the image-parsing approach for Slide Ingestion & Extraction (above) — vision-LLM call, dedicated OCR/layout library, or both.
- Decide whether the free-model list (Google AI Studio + OpenRouter) is static/hardcoded or periodically refreshed against provider offerings (above).
- The claim that "LLM prompts are suggestions, not constraints" (motivating the constraint-enforcement design) is currently anecdotal in the original design — worth firmer, citable support if this needs to hold up in a thesis/FYP report, not just as an internal design rationale.