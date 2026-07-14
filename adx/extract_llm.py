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
clause *means*). The LLM sees ~400 characters, not 6 pages.

WHY NOT A VLM. Both PDFs have a complete, correctly-ordered text layer -- I
checked before choosing (see pdf_text.py). A VLM here buys nothing and costs
~100x, plus adds a transcription error mode ("24591" -> "24581") that text
extraction structurally cannot have. A VLM earns its place when applicability
lives in a *table* (MSN ranges per variant, common in Boeing ADs) where reading
order collapses, or when the PDF is a scan. pdf_text.py detects both and refuses
rather than guessing. I did not build the VLM branch: it isn't needed for these
documents and building it inside the time box would be architecture theatre.

WHAT STOPS THE LLM LYING. Three things, all deterministic, all outside the model:

  1. SCHEMA BINDING. Each SDK is handed the Pydantic class itself, not a
     hand-written JSON schema -- Gemini and OpenAI both derive (and, for OpenAI,
     strict-ify) it natively. Hand-rolling the schema is how you end up with
     $defs/$ref that one provider silently rejects and another quietly ignores.

  2. SCHEMA SCOPE. The model is bound to ExtractedApplicability, which contains no
     provenance fields. OpenAI's strict mode marks *every* property required, so a
     source_sha256 in the schema would oblige the model to invent a hash. The LLM
     extracts meaning; the pipeline attests to origin.

  3. GROUNDING. Every model designation, mod number, SB number and source_span the
     model emits must appear verbatim in the clause it was given, or extract()
     raises. Cheap, and it kills the one failure mode that actually matters here:
     inventing an aircraft variant.
"""

from __future__ import annotations

import json
import os
import re
import time

from .models import ADApplicability, ExtractedApplicability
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
        f'"""\n{sec.text}\n"""\n'
    )


# ---------------------------------------------------------------- providers
#
# Each returns an ExtractedApplicability. No hand-written JSON schema anywhere:
# the SDKs derive it from the Pydantic class, which is the only way to get one
# schema all three providers actually agree on.


# Model strings rot. Google retired gemini-2.0-flash in Mar 2026, moved Pro off the free
# tier in Apr 2026, and gemini-2.5-flash now 404s for new keys ("no longer available to
# new users"). Hardcoding a model name means the pipeline breaks on someone else's release
# schedule, which is a stupid way for a regulatory pipeline to fail. So: ask the API what
# it actually serves, and pick the cheapest thing that can do the job.
#
# Preference order is deliberate -- small models first. The model gets ~400 characters of
# already-isolated clause against a rigid schema; the reasoning was done upstream by the
# sectioniser. If this only works on a frontier model, the pipeline is badly designed.
GEMINI_PREFERENCE = [
    "flash-lite",   # cheapest tier that can do constrained extraction
    "flash",        # then flash
    "pro",          # only if nothing else is available
]


def _resolve_gemini_model(client) -> str:
    """Pick a live model from the API's own catalogue rather than a hardcoded guess."""
    try:
        names = [
            m.name.split("/")[-1]
            for m in client.models.list()
            if "generateContent" in (getattr(m, "supported_actions", None) or [])
        ]
    except Exception as e:
        raise SystemExit(f"Could not list Gemini models: {e}") from e

    # Drop non-text and preview-only noise we don't want silently selected.
    cand = [
        n
        for n in names
        if n.startswith("gemini-")
        and not any(x in n for x in ("embedding", "image", "tts", "live", "vision", "robotics", "computer-use"))
    ]
    if not cand:
        raise SystemExit(f"No usable Gemini text models on this key. Saw: {sorted(names)[:20]}")

    for tier in GEMINI_PREFERENCE:
        hits = sorted(
            (n for n in cand if tier in n),
            key=lambda n: ("preview" in n, "-latest" in n, n),  # stable before preview
            reverse=True,
        )
        if hits:
            chosen = hits[0]
            print(f"  [model] auto-selected {chosen} (override with --model)")
            return chosen

    return sorted(cand)[-1]


def _call_gemini(sec: Section, ad_hint: str, model: str | None) -> tuple[ExtractedApplicability, str]:
    from google import genai
    from google.genai import types

    key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not key:
        raise SystemExit("Set GEMINI_API_KEY (free key: https://aistudio.google.com/apikey).")

    client = genai.Client(api_key=key)
    model = model or _resolve_gemini_model(client)

    cfg = types.GenerateContentConfig(
        system_instruction=SYSTEM,
        temperature=0,
        response_mime_type="application/json",
        response_schema=ExtractedApplicability,  # SDK derives the schema
    )

    # Free-tier quota is per-minute AND per-day, and a 429 here is a normal
    # operating condition, not an exception. Honour the server's RetryInfo.
    for attempt in range(5):
        try:
            resp = client.models.generate_content(
                model=model, contents=_user_prompt(sec, ad_hint), config=cfg
            )
            break
        except Exception as e:
            msg = str(e)
            if "NOT_FOUND" in msg or "404" in msg:
                raise SystemExit(
                    f"\n{model} is not available on this key "
                    f"(Google retires model strings on its own schedule).\n"
                    f"Run `python -m adx.cli models` to see what this key can actually call,\n"
                    f"then either drop --model (auto-select) or pass a live one.\n"
                ) from e
            if "RESOURCE_EXHAUSTED" not in msg and "429" not in msg:
                raise
            if "limit: 0" in msg:
                raise SystemExit(
                    f"\n{model} has NO free-tier quota (the API reports limit: 0).\n"
                    f"Either use a free-tier model:\n"
                    f"    make extract MODEL=gemini-2.5-flash\n"
                    f"or enable billing on the Google Cloud project behind this key.\n"
                ) from e
            wait = _retry_delay(msg, default=20 * (attempt + 1))
            print(f"  [429] rate-limited on {model}; sleeping {wait:.0f}s (attempt {attempt + 1}/5)")
            time.sleep(wait)
    else:
        raise SystemExit(f"{model}: rate-limited five times. Slow down (--runs 1) or switch model.")

    parsed = getattr(resp, "parsed", None)
    if isinstance(parsed, ExtractedApplicability):
        return parsed, model
    return ExtractedApplicability.model_validate(json.loads(resp.text)), model


