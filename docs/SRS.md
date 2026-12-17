# Software Requirements Specification

## Deckly (Course Narrative Engine)

| Field | Value |
|---|---|
| Project title | Deckly (Course Narrative Engine) |
| Group ID | [Group ID] |
| Team | [Member 1, registration no.] / [Member 2, registration no.] / [Member 3, registration no.] |
| Supervisor | [Name] |
| Co-supervisor | [Name or N/A] |
| Institution | School of Electrical Engineering and Computer Science (SEECS), NUST, Islamabad |
| Document version | 1.0, Mid Defense |
| Date | 16 December 2026 |
| Basis | Actual repository implementation and tests, README/docs, and SEECS FYDP Mid Defense Evaluation Rubric |

## Document Control

### Version History

| Version | Date | Author | Change |
|---|---|---|---|
| 0.0 | [Proposal Defense date] | [Author] | Proposal Defense baseline |
| 1.0 | 16 December 2026 | [Author/team] | Reconciled the SRS with the current code, tests, routes, methods, benchmarks, and Mid Defense rubric. |

### Approval

| Role | Name | Signature | Date |
|---|---|---|---|
| Supervisor | [Name] | [Signature] | [Date] |
| Team lead | [Name] | [Signature] | [Date] |

## 1. Introduction

### 1.1 Purpose

This document defines the requirements for Deckly, a local web application that turns PowerPoint (`.ppt`/`.pptx`), PDF, or Word (`.docx`) lecture material into a question-led study plan. It distinguishes implemented MVS behavior from in-progress verification and planned work.

### 1.2 Scope

Deckly shall:

- accept `.ppt`, `.pptx`, `.pdf`, and `.docx` uploads;
- extract PowerPoint text/tables/grouped shapes and picture content, PDF page text, and DOCX paragraph/table text;
- preserve PowerPoint pictures and attempt local OCR through RapidOCR; report that scanned PDF pages and DOCX images are not OCR-processed;
- build main Home/Results/Engineering question pyramids with Title Hybrid as the default method;
- compare selected methods on the Evaluation page, with evaluation data stored separately from main results;
- validate source-unit placement and formula/term retention;
- create a text slide plan using a local or LLM planner;
- save, reopen, and list completed runs;
- compare pipeline methods, provider/model settings, timing, source coverage, and quality metrics;
- support owner-scoped benchmark/review workflows and blind reviewer studies; local loopback sign-ins use one shared identity.

The MVS does not require a rendered `.pptx` study deck, course-wide aggregation, or revision chat. Those items remain planned.

### 1.3 Definitions

| Term | Definition |
|---|---|
| Unit | A text-bearing slide unit or embedded picture, identified by `S{slide}.{n}` |
| Pyramid | A tree of questions with source-unit IDs attached to nodes |
| Baseline | A standard or comparison approach used to judge a proposed method |
| MVS | Minimum Viable Solution demonstrated at Mid Defense |
| Blind review | Reviewer sees plans without the generating method label |
| Implemented | Code and at least one repository integration or unit test demonstrate the feature |
| In Progress / MVS | Code exists but the repository suite or benchmarks do not yet fully verify it |
| Planned | Not implemented in the current code |

## 2. Overall Description

### 2.1 Product Perspective

```mermaid
flowchart LR
  U[Browser] -->|PPT/PPTX/PDF/DOCX upload| API[FastAPI]
  API --> EX[Extraction and OCR]
  EX --> PY[Pyramid method]
  PY --> VC[Coverage and detail validation]
  VC --> SP[Local or LLM slide planner]
  SP --> OUT[JSON result and viewer]
  PY -. provider calls .-> LLM[LLM providers]
  API --> EV[Benchmarks and blind reviews]
```

The implementation uses a static HTML/JavaScript browser client, FastAPI, Python pipeline modules, separate local JSON/SQLite stores for main and evaluation data, and optional external LLM APIs.

