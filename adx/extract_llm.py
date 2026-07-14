"""
Structure the (already isolated) applicability clause into the Pydantic schema.

WHY AN LLM AT ALL. I could regex these two ADs. I'd be done in 30 minutes and it
would pass every test in the assignment. It would also be the wrong answer to the
actual brief, which is "hundreds of new ADs monthly ... should work on new, unseen
ADs". The exclusion grammar is where regex dies:

    "all MSN, except those on which Airbus mod 24591 has been embodied in
     production and except those on which have Airbus SB A320-57-1089 at
     Revision 04 has been embodied in service"

Note "except those on which have ... has been embodied" -- the AD itself is
ungrammatical. EASA writes these by hand and the phrasing drifts between ADs:
"except aeroplanes modified in accordance with", "post-mod NNNNN aeroplanes",
"pre-mod", "except those having ... embodied in production". Each variant is
another regex, each regex is a silent-miss risk, and a silent miss here means an
aircraft is wrongly cleared of a mandatory structural inspection.

So the split is: deterministic where the document structure is deterministic
(which section, which clause), LLM where the language is free-form (what the
clause *means*). The LLM sees ~500 characters, not 6 pages.

WHY NOT A VLM. Both PDFs have a complete, correctly-ordered text layer -- I
checked before choosing (see pdf_text.py). A VLM here buys nothing and costs
~100x, plus adds a transcription error mode ("24591" -> "24581") that text
extraction structurally cannot have. A VLM earns its place when applicability
lives in a *table* (MSN ranges per variant, common in Boeing ADs) where reading
order collapses, or when the PDF is a scan. pdf_text.py detects both and refuses
rather than guessing. I did not build the VLM branch: it isn't needed for these
documents and building it inside the time box would be architecture theatre.

WHAT STOPS THE LLM LYING. Two things, both deterministic and both after the call:
  1. Schema-forced output (tool-use / JSON-schema), so it cannot return prose.
  2. Grounding check: every model designation, mod number and SB number in the
     output must appear verbatim in the source span. A hallucinated "A319-112"
     fails the substring test and raises. This is cheap and it catches the one
     failure mode that actually matters here.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

from .models import ADApplicability
from .sectionize import Section

SYSTEM = """You are extracting the APPLICABILITY of an aviation Airworthiness Directive into a strict schema.

You are given ONLY the operative applicability clause. Do not infer anything not stated in it.

Rules:
- Emit one applicability GROUP per independent clause. If the AD says
  "<models A> except <exclusion X>; and <models B> except <exclusion Y>",
  that is TWO groups. Exclusion X must NOT be attached to models B.
- Expand every model designation exactly as written. Never expand a family
  ("A320") into variants that are not written, and never collapse written
  variants into a family.
- "all MSN" / "all manufacturer serial numbers" -> msn_constraint.mode = "all".
- Airbus "mod NNNNN" -> kind="mod". "SB XXX-YY-ZZZZ" -> kind="service_bulletin".
- "embodied in production" -> embodiment="production".
  "embodied in service" -> embodiment="in_service". Otherwise "unknown".
- "at Revision 04" -> revision="04". Because ADs accept later approved revisions
  of a referenced SB, use revision_operator="at_or_later" unless the AD explicitly
  restricts to one revision.
