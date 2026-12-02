import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import evaluate_p14_full_retrieval_context as runner


class P14FullRetrievalContextTests(unittest.TestCase):
    def test_p14_qa_failure_summary_matches_sanitized_historical_report(self):
        root = Path(__file__).resolve().parents[1]
        report = json.loads(
            (root / "reports/p14-challenge-20261023.json").read_text(encoding="utf-8")
        )["model_reviewed"]["cases"]
        cases = {case["id"]: case for case in report}
        p14_01 = cases["P14-01"]
        p14_02 = cases["P14-02"]

        self.assertFalse(p14_01["answered"])
        self.assertEqual(p14_01["status"], "abstained")
        self.assertEqual(p14_01["rejected_claims"], 2)
        self.assertEqual(p14_01["diagnostics"]["refusal_stage"], "synthesis_or_review")
        self.assertTrue(p14_02["answered"])
        self.assertTrue(p14_02["coverage_complete"])
        self.assertEqual(p14_02["status"], "generated_claims_reviewed")

        readme = (root / "README.md").read_text(encoding="utf-8")
        learning_note = (
            root / "docs/learning/p14-full-retrieval-context-2026-12-02.md"
        ).read_text(encoding="utf-8")
        self.assertNotIn("P14-02 隔离检索引文齐全但旧 QA false abstention", readme)
        self.assertIn("P14-01 的生成遗漏与审查误拒无法由现有记录区分", readme)
        self.assertIn("**P14-01**", learning_note)
        self.assertIn("**P14-02**", learning_note)

    def test_inputs_bind_exact_twelve_questions_to_manifest_and_gold_hash(self):
        manifest, rows, manifest_sha, gold_sha = runner._load_inputs()

        self.assertEqual(len(rows), 12)
        self.assertEqual(manifest["question_count"], 12)
        self.assertEqual(len(manifest_sha), 64)
        self.assertEqual(len(gold_sha), 64)
        self.assertEqual(set(manifest["documents"]), {
            "study-a.pdf", "study-b.pdf", "study-c.pdf", "study-d.pdf"
        })

    def test_report_is_retrieval_only_and_does_not_copy_gold_answers_or_quotes(self):
        fake_hits = [{"sha256": "a" * 64, "pdf_page": 1,
                      "text": "synthetic retrieved text", "chunk_id": "chunk-1"}]
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "report.json"
            with patch.object(runner, "index_selection", return_value={
                "selected": 4, "added": 4, "sections": 4, "chunks": 20
            }), patch.object(runner, "retrieve", return_value=fake_hits) as retrieve:
                report = runner.run(output)

            self.assertEqual(retrieve.call_count, 49)
            self.assertEqual(report["question_count"], 12)
            self.assertEqual(len(report["cases"]), 48)
            self.assertEqual(report["model_calls"], 0)
            self.assertFalse(report["answer_correctness_evaluated"])
            self.assertFalse(report["abstention_correctness_evaluated"])
            self.assertEqual(report["visible_development_rewrite_probe"]["case_id"], "P14-07")
            self.assertTrue(report["visible_development_rewrite_probe"]["tuned_on_visible_development_case"])
            self.assertFalse(report["visible_development_rewrite_probe"]["production_query_rewrite_changed"])
            serialized = output.read_text(encoding="utf-8")
            self.assertNotIn("expected_answer", serialized)
            self.assertNotIn('"quote"', serialized)
            self.assertNotIn("failed shipments", serialized)


if __name__ == "__main__":
    unittest.main()