### 2.2 Implemented/Planned Methodology

| Method | Classification | Implementation |
|---|---|---|
| Single prompt | Primary LLM baseline | **Implemented.** Sends all source units once to the model using `single.txt`. |
| Stepwise | Standard chunked-LLM baseline | **Implemented.** Groups units, asks the model to build group descriptions, and then combines them into a hierarchy. |
| Title Hybrid | Rule-based grouping with LLM refinement | **Implemented.** Groups consecutive slides with Jaccard-like shared-term similarity and slide-title evidence; the model writes the hierarchy. |
| Embedding Hybrid | Embedding-based hybrid baseline | **Implemented.** Uses local `sentence-transformers/all-MiniLM-L6-v2` through FastEmbed; groups consecutive slides with cosine similarity and asks the model to refine hierarchy. |
| Retrieval Hybrid | Retrieval-augmented hybrid baseline | **Implemented.** Uses the embedding and lexical evidence selection in `hybrid.py`, adds selected deck passages to the compact prompt, and hydrates every source group. |
| Local-only | Non-LLM/local rule-based reference | **Implemented.** Builds deterministic slide groups and a local question/setup hierarchy with no generative model calls. |
| LLM slide planner | Baseline planner for Plan B | **Implemented.** Writes `plan_text` with `plan.txt`. If provider/model calls fail, the code falls back to the local planner. |
| Local slide planner | Rule-based planner baseline | **Implemented.** Renders every tree node and source unit deterministically in `slide_plan.py`. |
| Coverage/ID repair | Validation and repair heuristic, not a pyramid baseline | **Implemented.** Removes unknown/duplicate IDs and re-asks for residual placement up to three times. |
| Curiosity/question normalizer | Rule-based heuristic | **Implemented.** Replaces generic or answer-first questions and preserves source units. |
| Score/structure metrics | Determinative reference metrics | **Implemented.** Coverage, formula/term retention, visual preservation, tree/question counts, depth, duplicate/unknown IDs, and order/splitting indicators are measured without another model. |
| Gold ARI/AMI | Planned external gold-set scoring | **Not implemented.** `score_structure.py` has no ARI/AMI; its function reports source-fidelity and tree metrics. |
| Gold engagement scoring | Planned human/automated scoring module | **Stubbed.** `evaluation/score_engagement.py` is empty. The blind-review workflow is implemented and collects five-category human ratings. |

The main upload workflow defaults to **Title Hybrid**. **Single prompt** remains the primary LLM benchmark baseline; the other approaches are comparison candidates, not all at the same maturity. All six pyramid methods are registered; only provider-dependent methods require a configured provider.

### 2.3 Technology and Constraints

- Python 3.10+; FastAPI and uvicorn.
- Static browser UI.
- `python-pptx` for PowerPoint extraction; `pypdf` for PDF; `python-docx` for DOCX; RapidOCR/ONNX Runtime for optional local OCR.
- Legacy `.ppt` conversion uses LibreOffice (`soffice` or `libreoffice` on `PATH`) or Microsoft PowerPoint automation on Windows.
- FastEmbed for MiniLM embedding methods.
- Optional providers: OpenRouter, Gemini, Groq, Mistral, and OpenCode.
- `.env` for provider keys and model overrides.
- Main uploads/results are stored under `data/uploads/` and `data/outputs/`; evaluation benchmarks, plans, and reviews use the separate `data/evaluation/` scope.
- SQLite stores local accounts/sessions and evaluation reviews; JSON files store main results, metrics, and evaluation benchmark data.
- Default local server URL: `127.0.0.1:8000`.
- Maximum benchmark upload size: 30 MB.

### 2.4 SEECS Mid Defense Rubric Alignment

