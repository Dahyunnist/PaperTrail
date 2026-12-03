import hashlib
import json
from pathlib import Path

import pytest

import papertrail.synthetic_eval as synthetic_eval
from papertrail.synthetic_eval import (
    build_model_payload, full_run_reserve, preflight_balance, preflight_ledger,
    run_preflight, validate_cap, verify_frozen_inputs,
)


def _frozen_fixture(tmp_path: Path, monkeypatch) -> tuple[Path, Path, Path]:
    root = tmp_path
    fixtures = root / "evals/fixtures/pt3-synthetic"
    fixtures.mkdir(parents=True)
    (fixtures / "alpha.pdf").write_bytes(b"synthetic pdf fixture")
    gold = root / "evals/gold.jsonl"
    gold.parent.mkdir(parents=True, exist_ok=True)
    gold.write_text("".join(json.dumps({"question": f"Synthetic Q {i}", "answer": "Synthetic A"}) + "\n"
                             for i in range(6)), encoding="utf-8")
    manifest = root / "evals/manifest.json"
    document = {"source_type": "synthetic_only", "cloud_evaluation_allowed": True,
                "gold_file": gold.name, "gold_sha256": hashlib.sha256(gold.read_bytes()).hexdigest(),
                "question_count": 6,
                "sources": {"alpha.pdf": hashlib.sha256((fixtures / "alpha.pdf").read_bytes()).hexdigest()}}
    manifest.write_text(json.dumps(document), encoding="utf-8")
    monkeypatch.setattr(synthetic_eval, "MANIFEST_SHA256",
                        hashlib.sha256(manifest.read_bytes()).hexdigest())
    return root, manifest, gold


def test_frozen_synthetic_hashes_and_payload_allowlist(tmp_path, monkeypatch):
    root, manifest, gold = _frozen_fixture(tmp_path, monkeypatch)
    hashes = verify_frozen_inputs(root, manifest, gold)
    assert hashes["question_count"] == 6
    assert len(hashes["source_sha256"]["alpha.pdf"]) == 64
    payload = build_model_payload(
        {"source_type": "synthetic_only", "question": "Synthetic Q",
         "answer": "DO NOT SEND", "gold": "DO NOT SEND"},
        [{"source_type": "synthetic_only", "text": "Synthetic evidence",
          "sha256": "a" * 64, "page": 1, "path": "private/path.pdf"}],
    )
    serialized = json.dumps(payload)
    assert set(payload) == {"question", "evidence"}
    assert "DO NOT SEND" not in serialized and "private/path.pdf" not in serialized


def test_frozen_pdf_or_manifest_mutation_is_rejected(tmp_path, monkeypatch):
    root, manifest, gold = _frozen_fixture(tmp_path, monkeypatch)
    (root / "evals/fixtures/pt3-synthetic/alpha.pdf").write_bytes(b"changed")
    with pytest.raises(ValueError, match="PDF hash mismatch"):
        verify_frozen_inputs(root, manifest, gold)


def test_blocked_ledger_stops_before_any_balance_or_model_call(tmp_path):
    ledger = tmp_path / "ledger.json"
    ledger.write_text(json.dumps({"schema_version": 2, "status": "blocked",
                                  "model_calls_allowed": False,
                                  "block_reasons": ["unattributed_master_snapshot_requests"]}),
                      encoding="utf-8")
    with pytest.raises(RuntimeError, match="unattributed_master_snapshot_requests"):
        preflight_ledger(ledger, 0.75, 0.1)


def test_preflight_reserves_within_project_cap_without_exposing_credentials():
    result = preflight_balance(lambda: 0.30, 2.25, 0.25)
    assert result == {"cap_usd": 2.25, "reserve_usd": 0.25,
                      "available_usd": 0.30, "can_run": True}
    with pytest.raises(ValueError, match=r"project \$2\.25 cap"):
        validate_cap(2.26)


def test_full_four_arm_peak_reserve_uses_all_per_turn_calls():
    assert full_run_reserve(6) == 2.322432


def test_over_cap_run_does_not_read_provider_balance(tmp_path, monkeypatch):
    root, manifest, gold = _frozen_fixture(tmp_path, monkeypatch)
    ledger = tmp_path / "ledger.json"
    ledger.write_text(json.dumps({"schema_version": 2, "status": "blocked",
                                  "model_calls_allowed": False,
                                  "block_reasons": ["unattributed_master_snapshot_requests"]}),
                      encoding="utf-8")
    calls = []
    result = run_preflight(root, manifest, gold, ledger,
                           lambda: calls.append("balance") or 99.0)
    assert result["block_reasons"] == [
        "full_run_peak_reserve_exceeds_project_cap", "local_usage_ledger_blocks_calls"
    ]
    assert result["ledger_block_reasons"] == ["unattributed_master_snapshot_requests"]
    assert result["model_calls"] == 0
    assert result["external_provider_requests"] == 0
    assert calls == []
