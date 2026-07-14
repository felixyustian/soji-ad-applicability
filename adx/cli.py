"""
python -m adx.cli fetch
python -m adx.cli extract --provider anthropic|openai|gemini
python -m adx.cli sections            # no API key needed; prints what the LLM will see
python -m adx.cli evaluate            # runs the test matrix, writes out/results.md
"""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

from .models import ADApplicability, Aircraft, Verdict
from .normalize import parse_modifications
from . import evaluate as ev
from . import fetch as fetch_mod
from . import pdf_text, sectionize

ROOT = Path(__file__).resolve().parent.parent
PDF_DIR = ROOT / "data" / "raw"
TXT_DIR = ROOT / "data" / "text"
RULES_DIR = ROOT / "rules"
OUT_DIR = ROOT / "out"

# (requested reference, canonical id we file it under, text-cache stems in
#  preference order -- the second entry is the revision the library actually serves)
# (requested reference, canonical id we file rules under, text-cache stems in preference
#  order). The stems are the names `fetch` writes -- i.e. the RESOLVED AD number, including
#  the revision suffix. This matters: a stem that fetch never writes means the pipeline
#  quietly keeps reading a stale cached fixture instead of the PDF you just downloaded.
#  I shipped that bug once. The resolved name goes first, always.
TARGETS = [
    ("US-2025-23-53", "FAA-2025-23-53", ["US-2025-23-53"]),
    ("2025-0254", "EASA-2025-0254", ["2025-0254R1", "2025-0254"]),
]

# The assignment's 10 test configurations.
TEST_MATRIX = [
    ("MD-11", "48123", "None"),
    ("DC-10-30F", "47890", "None"),
    ("Boeing 737-800", "30123", "None"),
    ("A320-214", "5234", "None"),
    ("A320-232", "6789", "mod 24591 (production)"),
    ("A320-214", "7456", "SB A320-57-1089 Rev 04"),
    ("A321-111", "8123", "None"),
    ("A321-112", "364", "mod 24977 (production)"),
    ("A319-100", "9234", "None"),
    ("MD-10-10F", "46234", "None"),
]

# The three rows the assignment gives as ground truth.
VERIFICATION = [
    ("MD-11F", "48400", "None", Verdict.AFFECTED, Verdict.NOT_APPLICABLE),
    ("A320-214", "4500", "mod 24591 (production)", Verdict.NOT_APPLICABLE, Verdict.NOT_AFFECTED),
    ("A320-214", "4500", "None", Verdict.NOT_APPLICABLE, Verdict.AFFECTED),
]


def _aircraft(model: str, msn: str, mods: str) -> Aircraft:
    return Aircraft(model=model, msn=msn, modifications=parse_modifications(mods))


def load_rules() -> dict[str, ADApplicability]:
    out = {}
    for p in sorted(RULES_DIR.glob("*.json")):
        r = ADApplicability.model_validate_json(p.read_text())
        out[r.ad_id] = r
    if not out:
        raise SystemExit("No rules in rules/. Run `python -m adx.cli extract` first.")
    return out


def cmd_fetch(_args):
    meta = []
    for ref, canonical, _stems in TARGETS:
        m = fetch_mod.download(ref, PDF_DIR)
        m["canonical_id"] = canonical
        meta.append(m)
        text = pdf_text.extract_text(PDF_DIR / f"{m['resolved']}.pdf")
        TXT_DIR.mkdir(parents=True, exist_ok=True)
        (TXT_DIR / f"{m['resolved']}.txt").write_text(text, encoding="utf-8")
        print(f"  {ref} -> {m['resolved']}  sha256={m['sha256'][:16]}...  {len(text)} chars")
    (PDF_DIR / "provenance.json").write_text(json.dumps(meta, indent=2))


def _sections():
    for ref, canonical, stems in TARGETS:
        hit = next((TXT_DIR / f"{s}.txt" for s in stems if (TXT_DIR / f"{s}.txt").exists()), None)
        if hit is None:
            raise SystemExit(f"No text found for {ref} (looked for {stems}); run `fetch`.")
        text = hit.read_text(encoding="utf-8")
        sec = sectionize.applicability_section(text)
        warn = sectionize.sanity_check(sec)
        yield ref, canonical, hit, sec, warn


def cmd_sections(_args):
    for ref, canonical, path, sec, warn in _sections():
        print(f"\n=== {canonical}  ({path.name}, {sec.authority}) ===")
        if warn:
            print(f"[!] {warn}")
        print(f"--- header ---\n{sec.header}")
        print(f"--- operative applicability clause ({len(sec.text)} chars) ---\n{sec.text}")


def _provenance() -> dict:
    p = PDF_DIR / "provenance.json"
    if not p.exists():
        return {}
    return {m["canonical_id"]: m for m in json.loads(p.read_text())}


