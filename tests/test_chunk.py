"""Tests for core/chunk.py."""

import re
from pathlib import Path

from core import chunk as C
from core.extract import count_words, extract, markdown_to_text

FIX = Path(__file__).parent / "fixtures"

KEYS = {"id", "heading_path", "heading_level", "heading_is_question", "position", "word_count",
        "has_numbers", "has_list", "merged_paths", "text"}


def para(n: int, tag: str = "w") -> str:
    """A paragraph of n distinct words ending in a full stop, so sentence/word checks are exact."""
    return " ".join(f"{tag}{i}" for i in range(n - 1)) + " end."


def words_of(chunks) -> list[str]:
    return [w for c in chunks for w in re.findall(r"\w+", c["text"])]


# ---------------------------------------------------------------- the article fixture


def test_article_chunks_follow_headings():
    page = extract((FIX / "article.html").read_text(encoding="utf-8"), "https://a.test/")
    chunks = C.chunk(page.main_markdown).chunks
    paths = [c["heading_path"] for c in chunks]
    assert paths[0] == ["How to choose a CRM for a small agency"]  # intro keeps the H1
    assert paths[1] == ["What does a CRM cost for small teams?"]  # H1 dropped from deeper paths
    assert ["FAQ", "Is a free CRM enough?"] in paths
    for c in chunks:
        assert set(c) == KEYS
        assert c["id"] == c["position"]
    cost = chunks[1]
    assert cost["has_numbers"] and cost["has_list"] and cost["heading_is_question"]


def test_short_answer_under_question_heading_stays_standalone():
    md = "## Is a free CRM enough?\n\n" + para(25) + "\n\n## Pricing\n\n" + para(80)
    chunks = C.chunk(md).chunks
    assert [c["heading_path"] for c in chunks] == [["Is a free CRM enough?"], ["Pricing"]]
    assert chunks[0]["heading_is_question"]


# ---------------------------------------------------------------- sections and paths


def test_heading_path_stack():
    md = "# Title\n\nintro " + para(50, "i") + "\n\n## A\n\n" + para(50, "a") + "\n\n### A1\n\n" + para(50, "b") + \
         "\n\n## B\n\n" + para(50, "c") + "\n\n#### deep note\n\n" + para(10, "d")
    chunks = C.chunk(md).chunks
    assert [c["heading_path"] for c in chunks] == [["Title"], ["A"], ["A", "A1"], ["B"]]
    assert [c["heading_level"] for c in chunks] == [1, 2, 3, 2]
    assert "deep note" in chunks[-1]["text"]  # H4 stays inside its section


def test_no_headings_still_chunks():
    chunks = C.chunk(para(100) + "\n\n" + para(100)).chunks
    assert len(chunks) == 1 and chunks[0]["heading_path"] == [] and chunks[0]["heading_level"] == 0


def test_heading_only_sections_are_dropped():
    md = "## Pricing\n\n### Starter\n\n" + para(60, "s") + "\n\n### Pro\n\n" + para(60, "p")
    chunks = C.chunk(md).chunks
    assert [c["heading_path"] for c in chunks] == [["Pricing", "Starter"], ["Pricing", "Pro"]]


# ---------------------------------------------------------------- merging


def test_small_section_merges_forward_with_both_paths():
    md = "## Tiny\n\n" + para(20, "t") + "\n\n## Next\n\n" + para(60, "n")
    chunks = C.chunk(md).chunks
    assert len(chunks) == 1
    c = chunks[0]
    assert c["heading_path"] == ["Tiny"]
    assert c["merged_paths"] == [["Tiny"], ["Next"]]
    assert "Next" in c["text"]  # the inner heading stays in the text so it still reads right
    assert c["word_count"] == 20 + 60 + 1


def test_small_last_section_merges_backward():
    md = "## First\n\n" + para(60, "f") + "\n\n## Last\n\n" + para(10, "l")
    chunks = C.chunk(md).chunks
    assert len(chunks) == 1 and chunks[0]["merged_paths"] == [["First"], ["Last"]]


