"""
"Is aircraft X affected by AD Y?"

This layer is 100% deterministic. The LLM's job ended at extraction; nothing in
the affected/not-affected decision is left to a model. That matters for two
reasons: the answer has to be reproducible and auditable (a fleet engineer will
be asked "why did you not inspect this airframe?"), and it means the decision
logic can be unit-tested independently of any API.

Verdict semantics, and why there are four of them rather than a bool:

  AFFECTED        in scope, no exclusion fires
  NOT_AFFECTED    in the AD's model scope, but an exclusion / MSN / precondition
                  knocks it out  (assignment's "Not affected")
  NOT_APPLICABLE  the AD does not cover this model at all
                  (assignment's "Not applicable")
  NEEDS_REVIEW    cannot be decided from the data provided

The assignment's own verification table uses "Not applicable" for MD-11F vs the
EASA AD and "Not affected" for A320-214 + mod 24591 vs the same AD. Those are
different facts and a fleet-compliance user needs to be able to tell them apart:
one is "this AD is irrelevant to this tail", the other is "this AD was relevant
and this tail is exempted because of an embodied mod" -- the second one has to be
evidenced in the airworthiness record, the first one does not.
"""

from __future__ import annotations

from .models import (
    ADApplicability,
    Aircraft,
    ApplicabilityGroup,
    Embodiment,
    Evaluation,
    ModificationRef,
    Modification,
    RevisionOperator,
    Verdict,
)
from .normalize import default_embodiment, family, is_family_level, norm_model


def _rev_int(r: str | None) -> int | None:
    if r is None:
        return None
    try:
        return int(str(r).strip().lstrip("Rr").strip())
    except ValueError:
        return None


def _model_in_group(ac_model: str, group: ApplicabilityGroup) -> str:
    """Returns 'exact' | 'ambiguous' | 'no'."""
    ac = norm_model(ac_model)
    ad_models = [norm_model(m) for m in group.aircraft_models]

    if ac in ad_models:
        return "exact"

    ac_fam = family(ac)
    ad_fams = {family(m) for m in ad_models}

    if ac_fam is None or ac_fam not in ad_fams:
        return "no"

    # Same family, not an exact variant match.
    if is_family_level(ac):
        # e.g. fleet record says "A320" but the AD enumerates A320-211..-233.
        # Undecidable from the data given -- refuse to guess.
        return "ambiguous"

    # e.g. "A320-251N" against an AD listing only ceo variants: the AD enumerates
    # variants and this one is not among them -> genuinely out of scope.
    return "no"


def _exclusion_fires(ref: ModificationRef, mod: Modification) -> str:
    """Returns 'yes' | 'no' | 'unknown'."""
    if ref.kind != mod.kind:
        return "no"
    if norm_model(ref.identifier) != norm_model(mod.identifier):
        return "no"

    # Embodiment
    ref_emb = ref.embodiment if ref.embodiment != Embodiment.UNKNOWN else default_embodiment(ref.kind)
    mod_emb = mod.embodiment if mod.embodiment != Embodiment.UNKNOWN else default_embodiment(mod.kind)
    if ref_emb != mod_emb:
        return "no"

    # Revision
    want = _rev_int(ref.revision)
    if want is None:
        return "yes"
    have = _rev_int(mod.revision)
    if have is None:
        # AD exempts a specific revision; the fleet record does not say which one.
        # Cannot decide. Escalate rather than clear an airframe by default.
        return "unknown"
    if ref.revision_operator == RevisionOperator.AT_OR_LATER:
        return "yes" if have >= want else "no"
    return "yes" if have == want else "no"


def evaluate(aircraft: Aircraft, rules: ADApplicability) -> Evaluation:
    reasons: list[str] = []
    ambiguous = False

    if any(m.identifier == "?UNPARSED" for m in aircraft.modifications):
        return Evaluation(
            ad_id=rules.ad_id,
            aircraft=aircraft,
            verdict=Verdict.NEEDS_REVIEW,
            reasons=["Unparseable modification string in the fleet record."],
        )

    in_scope_groups: list[ApplicabilityGroup] = []
    for g in rules.groups:
        hit = _model_in_group(aircraft.model, g)
        if hit == "exact":
            in_scope_groups.append(g)
        elif hit == "ambiguous":
            ambiguous = True
            reasons.append(
                f"'{aircraft.model}' is a family-level designation; group '{g.label}' "
                f"enumerates specific variants. Cannot resolve without the TCDS variant."
            )

    if not in_scope_groups:
        if ambiguous:
            return Evaluation(
                ad_id=rules.ad_id, aircraft=aircraft, verdict=Verdict.NEEDS_REVIEW, reasons=reasons
            )
        return Evaluation(
            ad_id=rules.ad_id,
            aircraft=aircraft,
            verdict=Verdict.NOT_APPLICABLE,
            reasons=[
                f"Model '{aircraft.model}' is not enumerated in any applicability "
                f"group of {rules.ad_id}."
            ],
        )

    # In scope for at least one group. Conservative merge: if any group leaves the
    # aircraft affected, it is affected.
    group_results: list[tuple[ApplicabilityGroup, Verdict, list[str]]] = []

    for g in in_scope_groups:
        g_reasons = [f"Model '{aircraft.model}' matches group '{g.label}'."]

        if not g.msn_constraint.matches(aircraft.msn):
            group_results.append(
                (g, Verdict.NOT_AFFECTED, g_reasons + [f"MSN {aircraft.msn} outside the MSN constraint."])
            )
            continue
        if g.msn_constraint.mode != "all":
            g_reasons.append(f"MSN {aircraft.msn} satisfies the MSN constraint.")

        # Preconditions (rare inverse case)
        missing = []
        for req in g.required_modifications:
            if not any(_exclusion_fires(req, m) == "yes" for m in aircraft.modifications):
                missing.append(req.identifier)
        if missing:
            group_results.append(
                (g, Verdict.NOT_AFFECTED, g_reasons + [f"Required modification(s) {missing} not embodied."])
            )
            continue

        # Exclusions -- scoped to THIS group only. This is the whole reason the
        # schema is grouped: mod 24977 must not be able to clear an A320.
        undecided = False
        for ref in g.excluded_if:
            for m in aircraft.modifications:
                res = _exclusion_fires(ref, m)
                if res == "yes":
                    label = f"{ref.kind.value} {ref.identifier}" + (f" R{ref.revision}" if ref.revision else "")
                    group_results.append(
                        (g, Verdict.NOT_AFFECTED, g_reasons + [f"Excluded: {label} is embodied ({ref.embodiment.value})."])
                    )
                    break
                if res == "unknown":
                    undecided = True
            else:
                continue
            break
        else:
            if undecided:
                group_results.append(
                    (g, Verdict.NEEDS_REVIEW, g_reasons + ["An exclusion is revision-specific but the fleet record does not state a revision."])
                )
            else:
                group_results.append((g, Verdict.AFFECTED, g_reasons + ["No exclusion applies."]))

    for want in (Verdict.AFFECTED, Verdict.NEEDS_REVIEW, Verdict.NOT_AFFECTED):
        for g, v, r in group_results:
            if v == want:
                return Evaluation(
                    ad_id=rules.ad_id, aircraft=aircraft, verdict=v, matched_group=g.label, reasons=r
                )

    return Evaluation(
        ad_id=rules.ad_id, aircraft=aircraft, verdict=Verdict.NEEDS_REVIEW, reasons=["Unreachable."]
    )
