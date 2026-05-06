"""
Simple evaluation harness for the policy rule extractor.
Compares extractor output against a hand-labeled ground truth file.

Usage:
    python evaluate.py ground_truth/sample1_eligibility.json output/sample1_eligibility.json
"""

import argparse
import json
import sys
from pathlib import Path


FIELDS_TO_COMPARE = ["subject", "rule_type"]
CONSTRAINT_FIELDS = ["attribute", "operator", "value", "unit"]

# Attribute names that are semantically equivalent — treated as matches by the evaluator.
# Extend this as new documents surface new naming variants.
ATTRIBUTE_SYNONYMS: dict[str, str] = {
    "max_days_overdue": "days_overdue",
    "residence": "country_of_residence",
    "applicant_credit_score": "credit_score",
    "dti_ratio": "debt_to_income_ratio",
    "face_amount": "coverage_amount",
}


def load_rules(path: str) -> dict:
    """Return a dict of rule_id -> rule from a JSON envelope file."""
    data = json.loads(Path(path).read_text())
    return {r["id"]: r for r in data.get("rules", [])}


def compare_constraint(pred_c: dict | None, gold_c: dict | None) -> dict:
    """Field-level comparison of one constraint object. Returns per-field match results."""
    results = {}
    if pred_c is None and gold_c is None:
        return {f: True for f in CONSTRAINT_FIELDS}
    if pred_c is None or gold_c is None:
        return {f: False for f in CONSTRAINT_FIELDS}
    for field in CONSTRAINT_FIELDS:
        pv = str(pred_c.get(field, "")).strip().lower()
        gv = str(gold_c.get(field, "")).strip().lower()
        if field == "attribute":
            pv = ATTRIBUTE_SYNONYMS.get(pv, pv)
            gv = ATTRIBUTE_SYNONYMS.get(gv, gv)
        results[field] = pv == gv
    return results


def evaluate(ground_truth_path: str, prediction_path: str) -> None:
    gold = load_rules(ground_truth_path)
    pred = load_rules(prediction_path)

    gold_ids = set(gold.keys())
    pred_ids = set(pred.keys())

    matched_ids = gold_ids & pred_ids
    missing_ids = gold_ids - pred_ids
    extra_ids = pred_ids - gold_ids

    print(f"\n=== Evaluation: {Path(prediction_path).name} vs {Path(ground_truth_path).name} ===")
    print(f"Gold rules:      {len(gold_ids)}")
    print(f"Predicted rules: {len(pred_ids)}")
    print(f"Matched:         {len(matched_ids)}")
    print(f"Missing:         {len(missing_ids)}  {sorted(missing_ids) if missing_ids else ''}")
    print(f"Extra:           {len(extra_ids)}  {sorted(extra_ids) if extra_ids else ''}")

    if not matched_ids:
        print("\nNo matched rules to compare field-level accuracy.")
        return

    # Aggregate field-level accuracy across matched rules
    field_totals: dict[str, int] = {}
    field_correct: dict[str, int] = {}

    for rid in sorted(matched_ids):
        g = gold[rid]
        p = pred[rid]

        # Top-level fields
        for field in FIELDS_TO_COMPARE:
            field_totals[field] = field_totals.get(field, 0) + 1
            gv = str(g.get(field, "")).strip().lower()
            pv = str(p.get(field, "")).strip().lower()
            if gv == pv:
                field_correct[field] = field_correct.get(field, 0) + 1

        # Constraint sub-fields
        constraint_results = compare_constraint(p.get("constraint"), g.get("constraint"))
        for cf, match in constraint_results.items():
            key = f"constraint.{cf}"
            field_totals[key] = field_totals.get(key, 0) + 1
            if match:
                field_correct[key] = field_correct.get(key, 0) + 1

    print("\n--- Field-level accuracy (matched rules only) ---")
    all_fields = FIELDS_TO_COMPARE + [f"constraint.{f}" for f in CONSTRAINT_FIELDS]
    for field in all_fields:
        total = field_totals.get(field, 0)
        correct = field_correct.get(field, 0)
        pct = (correct / total * 100) if total > 0 else 0
        bar = "█" * int(pct / 5) + "░" * (20 - int(pct / 5))
        print(f"  {field:<28} {bar} {correct}/{total} ({pct:.0f}%)")

    # Overall accuracy (across all fields)
    total_all = sum(field_totals.values())
    correct_all = sum(field_correct.values())
    overall = correct_all / total_all * 100 if total_all > 0 else 0
    print(f"\n  {'OVERALL':<28} {'':20} {correct_all}/{total_all} ({overall:.0f}%)")

    # Per-rule breakdown for mismatches
    print("\n--- Per-rule mismatches ---")
    any_mismatch = False
    for rid in sorted(matched_ids):
        g = gold[rid]
        p = pred[rid]
        mismatches = []
        for field in FIELDS_TO_COMPARE:
            if str(g.get(field, "")).lower() != str(p.get(field, "")).lower():
                mismatches.append(f"{field}: gold={g.get(field)!r} pred={p.get(field)!r}")
        cr = compare_constraint(p.get("constraint"), g.get("constraint"))
        for cf, match in cr.items():
            if not match:
                gc = (g.get("constraint") or {}).get(cf)
                pc = (p.get("constraint") or {}).get(cf)
                mismatches.append(f"constraint.{cf}: gold={gc!r} pred={pc!r}")
        if mismatches:
            any_mismatch = True
            print(f"\n  Rule {rid}:")
            for m in mismatches:
                print(f"    ✗ {m}")

    if not any_mismatch:
        print("  All matched rules agree on all compared fields.")


def main():
    parser = argparse.ArgumentParser(
        description="Evaluate extractor output against ground truth."
    )
    parser.add_argument("ground_truth", help="Ground truth JSON file")
    parser.add_argument("prediction", help="Extractor output JSON file")
    args = parser.parse_args()
    evaluate(args.ground_truth, args.prediction)


if __name__ == "__main__":
    main()
