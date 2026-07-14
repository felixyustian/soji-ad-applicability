# Report

*I spent the first ~40 minutes reading the two ADs before writing any code, which turned out to be the whole game. On the time box, see the last section.*

## Approach

Four things in these documents will silently break an extraction pipeline. Only one of them is visible from the test matrix you supplied.

**1. The FAA AD's SUMMARY is a trap.** It opens: *"The FAA is superseding Emergency AD 2025-23-51, which applied to all The Boeing Company Model MD-11 and MD-11F airplanes."* That is the applicability of the **superseded** AD, past tense, three pages before the real one. The operative clause is paragraph (c), and it lists **eleven** models — MD-11, MD-11F, MD-10-10F, MD-10-30F, and the entire DC-10 line. Hand a whole 6-page Federal Register PDF to an LLM and there is a good chance it returns `["MD-11", "MD-11F"]`, confidently. The part that bothered me: **all three of your verification examples still pass with that wrong extraction** — they all use MD-11F, which is affected either way. Your ground truth cannot detect the most likely failure of the most obvious implementation. Only the DC-10-30F and MD-10-10F rows in the 10-row matrix catch it.

I didn't fix this with a better prompt. I fixed it by keeping the trap out of the context window. `sectionize.py` cuts the document down to the operative clause — FAA `(c) Applicability` → `(d) Subject`; EASA `Applicability:` → `Definitions:` — and the model only ever sees that. Six pages become ~400 characters. **Deterministic where the document structure is deterministic; LLM only where the language is genuinely free-form.**

**2. Your example schema cannot represent the EASA AD.** Its applicability is two independent clauses: A320-211…-233, all MSN, *except* mod 24591 in production *and except* SB A320-57-1089 at Rev 04 in service; **and** A321-111/-112/-131, all MSN, *except* mod 24977 in production. Flatten that into `{aircraft_models, excluded_if_modifications}` and mod 24977 — an A321-only exclusion — will clear an A320, and SB A320-57-1089 R04 will clear an A321. Both wrongly skip a mandatory structural inspection on an aircraft with fatigue cracking in the wing rear spar. **Neither is caught by your 10-row matrix**, which never pairs an A320 with 24977 or an A321 with the SB. A flat schema passes your tests and is broken. So applicability is a **list of groups**, each carrying its own models, MSN constraint and exclusions, scoped to the clause they were written in.

**3. "Not applicable" and "not affected" are different facts — and your own verification table uses both.** MD-11F vs the EASA AD is *not applicable*. A320-214 + mod 24591 vs the same AD is *not affected*. The first means the AD is irrelevant to the tail; the second means it was relevant and the airframe is exempt **because of an embodied modification that must be evidenced in the airworthiness record**. A boolean throws that away. I return `AFFECTED` / `NOT_AFFECTED` / `NOT_APPLICABLE` / `NEEDS_REVIEW`, with a reason trail on every decision.

**4. The AD you asked for is not the AD that gets served.** `/ad/2025-0254` redirects to **2025-0254R1** (5 Dec 2025, revising the 17 Nov original and its 28 Nov correction). R1 amends paragraphs (1), (7), (8) — compliance actions, not applicability — so my rules are the same either way. That is luck, and I only know it is luck because I read both. The fetcher records the *resolved* number and a SHA-256 of the bytes. "We extracted from whatever the URL served that Tuesday" is not an answer you want to give a regulator.

The rest: pdfplumber for text, a schema-bound LLM call, then a **deterministic grounding check** — every model designation, mod, SB and source span the model emits must appear verbatim in the clause it was given, or the pipeline raises. The evaluator is 100% deterministic. The LLM's job ends at extraction; it gets no vote on the verdict.

## Validation — what the model actually did

Three runs per AD at temperature 0 on `gemini-3.1-flash-lite`, diffed against a reference I built by reading the clauses myself. **Every field that can flip a verdict was reproduced exactly, 3/3 runs.** All eleven FAA designations across the three sub-paragraphs — it did not take the SUMMARY bait. Both EASA clauses as separate groups, each exclusion bound to the right models, never leaking across. Correct embodiments; correct *at-or-later* on the SB revision. All 13 supplied rows correct; 33/33 tests green.

Worth stating plainly: a **cheapest-tier, non-frontier model** got a regulatory extraction exactly right, repeatably, because it was handed 400 characters of pre-isolated clause and a schema that could only be filled one way. That is the sectioniser working, not the model being clever.

**And the diff found a bug in my schema.** My reference said `supersedes: [2007-0162, 2014-0169]`. The model said `[2025-0254, 2007-0162, 2014-0169]`. Back to the source:

> "This AD **revises** EASA AD 2025-0254 … which **superseded** EASA AD 2007-0162 … and AD 2014-0169."

*Revises* and *supersedes* are different legal relations. R1 revises 2025-0254 (same AD, reissued); it supersedes the 2007 and 2014 ADs (different ADs, withdrawn). My schema has one field for two relations, so the model had one bucket and merged them — the only thing it could have done. **The model's output is correct given my schema. My schema is wrong.** An AD graph that cannot tell "replaced by" from "reissued as" will eventually tell someone an AD is closed when it isn't.

I'm reporting it rather than quietly patching it, because *how* it surfaced is the point: not from your ground truth, not from my own adversarial tests, but from diffing a model against a human-verified baseline. It changes no verdict here. It would matter enormously at a hundred ADs a month.

## Challenges

**Modification semantics, not model matching, are the hard part.** Three axes, each able to flip a verdict:

