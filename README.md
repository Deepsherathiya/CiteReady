# CiteReady

**Will AI answer engines quote this page?** CiteReady audits one web page against the question it should answer and estimates how likely ChatGPT, Perplexity or Google AI Overviews are to retrieve and quote it.

**Live:** https://citeready-puce.vercel.app

Given a URL and a target query, it returns:

- a **GEO Readiness Score (0–100)** built from visible, explainable components, never a number an LLM chose
- the page's **most quotable passage** for the query
- **concrete fixes**: vague claims to sharpen (quotes verified word for word), missing subtopics, suggested FAQs, an answer-first intro
- a **client-ready report**: PDF (browser print), editable DOCX, Markdown, JSON

## Evaluation

17 real pages (explainers, product pages, docs), one target query each, labelled by hand and blind
(no model output shown while labelling). Page HTML is frozen by SHA-256 so labels and runs use the
same bytes. Run: [`eval/runs/20261215-222423-baseline`](eval/runs/20261215-222423-baseline/report.md), every page audited twice.

| Metric | Result | n |
|---|---|---|
| Verdict agreement ("answers the query directly") | **75%** (TP 7, TN 5, FP 4, FN 0) | 16 |
| Best passage, dense ranking: hit@1 / hit@3 / MRR | **54% / 85% / 0.73** | 13 |
| Best passage, lexical-overlap ranking (ablation) | 31% / 62% / 0.50 | 13 |
| LLM's best-passage pick matches the label | 69% | 13 |
| Structured output valid on first try | **100%** | 16 |
| Latency per audit, excl. fetch (median / p90) | 16 s / 45 s | 17 |
| Score change between two runs (median / max) | 2 / 12 points | 17 |

- Dense retrieval beats lexical overlap on every ranking metric, which supports the PRD's choice of embeddings over BM25 for single-page retrieval.
- The LLM errs towards "yes" (4 false positives, 0 false negatives): it is generous about whether a page answers the query.
- Labelled best passages score higher cosine than the rest (AUC 0.85); the strong-match threshold (0.70) and the score ramp (0.67–0.77) are now calibrated from this run instead of guessed.
- Worst-case latency comes from model overload and the fallback model; 6 of 16 analyses used the fallback.
- Small sample, one annotator: treat these as indicative, not definitive.

## How it works

```
URL + query
  → validate + SSRF guard (public IPs only, re-checked on every redirect, DNS pinned)
  → fetch (10 s, 5 MB cap) → extract (trafilatura + BeautifulSoup)
  → 12 deterministic rule checks
  → heading-based chunking (no overlap)
  → Gemini embeddings → cosine ranking in numpy
  → Gemini analysis: JSON schema → Pydantic validation → 1 retry → quote and heading checks
  → score = sum of 5 weighted components (each item returned with its reason)
```

| Layer | Choice |
|---|---|
| Frontend | Plain HTML, CSS custom properties, vanilla JS (no build step) |
| Backend | FastAPI on a Vercel Python function |
| Extraction | trafilatura (main text) + BeautifulSoup (structure, meta, JSON-LD) |
| Retrieval | `gemini-embedding-001` (768-dim), cosine in numpy, no vector DB |
| Analysis | `gemini-3.5-flash-lite` with structured output; `gemini-3.1-flash-lite` fallback when overloaded |
| Reports | PDF via print stylesheet; DOCX via python-docx |

No LangChain or LlamaIndex: every step is plain Python you can read.

## Score

| Component | Points | From |
|---|---|---|
| Query relevance | 25 | top cosine, strong-match count, "answers directly" verdict |
| Extractability & structure | 25 | heading hierarchy, question headings, FAQ, passage length, single H1 |
| Evidence & specificity | 20 | passages with figures, outbound citations, verified vague claims |
| Credibility signals | 15 | author, date, JSON-LD, title, meta description |
| Topic coverage | 15 | missing subtopics, query-term coverage |

Weights are v1 design heuristics. Relevance thresholds are calibrated on the labelled set (see Evaluation).

## Run locally

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
copy .env.example .env    # then add your GEMINI_API_KEY
.venv\Scripts\python scripts\dev.py          # http://localhost:8787
.venv\Scripts\python -m pytest               # offline tests, no API calls
.venv\Scripts\python scripts\try_page.py https://example.com/page --query "your question" --analyze
```

## Limitations

- Readiness is estimated; actual AI citations are not measured.
- JavaScript-rendered pages are detected and rejected, not rendered.
- Score weights are heuristic (v1); the eval set is small and labelled by one person.
- Rate limited to 5 audits per hour per IP (Gemini free tier).
