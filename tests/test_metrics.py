"""Tests for eval/metrics.py: every metric on hand-computed examples."""

import pytest

from eval import metrics as M


def test_accuracy_and_confusion():
    r = M.accuracy([(True, True), (True, False), (False, False), (False, True), (True, True)])
    assert r == {"n": 5, "accuracy": 0.6, "tp": 2, "tn": 1, "fp": 1, "fn": 1}
    assert M.accuracy([])["accuracy"] is None


def test_hit_at_k_and_mrr():
    ranked = [[3, 1, 2], [5, 4, 6], [7, 8, 9]]
    gold = [3, 4, 9]
    assert M.hit_at_k(ranked, gold, 1)["rate"] == pytest.approx(1 / 3, abs=1e-3)
    assert M.hit_at_k(ranked, gold, 3)["rate"] == 1.0
    assert M.mrr(ranked, gold) == pytest.approx((1 + 1 / 2 + 1 / 3) / 3, abs=1e-3)


def test_percentile_is_nearest_rank():
    values = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
    assert M.percentile(values, 50) == 5
    assert M.percentile(values, 90) == 9
    assert M.percentile([4.2], 90) == 4.2
    assert M.percentile([], 50) is None


def test_auc():
    assert M.auc([0.9, 0.8], [0.1, 0.2]) == 1.0
    assert M.auc([0.1], [0.9]) == 0.0
    assert M.auc([0.5], [0.5]) == 0.5


def test_best_threshold_separates_classes():
    r = M.best_threshold(positives=[0.80, 0.78, 0.75], negatives=[0.70, 0.66, 0.72, 0.60])
    assert r["threshold"] == 0.75 and r["tpr"] == 1.0 and r["fpr"] == 0.0 and r["j"] == 1.0


def test_precision_and_spread():
    assert M.precision([True, False, True, True]) == {"n": 4, "useful": 3, "precision": 0.75}
    assert M.spread([72, 74, 73])["range"] == 2
    assert M.spread([70])["stdev"] == 0.0


def test_compute_aggregates_a_run(monkeypatch, tmp_path):
    from eval import run_eval as R
    monkeypatch.setattr(R, "JUDGEMENTS", tmp_path / "none.csv")  # no subtopic judgements yet
    base = {"status": 200, "repeat": 0, "score": 60, "models": {"llm": "main"}, "missing_subtopics": [],
            "analysis_info": {"first_try_valid": True, "partial": False, "dropped_claims": 0, "dropped_subtopics": []},
            "timings": {"total": 10.0, "embed": 1.0, "llm": 8.0}}
    results = [
        {**base, "pid": "p01", "verdict_pred": True, "best_pred": 2, "dense_order": [2, 0, 1],
         "dense_scores": {"2": 0.8, "0": 0.7, "1": 0.65}, "lexical_order": [0, 2, 1]},
        {**base, "pid": "p02", "verdict_pred": True, "best_pred": 1, "dense_order": [0, 1],
         "dense_scores": {"0": 0.71, "1": 0.69}, "lexical_order": [1, 0], "models": {"llm": "backup"}},
    ]
    labels = {"p01": {"answers_query_directly": "yes", "best_passage_chunk_id": "2"},
              "p02": {"answers_query_directly": "no", "best_passage_chunk_id": "1"}}
    m = R.compute(results, labels, primary_llm="main")
    assert m["verdict"]["accuracy"] == 0.5 and m["verdict"]["fp"] == 1
    assert m["dense"]["hit@1"]["rate"] == 0.5 and m["dense"]["hit@3"]["rate"] == 1.0
    assert m["lexical"]["hit@1"]["rate"] == 0.5
    assert m["llm_best_passage"]["rate"] == 1.0
    assert m["fallback_used"] == 1
    assert m["calibration"]["top_cosine_answering_pages"] == [0.8]
    assert m["calibration"]["top_cosine_non_answering_pages"] == [0.71]
