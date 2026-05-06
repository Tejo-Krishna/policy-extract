# Legal Policy Intelligence Engine

An AI-powered pipeline that reads raw policy documents and converts them into structured, machine-readable JSON rules. Built for insurance policies, vendor contracts, and compliance documents — the kind of documents that analysts currently read manually and enter into systems by hand.

---

## What it does

Policy documents are written in natural language. Software systems need structured data. This project bridges that gap.

You give it a plain text policy document. It gives you back a clean JSON file where every rule — every eligibility condition, portfolio limit, and fee structure — is broken down into structured fields with consistent IDs, operators, values, and traceability back to the exact source clause.

That output can feed directly into compliance systems, decision engines, or review queues without any manual transcription.

---

## Features

- Extracts eligibility rules, concentration limits, fee structures, and categorical requirements
- Outputs structured JSON with consistent rule IDs and full source traceability
- Handles phrasing variation — "shall not exceed", "must not be more than", and "may not exceed" all map to the same operator
- Correctly identifies exceptions nested inside rules rather than treating them as separate rules
- Supports cross-rule references without hardcoding values
- Flags low-confidence extractions for human review automatically
- Validates clause coverage and reference integrity after every extraction

---

## Tech Stack

| Component | Technology |
|---|---|
| Language | Python |
| LLM Provider | Anthropic Claude |
| Data Validation | Pydantic |
| Output Format | JSON |
| Key Management | python-dotenv |

---

## Setup

```bash
pip install -r requirements.txt
```

Add your Anthropic API key to `.env`:
```
ANTHROPIC_API_KEY=sk-...
```

Then run:
```bash
python extract.py                          # runs all three samples
python extract.py samples/sample1_eligibility.txt --output-dir output/
```

Outputs go to `output/` as JSON. Warnings and progress print to stderr so you can pipe the JSON without noise.

---

## How the pipeline works

The system uses a hybrid approach — regex for document structure, LLM for language understanding. Each tool handles what it is actually good at.

**Why not pure regex?** Policy language is too varied. "Shall not exceed", "must not be more than", and "may not exceed" all mean the same constraint but would require a constantly growing synonym list to catch with regex. Every new document that phrases things differently would break something.

**Why not pure LLM?** Outputs aren't stable enough for structural fields. Run the same document twice and you might get `credit_score` one run and `applicant_credit_score` the next. Rule IDs shift. Cross-references become unresolvable. For anything a downstream system keys on, you need determinism.

**The split:** regex handles section headers, clause boundaries, and rule IDs. The LLM handles meaning — what a clause says, what type of rule it is, how exceptions relate to the base rule.

The pipeline runs in five stages:

```
text file
  → segmenter.py       finds section header + splits into clauses
  → prompt_builder.py  builds the LLM prompt with context + examples
  → llm_client.py      calls Claude via tool use (structured output)
  → reconciler.py      overwrites traceability fields with regex values
  → validator.py       checks clause coverage + reference integrity
  → output JSON
```

Each stage is a separate file with a single responsibility. The orchestrator in `extract.py` connects them in order.

---

## Understanding the output

Every extracted rule follows a consistent schema. Here is a simple example:

```json
{
  "id": "sec_5.1_a",
  "rule_family": "eligibility",
  "rule_type": "threshold",
  "subject": "applicant",
  "constraint": {
    "attribute": "credit_score",
    "operator": "gte",
    "value": 680,
    "unit": "score"
  },
  "confidence": "high",
  "needs_review": false,
  "original_text": "Applicant must have a minimum credit score of 680."
}
```

Each rule has two classification fields:

- `rule_type` — the shape of the constraint: `threshold`, `concentration_limit`, `categorical_requirement`, or `fee`
- `rule_family` — the business domain: `eligibility`, `portfolio_limit`, or `fee`

**A few schema decisions worth knowing:**

Percentages are always stored as `value: 40, unit: "percent"` — never as `0.40`. Normalizing to decimals silently breaks any consumer doing a direct comparison.

When a clause contains two constraints with different evaluation contexts — one checked per applicant, one checked against the aggregate portfolio — the pipeline splits them into two rules (`sec_5.1_c_1` and `sec_5.1_c_2`) rather than collapsing them into one.

