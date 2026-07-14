# Report

*~4 hours. Forty minutes of that was reading the two ADs before writing any code, which turned out to be the whole game.*

## Approach

Four things in these documents will silently break an extraction pipeline. Only one of them is visible from the test matrix you supplied.

**1. The FAA AD's SUMMARY is a trap.** It opens: *"The FAA is superseding Emergency AD 2025-23-51, which applied to all The Boeing Company Model MD-11 and MD-11F airplanes."* That is the applicability of the **superseded** AD, past tense, three pages before the real one. The operative clause is paragraph (c), and it lists **eleven** models — MD-11, MD-11F, MD-10-10F, MD-10-30F, and the entire DC-10 line. Feed a whole 6-page Federal Register PDF to an LLM and ask which models it covers, and you have a very good chance of getting `["MD-11", "MD-11F"]` back, confidently.

The part that bothered me: **all three of your verification examples still pass with that wrong extraction.** They all use MD-11F, which is affected either way. Your supplied ground truth cannot detect the most likely failure of the most obvious implementation. Only the DC-10-30F and MD-10-10F rows in the 10-row matrix catch it.

I didn't try to fix this with a better prompt. I fixed it by keeping the trap out of the context window. `sectionize.py` regexes the document down to the operative clause — FAA `(c) Applicability` → `(d) Subject`; EASA `Applicability:` → `Definitions:` — and the model only ever sees that. Six pages become ~400 characters. **Deterministic where the document structure is deterministic; LLM only where the language is genuinely free-form.**

**2. Your example schema cannot represent the EASA AD.** Its applicability is two independent clauses:

> A320-211…-233, all MSN, **except** mod 24591 in production **and except** SB A320-57-1089 at Rev 04 in service; **and** A321-111/-112/-131, all MSN, **except** mod 24977 in production.

Flatten that to `{aircraft_models, excluded_if_modifications}` and mod 24977 — an A321-only exclusion — will clear an A320, and SB A320-57-1089 R04 will clear an A321. Both wrongly skip a mandatory structural inspection on an aircraft with fatigue cracking in the wing rear spar. **Neither is caught by your 10-row matrix**, which never pairs an A320 with 24977 or an A321 with the SB. A flat schema passes your tests and is broken.

So applicability is a **list of groups**, each carrying its own models, MSN constraint and exclusions, scoped to the clause they were written in. Your brief says "adapt as needed"; this is what needed adapting.

**3. "Not applicable" and "not affected" are different facts — and your own verification table uses both.** MD-11F vs the EASA AD is *not applicable*. A320-214 + mod 24591 vs the same AD is *not affected*. A boolean throws that away. The first means the AD is irrelevant to the tail; the second means it was relevant and the airframe is exempt **because of an embodied modification that must be evidenced in the airworthiness record**. I return `AFFECTED` / `NOT_AFFECTED` / `NOT_APPLICABLE` / `NEEDS_REVIEW`, with a reason trail on every decision.

**4. The AD you asked for is not the AD that gets served.** `/ad/2025-0254` redirects to **2025-0254R1** (5 Dec 2025, revising the 17 Nov original and its 28 Nov correction). R1 amends paragraphs (1), (7), (8) — compliance actions, not applicability — so my rules are the same either way. That's luck, and I only know it's luck because I read both. `fetch.py` records the *resolved* number and a SHA-256 of the bytes. "We extracted from whatever the URL served that Tuesday" is not an answer you want to give a regulator.

The rest: pdfplumber for text, a schema-bound LLM call, then a **deterministic grounding check** — every model designation, mod, SB and source span the model emits must appear verbatim in the clause it was given, or the pipeline raises. The evaluator is 100% deterministic. The LLM's job ends at extraction; it gets no vote on the verdict.

## Validation — what the model actually did

Three runs per AD at temperature 0 on `gemini-3.1-flash-lite`, diffed against a reference I built by reading the clauses myself.

**Every field that can flip a verdict was reproduced exactly, 3/3 runs.** All eleven FAA designations across the three sub-paragraphs — it did not take the SUMMARY bait. Both EASA clauses as separate groups, with each exclusion bound to the right models and never leaking across. Correct embodiments; correct `at_or_later` on the SB revision. All 13 supplied rows correct; 33/33 unit tests green.

