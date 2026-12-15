# Eval run 20261215-222423-baseline

- Pages run: 17 · labelled: 17 · repeats: 2
- Models: embeddings `gemini-embedding-001`, LLM `gemini-3.5-flash-lite` (fallback `gemini-3.1-flash-lite`)
- Labels: one annotator; page snapshots fixed by SHA-256 in eval/pages.json

| Metric | Result | n |
|---|---|---|
| Verdict agreement (answers directly) | 75% (TP 7, TN 5, FP 4, FN 0) | 16 |
| Best passage, dense ranking hit@1 / hit@3 / MRR | 54% / 85% / 0.727 | 13 |
| Best passage, lexical ranking hit@1 / hit@3 / MRR (ablation) | 31% / 62% / 0.5 | 13 |
| LLM best-passage agreement | 69% | 13 |
| Schema valid on first try | 100% (0 partial) | 16 |
| Latency, no fetch (median / p90) | 15.99 s / 45.18 s | 17 |
| Score range across repeats (median / max) | 2 / 12 pts; 1 verdict flips | 17 |

## Calibration

- Labelled best passage vs other passages, cosine AUC: 0.846
- Suggested strong-match threshold (max Youden J): {'threshold': 0.6976, 'j': 0.655, 'tpr': 0.923, 'fpr': 0.268}
- Top cosine on answering pages: [0.6976, 0.7181, 0.7361, 0.7406, 0.7446, 0.7645, 0.77]
- Top cosine on non-answering pages: [0.6721, 0.6839, 0.6889, 0.6915, 0.6996, 0.7035, 0.7295, 0.733, 0.7377, 0.7552]
- Verdict from top cosine alone: cut-off {'threshold': 0.7361, 'j': 0.514, 'tpr': 0.714, 'fpr': 0.2}, AUC 0.8
- Current thresholds: {'floor': 0.6, 'ceil': 0.8, 'strong_match': 0.72}

LLM models used: {'gemini-3.1-flash-lite': 6, 'gemini-3.5-flash-lite': 10} · fallback used on 6 page(s) · quotes dropped 0 · subtopics dropped as already covered 1
