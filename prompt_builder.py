"""
prompt_builder.py — Stage 2a: Prompt Construction

Responsibility: turn a segmented Document into the LLM prompt.

The prompt has four parts:
  1. Task framing + document context (section, preamble, clauses)
  2. Rule type and family definitions
  3. CONVENTIONS — the load-bearing instructions that pin model behaviour
  4. Few-shot examples — one per output pattern (exception, fee, concentration limit)

Why one prompt per document, not per clause?
  Cross-clause context matters. Rule 12.2.d ("3 months of the annual service fee")
  can only be extracted correctly if the model has already seen 12.2.b in the same
  context window. Splitting to per-clause calls would break cross-references.
"""

from models import Document


# ── Conventions ────────────────────────────────────────────────────────────────
# These are the load-bearing instructions. Most extraction failures traced back
# to missing or ambiguous conventions, not to model capability.
CONVENTIONS = """
CONVENTIONS (read carefully):

1. SPLITTING RULES: Extract ONE rule per clause UNLESS the clause contains constraints at
   different evaluation contexts (e.g., one constraint on an individual applicant AND a separate
   constraint on the overall portfolio). In that case, emit two rules sharing the same clause_id,
   with IDs suffixed _1 and _2. Use original_text = the full clause text in both.

2. EXCEPTIONS: When a clause states a base rule with a conditional override ("unless X, in which
   case Y" or "or Z if condition W"), use ONE rule with the base value in `constraint` and the
   override in `exceptions[]`. Do NOT emit two separate rules.

3. NUMBERS: All numeric values MUST be JSON numbers, not strings. "680" → 680. "40%" → value: 40,
   unit: "percent". NEVER normalize percentages to decimals: 40% is value 40, NOT 0.40.

4. CROSS-RULE REFERENCES: If a fee amount is defined as a multiple of another fee defined
   elsewhere in this document, use amount.kind = "derived" with a "ref" pointing to that rule's
   exact id (from the expected ID list), a "multiplier" number, and a "period" string. Do NOT
   inline or resolve the reference — leave it as a pointer.

5. CONFIDENCE and NEEDS_REVIEW:
   - confidence "high": clause is unambiguous, mapped cleanly. Set needs_review: false.
   - confidence "medium": required an interpretive choice. Set needs_review: false unless the
     choice significantly changes the rule's meaning.
   - confidence "low": genuinely ambiguous, references something outside the document, or you are
     uncertain. Set needs_review: true.
   Always populate extraction_notes when confidence is medium or low.

6. FIELD DEFAULTS: When a field does not apply, use null for object fields and [] for array
   fields. Use "" for extraction_notes when there is nothing to note.

7. SUBJECTS: Use "applicant" for rules about individual applicants, "portfolio" for rules about
   the aggregate portfolio, "policy" for per-policy rules, "payment" for fee/charge rules where
   a payment event triggers a charge. Use "applicant" (not "payment") when a rule checks an
   applicant's payment history as an eligibility condition (e.g., "must not have any payment
   more than 30 days overdue" is an applicant eligibility rule, not a fee rule).
   Use the preamble context to determine scope when the clause text is ambiguous.

8. RULE FAMILY:
   - "eligibility": rules that determine whether an individual applicant qualifies.
   - "portfolio_limit": rules that apply to the aggregate portfolio across all policies.
   - "fee": rules that define charges, fees, or penalties.

9. APPLIES_WHEN (array): Use applies_when to capture sub-population filters — conditions that
   define which subset of policies/applicants the rule constrains. This is an array, not a single
   object — list every condition separately if there are multiple. Rules with no sub-population
   filter use applies_when: [].

10. ATTRIBUTE NAMES: Use these exact names when the concept appears:
    - days_overdue          (days a payment is past due)
    - country_of_residence  (applicant's country or territory of residence)
    - credit_score          (applicant FICO / credit score)
    - debt_to_income_ratio  (DTI ratio)
    - coverage_amount       (policy coverage / face amount)
    - annual_income         (applicant gross annual income)
    - portfolio_value_share (a sub-group's share of total portfolio value, percent)
    For any concept not listed, use snake_case and be as specific as possible.

11. OUTPUT: Call the submit_extracted_rules tool with your result. Do not return plain text.
"""

