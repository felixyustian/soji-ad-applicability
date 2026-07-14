# AD Applicability Extraction

Automated pipeline that reads Airworthiness Directive PDFs, extracts the **applicability rules**
into a machine-readable schema, and answers *"is aircraft X affected by AD Y?"*

Targets:
- **FAA AD 2025-23-53** — Nacelles/Pylons, suspension of flight operations (MD-11 / MD-10 / DC-10)
- **EASA AD 2025-0254** — Wing / MLG retraction actuator fitting inspection (A320 / A321)
  → note: the AD library serves **2025-0254R1**. See `report.md`.

**Read `report.md` first.** The code is the easy part; the reasoning is in the report.

---

## Run

```bash
pip install -r requirements.txt

# 1. Fetch both PDFs, hash them, cache the text layer.
make fetch

# 2. See exactly what the LLM will be shown (deterministic; no API key needed).
make sections

# 3. LLM structuring step -> rules/*.json
export GEMINI_API_KEY=...           # free key: https://aistudio.google.com/apikey
make models                         # what this key can actually call today
make extract                        # auto-selects the cheapest live model; prints it
# make extract PROVIDER=openai      # or: openai | anthropic
# make extract MODEL=gemini-3.5-flash  # pin a model explicitly
# make extract RUNS=5               # stability check: N samples, diff-flagged

# 4. Evaluate the assignment's test matrix -> out/results.md
make evaluate

# 5. Tests (supplied ground truth + adversarial cases)
make test
```

The repo runs **end-to-end with no API key and no network**: `data/text/` holds the cached
text layer of both PDFs and `rules/` holds committed reference rules. `make evaluate` and
`make test` work straight from a clone. Step 3 is the only part that needs a key, and its
output is diffable against the committed reference (`make extract && git diff rules/`).

---

## Pipeline

```
fetch.py        AD library -> PDF bytes + SHA-256 + resolved revision number
   |            (2025-0254 redirects to 2025-0254R1 — recorded, not swallowed)
pdf_text.py     PDF -> text via pdfplumber; measures the text layer and REFUSES
   |            image-only documents instead of feeding an LLM 12 chars of noise
sectionize.py   regex the document down to the *operative applicability clause*
   |            (FAA para (c); EASA "Applicability:") — 6 pages -> ~400 chars
extract_llm.py  schema-bound LLM call on that clause only (gemini|openai|anthropic;
   |              the Pydantic class is handed to the SDK, not a hand-rolled schema)
   |            + N-run stability check, disagreement -> unresolved_notes
   |            + deterministic grounding check: every model / mod / SB / span
   |              emitted must appear verbatim in the source, or it raises
models.py       Pydantic: applicability is a LIST OF GROUPS, not a flat model list
evaluate.py     100% deterministic rule engine, 4-state verdict, audit trail
```

The split is the whole design: **deterministic where the document structure is
deterministic, LLM only where the language is genuinely free-form.** The LLM never
sees six pages of Federal Register boilerplate, and never gets a vote on the
affected/not-affected decision.

## Layout

| path | what |
|---|---|
| `report.md` | **the actual submission** — approach, challenges, limitations, trade-offs |
| `out/results.md` | test results + per-decision audit trail |
| `adx/models.py` | schema, and why it isn't the flat one in the brief |
| `adx/sectionize.py` | the SUMMARY-vs-paragraph-(c) trap and how it's defused |
| `adx/evaluate.py` | the rule engine |
| `tests/test_applicability.py` | supplied ground truth **+** the cases it doesn't cover |
| `rules/*.json` | extracted applicability, with provenance and source spans |
| `data/text/*.txt` | cached text layer (lets everything run offline) |

## Results

All three supplied verification examples pass. Full matrix in `out/results.md`.

| Aircraft | MSN | Modifications | FAA 2025-23-53 | EASA 2025-0254 |
|---|---|---|---|---|
| MD-11 | 48123 | None | AFFECTED | NOT_APPLICABLE |
| DC-10-30F | 47890 | None | AFFECTED | NOT_APPLICABLE |
| Boeing 737-800 | 30123 | None | NOT_APPLICABLE | NOT_APPLICABLE |
| A320-214 | 5234 | None | NOT_APPLICABLE | AFFECTED |
| A320-232 | 6789 | mod 24591 (production) | NOT_APPLICABLE | NOT_AFFECTED |
| A320-214 | 7456 | SB A320-57-1089 Rev 04 | NOT_APPLICABLE | NOT_AFFECTED |
| A321-111 | 8123 | None | NOT_APPLICABLE | AFFECTED |
| A321-112 | 364 | mod 24977 (production) | NOT_APPLICABLE | NOT_AFFECTED |
| A319-100 | 9234 | None | NOT_APPLICABLE | NOT_APPLICABLE |
| MD-10-10F | 46234 | None | AFFECTED | NOT_APPLICABLE |

`NOT_AFFECTED` = in the AD's scope but exempted by an embodied mod.
`NOT_APPLICABLE` = the AD does not cover this model at all. They are different facts
and the assignment's own verification table distinguishes them.