| Rubric evidence area | SRS trace |
|---|---|
| Problem statement, scope, and objectives | Sections 1–2 |
| Methodology and comparison baseline | Section 2.2 |
| System analysis and design | Sections 2–3 |
| Requirements, priorities, and interfaces | Section 4 |
| Measurable quality and responsible use | Sections 5–6 |
| Implementation status and test evidence | Section 7 |
| Changes from Proposal Defense | Section 8 |

## 3. External Interfaces

### 3.1 REST and Browser Routes

| Route | Method | Purpose | Actual status |
|---|---|---:|---|
| `/api/auth/register`, `/api/auth/login`, `/api/auth/logout`, `/api/auth/me` | POST/GET | Account and cookie sessions | Implemented |
| `/api/health` | GET | Configured-provider status | Implemented |
| `/api/run` | POST | Upload `.ppt`, `.pptx`, `.pdf`, or `.docx`; run the selected approach, defaulting to Title Hybrid | Implemented |
| `/api/uploads/check` | POST | Check whether a successful upload has the same SHA-256 fingerprint | Implemented |
| `/api/history`, `/api/history/{run_id}` | GET | List main-scope Title Hybrid runs and open saved transformations by ID | Implemented |
| `/api/metrics` | GET | Saved run and request metrics | Implemented |
| `/api/evaluation/benchmarks` | POST/GET | Start/list benchmarks | Implemented |
| `/api/evaluation/benchmarks/{id}` and `/results.csv` | GET | Read/export a benchmark | Implemented |
| `/api/evaluation/reviews` and reviewer routes | POST/GET/PUT | Blind study setup, ratings, submissions, results | Implemented |
| `/docs` | GET | FastAPI OpenAPI UI | Implemented |

### 3.2 Result and Metrics Shape

A successful `/api/run` result includes `ids`, `missing`, `details_missed`, `pyramid`, `plan_text`, `slides`, `visuals`, `ocr_warning`, `meta`, `run_id`, `source_name`, and `transformed_at`. Metrics include stage timings, provider attempts, cache hits, retries, prompt bytes, token counts, cost, and bottleneck information.

## 4. Requirements

Priorities: **Must-Have** is required for the Mid Defense MVS; **Should-Have** is important but not needed for core value; **Could-Have** is optional. Status is based on repository code/tests, not claimed performance.

