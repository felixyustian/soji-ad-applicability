"""
Normalisation between how a fleet database writes an aircraft and how an AD
writes it.

The test matrix hides two traps here.

1. "Boeing 737-800". FAA AD 2025-23-53 is titled "Airworthiness Directives; The
   Boeing Company Airplanes" and its clause (c) opens "applies to all The Boeing
   Company airplanes, certificated in any category, as identified in paragraphs
   (c)(1) through (3)". Match on manufacturer and every 737 in the world is
   grounded. The manufacturer line is scope-setting prose; the *enumeration* is
   the rule. We match only against the enumerated designations.

2. "A319-100". That is a marketing/family designation, not a TCDS variant (the
   certified variants are A319-111, -112, -115, ...). Here it resolves cleanly to
   NOT_APPLICABLE because EASA AD 2025-0254R1 scopes no A319 variant at all, so
   the ambiguity never bites. But the general case does bite: an input of plain
   "A320" against an AD that lists A320-211..-233 is genuinely undecidable from
   the data given, and the honest output is NEEDS_REVIEW, not a coin flip. So
   family-vs-variant is resolved by rule, not by luck.
"""

from __future__ import annotations

import re
from typing import Optional

from .models import Embodiment, ModKind, Modification

MANUFACTURER_PREFIXES = re.compile(
    r"^(the\s+)?(boeing(\s+company)?|airbus(\s+s\.?a\.?s\.?)?|mcdonnell[\s-]*douglas|douglas)\s+",
    re.I,
)

FAMILY_PATTERNS = [
    re.compile(r"^(A3\d{2})"),          # A319, A320, A321
    re.compile(r"^((?:MD|DC)-\d+)"),    # MD-11, MD-10, DC-10
    re.compile(r"^(B?7\d7)"),           # 737, 747, 777
]


def norm_model(s: str) -> str:
    s = MANUFACTURER_PREFIXES.sub("", s.strip())
    s = re.sub(r"\bmodel\b", "", s, flags=re.I)
    s = re.sub(r"\s*\(.*?\)\s*", "", s)          # drop "(KC-10A and KDC-10)"
    s = re.sub(r"[\s\u2010-\u2015]+", "-", s.strip())
    s = re.sub(r"-+", "-", s).strip("-")
    return s.upper()


def family(model: str) -> Optional[str]:
    m = norm_model(model)
    for pat in FAMILY_PATTERNS:
        hit = pat.match(m)
        if hit:
            return hit.group(1).lstrip("B")
    return None


def is_family_level(model: str) -> bool:
    """True if the designation names a family without pinning a variant."""
    m = norm_model(model)
    fam = family(m)
    if fam is None:
        return False
    if m == fam:
        return True
    # "A319-100" -> the -100 suffix is a marketing series, not a TCDS variant.
    if re.fullmatch(rf"{re.escape(fam)}-?\d00", m):
        return True
    return False


# ------------------------------------------------------------------ mods

MOD_RE = re.compile(r"\bmod(?:ification)?\.?\s*#?\s*(\d{4,6})\b", re.I)
SB_RE = re.compile(
    r"\b(?:SB\s*)?((?:A3\d{2}|MD|DC|\d{3})[-\s]?\d{2}[-\s]?\d{4})\b(?:\s*(?:at\s*)?rev(?:ision)?\.?\s*0?(\d{1,2}))?",
    re.I,
)
PROD_RE = re.compile(r"\bproduction\b", re.I)
SERVICE_RE = re.compile(r"\bin[-\s]?service\b", re.I)


def parse_modifications(raw: str) -> list[Modification]:
    """
    Parse a fleet-record modification string such as:
        "mod 24591 (production)"
        "SB A320-57-1089 Rev 04"
        "None"
    """
    out: list[Modification] = []
    if not raw or raw.strip().lower() in {"none", "-", "n/a", ""}:
        return out

    for chunk in re.split(r"[;,]| and ", raw):
        chunk = chunk.strip()
        if not chunk:
            continue

        emb = Embodiment.UNKNOWN
        if PROD_RE.search(chunk):
            emb = Embodiment.PRODUCTION
        elif SERVICE_RE.search(chunk):
            emb = Embodiment.IN_SERVICE

        m = MOD_RE.search(chunk)
        if m:
            out.append(
                Modification(
                    kind=ModKind.MOD, identifier=m.group(1), embodiment=emb, raw=chunk
                )
            )
            continue

        s = SB_RE.search(chunk)
        if s:
            ident = re.sub(r"[\s]", "-", s.group(1)).upper()
            rev = s.group(2).zfill(2) if s.group(2) else None
            out.append(
                Modification(
                    kind=ModKind.SERVICE_BULLETIN,
                    identifier=ident,
                    revision=rev,
                    embodiment=emb,
                    raw=chunk,
                )
            )
            continue

        # Unparsed but non-empty -> keep it, flagged, so the evaluator can escalate.
        out.append(
            Modification(kind=ModKind.MOD, identifier="?UNPARSED", raw=chunk)
        )

    return out


def default_embodiment(kind: ModKind) -> Embodiment:
    """
    Stated assumption: Airbus 'mod NNNNN' numbers are production modifications;
    Service Bulletins are, by definition, embodied in service. When a record or an
    AD omits the embodiment we fall back to these. This is what makes
    "SB A320-57-1089 Rev 04" (no embodiment stated in the fleet record) match the
    AD's "embodied in service" exclusion.
    """
    return Embodiment.PRODUCTION if kind == ModKind.MOD else Embodiment.IN_SERVICE
