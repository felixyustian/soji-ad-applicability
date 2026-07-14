"""
Schema for AD applicability.

Design note (this is the load-bearing decision of the whole project):

The schema suggested in the assignment is flat --

    {"aircraft_models": [...], "excluded_if_modifications": [...]}

-- and it CANNOT represent EASA AD 2025-0254R1 without corrupting it.
That AD contains two independent applicability clauses:

    A320-2xx  ... except mod 24591 (production) or SB A320-57-1089 R04 (in service)
    A321-1xx  ... except mod 24977 (production)

Flatten those into one model list + one exclusion list and you get an evaluator
that clears an A320 carrying mod 24977 (an A321-only exclusion) and clears an
A321 carrying SB A320-57-1089 R04 (an A320-only exclusion). Both are wrong, and
neither is caught by the test matrix in the assignment.

So: applicability is a LIST OF GROUPS, each with its own model set, MSN
constraint and exclusion set. An aircraft is in scope for the AD if it satisfies
any group.

Second design decision: the verdict is not a boolean. The assignment's own
verification table distinguishes "Not applicable" (MD-11F vs an Airbus AD) from
"Not affected" (A320 in scope but carrying the exclusion mod). Collapsing those
to False throws away the reason, which is exactly what a fleet-compliance user
needs. Hence a 4-state Verdict, including NEEDS_REVIEW for genuinely
undecidable inputs rather than a silent guess.
"""

from __future__ import annotations

from enum import Enum
from typing import List, Literal, Optional

from pydantic import BaseModel, Field


class Embodiment(str, Enum):
    """How a modification got onto the airframe."""

    PRODUCTION = "production"  # embodied on the line (Airbus "mod NNNNN")
    IN_SERVICE = "in_service"  # embodied post-delivery (Service Bulletin)
    UNKNOWN = "unknown"


class ModKind(str, Enum):
    MOD = "mod"  # manufacturer modification number, e.g. 24591
    SERVICE_BULLETIN = "service_bulletin"  # e.g. A320-57-1089


class RevisionOperator(str, Enum):
    EXACT = "exact"
    AT_OR_LATER = "at_or_later"


# --------------------------------------------------------------------------
# AD side
# --------------------------------------------------------------------------


class ModificationRef(BaseModel):
    """A mod/SB as *referenced by the AD* (in an exclusion or a precondition)."""

    kind: ModKind
    identifier: str = Field(description="e.g. '24591' or 'A320-57-1089'")
    revision: Optional[str] = Field(
        default=None, description="Two-digit revision, e.g. '04'. None = any revision."
    )
    revision_operator: RevisionOperator = RevisionOperator.AT_OR_LATER
    embodiment: Embodiment = Embodiment.UNKNOWN
    source_span: str = Field(
        description="Verbatim text from the AD that this was extracted from."
    )


class MSNConstraint(BaseModel):
    mode: Literal["all", "list", "range", "below", "above"] = "all"
    values: List[str] = Field(default_factory=list)
    min: Optional[int] = None
    max: Optional[int] = None
    source_span: str = ""

    def matches(self, msn: str) -> bool:
        if self.mode == "all":
            return True
        if self.mode == "list":
            return str(msn).lstrip("0") in {v.lstrip("0") for v in self.values}
        try:
            n = int(str(msn).strip())
        except ValueError:
            return False
        if self.mode == "range":
            return (self.min or 0) <= n <= (self.max or 10**9)
        if self.mode == "below":
            return n <= (self.max or 10**9)
        if self.mode == "above":
            return n >= (self.min or 0)
        return False


class ApplicabilityGroup(BaseModel):
    """One self-contained applicability clause."""

    label: str = Field(description="Human label, e.g. 'A320 family clause'")
    aircraft_models: List[str] = Field(
        description="Exact model designations as written in the AD, e.g. 'A320-214'."
    )
    msn_constraint: MSNConstraint = Field(default_factory=MSNConstraint)
    excluded_if: List[ModificationRef] = Field(
        default_factory=list,
        description="If ANY of these is embodied, the aircraft is NOT affected.",
    )
    required_modifications: List[ModificationRef] = Field(
        default_factory=list,
        description="AD only bites if ALL of these are embodied. Usually empty.",
    )
    source_span: str = ""


class ExtractedApplicability(BaseModel):
    """
    The part the LLM is allowed to fill in. Deliberately does NOT contain the
    provenance fields.

    This split is not cosmetic. OpenAI's strict structured-output mode marks every
    property in the schema as required -- so if source_sha256 were in the schema the
    model would be obliged to emit one, and it would cheerfully invent a 64-character
    hex string. A fabricated hash on a regulatory record is a worse failure than no
    hash at all. The LLM extracts meaning; the pipeline attests to origin. Different
    jobs, different objects.
    """

    authority: Literal["FAA", "EASA", "OTHER"]
    document_number: str = Field(description="As printed, e.g. '2025-0254R1'")
    revision: Optional[str] = None
    supersedes: List[str] = Field(default_factory=list)
    manufacturer: Optional[str] = None
    ata_chapter: Optional[str] = None
    groups: List[ApplicabilityGroup]
    unresolved_notes: List[str] = Field(default_factory=list)


class ADApplicability(ExtractedApplicability):
    """The extraction, plus provenance the pipeline attaches. This is what gets stored."""

    ad_id: str = Field(description="Canonical id, e.g. 'FAA-2025-23-53'")

    # Provenance -- non-negotiable in a regulatory pipeline, and never model-authored.
    source_url: Optional[str] = None
    source_sha256: Optional[str] = None
    applicability_section_text: str = ""
    extractor: str = ""

    @classmethod
    def from_extraction(cls, e: ExtractedApplicability, **provenance) -> "ADApplicability":
        return cls(**e.model_dump(), **provenance)


# --------------------------------------------------------------------------
# Aircraft side
# --------------------------------------------------------------------------


class Modification(BaseModel):
    """A mod/SB embodied on a real airframe."""

    kind: ModKind
    identifier: str
    revision: Optional[str] = None
    embodiment: Embodiment = Embodiment.UNKNOWN
    raw: str = ""


class Aircraft(BaseModel):
    model: str
    msn: str
    modifications: List[Modification] = Field(default_factory=list)


# --------------------------------------------------------------------------
# Verdict
# --------------------------------------------------------------------------


class Verdict(str, Enum):
    AFFECTED = "AFFECTED"
    # In the AD's model scope, but knocked out by an exclusion / MSN / precondition.
    NOT_AFFECTED = "NOT_AFFECTED"
    # The AD does not cover this model at all (wrong manufacturer, wrong family).
    NOT_APPLICABLE = "NOT_APPLICABLE"
    # Cannot be decided from the data given. Never guess on a safety artefact.
    NEEDS_REVIEW = "NEEDS_REVIEW"


class Evaluation(BaseModel):
    ad_id: str
    aircraft: Aircraft
    verdict: Verdict
    matched_group: Optional[str] = None
    reasons: List[str] = Field(default_factory=list)
