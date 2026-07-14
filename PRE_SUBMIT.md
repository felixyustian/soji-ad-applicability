# Pre-submit checklist

Delete this file before pushing. It exists so nothing ships unverified.

## 1. Verify the fetch + text-extraction path

```bash
make fetch
```

Expect:
- a warning that `2025-0254` redirected to `2025-0254R1` (this is correct behaviour, not a bug)
- two PDFs in `data/raw/`, a `provenance.json` with SHA-256 hashes
- `data/text/` regenerated **by pdfplumber**

Then:

```bash
make sections
```

The applicability clause printed for each AD must be the operative one:

- **FAA-2025-23-53** → must contain `MD-11`, `MD-10-10F`, **and the DC-10 line**.
  If it only shows `MD-11 / MD-11F`, the regex latched onto the SUMMARY. Fix before pushing.
- **EASA-2025-0254** → must contain both the A320 clause **and** the A321 clause,
  including `mod 24591`, `SB A320-57-1089`, `mod 24977`.

```bash
make test
```

23 tests must still pass **against the pdfplumber-generated text**, not the pre-cached
fixture. If a regex broke on pdfplumber's line-breaking, fix `adx/sectionize.py`.

## 2. Verify the LLM actually produces the rules

```bash
export ANTHROPIC_API_KEY=...      # or OPENAI_API_KEY / GEMINI_API_KEY
make extract PROVIDER=anthropic
git diff rules/
make test
```

- If the diff is empty (modulo the `extractor` field): say so in `report.md`.
- **If the LLM diverges from the reference: do not hide it.** Write what it got wrong and
  why into `report.md`. A candidate who says "the model dropped the `at_or_later` revision
  operator on first run, here's how I caught it" is a stronger hire than one who says
  nothing went wrong. The grounding check and the tests exist precisely to catch this.
- Run it 3× at temperature 0 and note whether it's stable. That's your confidence signal.

## 3. Final pass

- [ ] `report.md` rewritten in my own voice — not the draft's
- [ ] Any divergence between the LLM run and the reference rules documented
- [ ] `out/results.md` regenerated after the real extraction
- [ ] `data/raw/` is gitignored (PDFs are the authorities', not mine to redistribute)
- [ ] I can answer, cold: why not feed the whole PDF to the LLM; why I changed their schema;
      why four verdict states; VLM vs text; where this breaks; what I'd do with another day
- [ ] Delete this file
