# Legal Policy Intelligence Engine

An AI-powered pipeline that reads raw policy documents and converts them into structured, machine-readable JSON rules. Built for insurance policies, vendor contracts, and compliance documents — the kind of documents that analysts currently read manually and enter into systems by hand.

---

## What it does

Given a plain text policy document. It would give back a clean JSON file. In the JSON where every rule, eligibility condition, portfolio limit, and fee structure would be broken down into structured fields with consistent IDs, operators, values, and traceability back to the exact source clause.

That output can be feed easily into compliance systems, decision engines, or review queues without any manual transcription.

---

## Features

Extracts eligibility rules, concentration limits, fee structures, and categorical requirements.

Outputs structured JSON with consistent rule IDs and full source traceability.

Handles phrasing variation — "shall not exceed", "must not be more than", and "may not exceed" all map to the same operator.

Correctly identifies exceptions nested inside rules rather than treating them as separate rules.

Supports cross rule references without hardcoding values.

Flags low confidence extractions for human review automatically.

Validates clause coverage and reference integrity after every extraction.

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

## How to run your solution (setup, dependencies, commands)?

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

## Your approach and design decisions — why you chose the method you did (regex, LLM, hybrid, etc.)

I have used uses a hybrid approach where regex used for parsing document structure, LLM for language understanding. Each tool handles what it is actually good at.

**Why not pure regex?** Policy language is too varied. "Shall not exceed", "must not be more than", and "may not exceed" all mean the same constraint but would require a constantly growing synonym list to catch with regex. Every new document that phrases things differently would break something. That would be humanly difficult.

**Why not pure LLM?** Outputs aren't stable enough for structural fields. Run the same document twice and there is likelihood of getting of getting different answers for credit_score one run and applicant_credit_score the next. Rule IDs may shift. Cross references become unresolvable. For anything a downstream system keys on, we need determinism.

Hence, the split: regex handles section headers, clause boundaries, and rule IDs. The LLM handles meaning semantically what a clause says, what type of rule it is, how exceptions relate to the base rule.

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

`rule_type` — the shape of the constraint: `threshold`, `concentration_limit`, `categorical_requirement`, or `fee`.

`rule_family` — the business domain: `eligibility`, `portfolio_limit`, or `fee`.

---

## Reliability features

The input is pre-processed through regex function before it is passed to LLM. This enforces LLM to have write the schema before the input is processed by LLM. This ensures that LLM the response has no fence stripping and format guessing.

Every LLM response is validated against a strict Pydantic schema. If validation fails, the exact error is sent back to the model and it gets chance to correct its output before the pipeline gives up.

**Reconciliation.** After the LLM responds, the pipeline overwrites all structural fields clause IDs, source references, original text with values derived from the regex parser. The LLM's semantic output is preserved, but traceability is always grounded in the source document.

**Document-level validation.** After reconciliation, the validator checks three things:

Every clause produced at least one rule.

Checks derived fee references point to real rule IDs.

Low confidence rules are flagged for human review.

---

## What an LLM does well here and where it struggles — be specific, reference actual examples from the samples

Testing against all three sample documents revealed clear patterns in where the model handles well and where it needed guardrails.

**What it gets right:**

Observed that across the samples, whenever the same constraint appeared as "shall not exceed", "must not be more than", and "may not exceed.", The model mapped all three to less than equal to without any special handling. A regex approach would need an explicit synonym list for every variation and still break on anything new.

In sample 1 of section 5.1.d the eligibility sample reads: "DTI must not exceed 40%, or 45% if a co-signer has a credit score above 750." The model correctly reads this as one rule with a conditional override rather than two independent rules. Getting this wrong would cause double counting in any downstream system that evaluates rules separately.

In sample 2, the section says that the limits apply to the entire portfolio. But the five clauses that follow does not repeat this. If a model looks at each clause separately, it will assume each rule applies only to the applicant. However, since the opening statement is included as shared context, the model understands that all five rules actually apply to the overall portfolio.

**Where it needs help:**

The model does not naturally know when to split a clause. In Rule 5.1.c, one sentence includes both a personal credit score rule and a portfolio-level limit. The prompt has been written in such a way so that the model understands these into two rules separately. Hence, the output depends heavily on both the schema design and how the prompt is written.

Cross rule references require explicit instruction to leave unresolved. Rule 12.2.d talks about early termination fee as "If the policy is cancelled within the first 24 months, the applicant shall pay a fee equal to 3 months of the annual service fee." Left to itself, the model would to give a complete answer it would look up the 0.35% rate from rule 12.2.b and inline it directly into 12.2.d. The prompt must explicitly tell it to keep the reference as a pointer instead. This is a case where the model's instinct to be helpful works against the system design.

The model does not automatically cross-references. It may hallucinate. In Rule 12.2.d, the early termination fee depends on another rule (12.2.b). On its own, the model would pull the 0.35% rate from 12.2.b and include it directly. Hence the prompt needs to be clearly defines so that it keeps a reference instead of filling it in. If not, the model would instinct to complete the answer, instead of actually going against the intended design.

---

## How would you evaluate accuracy if this ran on 500 documents instead of 3 samples?

At 500 documents, we need to move from it looks right to measurable and repeatable.

**Define what "accuracy" means (very explicitly).** It should be evaluated at multiple levels:

Rule detection accuracy: Did we find the right number of rules?

Field-level accuracy: subject, condition, threshold, unit, scope, exceptions.

Structural accuracy: Did we split/merge rules correctly?

Context handling: portfolio vs applicant, inherited clauses, cross-references.

**Create a gold standard with ground truth.** Sample roughly 50–100 documents (not all 500). Annotate each rule, correct decomposition (split vs single), and all structured fields. Then use double annotation plus adjudication for consistency. This becomes your evaluation dataset.

**Use precision / recall / F1 at multiple layers.** Rule-level (detection) and field-level (extraction quality). Build automated validation rules wherever possible and continuously based on the learning.

Some errors do not need humans: percentage values must have %, money fields must have currency, thresholds must match operator types, no missing required fields, cross-rule references must remain unresolved (if that is your design). This gives you a sanity accuracy layer at scale.

**Measure consistency (important for LLMs).** Run the same documents multiple times. Check variance in outputs. Track stability of rule count, extracted values, and structure. If outputs fluctuate, system is not production ready.

**Scale strategy for 500 docs.** Evaluate deeply on 50–100 docs (gold set). Run lightweight checks on all 500: rule counts, schema validation, anomaly detection (outliers).

---

## What you would change for a production system (you do not need to build it, just describe it)

Real policy documents may come as scanned PDFs in printed or handwritten form, not as plain text. Have to use hybrid approach of OCR and Regex, probably VLM for proper extraction of different entities. Proper chunking and breaking of rules. Rules engines. Continuous learning and updating dictionary. Human review before accepting.

---

## Evaluation harness

```bash
python evaluate.py ground_truth/sample1_eligibility.json output/sample1_eligibility.json
```

Currently scores 100% on sample 1. Fields compared: `rule_type`, `subject`, `constraint.attribute`, `constraint.operator`, `constraint.value`, `constraint.unit`. Missing and extra rules are reported separately from field-level accuracy.
