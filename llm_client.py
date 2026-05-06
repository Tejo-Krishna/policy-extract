"""
llm_client.py — Stage 2b: LLM Call

Responsibility: send the prompt to Claude and return a validated ExtractionOut.

Two key design decisions here:

1. Tool use instead of plain text prompting
   We pass TOOL_DEF to the API and force the model to respond through the tool.
   This means the API enforces the schema before our code sees the response —
   no more fence-stripping, no more rfind("}") hacks. If the schema is violated,
   the API rejects it, not us.

2. Retry on Pydantic validation failure
   If the LLM returns structurally valid JSON but semantically wrong fields
   (e.g. a missing required key), Pydantic raises ValidationError. We send the
   error message back to the model and give it one chance to fix its output.
   Previously, any validation failure crashed the whole document. Now it recovers.
"""

import time
from typing import Optional

import anthropic
from pydantic import ValidationError

from models import TOOL_DEF, ExtractionOut

# ── LLM config ─────────────────────────────────────────────────────────────────
MODEL       = "claude-sonnet-4-6"
MAX_TOKENS  = 4096
TEMPERATURE = 0    # zero temperature for deterministic, consistent extractions


def call_llm(prompt: str) -> ExtractionOut:
    """
    Call Claude with tool use and return a validated ExtractionOut.

    Retry logic (up to 2 attempts):
      - Attempt 1: send the prompt, parse and validate the response.
      - If ValidationError: append the error to the conversation and retry once.
        The model sees exactly what it got wrong and can correct it.
      - If APIError (network/transient): wait 2 seconds and retry once.
      - If both attempts fail: raise so extract_from_file() returns an error envelope.
    """
    client   = anthropic.Anthropic()
    messages: list[dict] = [{"role": "user", "content": prompt}]
    last_error: Optional[Exception] = None
    last_response = None

    for attempt in range(2):
        try:
            last_response = client.messages.create(
                model=MODEL,
                max_tokens=MAX_TOKENS,
                temperature=TEMPERATURE,
                tools=[TOOL_DEF],
                # Force the model to call this specific tool — no free-text fallback
                tool_choice={"type": "tool", "name": "submit_extracted_rules"},
                messages=messages,
            )

            # Extract the tool_use block from the response
            tool_block = next(
                (b for b in last_response.content if b.type == "tool_use"), None
            )
            if tool_block is None:
                raise ValueError("No tool_use block in LLM response")

            # Pydantic validates field types and required fields.
            # If this passes, the output is structurally correct.
            return ExtractionOut.model_validate(tool_block.input)

        except ValidationError as exc:
            last_error = exc
            if attempt == 0 and last_response is not None:
                # Send the validation error back so the model can self-correct
                messages.append({"role": "assistant", "content": last_response.content})
                messages.append({
                    "role": "user",
                    "content": (
                        f"Your output failed schema validation with the following errors:\n\n{exc}\n\n"
                        "Please correct the output and call submit_extracted_rules again."
                    ),
                })

        except anthropic.APIError:
            if attempt == 0:
                time.sleep(2)   # brief wait for transient API errors
            else:
                raise

    raise ValueError(f"Output failed validation after 2 attempts: {last_error}")