When a clause has a base rule with a conditional override ("$35k income requirement, except $25k for assistance program applicants"), it stays as one rule with the override inside an `exceptions[]` array. Splitting them would create two rules that could contradict each other if one is ever updated without the other.

When a fee references another fee ("3 months of the annual service fee"), the pipeline stores it as a pointer rather than resolving it inline:

```json
"amount": {
  "kind": "derived",
  "ref": "sec_12.2_b",
  "multiplier": 3,
  "period": "monthly"
}
```

If 12.2.b's rate ever changes and the document gets re-extracted, 12.2.d automatically reflects the new value. The validator also checks that the ref points to a real rule ID — so if the LLM hallucinates a reference, you get a warning.

---

## Reliability features

**Structured output via tool use.** The LLM is forced to respond through a specific tool call rather than returning plain text JSON. This means the API enforces the schema before the code ever sees the response — no fence stripping, no format guessing.

**Pydantic validation with self-correction.** Every LLM response is validated against a strict Pydantic schema. If validation fails, the exact error is sent back to the model and it gets one chance to correct its output before the pipeline gives up.

**Reconciliation.** After the LLM responds, the pipeline overwrites all structural fields — clause IDs, source references, original text — with values derived from the regex parse. The LLM's semantic output is preserved, but traceability is always grounded in the source document.

**Document-level validation.** After reconciliation, the validator checks three things Pydantic cannot: whether every clause produced at least one rule, whether derived fee references point to real rule IDs, and whether low-confidence rules are flagged for human review.

---

## Where the LLM helps and where it struggles

Testing against all three sample documents revealed clear patterns in what the model handles well and where it needs guardrails.

**What it gets right:**

Phrasing variation is where the LLM earns its place. Across the samples, the same constraint appeared as "shall not exceed", "must not be more than", and "may not exceed." The model maps all three to `lte` without any special handling. A regex approach would need an explicit synonym list for every variation — and still break on anything new.

Exception recognition works reliably. Rule 5.1.d in the eligibility sample reads: "DTI must not exceed 40%, or 45% if a co-signer has a credit score above 750." The model correctly reads this as one rule with a conditional override rather than two independent rules. Getting this wrong would cause double-counting in any downstream system that evaluates rules separately.

Preamble context carries through correctly. Sample 2's section opens with "the following limits shall apply to the overall portfolio" — but none of the five individual clauses repeat that. Without being explicitly told, a model processing clauses in isolation would classify each one as an applicant-level rule. Because the preamble is injected as shared context, the model correctly sets `subject: "portfolio"` across all five rules.

**Where it needs help:**

Attribute naming drifts without explicit constraints. In early testing, the model used `credit_score` in one run and `applicant_credit_score` in the next for the exact same concept. The prompt now pins a preferred attribute vocabulary, and the evaluator has a synonym map as a fallback — but this required deliberate intervention, it didn't work out of the box.

Deciding when to split a clause is not something the model figures out naturally. Rule 5.1.c contains both an individual credit score threshold and a portfolio-level concentration limit in the same clause. The model doesn't inherently know these belong in separate rules — that decision is encoded entirely in the prompt conventions. Change the wording of that convention slightly and the behavior changes. The schema design and the prompt are load-bearing together here.

Cross-rule references require explicit instruction to leave unresolved. Rule 12.2.d defines an early termination fee as "3 months of the annual service fee." Left to itself, the model wants to give a complete answer — it would look up the 0.35% rate from rule 12.2.b and inline it directly into 12.2.d. The prompt has to explicitly tell it to keep the reference as a pointer instead. This is a case where the model's instinct to be helpful works against the system design.

---

## Evaluating accuracy at scale

Three sample documents are enough to build and validate the pipeline. Five hundred documents need a more systematic approach.

**Building ground truth first.** The starting point is hand-labeling a 10% sample — around 50 documents — spread across every document type in the collection. Two annotators label each document independently, then compare. If they disagree on a field more than 30% of the time, the schema definition is ambiguous. That ambiguity needs to be fixed in the schema before evaluating the model — otherwise you're measuring schema confusion, not model accuracy.

