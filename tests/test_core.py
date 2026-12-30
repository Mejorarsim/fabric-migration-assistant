"""Unit tests for the parts that need no database or model."""
from evals.score import first_hit_rank, hit_at_k, reciprocal_rank, summarise_retrieval
from generation.answer import REFUSAL, build_prompt, cited_numbers, is_refusal
from ingest.load import chunk_page, clean_markdown, pack, parse_front_matter, split_sections
from retrieval.search import reciprocal_rank_fusion, to_or_query


def test_front_matter_is_parsed_and_removed():
    fields, body = parse_front_matter("---\ntitle: Migrate data\nms.date: 08/19/2025\n---\n# Heading\ntext")
    assert fields == {"title": "Migrate data", "ms.date": "08/19/2025"}
    assert body.startswith("# Heading")


def test_clean_markdown_drops_platform_syntax_but_keeps_link_words():
    text = "See [the guide](guide.md). [!INCLUDE [x](y.md)]\n> [!NOTE]\n> Keep this.\n![shot](a.png)"
    cleaned = clean_markdown(text)
    assert "the guide" in cleaned and "guide.md" not in cleaned
    assert "INCLUDE" not in cleaned and "a.png" not in cleaned
    assert "Note:" in cleaned and "Keep this." in cleaned


def test_sections_follow_headings_and_ignore_hashes_in_code():
    md = "intro\n# A\none\n## B\ntwo\n```sql\n# not a heading\n```\n# C\nthree"
    sections = split_sections(md)
    assert [path for path, _ in sections] == [[], ["A"], ["A", "B"], ["C"]]
    assert "# not a heading" in sections[2][1]


def test_pack_respects_the_limit():
    body = "\n\n".join(["x" * 300] * 6)
    pieces = pack(body, limit=700)
    assert all(len(p) <= 700 for p in pieces) and len(pieces) == 3


def test_chunks_carry_the_heading_path_and_merge_short_sections():
    md = "# Title\n\n## Short\n\ntiny\n\n## Long\n\n" + ("word " * 80)
    chunks = chunk_page("Title", md)
    assert len(chunks) == 1
    heading, body = chunks[0]
    assert heading == "Title > Long" and body.startswith("tiny")


def test_or_query_keeps_each_word_once():
    assert to_or_query("Copy copy INTO, tables?") == "copy | into | tables"
    assert to_or_query("?!") == ""


def test_fusion_rewards_items_found_by_both_searches():
    assert reciprocal_rank_fusion([[1, 2, 3], [3, 4, 1]])[:2] == [1, 3]


def test_retrieval_metrics():
    rank = first_hit_rank(["a", "b", "c"], ["c", "z"])
    assert rank == 3 and hit_at_k(rank, 5) and not hit_at_k(rank, 2)
    assert reciprocal_rank(rank) == 1 / 3 and reciprocal_rank(None) == 0.0
    assert summarise_retrieval([1, 2, None, 8]) == {"questions": 4, "hit_at_5": 0.5, "mrr": 0.406}


def test_prompt_numbers_sources_and_refusals_are_detected():
    prompt = build_prompt("q?", [{"heading": "H1", "body": "b1"}, {"heading": "H2", "body": "b2"}])
    assert "[1] H1" in prompt and "[2] H2" in prompt and prompt.endswith("Question: q?")
    assert is_refusal(REFUSAL) and not is_refusal("Use COPY INTO [1].")
    assert cited_numbers("A [2]. B [1][2].") == [1, 2]
