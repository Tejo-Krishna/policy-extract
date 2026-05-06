"""
validator.py — Stage 4: Validation

Responsibility: post-LLM checks that Pydantic and the tool schema cannot enforce.

Why this stage still exists even with Pydantic:
  Pydantic validates field types and required keys — it knows nothing about the
  document. These three checks require document-level knowledge:

  1. Clause coverage   — did every clause from the regex parse produce at least one rule?
                         Pydantic cannot know which clauses were expected.

  2. Reference integrity — does every derived fee's "ref" point to a real rule ID
                           in the same document? Pydantic validates the field exists
                           and is a string, not that the string resolves to anything.

  3. needs_review safety net — if confidence is "low", force needs_review = True
                                regardless of what the LLM set. This ensures the
                                human review routing never misses a low-confidence rule
                                even if the model forgot to set the flag.
"""

import sys

from models import Document


def validate(rules: list[dict], doc: Document) -> list[dict]:
    """
    Run document-level checks on the extracted rules.
    Failures append warnings to stderr and set needs_review = True where relevant.
    Nothing raises — a partial result is better than no result.
    """
    # ── 1. Clause coverage ──────────────────────────────────────────────────────
    extracted_clause_ids = {r.get("clause_id") for r in rules}
    expected_clause_ids  = {c.label for c in doc.clauses}

    missing = expected_clause_ids - extracted_clause_ids
    extra   = extracted_clause_ids - expected_clause_ids

    if missing:
        print(f"[WARN] Missing clauses in output: {missing}", file=sys.stderr)
    if extra:
        print(f"[WARN] Extra clause IDs in output: {extra}", file=sys.stderr)

    # ── 2 & 3. Per-rule checks ──────────────────────────────────────────────────
    all_rule_ids = {r.get("id") for r in rules}

    for rule in rules:

        # Safety net: low confidence must always route to human review.
        # The LLM is supposed to set this, but validate() enforces it as a guarantee.
        if rule.get("confidence") == "low":
            rule["needs_review"] = True

        # Reference integrity: "derived" fees point to another rule by ID.
        # If that ID doesn't exist in this document, flag it.
        fd     = rule.get("fee_details") or {}
        amount = fd.get("amount") or {}
        if amount.get("kind") == "derived":
            ref = amount.get("ref")
            if ref and ref not in all_rule_ids:
                msg   = f"Unresolved rule reference '{ref}'"
                notes = rule.get("extraction_notes") or ""
                print(f"[WARN] {msg} in rule {rule.get('id')}", file=sys.stderr)
                rule["extraction_notes"] = (notes + " " + msg).strip()
                rule["needs_review"]     = True

    return rules