| ID | Requirement | Priority | Status | Verification |
|---|---|---|---|---|
| FR-1 | Accept one `.ppt`, `.pptx`, `.pdf`, or `.docx` and return 400 for unsupported input. | Must-Have | Implemented | TC-01 |
| FR-2 | Extract PowerPoint slide text/tables/groups, PDF page text, and DOCX paragraph/table text into stable units; benchmark ranges use page/slide numbers, with DOCX fixed to 1–1. | Must-Have | Implemented | TC-02 |
| FR-3 | Preserve PowerPoint pictures and attempt local OCR without dropping visuals on OCR failure; report unsupported image-only content in PDF/DOCX. | Should-Have | Implemented with format limits | TC-03 |
| FR-4 | Never silently omit a slide lacking readable text; return a placeholder unit. | Must-Have | Implemented | TC-04 |
| FR-5 | Detect formulas and bold terms for retention checking. | Must-Have | Implemented | TC-05 |
| FR-6 | Implement Single prompt as the full-deck LLM baseline. | Must-Have | Implemented | TC-06 |
| FR-7 | Implement Stepwise pyramid generation. | Must-Have | Implemented | TC-07 |
| FR-8 | Implement Title Hybrid local grouping plus model refinement. | Should-Have | Implemented | TC-08 |
| FR-9 | Implement MiniLM Embedding Hybrid grouping. | Should-Have | Implemented | TC-09 |
| FR-10 | Implement Retrieval Hybrid evidence selection. | Should-Have | Implemented | TC-10 |
| FR-11 | Implement zero-model-call Local-only as a rule-based reference. | Must-Have | Implemented | TC-11 |
| FR-12 | Return every pyramid node with question text and valid source units, removing invented/duplicate IDs. | Must-Have | Implemented | TC-12 |
| FR-13 | Re-ask for placement of missing IDs at bounded retries and report residual misses. | Must-Have | Implemented | TC-13 |
| FR-14 | Check formula and bold-term exact/normalized retention and return `details_missed`. | Must-Have | Implemented | TC-14 |
| FR-15 | Generate a slide plan using the selected local or LLM planner and preserve source coverage. | Must-Have | In Progress / MVS | TC-15 |
| FR-16 | Fall back from a failed LLM slide plan to a deterministic local plan. | Must-Have | Implemented | TC-15 |
| FR-17 | Render source images and generated content in the result viewer. | Should-Have | Implemented | TC-16 |
| FR-18 | Save successful and failed metrics; save successful transformations as JSON. | Must-Have | Implemented | TC-17 |
| FR-19 | List main-scope Title Hybrid runs and reopen saved transformations by ID. | Should-Have | Implemented | TC-18 |
| FR-20 | Report provider key availability and supported configured providers. | Should-Have | Implemented | TC-19 |
| FR-21 | Support provider fallback, retry limits, retry waits, and disk response caching. | Should-Have | In Progress / MVS | TC-20 |
| FR-22 | Pin benchmark providers/models and reject substituted served models. | Must-Have | Implemented | TC-21 |
| FR-23 | Run repeated benchmarks with the same extraction source and export CSV/JSON. | Must-Have | Implemented | TC-22 |
| FR-24 | Run optional local/LLM planner A/B comparison. | Should-Have | Implemented | TC-23 |
| FR-25 | Support source-fidelity, blind review, and benchmark quality fields. | Must-Have | In Progress / MVS | TC-24 |
| FR-26 | Support loopback shared-identity sign-in and owner-scoped benchmarks/reviews. | Should-Have | Implemented | TC-25 |
| FR-27 | Export standalone HTML/.pptx deck. | Could-Have | Planned | TC-32 |
| FR-28 | Automatic ARI/AMI scoring against a gold set. | Could-Have | Planned | TC-33 |
| FR-29 | Context-window budgeting and long-deck chunking. | Should-Have | In Progress / MVS | TC-30 |
| FR-30 | Update/revision request handling and course-level organization. | Could-Have | Planned | TC-34 |

## 5. Non-Functional Requirements