Worth stating plainly: a **cheapest-tier, non-frontier model** got a regulatory extraction exactly right, repeatably — because it was handed 400 characters of pre-isolated clause and a schema that could only be filled one way. That is the sectioniser working, not the model being clever.

**And the diff found a bug in my schema.** My reference said `supersedes: [2007-0162, 2014-0169]`. The model said `supersedes: [2025-0254, 2007-0162, 2014-0169]`. Back to the source:

> "This AD **revises** EASA AD 2025-0254 … which **superseded** EASA AD 2007-0162 … and AD 2014-0169"

*Revises* and *supersedes* are different legal relations. R1 revises 2025-0254 (same AD, reissued); it supersedes the 2007 and 2014 ADs (different ADs, withdrawn). My schema has one field for two relations, so the model had one bucket and merged them — the only thing it could have done. **The model's output is correct given my schema. My schema is wrong.** It needs a `revises` field distinct from `supersedes`; an AD graph that can't tell "replaced by" from "reissued as" will eventually tell someone an AD is closed when it isn't.

I'm reporting this rather than quietly patching it, because *how* it surfaced is the point: not from your ground truth, not from my own adversarial tests, but from diffing a model against a human-verified baseline. It changes no verdict here. It would matter enormously at a hundred ADs a month.

## Challenges

**Modification semantics, not model matching, are the hard part.** Three axes, each capable of flipping a verdict:

- *Embodiment.* Mod 24591 exempts only aircraft on which it was embodied **in production**. Retrofitted in service, same number, not an exemption. Stated assumption in code: Airbus `mod NNNNN` defaults to production, SBs default to in-service.
- *Revision.* The AD exempts SB A320-57-1089 **at Rev 04**. Rev 03 is not an exemption — it is arguably the cause (the AD blames "insufficient re-sealing … as per SB A320-57-1089 up to Revision 3", and paragraph (10) forbids embodying anything lower). A revision-blind match clears that aircraft; mine doesn't. And since Ref. Publications accepts later approved revisions, the exclusion is "Rev 04 **or later**", not "exactly 04".
- *Missing data.* Fleet record says `SB A320-57-1089`, no revision, against a revision-specific exclusion → **undecidable**, not "not excluded". Returns `NEEDS_REVIEW`. A pipeline that quietly guesses across hundreds of ADs is worse than one that raises a hand.

**EASA's "Groups" are a false friend.** The AD defines Groups 1–4, and Group 2 is *"A321 aeroplanes having MSN 364 or MSN 385"* — which reads exactly like an MSN applicability constraint, and your matrix hands me an A321-112 at **MSN 364** as if daring me to use it. It isn't applicability; it selects an inspection threshold. That airframe's applicability was already decided one paragraph earlier by mod 24977, which excludes it outright.

**Designations don't normalise cleanly.** `Boeing 737-800` sits in your matrix against an AD titled *"…The Boeing Company Airplanes"* whose clause (c) opens *"applies to all The Boeing Company airplanes, certificated in any category"*. Match the manufacturer and you ground every 737 in service. The enumeration is the rule; the manufacturer line is scope-setting prose. And `A319-100` is a marketing designation, not a TCDS variant — it resolves cleanly only because the EASA AD scopes **no** A319 at all, despite A319 sharing TCDS EASA.A.064. A record reading just `A320` against an AD enumerating A320-211…-233 is genuinely undecidable → `NEEDS_REVIEW`.

**Two bugs I shipped and caught.** (a) The embodiment logic treated `mod 24591 (in service)` as an exemption, because "not explicitly production" fell through to the production default. None of your 13 rows would ever have caught it; my own adversarial test did. (b) I wrote the AD-library attachment-link parser against the *rendered* page and assumed a relative `href`. The link is absolute. It died on the first live fetch and now has its own offline regression suite pinned to real markup from both authorities.

## Limitations

