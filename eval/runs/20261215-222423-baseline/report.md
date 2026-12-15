# Eval run 20261215-222423-baseline

- Pages run: 17 · labelled: 0 · repeats: 2
- Models: embeddings `gemini-embedding-001`, LLM `gemini-3.5-flash-lite` (fallback `gemini-3.1-flash-lite`)
- Labels: one annotator; page snapshots fixed by SHA-256 in eval/pages.json

| Metric | Result | n |
|---|---|---|
| Schema valid on first try | 100% (0 partial) | 16 |
| Latency, no fetch (median / p90) | 15.99 s / 45.18 s | 17 |
| Score range across repeats (median / max) | 2 / 12 pts; 1 verdict flips | 17 |

## Calibration

- Labelled best passage vs other passages, cosine AUC: None
- Suggested strong-match threshold (max Youden J): None
- Top cosine on answering pages: []
- Top cosine on non-answering pages: []
- Verdict from top cosine alone: cut-off None, AUC None
- Current thresholds: {'floor': 0.6, 'ceil': 0.8, 'strong_match': 0.72}

LLM models used: {'gemini-3.1-flash-lite': 6, 'gemini-3.5-flash-lite': 10} · fallback used on 6 page(s) · quotes dropped 0 · subtopics dropped as already covered 1