# ── Few-shot examples ──────────────────────────────────────────────────────────
# Three examples covering the three hardest output patterns:
#   A — threshold with an exception (shows exceptions[] structure)
#   B — fee with min/max bounds    (shows fee_details structure)
#   C — concentration limit        (shows applies_when array + aggregation)
FEW_SHOT_EXAMPLES = """
EXAMPLES (generic — not from the test document):

Example A — threshold with exception:
Clause text: "The loan-to-value ratio shall not exceed 80%, except for applicants with a
guarantor holding assets above $500,000, in which case the limit is 90%."

{
  "id": "sec_3.2_b",
  "clause_id": "b",
  "source_section": "3.2 LOAN CRITERIA",
  "source_clause": "b",
  "original_text": "The loan-to-value ratio shall not exceed 80%, except for applicants with a guarantor holding assets above $500,000, in which case the limit is 90%.",
  "rule_family": "eligibility",
  "rule_type": "threshold",
  "subject": "applicant",
  "constraint": {"attribute": "loan_to_value_ratio", "operator": "lte", "value": 80, "unit": "percent"},
  "exceptions": [
    {
      "trigger": {"subject": "guarantor", "attribute": "assets", "operator": "gt", "value": 500000, "unit": "USD", "description": "applicant has a guarantor with assets above $500,000"},
      "then": {"constraint": {"attribute": "loan_to_value_ratio", "operator": "lte", "value": 90, "unit": "percent"}}
    }
  ],
  "aggregation": null,
  "applies_when": [],
  "fee_details": null,
  "confidence": "high",
  "needs_review": false,
  "extraction_notes": ""
}

Example B — fee with min/max bounds:
Clause text: "Overdue Fee: If any payment is more than 10 days late, a charge of 1.5% of the
overdue balance shall apply, with a minimum of $20 and a maximum of $300."

{
  "id": "sec_8.1_c",
  "clause_id": "c",
  "source_section": "8.1 FEES",
  "source_clause": "c",
  "original_text": "Overdue Fee: If any payment is more than 10 days late, a charge of 1.5% of the overdue balance shall apply, with a minimum of $20 and a maximum of $300.",
  "rule_family": "fee",
  "rule_type": "fee",
  "subject": "payment",
  "constraint": null,
  "exceptions": [],
  "aggregation": null,
  "applies_when": [],
  "fee_details": {
    "name": "Overdue Fee",
    "trigger": "on_late_payment",
    "amount": {"kind": "rate", "value": 1.5, "unit": "percent", "basis": "overdue_balance", "frequency": "per_event"},
    "min": 20, "max": 300, "min_unit": "USD", "max_unit": "USD",
    "applies_when": {"description": "payment more than 10 days late", "attribute": "days_overdue", "operator": "gt", "value": 10, "unit": "days"}
  },
  "confidence": "high",
  "needs_review": false,
  "extraction_notes": ""
}

Example C — concentration limit with applies_when filter:
Clause text: "No more than 8% of the total portfolio value shall consist of policies with
a remaining term exceeding 30 years."

{
  "id": "sec_6.4_ii",
  "clause_id": "ii",
  "source_section": "6.4 CONCENTRATION LIMITS",
  "source_clause": "ii",
  "original_text": "No more than 8% of the total portfolio value shall consist of policies with a remaining term exceeding 30 years.",
  "rule_family": "portfolio_limit",
  "rule_type": "concentration_limit",
  "subject": "portfolio",
  "constraint": {"attribute": "portfolio_value_share", "operator": "lte", "value": 8, "unit": "percent"},
  "exceptions": [],
  "aggregation": "share",
  "applies_when": [
    {"attribute": "remaining_term", "operator": "gt", "value": 30, "unit": "years", "description": "policies with remaining term exceeding 30 years"}
  ],
  "fee_details": null,
  "confidence": "high",
  "needs_review": false,
  "extraction_notes": ""
}
"""


def build_prompt(doc: Document) -> tuple[str, list[str]]:
    """
    Build the LLM prompt from a segmented Document.

    Returns:
        prompt       — the full prompt string to send to the LLM
        expected_ids — the IDs we expect in the response (used for validation warnings)

    The expected_ids are base IDs like "sec_5.1_c". The LLM may suffix _1/_2 for
    split clauses — reconcile() handles that mapping.
    """
    section_ref  = f"{doc.section_number} {doc.section_title}"
    expected_ids = [f"sec_{doc.section_number}_{c.label}" for c in doc.clauses]
    clause_block = "\n".join(f"  ({c.label}) {c.text}" for c in doc.clauses)

    # Preamble is injected so the LLM knows the scope that applies to every clause.
    # Without this, Sample 2's clauses look like they're about individual policies,
    # not the aggregate portfolio.
    preamble_block = (
        f"\nSECTION PREAMBLE (applies to all clauses below):\n{doc.preamble}\n"
        if doc.preamble else ""
    )

    prompt = f"""You are extracting structured rules from a policy document into JSON.
Call the submit_extracted_rules tool with all extracted rules.

DOCUMENT CONTEXT:
Section: {section_ref}
{preamble_block}
CLAUSES TO EXTRACT:
{clause_block}

RULE TYPES:
- "threshold": numeric floor/ceiling on an applicant or policy attribute (e.g., credit score >= 680).
- "concentration_limit": portfolio-level percentage cap or aggregate statistic.
- "categorical_requirement": set membership, status check, or residency requirement.
- "fee": any charge structure — fixed, rate-based, conditional, or derived from another rule.

RULE FAMILIES:
- "eligibility": rules about individual applicant qualification.
- "portfolio_limit": rules about the aggregate portfolio across all policies.
- "fee": rules that define charges, fees, or penalties.

{CONVENTIONS}

EXPECTED IDs (use these exact IDs; append _1 and _2 only when a clause must split into two rules):
{", ".join(expected_ids)}

{FEW_SHOT_EXAMPLES}

Now extract all rules from the clauses listed above and call submit_extracted_rules.
"""
    return prompt, expected_ids
