"""
Build the REFERENCE rules JSON.

These are the structures the LLM extraction step is expected to produce. They are
committed so that (a) the evaluator and the whole test suite run offline with no
API key, and (b) a real LLM run can be diffed against a known-good target instead
of being eyeballed.

They are not hand-waved: this script pushes them through the *same* grounding
check (adx.extract_llm.ground) that gates real LLM output, so every model
designation, mod number, SB number and source_span here is verified verbatim
against the operative applicability clause of the actual PDF.

Regenerate with:  python -m scripts.build_reference_rules
Compare a live run against them with:  python -m adx.cli extract && git diff rules/
"""

from __future__ import annotations

from pathlib import Path

from adx.extract_llm import ground
from adx.models import (
    ADApplicability,
    ApplicabilityGroup,
    Embodiment,
    ModKind,
    ModificationRef,
    MSNConstraint,
    RevisionOperator,
)
from adx.pdf_text import load_or_extract
from adx.sectionize import applicability_section

ROOT = Path(__file__).resolve().parent.parent
TXT = ROOT / "data" / "text"
RULES = ROOT / "rules"

FAA_SPAN_1 = "(1) Model MD-11 and MD-11F airplanes."
FAA_SPAN_2 = "(2) Model MD-10-10F and MD-10-30F airplanes."
FAA_SPAN_3 = (
    "(3) Model DC-10-10, DC-10-10F, DC-10-15, DC-10-30, DC-10-30F (KC-10A and KDC-10), "
    "DC-10-40, and DC-10-40F airplanes."
)


def faa() -> ADApplicability:
    return ADApplicability(
        ad_id="FAA-2025-23-53",
        authority="FAA",
        document_number="2025-23-53",
        revision=None,
        supersedes=["FAA-2025-23-51"],
        manufacturer="The Boeing Company",
        ata_chapter="54",
        source_url="https://ad.easa.europa.eu/ad/US-2025-23-53",
        groups=[
            ApplicabilityGroup(
                label="(c)(1) MD-11 family",
                aircraft_models=["MD-11", "MD-11F"],
                msn_constraint=MSNConstraint(mode="all", source_span="applies to all The Boeing Company airplanes, certificated in any category"),
                source_span=FAA_SPAN_1,
            ),
            ApplicabilityGroup(
                label="(c)(2) MD-10 family",
                aircraft_models=["MD-10-10F", "MD-10-30F"],
                msn_constraint=MSNConstraint(mode="all", source_span="applies to all The Boeing Company airplanes, certificated in any category"),
                source_span=FAA_SPAN_2,
            ),
            ApplicabilityGroup(
                label="(c)(3) DC-10 family",
                aircraft_models=[
                    "DC-10-10",
                    "DC-10-10F",
                    "DC-10-15",
                    "DC-10-30",
                    "DC-10-30F",
                    "DC-10-40",
                    "DC-10-40F",
                ],
                msn_constraint=MSNConstraint(mode="all", source_span="applies to all The Boeing Company airplanes, certificated in any category"),
                source_span=FAA_SPAN_3,
            ),
        ],
        unresolved_notes=[
            "The AD's SUMMARY states the SUPERSEDED AD 2025-23-51 applied to MD-11/MD-11F "
            "only. That is not this AD's applicability; paragraph (c) is operative and adds "
            "the MD-10 and DC-10 lines. Extraction is scoped to paragraph (c) for exactly "
            "this reason.",
            "No MSN constraints and no modification-based exclusions: applicability is by "
            "model designation alone. Grounding is unconditional (further flight prohibited), "
            "so there is no fleet-hours/cycles gate either.",
            "(c)(3) lists 'DC-10-30F (KC-10A and KDC-10)'. The parenthetical names military "
            "derivatives of the DC-10-30F, not separate civil designations; recorded under "
            "DC-10-30F.",
        ],
    )


EASA_A320_SPAN = (
    "Airbus A320-211, A320-212, A320-214, A320-215, A320-216, A320-231, A320-232 and A320-233 "
    "aeroplanes, all manufacturer serial numbers (MSN), except those on which Airbus modification "
    "(mod) 24591 has been embodied in production and except those on which have Airbus Service "
    "Bulletin (SB) A320-57-1089 at Revision 04 has been embodied in service;"
)
EASA_A321_SPAN = (
    "Airbus A321-111, A321-112 and A321-131, all MSN, except those on which Airbus mod 24977 has "
    "been embodied in production."
)


