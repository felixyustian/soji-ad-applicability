"""
Two tiers of test.

TIER 1 -- the assignment's ground truth. Necessary, and nowhere near sufficient:
all three rows use MD-11F for the FAA AD, and MD-11F is AFFECTED under both the
correct extraction (paragraph (c), eleven models) and the most likely wrong one
(the SUMMARY's mention of the superseded AD's MD-11/MD-11F scope). A pipeline can
pass every supplied example while getting the FAA AD's applicability materially
wrong. So:

TIER 2 -- adversarial cases I wrote to kill the failure modes I could actually
see in these documents. Each one is a bug I was able to produce, not a
hypothetical.
"""

from __future__ import annotations

import pytest

from adx.cli import TEST_MATRIX, VERIFICATION, _aircraft, load_rules
from adx.evaluate import evaluate
from adx.models import Verdict

RULES = load_rules()
FAA = RULES["FAA-2025-23-53"]
EASA = RULES["EASA-2025-0254"]


def v(model, msn, mods, ad):
    return evaluate(_aircraft(model, msn, mods), ad).verdict


# ---------------------------------------------------------------- tier 1


@pytest.mark.parametrize("model,msn,mods,exp_faa,exp_easa", VERIFICATION)
def test_supplied_verification_examples(model, msn, mods, exp_faa, exp_easa):
    assert v(model, msn, mods, FAA) == exp_faa
    assert v(model, msn, mods, EASA) == exp_easa


EXPECTED_MATRIX = {
    ("MD-11", "48123"): (Verdict.AFFECTED, Verdict.NOT_APPLICABLE),
    ("DC-10-30F", "47890"): (Verdict.AFFECTED, Verdict.NOT_APPLICABLE),
    ("Boeing 737-800", "30123"): (Verdict.NOT_APPLICABLE, Verdict.NOT_APPLICABLE),
    ("A320-214", "5234"): (Verdict.NOT_APPLICABLE, Verdict.AFFECTED),
    ("A320-232", "6789"): (Verdict.NOT_APPLICABLE, Verdict.NOT_AFFECTED),
    ("A320-214", "7456"): (Verdict.NOT_APPLICABLE, Verdict.NOT_AFFECTED),
    ("A321-111", "8123"): (Verdict.NOT_APPLICABLE, Verdict.AFFECTED),
    ("A321-112", "364"): (Verdict.NOT_APPLICABLE, Verdict.NOT_AFFECTED),
    ("A319-100", "9234"): (Verdict.NOT_APPLICABLE, Verdict.NOT_APPLICABLE),
    ("MD-10-10F", "46234"): (Verdict.AFFECTED, Verdict.NOT_APPLICABLE),
}


@pytest.mark.parametrize("model,msn,mods", TEST_MATRIX)
def test_assignment_matrix(model, msn, mods):
    exp_faa, exp_easa = EXPECTED_MATRIX[(model, msn)]
    assert v(model, msn, mods, FAA) == exp_faa
    assert v(model, msn, mods, EASA) == exp_easa


# ---------------------------------------------------------------- tier 2


def test_faa_applicability_is_the_operative_clause_not_the_summary():
    """
    The killer. If extraction read the SUMMARY ("...which applied to all The Boeing
    Company Model MD-11 and MD-11F airplanes"), the DC-10 and MD-10 lines vanish and
    ~half the grounded fleet is wrongly cleared. Every supplied verification row
    still passes. This test does not.
    """
    models = {m for g in FAA.groups for m in g.aircraft_models}
    assert models >= {
        "MD-11", "MD-11F", "MD-10-10F", "MD-10-30F",
        "DC-10-10", "DC-10-10F", "DC-10-15", "DC-10-30", "DC-10-30F", "DC-10-40", "DC-10-40F",
    }
    assert v("DC-10-40F", "46900", "None", FAA) == Verdict.AFFECTED


def test_a321_exclusion_cannot_clear_an_a320():
    """
    Flat-schema bug. mod 24977 is an A321-only exclusion. With a single flat
    excluded_if list this A320 comes back NOT_AFFECTED and skips a mandatory
    structural inspection. The supplied matrix never tries this combination.
    """
    assert v("A320-214", "5555", "mod 24977 (production)", EASA) == Verdict.AFFECTED


def test_a320_sb_exclusion_cannot_clear_an_a321():
    """Mirror image: SB A320-57-1089 R04 is scoped to the A320 clause only."""
    assert v("A321-131", "5556", "SB A320-57-1089 Rev 04", EASA) == Verdict.AFFECTED


def test_sb_below_revision_04_does_not_exclude():
    """
    The AD exempts SB A320-57-1089 *at Revision 04*, and paragraph (10) explicitly
    forbids embodying anything lower. Rev 03 is not an exclusion -- it is arguably
    the root cause (insufficient re-sealing per SB up to Rev 3). A revision-blind
    identifier match clears this aircraft. It must not.
    """
    assert v("A320-214", "5557", "SB A320-57-1089 Rev 03", EASA) == Verdict.AFFECTED
    assert v("A320-214", "5558", "SB A320-57-1089 Rev 05", EASA) == Verdict.NOT_AFFECTED


def test_sb_with_unstated_revision_escalates_rather_than_guessing():
    """The exclusion is revision-specific; the record is not. Refuse to decide."""
    assert v("A320-214", "5559", "SB A320-57-1089", EASA) == Verdict.NEEDS_REVIEW


def test_manufacturer_scope_prose_does_not_ground_the_737():
    """
    FAA (c) opens "applies to all The Boeing Company airplanes ... as identified in
    paragraphs (c)(1) through (3)". Matching the manufacturer instead of the
    enumeration grounds every Boeing ever built.
    """
    assert v("Boeing 737-800", "30123", "None", FAA) == Verdict.NOT_APPLICABLE
    assert v("Boeing 777-300ER", "41000", "None", FAA) == Verdict.NOT_APPLICABLE


def test_family_level_input_escalates():
    """
    A fleet record that says only "A320" cannot be resolved against an AD that
    enumerates A320-211..-233. NEEDS_REVIEW, not a coin flip.
    (A319-100 is different: no A319 variant is in scope at all -> NOT_APPLICABLE.)
    """
    assert v("A320", "6000", "None", EASA) == Verdict.NEEDS_REVIEW
    assert v("A319-100", "9234", "None", EASA) == Verdict.NOT_APPLICABLE


def test_group2_msn_is_a_compliance_group_not_an_applicability_constraint():
    """
    EASA "Group 2 = A321 MSN 364 or 385" looks like an MSN applicability rule and is
    not one -- it selects an inspection threshold. MSN 364 with mod 24977 is out of
    the AD's applicability entirely; MSN 364 without it is in.
    """
    assert v("A321-112", "364", "mod 24977 (production)", EASA) == Verdict.NOT_AFFECTED
    assert v("A321-112", "364", "None", EASA) == Verdict.AFFECTED
    assert v("A321-112", "9999", "None", EASA) == Verdict.AFFECTED


def test_wrong_embodiment_does_not_exclude():
    """mod 24591 exempts only aircraft on which it was embodied IN PRODUCTION."""
    assert v("A320-214", "6001", "mod 24591 (in service)", EASA) == Verdict.AFFECTED


def test_every_group_carries_its_source_span():
    """No rule row without provenance."""
    for ad in (FAA, EASA):
        for g in ad.groups:
            assert g.source_span.strip(), f"{ad.ad_id}/{g.label} has no source_span"
        assert ad.applicability_section_text.strip()