| ID | Requirement | Measurable target | Status |
|---|---|---|---|
| NFR-1 | **Security:** API keys exist only in `.env` or environment variables and are not returned by APIs. | 0 key values in repository files, API responses, and logs tested. | In Progress / MVS |
| NFR-2 | **Upload security:** reject unsupported files and limit benchmark uploads. | 100% of unsupported extensions return 400; benchmark payload >30 MB returns 400. | Implemented in current routes |
| NFR-3 | **Network exposure:** document and use loopback binding for local MVS. | Default launch is `127.0.0.1:8000`; hosted deployment needs auth/TLS. | Implemented/configurable |
| NFR-4 | **Privacy:** uploaded deck content is disclosed before external-provider use. | README/UI states third-party provider transmission; no provider call is made by Local-only. | In Progress / MVS |
| NFR-5 | **Local access:** loopback sign-in accepts any non-empty username/password and maps them to the shared local identity. | `test_local_sign_in_accepts_any_credentials_for_one_shared_account`; this bypass is loopback-only. | Implemented |
| NFR-6 | **Reliability:** residual missing units are reported; they are never presented as placed. | 100% of extracted IDs equal placed IDs plus `missing` in test data. | Implemented |
| NFR-7 | **Reliability:** invalid, duplicate, and invented IDs do not enter the cleaned pyramid. | Unit test TC-12/TC-13 must pass for seeded invalid/duplicate/missing values. | Implemented |
| NFR-8 | **Provider resilience:** at least one fallback provider is attempted according to configured lane order. | With pinned-provider tests and provider failures, the next configured provider is attempted or a clear 502/LLM error is returned. | In Progress / MVS |
| NFR-9 | **Cache correctness:** normal mode may cache disk responses; pinned benchmarks must bypass cache. | Pinned test makes zero cache hits and rejects model mismatch. | Implemented |
| NFR-10 | **Performance:** report, rather than promise, total and per-stage timing. | Each run/benchmark records extraction, question-tree, validation, plan, request, retry, and bottleneck timings. | Implemented |
| NFR-11 | **Performance:** Local-only transformation shall make zero provider requests. | TC-11 records `request_count = 0`; no provider key is required. | Implemented |
| NFR-12 | **Usability:** primary upload-to-result flow shall work with the default method without requiring a selection. | Test: a student opens Home, selects one supported file, and clicks Transform; Title Hybrid is used. | Implemented |
| NFR-13 | **Maintainability:** prompts and methods are modular and text-backed. | Each method implementation is separate; prompts live in `app/prompts/`. | Implemented |
| NFR-14 | **Maintainability:** benchmark metrics remain reproducible. | A report pins provider/model/endpoint/output limit; cache is bypassed for pinned runs. | Implemented |
| NFR-15 | **Ethical use:** output is identified as a study aid, not a factual-validation or grading system. | SRS/UI documentation identifies coverage and missed-detail limitations. | In Progress / MVS |
| NFR-16 | **Legal/IP:** only user-authorized supported document content is processed; provider terms and library licenses are reviewed. | Upload policy and third-party provider notice documented; [final license review pending]. | Planned at submission level |
| NFR-17 | **Quality:** the MVS shall report source coverage and exact detail misses for every completed run. | `ids`, `missing`, `details_missed`, and quality fields are present or the run is failed. | Implemented |
| NFR-18 | **Measurement target:** placement, detail, and engagement benchmarks require measured evidence before numeric acceptance targets are claimed. | [Target values and number of decks/raters to confirm after benchmark]. | Planned |

## 6. Use Cases

| ID | Actor | Flow | Exceptions | Requirements |
|---|---|---|---|---|
| UC-1 | Student | Upload `.ppt`, `.pptx`, `.pdf`, or `.docx`; the main workflow uses the selected method and opens the result. | Unsupported file 400; `.ppt` without LibreOffice or Windows PowerPoint reports its requirement; provider failure 502; no units 400. | FR-1–FR-15 |
| UC-2 | Researcher | Start benchmark, select repeats/model/method, inspect CSV/JSON. | Missing key, unpinned model, duplicate method, or active job rejection. | FR-22–FR-24 |
| UC-3 | Review owner | Create blind review from successful benchmark plans. | Incomplete benchmark or mismatched settings 400. | FR-25 |
| UC-4 | Reviewer | Open bearer-link task, rate plans and submit. | Results remain locked until every invite submits. | FR-25 |
| UC-5 | Student | Sign in on loopback, list main-scope Title Hybrid runs, and reopen a result. | Evaluation runs remain outside main history; missing result 404. | FR-18–FR-19, FR-26 |

## 7. Requirement-to-Test Traceability

Latest local test run: **17 repository tests passed; 0 failed**.

- Test suite: `python -m unittest discover -s tests -v`.