_RETRY_RE = re.compile(r"[\'\"]retryDelay[\'\"]:\s*[\'\"](\d+(?:\.\d+)?)s")


def _retry_delay(msg: str, default: float) -> float:
    m = _RETRY_RE.search(msg)
    return float(m.group(1)) + 2 if m else default


def _call_openai(sec: Section, ad_hint: str, model: str) -> tuple[ExtractedApplicability, str]:
    from openai import OpenAI

    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        raise SystemExit("Set OPENAI_API_KEY.")

    client = OpenAI(api_key=key)
    resp = client.beta.chat.completions.parse(
        model=model,
        temperature=0,
        messages=[
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": _user_prompt(sec, ad_hint)},
        ],
        response_format=ExtractedApplicability,  # SDK strict-ifies the schema
    )
    msg = resp.choices[0].message
    if msg.refusal:
        raise RuntimeError(f"OpenAI refused: {msg.refusal}")
    return msg.parsed, model


def _call_anthropic(sec: Section, ad_hint: str, model: str) -> tuple[ExtractedApplicability, str]:
    import anthropic

    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise SystemExit("Set ANTHROPIC_API_KEY.")

    client = anthropic.Anthropic(api_key=key)
    resp = client.messages.create(
        model=model,
        max_tokens=4000,
        temperature=0,
        system=SYSTEM,
        tools=[
            {
                "name": "emit_applicability",
                "description": "Emit the structured applicability of this AD.",
                "input_schema": ExtractedApplicability.model_json_schema(),
            }
        ],
        tool_choice={"type": "tool", "name": "emit_applicability"},
        messages=[{"role": "user", "content": _user_prompt(sec, ad_hint)}],
    )
    for block in resp.content:
        if block.type == "tool_use":
            return ExtractedApplicability.model_validate(block.input), model
    raise RuntimeError("Anthropic returned no tool_use block.")


# gemini-2.5-flash, not -pro: Pro has NO free tier (the API reports "limit: 0" on a
# free key), and this task does not need Pro. The model is being handed ~400 characters
# of already-isolated clause and a rigid schema -- the hard part was removed upstream by
# the sectioniser. If the extraction is only correct on a frontier model, the pipeline is
# badly designed. Override with --model if you want to compare.
PROVIDERS: dict[str, tuple] = {
    "gemini": (_call_gemini, None, "GEMINI_API_KEY"),
    "openai": (_call_openai, "gpt-4.1", "OPENAI_API_KEY"),
    "anthropic": (_call_anthropic, "claude-sonnet-4-6", "ANTHROPIC_API_KEY"),
}

DEFAULT_PROVIDER = os.environ.get("LLM_PROVIDER", "gemini")


# ---------------------------------------------------------------- grounding


TOKEN_RE = re.compile(r"[^A-Za-z0-9]")


def _norm(s: str) -> str:
    return TOKEN_RE.sub("", s).upper()


def ground(rules: ADApplicability | ExtractedApplicability, sec: Section) -> None:
    """
    Deterministic anti-hallucination gate. Every identifier the model emitted must
    literally occur in the clause it was given. Raises on the first violation -- a
    wrong applicability list is not something to warn about and continue past.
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


def extract(
    sec: Section,
    ad_hint: str,
    provider: str = DEFAULT_PROVIDER,
    model: str | None = None,
    source_url: str | None = None,
    source_sha256: str | None = None,
) -> ADApplicability:
    fn, default_model, _env = PROVIDERS[provider]
    requested = model or default_model  # may be None -> the provider resolves it live

    # The provider hands back the model it ACTUALLY called. Recording "auto" would be a
    # provenance hole: a rules row you cannot reproduce is a rules row you cannot defend.
    extracted, used = fn(sec, ad_hint, requested)

    rules = ADApplicability.from_extraction(
        extracted,
        ad_id=ad_hint,
        source_url=source_url,
        source_sha256=source_sha256,
        applicability_section_text=sec.text,
        extractor=f"{provider}:{used}",
    )
    ground(rules, sec)
    return rules
