"""Measure matching on labeled examples without a service, credentials or model calls."""

import argparse
import json
from pathlib import Path

from aeai_os.payments.domain import money
from aeai_os.payments.ingest import prepare
from aeai_os.payments.matching import RULE_VERSION, adjustments, find_exceptions

EXAMPLES = Path(__file__).resolve().parents[1] / "examples/payment_review/evaluation_v1.json"


def evaluate(dataset: dict) -> dict:
    if dataset.get("version") != 1 or not dataset.get("cases"):
        raise ValueError("Expected a nonempty payment review evaluation v1 dataset.")
    ids = set()
    false_positives = []
    missed = []
    wrong_amounts = []
    hits = 0
    for case in dataset["cases"]:
        ident = case["id"]
        if ident in ids:
            raise ValueError("Each example needs a unique scenario ID.")
        ids.add(ident)
        data = prepare([{**dataset.get("base", {}), **r} for r in case["rows"]])
        if len({p.posting_id for p in data}) != len(data):
            raise ValueError("Use distinct posting IDs within each evaluation scenario.")
        findings = find_exceptions(data, adjustments(data))
        actual = {
            f.extra.posting_id: f.extra.currency + " " + money(f.excess, f.extra.currency)
            for f in findings
        }
        if len(findings) != len(actual):
            raise AssertionError("Repeated finding for the same excess posting.")
        expected = case["expected"]
        hits += len(expected.keys() & actual.keys())
        false_positives.extend([ident, k] for k in sorted(actual.keys() - expected.keys()))
        missed.extend([ident, k] for k in sorted(expected.keys() - actual.keys()))
        wrong_amounts.extend(
            [ident, k] for k in sorted(expected.keys() & actual.keys()) if expected[k] != actual[k]
        )
    return {
        "rule_version": RULE_VERSION,
        "scenarios": len(ids),
        "true_positives": hits,
        "false_positives": false_positives,
        "missed": missed,
        "wrong_amounts": wrong_amounts,
        "precision": hits / (hits + len(false_positives)) if hits + len(false_positives) else None,
        "recall": hits / (hits + len(missed)) if hits + len(missed) else None,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", nargs="?", type=Path, default=EXAMPLES)
    result = evaluate(json.loads(parser.parse_args().file.read_text(encoding="utf-8")))
    print(json.dumps(result, indent=2))
    return int(any(result[name] for name in ("false_positives", "missed", "wrong_amounts")))


if __name__ == "__main__":
    raise SystemExit(main())
