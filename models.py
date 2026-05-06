"""
models.py — All data shapes for the pipeline.

Three categories:
  1. Internal pipeline types  (Clause, Document)  — what the segmenter produces
  2. Valid enum sets           (VALID_*)           — closed vocabularies enforced at the API level
  3. Pydantic output models   (RuleOut, etc.)      — what the LLM must return, validated at parse time
  4. TOOL_DEF                                      — the JSON schema passed to Anthropic tool use
"""

from typing import Any, NamedTuple, Optional
from pydantic import BaseModel


# ── 1. Internal pipeline types ─────────────────────────────────────────────────

class Clause(NamedTuple):
    label: str   # "a", "b", "i", "ii" — extracted by regex, not the LLM
    text: str    # whitespace-normalised clause body


class Document(NamedTuple):
    section_number: str   # "5.1"
    section_title: str    # "ELIGIBILITY CRITERIA"
    preamble: str         # text between the section header and the first clause, if any
    clauses: list         # list[Clause]
    full_text: str        # section body after the header (used for debugging)


# ── 2. Valid enum sets ──────────────────────────────────────────────────────────
# These are the only values the LLM is allowed to use.
# They appear in TOOL_DEF so the API enforces them, and in validate() as a safety net.

VALID_OPERATORS = {"gte", "lte", "gt", "lt", "eq", "neq", "between", "in_set", "not_in_set"}
VALID_RULE_TYPES = {"threshold", "concentration_limit", "categorical_requirement", "fee"}
VALID_RULE_FAMILIES = {"eligibility", "portfolio_limit", "fee"}
VALID_UNITS = {"USD", "percent", "score", "days", "months", "years", "count", "ratio", "none"}
VALID_AGGREGATIONS = {"weighted_average", "simple_average", "share", "sum", "count", None}


# ── 3. Pydantic output models ──────────────────────────────────────────────────
# Pydantic validates the LLM's response at parse time.
# If the model returns "value": "680" (string) instead of 680 (number), ValidationError
# is raised immediately and the retry loop in llm_client.py kicks in.

class ConstraintOut(BaseModel):
    attribute: str    # snake_case name of what's being measured, e.g. "credit_score"
    operator: str     # must be one of VALID_OPERATORS
    value: Any        # int, float, bool, list — never a string
    unit: str         # must be one of VALID_UNITS


class FilterCondition(BaseModel):
    """One condition in the applies_when array — defines the sub-population a rule targets."""
    attribute: str
    operator: str
    value: Any
    unit: str
    description: Optional[str] = None   # human-readable summary of the condition


class ExceptionTrigger(BaseModel):
    subject: str
    attribute: str
    operator: str
    value: Any
    unit: str
    description: str = ""


class ExceptionThen(BaseModel):
    constraint: ConstraintOut


class ExceptionOut(BaseModel):
    """
    One conditional override on a rule.
    Evaluation order: check trigger — if it matches, apply then.constraint;
    otherwise fall through to the rule's base constraint.
    """
    trigger: ExceptionTrigger
    then: ExceptionThen


class FeeAmountOut(BaseModel):
    kind: str                        # "fixed" | "rate" | "derived"
    value: Optional[float] = None
    unit: Optional[str] = None
    basis: Optional[str] = None      # what the rate is applied to, e.g. "overdue_amount"
    frequency: Optional[str] = None
    # derived-only fields — used when the fee is defined as a multiple of another fee
    ref: Optional[str] = None        # rule ID of the referenced fee, e.g. "sec_12.2_b"
    multiplier: Optional[float] = None
    period: Optional[str] = None


class FeeAppliesWhen(BaseModel):
    description: str
    attribute: str
    operator: str
    value: Any
    unit: str


class FeeDetailsOut(BaseModel):
    name: str
    trigger: str       # e.g. "on_late_payment", "on_application_submission"
    amount: FeeAmountOut
    min: Optional[float] = None
    max: Optional[float] = None
    min_unit: Optional[str] = None
    max_unit: Optional[str] = None
    applies_when: Optional[FeeAppliesWhen] = None


