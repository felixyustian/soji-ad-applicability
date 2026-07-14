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
import random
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
# it actually serves, rank the catalogue, and walk down it.
#
# Ranking is deliberate. Small models first: the model gets ~400 characters of
# already-isolated clause against a rigid schema, and the reasoning was done upstream by
# the sectioniser. If this only worked on a frontier model, the pipeline would be badly
# designed. Stable before preview, because preview capacity is exactly what evaporates
# under load (a 503 on a -preview model is not an anomaly, it's Tuesday).
TIER_RANK = {"flash-lite": 0, "flash": 1, "pro": 2}
_CATALOGUE: list[str] | None = None


def _tier(name: str) -> int | None:
    if "flash-lite" in name:
        return TIER_RANK["flash-lite"]
    if "flash" in name:
        return TIER_RANK["flash"]
    if "pro" in name:
        return TIER_RANK["pro"]
    return None


def _version(name: str) -> float:
    m = re.search(r"gemini-(\d+)(?:\.(\d+))?", name)
    return float(f"{m.group(1)}.{m.group(2) or 0}") if m else 0.0


def _gemini_candidates(client) -> list[str]:
    """Rank the models this key can actually call. Cached: one list() per process."""
    global _CATALOGUE
    if _CATALOGUE is not None:
        return _CATALOGUE

    try:
        names = [
            m.name.split("/")[-1]
            for m in client.models.list()
            if "generateContent" in (getattr(m, "supported_actions", None) or [])
        ]
    except Exception as e:
        raise SystemExit(f"Could not list Gemini models: {e}") from e

    cand = [
        n
        for n in names
        if n.startswith("gemini-")
        and _tier(n) is not None
        and not any(
            x in n
            for x in ("embedding", "image", "tts", "live", "vision", "robotics", "computer-use", "thinking")
        )
    ]
    if not cand:
        raise SystemExit(f"No usable Gemini text models on this key. Saw: {sorted(names)[:20]}")

    # cheap tier -> stable before preview -> newest version -> deterministic tiebreak
    cand.sort(key=lambda n: (_tier(n), "preview" in n, -_version(n), n))
    _CATALOGUE = cand
    return cand


_RETRYABLE = ("RESOURCE_EXHAUSTED", "429", "UNAVAILABLE", "503", "INTERNAL", "500")


_RETRYABLE = ("RESOURCE_EXHAUSTED", "429", "UNAVAILABLE", "503", "INTERNAL", "500")
_RETRY_RE = re.compile(r"""['"]retryDelay['"]:\s*['"](\d+(?:\.\d+)?)s""")


def _retry_delay(msg: str, default: float) -> float:
    """Honour the server's own RetryInfo when it gives us one."""
    m = _RETRY_RE.search(msg)
    return float(m.group(1)) + 2 if m else default


def _generate(client, cfg, model: str, prompt: str, attempts: int = 4):
    """One model, with backoff. Raises _ModelUnavailable when this model is a dead end."""
    for attempt in range(attempts):
        try:
            return client.models.generate_content(model=model, contents=prompt, config=cfg)
        except Exception as e:
            msg = str(e)
            if "NOT_FOUND" in msg or "404" in msg:
                raise _ModelUnavailable(f"{model}: not available on this key") from e
            if "limit: 0" in msg:
                raise _ModelUnavailable(f"{model}: no free-tier quota (limit: 0)") from e
            if not any(t in msg for t in _RETRYABLE):
                raise  # a real error -- schema rejection, auth, bad request. Do not paper over it.
            if attempt == attempts - 1:
                raise _ModelUnavailable(f"{model}: still failing after {attempts} attempts") from e
            wait = _retry_delay(msg, default=5 * (2 ** attempt)) + random.uniform(0, 2)
            why = "overloaded" if ("503" in msg or "UNAVAILABLE" in msg) else "rate-limited"
            print(f"  [retry] {model} {why}; sleeping {wait:.0f}s ({attempt + 1}/{attempts})")
            time.sleep(wait)


class _ModelUnavailable(RuntimeError):
    """This model can't serve us right now. Not fatal -- try the next one."""


def _call_gemini(sec: Section, ad_hint: str, model: str | None) -> tuple[ExtractedApplicability, str]:
    from google import genai
    from google.genai import types

    key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not key:
        raise SystemExit("Set GEMINI_API_KEY (free key: https://aistudio.google.com/apikey).")

    client = genai.Client(api_key=key)
    cfg = types.GenerateContentConfig(
        system_instruction=SYSTEM,
        temperature=0,
        response_mime_type="application/json",
        response_schema=ExtractedApplicability,  # SDK derives the schema
    )
    prompt = _user_prompt(sec, ad_hint)

    # A pinned model gets no fallback -- if you asked for it by name, you want it or an error.
    candidates = [model] if model else _gemini_candidates(client)

    failures: list[str] = []
    for name in candidates:
        try:
            resp = _generate(client, cfg, name, prompt)
        except _ModelUnavailable as e:
            failures.append(str(e))
            if model:
                raise SystemExit(
                    f"\n{e}\nRun `python -m adx.cli models` to see what this key can call, "
                    f"or drop --model to let the pipeline pick.\n"
                ) from e
            print(f"  [fallback] {e} -- trying the next model")
            continue

        parsed = getattr(resp, "parsed", None)
        out = (
            parsed
            if isinstance(parsed, ExtractedApplicability)
            else ExtractedApplicability.model_validate(json.loads(resp.text))
        )
        return out, name

    raise SystemExit(
        "\nEvery candidate Gemini model failed:\n  - " + "\n  - ".join(failures) + "\n"
        "This is a capacity/quota problem, not a code problem. Options:\n"
        "  make extract RUNS=1            (fewer calls)\n"
        "  make extract PROVIDER=openai   (different provider)\n"
        "  wait and retry\n"
    )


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