def test_run_of_small_sections_keeps_merging_until_big_enough():
    md = "".join(f"## S{i}\n\n{para(15, f's{i}_')}\n\n" for i in range(4))
    chunks = C.chunk(md).chunks
    assert len(chunks) == 1 and chunks[0]["word_count"] >= C.MIN_SECTION_WORDS


# ---------------------------------------------------------------- splitting


def test_long_section_splits_at_paragraphs_without_overlap():
    paras = [para(90, f"p{i}_") for i in range(8)]  # 720 words
    md = "## Long\n\n" + "\n\n".join(paras)
    chunks = C.chunk(md).chunks
    assert len(chunks) == 3
    assert all(c["word_count"] <= C.MAX_WORDS for c in chunks)
    assert all(c["word_count"] >= C.TARGET_MIN_WORDS for c in chunks)
    assert all(c["heading_path"] == ["Long"] for c in chunks)
    # no overlap and nothing lost: every word appears exactly once, in order
    assert words_of(chunks) == re.findall(r"\w+", markdown_to_text("\n\n".join(paras)))


def test_long_paragraph_splits_at_sentences():
    sentences = " ".join(f"Sentence {i} " + " ".join(f"s{i}w{j}" for j in range(38)) + "." for i in range(12))
    chunks = C.chunk("## One block\n\n" + sentences).chunks  # 480 words, no blank lines
    assert len(chunks) == 2
    assert all(c["text"].rstrip().endswith(".") for c in chunks)  # cuts land on sentence ends
    assert all(c["word_count"] <= C.MAX_WORDS for c in chunks)


def test_giant_run_on_sentence_falls_back_to_word_windows():
    chunks = C.chunk("## Wall\n\n" + " ".join(f"x{i}" for i in range(700))).chunks
    assert all(c["word_count"] <= C.MAX_WORDS for c in chunks)
    assert sum(c["word_count"] for c in chunks) == 700


# ---------------------------------------------------------------- cap and determinism


def test_cap_at_60_chunks_and_reported():
    md = "".join(f"## Section {i}\n\n{para(60, f'c{i}_')}\n\n" for i in range(75))
    result = C.chunk(md)
    assert len(result.chunks) == C.MAX_CHUNKS
    assert result.total_before_cap == 75 and result.truncated == 15
    assert result.warnings and "first 60" in result.warnings[0]
    assert result.chunks[-1]["heading_path"] == ["Section 59"]


def test_same_input_same_chunks():
    md = (FIX / "article.html").read_text(encoding="utf-8")
    page = extract(md, "https://a.test/")
    assert C.chunk(page.main_markdown).chunks == C.chunk(page.main_markdown).chunks


def test_embedding_text_uses_last_heading():
    c = {"heading_path": ["Pricing", "Small teams"], "text": "It costs $10."}
    assert C.embedding_text(c) == "Small teams: It costs $10."
    assert C.embedding_text({"heading_path": [], "text": "Plain."}) == "Plain."


def test_word_counts_match_text():
    page = extract((FIX / "article.html").read_text(encoding="utf-8"), "https://a.test/")
    for c in C.chunk(page.main_markdown).chunks:
        assert c["word_count"] == count_words(c["text"])


def test_exact_repeats_are_dropped():
    block = para(80, "r")
    md = f"## Plans\n\n{block}\n\n## Plans\n\n{block}\n\n## Other\n\n{para(80, 'o')}"
    result = C.chunk(md)
    assert len(result.chunks) == 2 and result.duplicates_removed == 1
    assert [c["id"] for c in result.chunks] == [0, 1]  # ids stay contiguous


def test_text_before_any_heading_has_no_path():
    md = para(60, "hero") + "\n\n# Customer story\n\n" + para(60, "story")
    chunks = C.chunk(md).chunks
    assert chunks[0]["heading_path"] == [] and chunks[0]["heading_level"] == 0
    assert chunks[1]["heading_path"] == ["Customer story"]