**Per-field metrics, not a single score.** Different fields carry different weights:

- `operator` and `value` are the most critical — a `gte` vs `lte` flip is a policy inversion, not a formatting preference. These are weighted highest.
- `attribute` requires a synonym map before comparison — `credit_score` and `applicant_credit_score` are semantically identical and should count as a match.
- `rule_type` and `subject` are closed enums and are evaluated as exact matches.
- `extraction_notes` and `confidence` are spot-checked qualitatively, not scored automatically.

**Running the remaining 450 documents.** Spot-check 10% of each batch run manually. Use an LLM-as-judge pass — where a second model reviews each extraction against the source clause — as a triage signal to surface likely errors quickly. Treat it as a flag, not a verdict. Per-field accuracy becomes a CI metric: any prompt change that drops a field score by 2 or more percentage points requires human sign-off before it ships.

**What to watch for at scale.** The biggest risks are document types the model hasn't seen before, clauses that mix multiple rule types in unexpected ways, and phrasing patterns not covered by the few-shot examples. Tracking failure modes by document type — not just overall accuracy — makes it much easier to target prompt improvements where they actually matter.

---

## What would change for production

The current system works well for the three sample documents. Scaling it to a production environment would require changes at the input layer, the output layer, and the operational layer — but the core pipeline stays the same.

**PDF and scanned document support.** Real policy documents come as PDFs, not plain text. Adding `pdfplumber` for digital PDFs and an OCR layer for scanned documents handles the input conversion. The segmenter and everything downstream wouldn't need to change — only the step before segmentation.

**Chunking for long documents.** The pipeline currently sends one LLM call per document. Past roughly 50 pages, extraction quality degrades because the model's attention dilutes across a very long context. Since the regex segmenter already identifies every section header, the natural fix is splitting by section and running one LLM call per section. Cross-section references become unresolved pointers on the first pass, resolved by a second pass once all sections are extracted.

**Human review queue.** Rules where `confidence` is `"low"` or `needs_review` is `true` should go to an analyst before entering any downstream system. The pipeline already sets these flags — routing them to a review queue is straightforward. The open question is the UI: analysts need to see the original clause text, the extracted rule, and enough context to approve or correct it efficiently.

**Schema versioning in practice.** Every output envelope already includes `schema_version: "0.2"`. When the schema evolves, downstream consumers check the version field and handle migrations explicitly rather than breaking silently on unexpected fields.

**Evaluation as a continuous check.** In production, accuracy shouldn't just be measured at launch. Any change to the prompt, the schema, or the model version should automatically run against the labeled ground truth set and block deployment if per-field accuracy drops below the established threshold.

---

## Use cases

- Compliance automation
- Insurance underwriting rule management
- Vendor contract analysis
- Financial policy operationalization
- Intelligent document processing
- Decision-support and audit workflows

---

## Evaluation harness

There is a working evaluator in `evaluate.py` with hand-labeled ground truth for sample 1.

```bash
python evaluate.py ground_truth/sample1_eligibility.json output/sample1_eligibility.json
```

Currently scores 100% on sample 1. Fields compared: `rule_type`, `subject`, `constraint.attribute`, `constraint.operator`, `constraint.value`, `constraint.unit`. Missing and extra rules are reported separately from field-level accuracy.

To build ground truth for samples 2 and 3: copy the extractor output, go through each rule against the source text, correct anything wrong, save to `ground_truth/`.

---

## Future enhancements

- PDF and scanned document ingestion via OCR
- Per-section chunking for documents exceeding ~50 pages
- Human review queue UI for low-confidence extractions
- Cross-document reference resolution
- Time-bounded rule support with effective and expiry dates
- Multi-level exception chains beyond one level deep
- Multi-provider LLM support

---

## Current limitations

The schema handles the three included sample document types well. Known gaps:

- Cross-document references ("as defined in the Master Agreement") — `ref` only resolves within the same document
- Definition clauses ("For purposes of this section, 'co-signer' means...") — currently misclassified as `categorical_requirement`
- Procedural obligations ("must submit Form X within 30 days") — no rule type for workflow rules

None of these require a pipeline rewrite — only schema extensions and prompt updates.
