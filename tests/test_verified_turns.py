from papertrail.qa import _term_overlap
from scripts.demo_verified_turns import run


def test_versioned_followup_and_abstention(tmp_path):
    result = run(tmp_path)
    first, second = result["turns"]
    assert first["sha256"] != second["sha256"]
    assert second["followup"] and second["stale_rejected"]
    assert all(t["citation_valid"] and t["exact_fact_supported"] for t in result["turns"])
    assert result["recall_at_5"] == result["mrr_at_5"] == 1
    assert result["refused"] and result["semantic_accuracy"] is None


def test_nominalization_does_not_double_count_or_match_unrelated_terms():
    assert _term_overlap({"adjustments", "adjustment"}, {"adjusted"}) == 1
    assert _term_overlap({"measurement"}, {"temperature"}) == 0
    assert _term_overlap({"adjustment", "adjusted"}, {"adjusted"}) == 1


def test_documented_defaults():
    from pathlib import Path
    from papertrail.cli import _parser

    args = _parser().parse_args(["ask", "--question", "synthetic"])
    readme = (Path(__file__).parents[1] / "README.md").read_text(encoding="utf8")
    assert args.mode == "bm25" and "默认 BM25" in readme
    assert not args.no_reflect
    assert "python -m scripts.demo_verified_turns" in readme
