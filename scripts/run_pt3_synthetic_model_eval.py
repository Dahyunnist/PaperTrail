"""Fail-closed preflight for the frozen synthetic PT3 set; never runs inference."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from papertrail.synthetic_eval import (
    PROJECT_MODEL_CAP_USD,
    read_deepseek_balance_usd,
    run_preflight,
)

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preflight-only", action="store_true", required=True,
                        help="required: this command does not run model inference")
    parser.add_argument("--manifest", type=Path,
                        default=ROOT / "evals/pt3-synthetic-manifest-20261023.json")
    parser.add_argument("--gold", type=Path,
                        default=ROOT / "evals/pt3-synthetic-gold-20261023.jsonl")
    parser.add_argument("--ledger", type=Path,
                        default=ROOT / ".local/pt-master-usage-rebuilt-v2-20261111.json")
    parser.add_argument("--cap-usd", type=float, default=PROJECT_MODEL_CAP_USD)
    args = parser.parse_args()

    result = run_preflight(ROOT, args.manifest, args.gold, args.ledger,
                           read_deepseek_balance_usd, args.cap_usd)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result["status"] == "preflight_passed_no_inference_run" else 2


if __name__ == "__main__":
    raise SystemExit(main())