- *Embodiment.* Mod 24591 exempts only aircraft on which it was embodied **in production**. Retrofitted in service, same number, not an exemption.
- *Revision.* The AD exempts SB A320-57-1089 **at Rev 04**. Rev 03 is not an exemption — it is arguably the cause (the AD blames insufficient re-sealing per that SB up to Rev 3, and paragraph (10) forbids embodying anything lower). And because Ref. Publications accepts later approved revisions, the exclusion is **Rev 04 or later**, not exactly 04.
- *Missing data.* A record reading "SB A320-57-1089" with no revision, against a revision-specific exclusion, is **undecidable** — not "not excluded". It returns `NEEDS_REVIEW`. A pipeline that quietly guesses across hundreds of ADs is worse than one that raises a hand.

**EASA's "Groups" are a false friend.** Group 2 is *"A321 aeroplanes having MSN 364 or MSN 385"* — which reads exactly like an MSN applicability constraint, and your matrix hands me an A321-112 at **MSN 364** as if daring me to use it. It isn't applicability; it selects an inspection threshold. That airframe's applicability was already settled one paragraph earlier by mod 24977, which excludes it outright.

**Designations don't normalise cleanly.** *Boeing 737-800* sits in your matrix against an AD whose clause (c) opens *"applies to all The Boeing Company airplanes, certificated in any category"*. Match the manufacturer and you ground every 737 in service — the enumeration is the rule, the manufacturer line is scope-setting prose. And *A319-100* is a marketing designation, not a TCDS variant; it resolves cleanly only because the EASA AD scopes **no** A319 at all, despite A319 sharing TCDS EASA.A.064. A record reading just "A320" against an AD enumerating A320-211…-233 is genuinely undecidable → `NEEDS_REVIEW`.

**A bug I shipped and caught.** The embodiment logic treated `mod 24591 (in service)` as an exemption, because "not explicitly production" fell through to the production default. None of your 13 rows would ever have caught it. My own adversarial test did.

## Limitations

- **The sectioniser is template-coupled.** Two regexes, two authorities; TCCA/ANAC/CAAC need new patterns. I take that trade because it fails **loudly** (a sanity check refuses a suspiciously short, long, or model-free section) where a whole-document LLM prompt fails **silently**. With more time I'd invert it: a cheap LLM clause-locator returning character offsets, regex-verified where a pattern exists.
- **No VLM branch.** Both PDFs are born-digital with clean, ordered text layers — I measured before choosing; the extractor refuses image-only documents rather than letting a model hallucinate around 12 characters of noise. A VLM earns its place when applicability lives in a **table** (MSN ranges per variant, common in Boeing ADs, where reading order collapses) or on scanned legacy ADs. I detect both and refuse; I did not build the branch. Building it for two documents that don't need it would be architecture theatre.
- **`supersedes` conflates two legal relations** (above). Needs splitting. No test would have caught it.
- **MSN ranges are implemented but unexercised.** Both ADs say "all MSN". Treat list/range/below/above as unvalidated until a real AD uses them.
- **Flight hours and cycles are deliberately out of scope.** They appear in both ADs, but in *compliance times*, never in *applicability*. I separated "is this aircraft in scope" from "what must be done, and by when", and built the first.
- **Model churn is mitigated, not solved.** Three model strings failed in one sitting (no free-tier quota; retired; overloaded), so the pipeline now resolves the model from the live catalogue, prefers stable over preview, falls back on failure, and stamps the model it actually called onto every rules row. But two runs three months apart may still silently use different models.

## Trade-offs

**Why an LLM at all?** I could regex these two ADs, finish in thirty minutes, and pass every test you set. It would be the wrong answer to your actual brief — *hundreds of new ADs monthly, must work on unseen ADs*. The exclusion grammar is where regex dies. The EASA clause reads *"except those on which **have** Airbus SB A320-57-1089 at Revision 04 **has been** embodied in service"* — the AD is ungrammatical; a human wrote it and nobody proofread it. Across ADs the same concept appears as "post-mod NNNNN", "pre-mod", "except aeroplanes modified in accordance with", "except those having … embodied in production". Each variant is another regex; each regex is a silent-miss risk; a silent miss wrongly clears an aircraft of a mandatory inspection.

**Why not only an LLM?** The two things a model is bad at here — knowing which of six pages is legally operative, and not inventing an aircraft variant — are both cheaply solved deterministically. So the LLM is sandwiched: deterministic section isolation before it, deterministic grounding after it, deterministic rule evaluation downstream. One job, 400 characters, everything verifiable against source. One consequence I did not anticipate: an earlier schema had `source_sha256` on it, and OpenAI's strict mode marks every property required — so the model would have been *obliged* to emit a hash, and a model asked for 64 hex characters produces a beautiful, fabricated one, on the one record whose whole job is traceability. The schema is now split. **The LLM extracts meaning; the pipeline attests to origin.**

**With another day** I would split `supersedes`/`revises`, and build the thing that actually matters: a **frozen regression corpus**. Fifty ADs, extracted once, human-verified once, locked. Every prompt change, model swap and schema tweak diffed against it before shipping. Extraction quality at a hundred ADs a month is not established by getting two documents right — it is established by never silently getting a document *wrong* again after you have once gotten it right. That, not the extraction code, is where I'd spend the second day.

## On the time box

I have not put a number on this, because I would only be estimating one after the fact and the commit timestamps would contradict me. I went over. Worth being straight about what that bought and what it cost.

The three-hour submission is the sectioniser, the grouped schema, and the deterministic evaluator. That is the whole argument, and it would have passed every test you set. Everything past it — multi-provider wiring, the model-catalogue resolver and its fallback chain, the N-run stability check, the fetch-layer regression suite — I built because I kept hitting failures that made each one necessary, not because the brief asked for it. Each is defensible on its own; the aggregate is scope creep, and I would rather name it than have you find it. If this were a sprint with a deadline, the right call would have been to ship the core, write the failures down, and take the rest to the next planning conversation.
