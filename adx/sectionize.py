"""
Isolate the legally-operative applicability clause BEFORE the LLM ever sees the
document. This is the highest-leverage 40 lines in the repo.

Motivation, concretely. FAA AD 2025-23-53's SUMMARY paragraph opens:

    "The FAA is superseding Emergency Airworthiness Directive (AD) 2025-23-51,
     which applied to all The Boeing Company Model MD-11 and MD-11F airplanes."

Hand the full 6-page PDF to any LLM and ask for the applicable models and there
is a fat chance it returns ["MD-11", "MD-11F"] -- the applicability of the
*superseded* AD, stated in the past tense, three pages before the real one. The
operative clause is paragraph (c), and it lists eleven models including the whole
DC-10 line.

Worse: that failure is invisible under the assignment's own verification rows,
all of which use MD-11F, which is affected under both the right and the wrong
extraction. A candidate who validates only against the given examples ships this
bug and never sees it.

The fix is not a better prompt. The fix is to not put the trap in the context
window. Regex the document down to the operative clause, and give the LLM only
that. Deterministic where the structure is deterministic; LLM only where the
language is genuinely free-form.

Trade-off, stated honestly: this couples us to two document templates. Adding a
new authority (TCCA, ANAC, CAAC) means adding a pattern. I accept that, because
the alternative -- trusting an LLM to pick the operative clause out of six pages
of Federal Register boilerplate -- fails silently, and this fails loudly.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional


@dataclass
class Section:
    authority: str
    text: str
    header: str  # small block of doc metadata (AD no, revision, manufacturer)


# FAA / Federal Register: "(c) Applicability" ... up to "(d) Subject"
FAA_APPLIC = re.compile(
    r"\(c\)\s*Applicability\s*(?P<body>.*?)(?=\(d\)\s*Subject)", re.S | re.I
)
FAA_HEADER = re.compile(
    r"(?P<body>Amendment\s+39-\d+;\s*Docket No\..*?Project Identifier[^\n]*)", re.S | re.I
)
FAA_SUPERSEDES = re.compile(r"\(b\)\s*Affected ADs\s*(?P<body>.*?)(?=\(c\)\s*Applicability)", re.S | re.I)

# EASA: "Applicability:" ... up to "Definitions:" or "Reason:"
EASA_APPLIC = re.compile(
    r"^Applicability:\s*(?P<body>.*?)(?=^\s*(Definitions:|Reason:|Required Action))",
    re.S | re.I | re.M,
)
EASA_HEADER = re.compile(
    r"(AD No\.:\s*\S+.*?)(?=^Applicability:)", re.S | re.I | re.M
)


def _squash(s: str) -> str:
    return re.sub(r"[ \t]+", " ", s).strip()


def detect_authority(text: str) -> str:
    head = text[:3000]
    if re.search(r"Federal Aviation Administration|Federal Register|14 CFR Part 39", head, re.I):
        return "FAA"
    if re.search(r"European Union Aviation Safety Agency|EASA AD No", head, re.I):
        return "EASA"
    return "OTHER"


def applicability_section(text: str) -> Section:
    authority = detect_authority(text)

    if authority == "FAA":
        m = FAA_APPLIC.search(text)
        if not m:
            raise ValueError("FAA: could not locate paragraph (c) Applicability.")
        body = m.group("body")
        hdr_bits = []
        h = FAA_HEADER.search(text)
        if h:
            hdr_bits.append(_squash(h.group("body")))
        sup = FAA_SUPERSEDES.search(text)
        if sup:
            hdr_bits.append("Affected ADs: " + _squash(sup.group("body")))
        return Section(authority, _squash(body), "\n".join(hdr_bits))

    if authority == "EASA":
        m = EASA_APPLIC.search(text)
        if not m:
            raise ValueError("EASA: could not locate the 'Applicability:' block.")
        h = EASA_HEADER.search(text)
        header = _squash(h.group(1)) if h else ""
        # Trim the EASA legal preamble out of the header; keep only the fielded block.
        header = re.sub(r"Note: This Airworthiness Directive.*?Article 129 of that Regulation\.", "", header, flags=re.S)
        return Section(authority, _squash(m.group("body")), _squash(header))

    raise ValueError("Unrecognised AD template; no applicability extractor registered.")


def sanity_check(sec: Section) -> Optional[str]:
    """Cheap guards against a regex that matched the wrong thing."""
    if len(sec.text) < 40:
        return "Applicability section suspiciously short."
    if len(sec.text) > 4000:
        return "Applicability section suspiciously long -- the end delimiter probably missed."
    if not re.search(r"[A-Z]{1,3}-?\d{2,3}", sec.text):
        return "No model-like token in the applicability section."
    return None
