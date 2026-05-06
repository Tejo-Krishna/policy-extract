"""
segmenter.py — Stage 1: Segmentation

Responsibility: parse raw policy text into a structured Document using regex.

Why regex here, not the LLM?
  Regex is deterministic — it produces the same clause labels and section numbers
  every time. If the LLM handled segmentation, clause IDs like "sec_5.1_a" would
  vary across runs ("5_1_a", "sec5.1a", etc.), breaking downstream consumers that
  key on rule IDs. Regex owns structure; the LLM owns meaning.
"""

import re
import sys

from models import Clause, Document


# Matches: "SECTION 5.1 ELIGIBILITY CRITERIA:"
#          "ARTICLE 3.1 LOAN TERMS:"
#          "PART II EXCLUSIONS:"
# The keyword group is case-insensitive so mixed-case headers ("Section") also match.
_HEADER_RE = re.compile(
    r"^\s*(?:SECTION|ARTICLE|PART|CLAUSE)\s+([\w.]+)\s+(.+?):\s*$",
    re.MULTILINE | re.IGNORECASE,
)

# Matches both parenthesised labels and plain numbered lists:
#   (a)  (ii)  (1)  — parenthesised letter, roman numeral, or digit
#   1.   2.    3.   — plain numbered clauses
# The body is captured lazily and ends at the next clause label or end-of-string.
_CLAUSE_RE = re.compile(
    r"^\s*(?:\(([a-zA-Z0-9]+)\)|(\d+)\.)\s+(.*?)(?=^\s*(?:\([a-zA-Z0-9]+\)|\d+\.)|\Z)",
    re.MULTILINE | re.DOTALL,
)


def segment_document(text: str) -> Document:
    """
    Parse raw text into a Document.

    Multi-section files: if the input contains more than one section header,
    only the first section is processed. A warning is printed so the caller
    knows rules from later sections are missing. The right fix is to split
    multi-section files before calling this function.
    """
    all_headers = list(_HEADER_RE.finditer(text))
    if not all_headers:
        raise ValueError(
            "No section header found. Expected format: SECTION/ARTICLE/PART/CLAUSE X.Y TITLE:"
        )

    header_match = all_headers[0]

    if len(all_headers) > 1:
        # Constrain to content between the first and second header so clauses
        # from later sections don't get mixed in under the wrong section ID.
        print(
            f"[WARN] {len(all_headers)} section headers found — processing only the first "
            f"({header_match.group(0).strip()}). Split multi-section files to extract all rules.",
            file=sys.stderr,
        )
        after_header = text[header_match.end() : all_headers[1].start()]
    else:
        after_header = text[header_match.end():]

    section_number = header_match.group(1).strip()
    section_title  = header_match.group(2).strip()

    # Everything before the first clause label is the preamble.
    # Preamble text is injected into the LLM prompt so it has context
    # for clauses that don't repeat the scope (e.g., Sample 2 where each
    # clause omits "for the overall portfolio").
    first_clause = _CLAUSE_RE.search(after_header)
    preamble_raw = after_header[: first_clause.start()] if first_clause else after_header
    preamble = " ".join(preamble_raw.split()).strip()

    clauses = []
    for m in _CLAUSE_RE.finditer(after_header):
        # Group 1 = parenthesised label e.g. "a", "ii"
        # Group 2 = plain number e.g. "1"
        # Group 3 = clause body
        label = (m.group(1) or m.group(2)).strip()
        body  = " ".join(m.group(3).split()).strip()   # collapse line-wrapping
        clauses.append(Clause(label=label, text=body))

    return Document(
        section_number=section_number,
        section_title=section_title,
        preamble=preamble,
        clauses=clauses,
        full_text=after_header,
    )
