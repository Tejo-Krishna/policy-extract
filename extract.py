"""
extract.py — Main orchestrator + CLI

Pipeline (each stage is a separate module):

  raw text
    │
    ▼  segmenter.py      Stage 1 — regex parses section header + clause labels
    │                              produces a structured Document
    │
    ▼  prompt_builder.py Stage 2a — injects Document into the LLM prompt
    │                               with conventions and few-shot examples
    │
    ▼  llm_client.py     Stage 2b — calls Claude with tool use (structured output)
    │                               retries once on Pydantic validation failure
    │
    ▼  reconciler.py     Stage 3 — overwrites LLM traceability fields with
    │                              regex ground truth (deterministic IDs)
    │
    ▼  validator.py      Stage 4 — document-level checks Pydantic can't enforce
    │                              (clause coverage, reference integrity, needs_review)
    │
    ▼  output/*.json

Why hybrid regex + LLM?
  Regex is deterministic — it produces stable IDs, clause boundaries, and section
  numbers on every run. The LLM handles phrasing variation ("shall not exceed",
  "must not be more than", "may not exceed" → all map to "lte") and complex
  exception patterns that would require an exhaustive synonym list in pure regex.
  Each tool does what it's actually good at.
"""

import argparse
import json
import sys
from pathlib import Path

from dotenv import load_dotenv

from segmenter      import segment_document
from prompt_builder import build_prompt
from llm_client     import call_llm
from reconciler     import reconcile
from validator      import validate

load_dotenv()

SCHEMA_VERSION = "0.2"


def extract_from_file(path: str) -> dict:
    """
    Run the full pipeline on one file.
    Returns an envelope dict ready to write as JSON.

    On any unrecoverable error, returns an error envelope rather than crashing
    the batch — so one bad file doesn't stop the others from processing.
    """
    source_file = Path(path).name
    try:
        text = Path(path).read_text(encoding="utf-8")

        # Stage 1 — segment
        doc = segment_document(text)

        # Stage 2a — build prompt
        prompt, _ = build_prompt(doc)

        # Stage 2b — call LLM
        print(f"  Calling LLM for {source_file} ({len(doc.clauses)} clauses)...", file=sys.stderr)
        extraction = call_llm(prompt)

        # Convert Pydantic models to plain dicts for stages 3 and 4
        rules = [r.model_dump() for r in extraction.rules]

        # Stage 3 — reconcile
        rules = reconcile(rules, doc)

        # Stage 4 — validate
        rules = validate(rules, doc)

        return {
            "schema_version": SCHEMA_VERSION,
            "source_file":    source_file,
            "source_section": f"{doc.section_number} {doc.section_title}",
            "rule_count":     len(rules),
            "rules":          rules,
        }

    except Exception as exc:
        print(f"[ERROR] {source_file}: {exc}", file=sys.stderr)
        return {
            "schema_version": SCHEMA_VERSION,
            "source_file":    source_file,
            "status":         "extraction_failed",
            "error":          str(exc),
            "rules":          [],
        }


def main():
    parser = argparse.ArgumentParser(
        description="Extract structured rules from policy document text files."
    )
    parser.add_argument(
        "inputs",
        nargs="*",
        default=list(Path("samples").glob("*.txt")),
        help="Input .txt files (default: samples/*.txt)",
    )
    parser.add_argument(
        "--output-dir",
        default="output",
        help="Directory to write JSON outputs (default: output/)",
    )
    args = parser.parse_args()

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    for input_path in args.inputs:
        input_path = Path(input_path)
        print(f"Processing {input_path.name}...", file=sys.stderr)

        result     = extract_from_file(str(input_path))
        out_path   = output_dir / (input_path.stem + ".json")
        out_path.write_text(json.dumps(result, indent=2), encoding="utf-8")

        rule_count = result.get("rule_count", 0)
        status     = result.get("status", "ok")
        print(f"  → {out_path} ({rule_count} rules, status: {status})", file=sys.stderr)


if __name__ == "__main__":
    main()