def cmd_extract(args):
    from . import extract_llm

    RULES_DIR.mkdir(parents=True, exist_ok=True)
    prov = _provenance()

    for ref, canonical, path, sec, warn in _sections():
        if warn:
            raise SystemExit(f"{canonical}: sectioniser sanity check failed: {warn}")

        meta = prov.get(canonical, {})

        # Multi-sample stability check. Extraction runs at temperature 0, but
        # temperature 0 is not a determinism guarantee -- it is a sampling policy,
        # and providers reserve the right to be non-deterministic. On a 400-char
        # prompt N=3 costs almost nothing, and disagreement between samples is the
        # only honest confidence signal available for a one-shot extraction. If the
        # runs disagree, that is a REVIEW flag, not something to average away.
        samples = []
        for i in range(args.runs):
            if i:
                time.sleep(args.sleep)  # free-tier RPM limits are real
            r = extract_llm.extract(
                sec,
                ad_hint=canonical,
                provider=args.provider,
                model=args.model,
                source_url=meta.get("landing_url"),
                source_sha256=meta.get("sha256"),
            )
            samples.append(r)

        fingerprints = {_fingerprint(r) for r in samples}
        rules = samples[0]
        if len(fingerprints) > 1:
            rules.unresolved_notes.append(
                f"UNSTABLE EXTRACTION: {args.runs} runs at temperature 0 produced "
                f"{len(fingerprints)} different applicability structures. Human review required."
            )
            print(f"  [!] {canonical}: UNSTABLE across {args.runs} runs -- see unresolved_notes.")

        (RULES_DIR / f"{canonical}.json").write_text(rules.model_dump_json(indent=2))
        stability = "stable" if len(fingerprints) == 1 else "UNSTABLE"
        print(
            f"  {canonical}: {len(rules.groups)} group(s), grounding OK, "
            f"{stability} over {args.runs} run(s) -> rules/{canonical}.json"
        )


def _fingerprint(r) -> str:
    """Semantic identity of an extraction: models + exclusions per group. Ignores prose."""
    parts = []
    for g in sorted(r.groups, key=lambda g: sorted(g.aircraft_models)):
        excl = sorted(
            f"{e.kind.value}:{e.identifier}:{e.revision}:{e.revision_operator.value}:{e.embodiment.value}"
            for e in g.excluded_if
        )
        req = sorted(f"{e.kind.value}:{e.identifier}" for e in g.required_modifications)
        parts.append(
            f"{sorted(g.aircraft_models)}|{g.msn_constraint.mode}|{excl}|{req}"
        )
    return "||".join(parts)


def cmd_models(_args):
    """What can this key actually call today? Model strings rot; ask, don't assume."""
    from google import genai

    key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not key:
        raise SystemExit("Set GEMINI_API_KEY.")
    client = genai.Client(api_key=key)
    for m in client.models.list():
        actions = getattr(m, "supported_actions", None) or []
        if "generateContent" in actions:
            print(f"  {m.name.split('/')[-1]}")


def cmd_evaluate(_args):
    rules = load_rules()
    ad_ids = [a for a in ("FAA-2025-23-53", "EASA-2025-0254") if a in rules]
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    lines = ["# Test Results\n"]

    lines.append("## Verification examples (ground truth supplied in the assignment)\n")
    lines.append("| Aircraft | MSN | Modifications | " + " | ".join(ad_ids) + " | Match |")
    lines.append("|---|---|---|" + "---|" * (len(ad_ids) + 1))
    ok = True
    for model, msn, mods, exp_faa, exp_easa in VERIFICATION:
        ac = _aircraft(model, msn, mods)
        got = {aid: ev.evaluate(ac, rules[aid]).verdict for aid in ad_ids}
        exp = {"FAA-2025-23-53": exp_faa, "EASA-2025-0254": exp_easa}
        match = all(got[a] == exp[a] for a in ad_ids)
        ok &= match
        lines.append(
            f"| {model} | {msn} | {mods} | "
            + " | ".join(got[a].value for a in ad_ids)
            + f" | {'PASS' if match else 'FAIL'} |"
        )
    lines.append("")

    lines.append("## Test configurations\n")
    lines.append("| Aircraft | MSN | Modifications | " + " | ".join(ad_ids) + " |")
    lines.append("|---|---|---|" + "---|" * len(ad_ids))
    detail = []
    for model, msn, mods in TEST_MATRIX:
        ac = _aircraft(model, msn, mods)
        row = []
        for aid in ad_ids:
            e = ev.evaluate(ac, rules[aid])
            row.append(e.verdict.value)
            detail.append((model, msn, aid, e))
        lines.append(f"| {model} | {msn} | {mods} | " + " | ".join(row) + " |")
    lines.append("")

    lines.append("## Why (audit trail)\n")
    for model, msn, aid, e in detail:
        lines.append(f"- **{model} / MSN {msn} / {aid} -> {e.verdict.value}**")
        for r in e.reasons:
            lines.append(f"  - {r}")
    lines.append("")

    text = "\n".join(lines)
    (OUT_DIR / "results.md").write_text(text)
    print(text)
    if not ok:
        raise SystemExit("Verification examples did NOT match. Fix extraction before submitting.")


def main():
    p = argparse.ArgumentParser(prog="adx")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("fetch").set_defaults(fn=cmd_fetch)
    sub.add_parser("sections").set_defaults(fn=cmd_sections)

    e = sub.add_parser("extract")
    e.add_argument(
        "--provider",
        default=os.environ.get("LLM_PROVIDER", "gemini"),
        choices=["gemini", "openai", "anthropic"],
    )
    e.add_argument("--model", default=None, help="Override the provider's default model.")
    e.add_argument(
        "--runs", type=int, default=3, help="Samples for the stability check (default 3)."
    )
    e.add_argument(
        "--sleep", type=float, default=4.0, help="Seconds between samples (free-tier RPM)."
    )
    e.set_defaults(fn=cmd_extract)

    sub.add_parser("models").set_defaults(fn=cmd_models)
    sub.add_parser("evaluate").set_defaults(fn=cmd_evaluate)

    args = p.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
