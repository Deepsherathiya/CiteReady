# CiteReady

**Will AI answer engines quote this page?** CiteReady audits one web page against the question it should answer and estimates how likely ChatGPT, Perplexity or Google AI Overviews are to retrieve and quote it.

**Live:** https://citeready-puce.vercel.app

Given a URL and a target query, it returns:

- a **GEO Readiness Score (0–100)** built from visible, explainable components, never a number an LLM chose
- the page's **most quotable passage** for the query
- **concrete fixes**: vague claims to sharpen (quotes verified word for word), missing subtopics, suggested FAQs, an answer-first intro
- a **client-ready report**: PDF (browser print), editable DOCX, Markdown, JSON

> Status: built and deployed. The evaluation on a hand-labelled set of 24 pages (accuracy, hit@k, ablations, latency) is in progress and will be reported here with real numbers only.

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

Weights are v1 design heuristics. Relevance thresholds are provisional until calibrated on the labelled set; every response says so (`score.calibrated`).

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