- An exclusion means: if embodied, the aircraft is NOT affected. Put it in excluded_if.
- required_modifications is for the rare inverse case ("applies only to aeroplanes
  on which mod N is embodied"). Usually empty.
- Every source_span must be copied verbatim from the input. Do not paraphrase.
- If something is genuinely ambiguous, still emit your best structure but add a
  sentence to unresolved_notes. Do not invent.
"""


def _user_prompt(sec: Section, ad_hint: str) -> str:
    return (
        f"Authority: {sec.authority}\n"
        f"AD reference: {ad_hint}\n\n"
        f"Document header:\n{sec.header}\n\n"
        f"OPERATIVE APPLICABILITY CLAUSE (this is the only text you may use):\n"
        f"\"\"\"\n{sec.text}\n\"\"\"\n"
    )


def _schema() -> dict[str, Any]:
    s = ADApplicability.model_json_schema()
    # These are filled in by the pipeline, not the model.
    for k in ("source_url", "source_sha256", "applicability_section_text", "extractor"):
        s.get("properties", {}).pop(k, None)
    return s


# ---------------------------------------------------------------- providers


def _call_anthropic(sec: Section, ad_hint: str, model: str) -> dict:
    import anthropic

    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    resp = client.messages.create(
        model=model,
        max_tokens=4000,
        temperature=0,
        system=SYSTEM,
        tools=[
            {
                "name": "emit_applicability",
                "description": "Emit the structured applicability of this AD.",
                "input_schema": _schema(),
            }
        ],
        tool_choice={"type": "tool", "name": "emit_applicability"},
        messages=[{"role": "user", "content": _user_prompt(sec, ad_hint)}],
    )
    for block in resp.content:
        if block.type == "tool_use":
            return block.input
    raise RuntimeError("Anthropic returned no tool_use block.")


def _call_openai(sec: Section, ad_hint: str, model: str) -> dict:
    from openai import OpenAI

    client = OpenAI(api_key=os.environ["OPENAI_API_KEY"])
    resp = client.chat.completions.create(
        model=model,
        temperature=0,
        response_format={
            "type": "json_schema",
            "json_schema": {"name": "applicability", "schema": _schema(), "strict": False},
        },
        messages=[
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": _user_prompt(sec, ad_hint)},
        ],
    )
    return json.loads(resp.choices[0].message.content)


def _call_gemini(sec: Section, ad_hint: str, model: str) -> dict:
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    resp = client.models.generate_content(
        model=model,
        contents=_user_prompt(sec, ad_hint),
        config=types.GenerateContentConfig(
            system_instruction=SYSTEM,
            temperature=0,
            response_mime_type="application/json",
            response_schema=_schema(),
        ),
    )
    return json.loads(resp.text)


PROVIDERS = {
    "anthropic": (_call_anthropic, "claude-sonnet-4-6"),
    "openai": (_call_openai, "gpt-4.1"),
    "gemini": (_call_gemini, "gemini-2.5-pro"),
}


# ---------------------------------------------------------------- grounding


TOKEN_RE = re.compile(r"[^A-Za-z0-9]")


def _norm(s: str) -> str:
    return TOKEN_RE.sub("", s).upper()


def ground(rules: ADApplicability, sec: Section) -> None:
    """
    Deterministic anti-hallucination gate. Every identifier the model emitted must
    literally occur in the clause it was given. Raises on the first violation --
    a wrong applicability list is not something to warn about and continue past.
    """
    haystack = _norm(sec.text)
    bad: list[str] = []

    for g in rules.groups:
        for m in g.aircraft_models:
            if _norm(m) not in haystack:
                bad.append(f"model '{m}' not present in source clause")
        for ref in list(g.excluded_if) + list(g.required_modifications):
            if _norm(ref.identifier) not in haystack:
                bad.append(f"{ref.kind.value} '{ref.identifier}' not present in source clause")
            if _norm(ref.source_span) not in haystack:
                bad.append(f"source_span for '{ref.identifier}' is not verbatim")

    if bad:
        raise ValueError("Grounding check failed:\n  - " + "\n  - ".join(bad))


def extract(sec: Section, ad_hint: str, provider: str = "anthropic", model: str | None = None) -> ADApplicability:
    fn, default_model = PROVIDERS[provider]
    raw = fn(sec, ad_hint, model or default_model)
    rules = ADApplicability.model_validate(raw)
    rules.applicability_section_text = sec.text
    rules.extractor = f"{provider}:{model or default_model}"
    ground(rules, sec)
    return rules