| Test ID | Linked requirements | Level | Repository test/action | Pass/fail criteria | Status |
|---|---|---|---|---|---|
| TC-01 | FR-1, NFR-2 | Integration | `test_upload_route_accepts_each_supported_extension_and_rejects_others` | Four supported extensions accepted; unsupported extensions return clear 400. | Passed |
| TC-02 | FR-2, FR-4 | Unit/integration | `test_pdf_extracts_text_and_respects_page_range`; `test_docx_extracts_paragraphs_tables_and_bold_terms` | Text and tables become stable source units; requested PDF page range is honored. | Passed for PDF/DOCX; PPTX has partial suite coverage |
| TC-03 | FR-3 | Unit | Picture/OCR extraction test | Visual preserved; OCR warning/error is not fatal. | Not started |
| TC-04 | FR-4 | Unit | `test_pdf_without_selectable_text_returns_page_placeholder` | Textless PDF page returns an explicit placeholder and warning. | Passed for PDF; PPTX slide placeholder not directly tested |
| TC-05 | FR-5, FR-14 | Unit | Seed formula/term retention test | Missed formula/term is listed in `details_missed`. | Not started |
| TC-06 | FR-6 | Unit/integration | `test_local_pipeline_and_quality_metrics`/single modules | Valid question pyramid and quality metrics. | Single itself not run live; local quality passed |
| TC-07 | FR-7 | Unit/integration | Stepwise implementation; no direct repository test | Valid hierarchy and coverage report. | Not started |
| TC-08 | FR-8 | Unit | Title Hybrid `_source_slides`/`_group` behavior | Adjacent groups are stable and every source ID is hydrated. | Partial; nested/hydration tests passed |
| TC-09 | FR-9 | Unit | Embedding grouping with MiniLM | Embedding call or clear LLMError; no source ID loss. | Not started |
| TC-10 | FR-10 | Unit | Retrieval evidence and hydration | Exact/semantic evidence selection stays linked to source IDs. | Not started |
| TC-11 | FR-11, NFR-11 | Unit | `test_local_pipeline_and_quality_metrics` | Success; `source_coverage = 1`; `request_count = 0`; local plan. | Passed |
| TC-12 | FR-12 | Unit | `test_hybrid_hydrates...`; coverage cleanup test | Invalid/duplicate IDs removed; unknown counts reported. | Passed |
| TC-13 | FR-13 | Unit | `test_coverage_repair_cannot_duplicate_already_placed_ids` | Missing ID repaired once; duplicate not recreated. | Passed |
| TC-14 | FR-14 | Unit | Formula/detail retention checks | Exact formula/term miss list is correct. | Partial suite coverage |
| TC-15 | FR-15, FR-16 | Unit/integration | `test_local_floyd_plan_starts_with...`; local and LLM plan code | Plan contains source content and local fallback on LLM failure. | Partial |
| TC-16 | FR-17 | System/UI | Result viewer/visual rendering | Cards show generated content and original pictures. | Not started |
| TC-17 | FR-18 | Unit/integration | Metrics and result JSON code; benchmark test | Success/failure metrics and JSON files are saved. | Partial |
| TC-18 | FR-19 | Integration | `test_main_history_only_lists_title_hybrid_from_main_storage`; `/api/history` routes | Main history lists only Title Hybrid runs and does not expose evaluation runs. | Passed |
| TC-19 | FR-20 | Integration | `/api/health` provider status | Boolean key status matches environment. | Not started |
| TC-20 | FR-21 | Unit/integration | Provider retry/cache implementation | Normal cache hit avoids call; provider fallback is bounded. | Partial implementation; no full test |
| TC-21 | FR-22 | Unit | `test_pinned_run_rejects_a_substituted_model_and_bypasses_cache` | Model mismatch raises; cache bypass and served model are recorded. | Passed |
| TC-22 | FR-23 | Integration/system | Local benchmark workflow plus CSV/JSON export | Benchmark finishes and exports `results.csv`/`results.json`. | Passed |
| TC-23 | FR-24 | Unit | Planner A/B implementation | Both local and LLM planners compare same pyramid. | Not started |
| TC-24 | FR-25 | Integration | `test_blind_ratings_unlock_only_after_every_reviewer_submits` | Every reviewer submits before unlock; evidence required for issues. | Passed |
| TC-25 | FR-26 | Unit/integration | Auth/storage implementation; no direct suite view | Registration/session/token and owner isolation meet tests. | Not started by suite |
| TC-26 | FR-26, NFR-5 | Integration | Owner isolation in evaluation workflow | User cannot read another owner's benchmark/review. | Partially asserted in passing workflow |
| TC-27 | NFR-8 | Integration | Mock provider failures | Bounded fallback or clear provider error. | Not started |
| TC-28 | NFR-10, NFR-11 | Unit | Bottleneck/retry metric test | Retry wait differs from request time; bottleneck stage recorded. | Passed |
| TC-29 | NFR-1 | Security | Secret scan and key-in-response review | No real API key in repository/results/responses. | Not started |
| TC-30 | FR-29, NFR-10 | System | Prompt-byte budget/long-deck benchmark | Oversized prompt behavior is explicit; stage timings are complete. | Not started |
| TC-31 | NFR-12 | Acceptance | Student demo task | Target: unaided upload-to-result; no current measured result exists. | Not started |
| TC-32 | FR-27 | System | `.pptx` or standalone HTML export | Planned feature opens in intended target format. | Planned |
| TC-33 | FR-28 | System | ARI/AMI against gold set | Gold set and numeric target are absent. | Planned |
| TC-34 | FR-30 | System | Revision/course-level workflows | Behavior is absent until implementation. | Planned |