class RuleOut(BaseModel):
    id: str                              # stable ID like "sec_5.1_c_1", derived from regex
    clause_id: str                       # clause label: "a", "ii", etc.
    source_section: str
    source_clause: str
    original_text: str                   # overwritten by reconciler with regex ground truth
    rule_family: str                     # "eligibility" | "portfolio_limit" | "fee"
    rule_type: str                       # "threshold" | "concentration_limit" | "categorical_requirement" | "fee"
    subject: str                         # "applicant" | "portfolio" | "policy" | "payment"
    constraint: Optional[ConstraintOut] = None
    exceptions: list[ExceptionOut] = []
    aggregation: Optional[str] = None    # "weighted_average" | "share" | etc.
    applies_when: list[FilterCondition] = []   # sub-population filter (array, not single object)
    fee_details: Optional[FeeDetailsOut] = None
    confidence: str                      # "high" | "medium" | "low"
    needs_review: bool = False           # True routes this rule to human review queue
    extraction_notes: str = ""


class ExtractionOut(BaseModel):
    """Top-level wrapper the LLM must return via the tool call."""
    rules: list[RuleOut]


# ── 4. Tool definition ─────────────────────────────────────────────────────────
# Passed to the Anthropic API as `tools=[TOOL_DEF]`.
# Using tool use (structured output) instead of plain text prompting means:
#   - The API enforces the schema shape before our code sees the response
#   - parse_response() / fence-stripping is eliminated entirely
#   - Enum fields (operator, unit, rule_type) are enforced at the API level

TOOL_DEF = {
    "name": "submit_extracted_rules",
    "description": "Submit structured rules extracted from a policy document section.",
    "input_schema": {
        "type": "object",
        "properties": {
            "rules": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "id":             {"type": "string"},
                        "clause_id":      {"type": "string"},
                        "source_section": {"type": "string"},
                        "source_clause":  {"type": "string"},
                        "original_text":  {"type": "string"},
                        "rule_family": {
                            "type": "string",
                            "enum": ["eligibility", "portfolio_limit", "fee"],
                        },
                        "rule_type": {
                            "type": "string",
                            "enum": ["threshold", "concentration_limit", "categorical_requirement", "fee"],
                        },
                        "subject": {"type": "string"},
                        "constraint": {
                            "type": ["object", "null"],
                            "properties": {
                                "attribute": {"type": "string"},
                                "operator":  {"type": "string", "enum": sorted(VALID_OPERATORS)},
                                "value":     {},
                                "unit":      {"type": "string", "enum": sorted(VALID_UNITS)},
                            },
                        },
                        "exceptions": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "trigger": {
                                        "type": "object",
                                        "properties": {
                                            "subject":     {"type": "string"},
                                            "attribute":   {"type": "string"},
                                            "operator":    {"type": "string"},
                                            "value":       {},
                                            "unit":        {"type": "string"},
                                            "description": {"type": "string"},
                                        },
                                        "required": ["subject", "attribute", "operator", "value", "unit", "description"],
                                    },
                                    "then": {
                                        "type": "object",
                                        "properties": {
                                            "constraint": {
                                                "type": "object",
                                                "properties": {
                                                    "attribute": {"type": "string"},
                                                    "operator":  {"type": "string"},
                                                    "value":     {},
                                                    "unit":      {"type": "string"},
                                                },
                                                "required": ["attribute", "operator", "value", "unit"],
                                            }
                                        },
                                        "required": ["constraint"],
                                    },
                                },
                                "required": ["trigger", "then"],
                            },
                        },
                        "aggregation":  {"type": ["string", "null"]},
                        "applies_when": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "attribute":   {"type": "string"},
                                    "operator":    {"type": "string"},
                                    "value":       {},
                                    "unit":        {"type": "string"},
                                    "description": {"type": "string"},
                                },
                                "required": ["attribute", "operator", "value", "unit"],
                            },
                        },
                        "fee_details":       {"type": ["object", "null"]},
                        "confidence":        {"type": "string", "enum": ["high", "medium", "low"]},
                        "needs_review":      {"type": "boolean"},
                        "extraction_notes":  {"type": "string"},
                    },
                    "required": [
                        "id", "clause_id", "source_section", "source_clause", "original_text",
                        "rule_family", "rule_type", "subject", "confidence", "needs_review",
                        "extraction_notes",
                    ],
                },
            }
        },
        "required": ["rules"],
    },
}