- **The sectioniser is template-coupled.** Two regexes, two authorities. TCCA/ANAC/CAAC need new patterns. I take that trade because it fails **loudly** (`sanity_check` refuses on a suspiciously short/long/model-free section) where a whole-document LLM prompt fails **silently**. With more time I'd invert it: a cheap LLM clause-locator returning character offsets, regex-verified where a pattern exists.
- **No VLM branch.** Both PDFs are born-digital with clean, ordered text layers — I measured before choosing (`pdf_text.py` raises `ScannedDocument` rather than letting a model hallucinate around 12 characters of noise). A VLM earns its place when applicability lives in a **table** (MSN ranges per variant, common in Boeing ADs, where reading order collapses) or on scanned legacy ADs. I detect both and refuse; I did not build the branch. Building it for two documents that don't need it would be architecture theatre.
- **`supersedes` conflates two legal relations** (above). Needs splitting. No test would have caught it.
- **MSN ranges are implemented but unexercised.** Both ADs say "all MSN". The model supports list/range/below/above because Boeing ADs use them — treat it as unvalidated until a real AD exercises it.
- **Flight hours/cycles deliberately out of scope.** They appear in both ADs, but in *compliance times*, never in *applicability*. I separated "is this aircraft in scope" from "what must be done and by when", and built only the first.
- **Model churn is mitigated, not solved.** Auto-selection stops the pipeline dying on a retired model string, but two runs three months apart may silently use different models. Hence `extractor` stamped on every rules row — and hence the regression corpus below.
- **`unresolved_notes` is written but nothing consumes it.** It should be a review queue, not a comment field.

## Trade-offs

**Why an LLM at all?** I could regex these two ADs, finish in thirty minutes, and pass every test you set. It would be the wrong answer to your actual brief — *hundreds of new ADs monthly, must work on unseen ADs*. The exclusion grammar is where regex dies. The EASA clause reads *"except those on which **have** Airbus SB A320-57-1089 at Revision 04 **has been** embodied in service"* — the AD is ungrammatical; a human wrote it and nobody proofread it. Across ADs the same concept appears as "post-mod NNNNN", "pre-mod", "except aeroplanes modified in accordance with", "except those having … embodied in production". Each variant is another regex; each regex is a silent-miss risk; a silent miss wrongly clears an aircraft of a mandatory inspection.

**Why not *only* an LLM?** The two things a model is bad at here — knowing which of six pages is legally operative, and not inventing an aircraft variant — are both cheaply solved deterministically. So the LLM is sandwiched: deterministic section isolation before it, deterministic grounding after it, deterministic rule evaluation downstream. One job, 400 characters, everything verifiable against source.

**Text vs VLM:** I chose text because I measured the text layer first, and I'd switch to a VLM the moment applicability moves into a table. The detector exists; the branch doesn't.

**Model choice, and why I stopped hardcoding it.** Three model strings, three failures in one sitting: `gemini-2.5-pro` → `limit: 0` (Pro is off the free tier — no quota, not exhausted quota); `gemini-2.5-flash` → 404, *"no longer available to new users"*; then the auto-picked preview model → 503, overloaded. So the pipeline resolves the model from the live catalogue, ranks it (cheapest tier first, **stable ahead of preview** — preview capacity is the first thing to evaporate under load), walks down the list on failure, retries 429/503 honouring the server's own `RetryInfo`, and stamps the model it actually called onto the record. A regulatory pipeline should not die on someone else's release schedule.

**Provider portability was a design constraint, not a nicety.** I originally hand-wrote the JSON schema; that carries `$defs`/`$ref`, which Gemini's structured-output mode rejects — so my "provider-agnostic" code only ever worked on one provider. Worse: OpenAI's strict mode marks **every** property required, and my schema had `source_sha256` on it. Strict mode would have obliged the model to emit one — and a model asked for a 64-character hex string will produce a beautiful, entirely fabricated hash, on the one record whose whole job is traceability. The schema is now split: `ExtractedApplicability` is what the model fills; `ADApplicability` adds provenance the pipeline computes. **The LLM extracts meaning; the pipeline attests to origin.**

**With another day:** split `supersedes`/`revises`; a cross-model comparator (same clause, two providers, diff the fingerprints — stronger than one model agreeing with itself); a table-aware branch for MSN ranges. And the one that actually matters: a **frozen regression corpus**. Fifty ADs, extracted once, human-verified once, locked. Every prompt change, model swap and schema tweak diffed against it before shipping. Extraction quality at a hundred ADs a month isn't established by getting two documents right — it's established by never silently getting a document *wrong* again after you've once gotten it right. That, not the extraction code, is where I'd spend the second day.