### Test Summary

| Status | Count |
|---|---:|
| Passed repository tests | 17 |
| Failed repository test | 0 |
| Partial/not started or planned verification | 24 rows include partial, not started, or planned cases |

The suite's 17 passed tests include PDF/DOCX extraction, API extension validation, local pipeline quality, hybrid hydration/nested branches, coverage cleanup, pinned model mismatch/cache bypass, benchmark workflow, blind-review submission, and unpinned benchmark validation. This section does not claim real-provider performance or real-deck quality results.

## 8. Change Log Since Proposal Defense

[Proposal Defense baseline details must be confirmed against the submitted proposal/presentation.]

| ID | Area | Proposal Defense placeholder/baseline | Mid Defense implementation | Status |
|---|---|---|---|---|
| CL-1 | Stack | [PD framework/database baseline] | FastAPI, static HTML/JS, JSON/SQLite; no database server | Implemented |
| CL-2 | LLM | [PD provider/model] | OpenRouter/Gemini/Groq/Mistral/OpenCode, pinned benchmark model support | Implemented |
| CL-3 | Methods | [PD method list] | Single prompt, Stepwise, Title Hybrid, Embedding Hybrid, Retrieval Hybrid, and Local-only | Implemented; provider-dependent |
| CL-4 | Coverage | [PD coverage claim] | ID cleaning, bounded re-placement, missing-ID reporting | Implemented |
| CL-5 | Fidelity | [PD detail claim] | Formula and bold-term exact/normalized checks | Implemented |
| CL-6 | Evaluation | [PD scoring/protocol] | Determinative metrics and blind-review workflow; ARI/AMI/gold engagement module absent | Partial |
| CL-7 | UI | [PD UI description] | Home, result, Engineering, evaluation, review, login pages | Implemented |
| CL-8 | Accounts | [PD account scope] | SQLite users/sessions and evaluation owner isolation | Implemented |
| CL-9 | Export | [PD export scope] | CSV benchmark/review exports; no standalone HTML or `.pptx` export found | Planned/partial |
| CL-10 | NFR | [PD NFR baseline] | Security/privacy/measurable requirements added | Added |

## 9. Open Items

- [ ] Confirm project title, Group ID, names, registration numbers, supervisor, and co-supervisor.
- [ ] Insert and verify Proposal Defense date and baseline details.
- [ ] Fix the failing benchmark integration test or adjust its polling/job-state behavior.
- [ ] Run real-provider benchmarks for all implemented methods using pinned models.
- [ ] Add a working engagement scoring module or keep human-blind ratings as the only engagement evidence.
- [ ] Decide ARI/AMI gold-set data, primary unit-placement policy, rater count, and acceptance targets.
- [ ] Run upload/OCR/security/usability/long-deck tests and record evidence.
- [ ] Decide whether standalone HTML/.pptx export remains out of scope.
