import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import evaluate_p14_full_retrieval_context as runner


class P14FullRetrievalContextTests(unittest.TestCase):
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