def easa() -> ADApplicability:
    return ADApplicability(
        ad_id="EASA-2025-0254",
        authority="EASA",
        document_number="2025-0254R1",
        revision="R1",
        supersedes=["EASA-2007-0162", "EASA-2014-0169"],
        manufacturer="Airbus S.A.S.",
        ata_chapter="57",
        source_url="https://ad.easa.europa.eu/ad/2025-0254",
        groups=[
            ApplicabilityGroup(
                label="A320 clause",
                aircraft_models=[
                    "A320-211",
                    "A320-212",
                    "A320-214",
                    "A320-215",
                    "A320-216",
                    "A320-231",
                    "A320-232",
                    "A320-233",
                ],
                msn_constraint=MSNConstraint(
                    mode="all", source_span="all manufacturer serial numbers (MSN)"
                ),
                excluded_if=[
                    ModificationRef(
                        kind=ModKind.MOD,
                        identifier="24591",
                        embodiment=Embodiment.PRODUCTION,
                        source_span="except those on which Airbus modification (mod) 24591 has been embodied in production",
                    ),
                    ModificationRef(
                        kind=ModKind.SERVICE_BULLETIN,
                        identifier="A320-57-1089",
                        revision="04",
                        revision_operator=RevisionOperator.AT_OR_LATER,
                        embodiment=Embodiment.IN_SERVICE,
                        source_span="except those on which have Airbus Service Bulletin (SB) A320-57-1089 at Revision 04 has been embodied in service",
                    ),
                ],
                source_span=EASA_A320_SPAN,
            ),
            ApplicabilityGroup(
                label="A321 clause",
                aircraft_models=["A321-111", "A321-112", "A321-131"],
                msn_constraint=MSNConstraint(mode="all", source_span="all MSN"),
                excluded_if=[
                    ModificationRef(
                        kind=ModKind.MOD,
                        identifier="24977",
                        embodiment=Embodiment.PRODUCTION,
                        source_span="except those on which Airbus mod 24977 has been embodied in production",
                    )
                ],
                source_span=EASA_A321_SPAN,
            ),
        ],
        unresolved_notes=[
            "Requested AD 2025-0254; the AD library serves 2025-0254R1 (issued 05 Dec 2025, "
            "revising the 17 Nov original and its 28 Nov correction). R1 amends paragraphs "
            "(1), (7) and (8) -- compliance actions, not applicability -- so the applicability "
            "extracted here is the same in both. Recorded as R1 regardless: a rules row that "
            "cannot name the exact document revision it came from is not auditable.",
            "The two clauses carry DIFFERENT exclusions (mod 24591 / SB A320-57-1089 R04 for "
            "A320; mod 24977 for A321). They are modelled as separate groups. A flat "
            "models+exclusions schema would let mod 24977 clear an A320 and SB A320-57-1089 "
            "R04 clear an A321. Both are wrong and neither is caught by the supplied test matrix.",
            "'Groups 1-4' defined later in the AD are COMPLIANCE groups (which inspection, at "
            "what threshold), not applicability. In particular Group 2 = A321 MSN 364/385, which "
            "looks like an MSN applicability constraint and is not one. A321 MSN 364 with mod "
            "24977 is out of the AD's applicability entirely, so its Group 2 membership is moot.",
            "No A319 variant appears in the applicability, despite A319 sharing TCDS EASA.A.064. "
            "A319s are NOT_APPLICABLE, not merely not-affected.",
            "SB exclusion is treated as 'Revision 04 or later' because the AD's Ref. Publications "
            "state that later approved revisions are acceptable for compliance. An aircraft with "
            "SB A320-57-1089 at Rev 03 is therefore still AFFECTED.",
        ],
    )


def main() -> None:
    RULES.mkdir(parents=True, exist_ok=True)

    pairs = [
        (faa(), load_or_extract("US-2025-23-53", ROOT / "data" / "raw", TXT)),
        (easa(), load_or_extract("EASA-2025-0254R1", ROOT / "data" / "raw", TXT)),
    ]

    for rules, text in pairs:
        sec = applicability_section(text)
        rules.applicability_section_text = sec.text
        rules.extractor = "reference (hand-verified against the operative clause)"
        ground(rules, sec)  # same gate the LLM output must pass
        (RULES / f"{rules.ad_id}.json").write_text(rules.model_dump_json(indent=2))
        print(f"  {rules.ad_id}: {len(rules.groups)} group(s), grounding OK")


if __name__ == "__main__":
    main()
