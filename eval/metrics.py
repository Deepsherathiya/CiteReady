"""Phase 9: metric functions, kept pure (no I/O) so each one is unit-tested.

Every number in the README comes from one of these, applied to a saved run in eval/runs/.
"""

from __future__ import annotations

import math
import statistics


def accuracy(pairs: list[tuple[bool, bool]]) -> dict:
    """pairs of (predicted, labelled). Returns accuracy plus the confusion counts."""
    n = len(pairs)
    tp = sum(p and g for p, g in pairs)
    tn = sum((not p) and (not g) for p, g in pairs)
    fp = sum(p and not g for p, g in pairs)
    fn = sum((not p) and g for p, g in pairs)
    return {"n": n, "accuracy": round((tp + tn) / n, 3) if n else None, "tp": tp, "tn": tn, "fp": fp, "fn": fn}


def hit_at_k(ranked_ids: list[list[int]], gold_ids: list[int], k: int) -> dict:
    """Share of pages whose labelled best passage is in the top k of the ranking."""
    n = len(gold_ids)
    hits = sum(g in r[:k] for r, g in zip(ranked_ids, gold_ids))
    return {"n": n, "hits": hits, "rate": round(hits / n, 3) if n else None}


def mrr(ranked_ids: list[list[int]], gold_ids: list[int]) -> float | None:
    """Mean reciprocal rank of the labelled passage (1.0 = always first)."""
    if not gold_ids:
        return None
    total = sum(1 / (r.index(g) + 1) if g in r else 0.0 for r, g in zip(ranked_ids, gold_ids))
    return round(total / len(gold_ids), 3)


def percentile(values: list[float], p: float) -> float | None:
    """Nearest-rank percentile (p in 0–100): always an observed value, simple to explain."""
    if not values:
        return None
    s = sorted(values)
    rank = max(1, math.ceil(p / 100 * len(s)))
    return s[rank - 1]


def latency(values: list[float]) -> dict:
    return {"n": len(values), "median": percentile(values, 50), "p90": percentile(values, 90),
            "max": max(values) if values else None}


def auc(positives: list[float], negatives: list[float]) -> float | None:
    """Probability a random positive scores above a random negative (ties count half)."""
    if not positives or not negatives:
        return None
    wins = sum((p > n) + 0.5 * (p == n) for p in positives for n in negatives)
    return round(wins / (len(positives) * len(negatives)), 3)


def best_threshold(positives: list[float], negatives: list[float]) -> dict | None:
    """Cut-off maximising Youden's J = true-positive rate − false-positive rate.

    Used to calibrate "strong match": positives are the cosines of the labelled best passages,
    negatives the cosines of every other passage on those pages.
    """
    if not positives or not negatives:
        return None
    best = None
    for t in sorted(set(positives + negatives)):
        tpr = sum(p >= t for p in positives) / len(positives)
        fpr = sum(n >= t for n in negatives) / len(negatives)
        j = tpr - fpr
        if best is None or j > best["j"]:
            best = {"threshold": round(t, 4), "j": round(j, 3), "tpr": round(tpr, 3), "fpr": round(fpr, 3)}
    return best


def precision(judgements: list[bool]) -> dict:
    n = len(judgements)
    return {"n": n, "useful": sum(judgements), "precision": round(sum(judgements) / n, 3) if n else None}


def spread(values: list[float]) -> dict:
    """Run-to-run variation of one page's score across repeats."""
    if len(values) < 2:
        return {"n": len(values), "range": 0, "stdev": 0.0}
    return {"n": len(values), "range": max(values) - min(values), "stdev": round(statistics.stdev(values), 2)}
