"""
reconciler.py — Stage 3: Reconciliation

Responsibility: overwrite LLM-generated traceability fields with values derived
from the regex segmentation.

Why this stage exists:
  The LLM produces source_section, source_clause, clause_id, and original_text
  as part of its output — but these are structural facts, not semantic ones.
  The LLM can hallucinate or rephrase them (e.g. paraphrasing original_text,
  or generating a slightly different section reference). reconcile() throws those
  away and replaces them with the ground truth from the regex parse.

  This is stronger than just verifying the LLM's version — it's a correction.
  The traceability fields are guaranteed to be deterministic regardless of how
  the LLM phrased its response.

  The LLM's semantic output (rule_type, constraint, exceptions, fee_details, etc.)
  is preserved untouched — only the structural/traceability fields are overwritten.
"""

import re

from models import Document


def reconcile(rules: list[dict], doc: Document) -> list[dict]:
    """
    Pin traceability fields and sort rules into document clause order.

    For split clauses (id = "sec_5.1_c_1", "sec_5.1_c_2"):
      The _1/_2 suffix is stripped to find the source clause label ("c"),
      then both rules are mapped back to clause c's text and label.
    """
    clause_map  = {c.label: c for c in doc.clauses}
    section_ref = f"{doc.section_number} {doc.section_title}"

    for rule in rules:
        rule_id = rule.get("id", "")

        # Strip the section prefix and any split suffix to get the clause label.
        # "sec_5.1_c_1" → strip "sec_5.1_" → "c_1" → strip "_1" → "c"
        id_parts     = rule_id.replace(f"sec_{doc.section_number}_", "")
        clause_label = re.sub(r"_\d+$", "", id_parts)

        clause = clause_map.get(clause_label)
        if clause:
            # Overwrite with regex ground truth — ignore whatever the LLM produced
            rule["source_section"] = section_ref
            rule["source_clause"]  = clause.label
            rule["clause_id"]      = clause.label
            rule["original_text"]  = clause.text

    # Sort by clause order as it appears in the document, then by split suffix.
    # This keeps sec_5.1_c_1 and sec_5.1_c_2 adjacent and in order.
    label_order = {c.label: i for i, c in enumerate(doc.clauses)}

    def sort_key(rule):
        cid          = rule.get("clause_id", "")
        base_order   = label_order.get(cid, 999)
        suffix_match = re.search(r"_(\d+)$", rule.get("id", ""))
        suffix       = int(suffix_match.group(1)) if suffix_match else 0
        return (base_order, suffix)

    rules.sort(key=sort_key)
    return rules
