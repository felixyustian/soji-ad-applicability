"""
Fetch AD PDFs from the EASA AD library.

Why the EASA library and not faa.gov: it is the one place that serves *both*
EASA ADs and the foreign (FAA) ADs EASA has adopted, under a uniform URL scheme,
so a single resolver covers both authorities. That is the whole point of an
automated pipeline.

Two gotchas this module deliberately handles rather than papering over:

1. The AD number in the URL is NOT necessarily the AD you get. Requesting
   /ad/2025-0254 302s to /ad/2025-0254R1 -- a revision issued 05 Dec 2025 that
   revises the 17 Nov original plus its 28 Nov correction. We record the
   *resolved* number, not the requested one. Silently storing R1 under the label
   "2025-0254" is a provenance bug, and in a regulatory system provenance bugs
   are the expensive kind.

2. We SHA-256 the PDF bytes. If a document is silently re-issued at the same
   URL, the hash changes and downstream rules are invalidated.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Optional, Tuple

import requests

BASE = "https://ad.easa.europa.eu"
UA = {"User-Agent": "soji-ad-pipeline/0.1 (takehome)"}

# The AD library emits the attachment link as an ABSOLUTE url, not a relative one,
# and the surrounding markup is not stable enough to anchor on href="...". So: match
# the blob path itself, quote-agnostic and host-optional, and take everything the page
# offers rather than assuming there is exactly one.
BLOB_RE = re.compile(
    r"""(?:https?://ad\.easa\.europa\.eu)?(/blob/[^\s"'<>)]+?\.pdf/AD_[^\s"'<>)]+)""",
    re.I,
)


def resolve(ad_ref: str, session: Optional[requests.Session] = None) -> Tuple[str, str, str]:
    """
    ad_ref: 'US-2025-23-53' or '2025-0254'.

    Returns (resolved_ad_number, landing_url, pdf_url).
    """
    s = session or requests.Session()
    landing = f"{BASE}/ad/{ad_ref}"
    r = s.get(landing, headers=UA, timeout=60, allow_redirects=True)
    r.raise_for_status()

    # The final URL after redirects carries the true (possibly revised) AD number.
    resolved = r.url.rstrip("/").split("/ad/")[-1]

    paths = list(dict.fromkeys(BLOB_RE.findall(r.text)))
    if not paths:
        raise RuntimeError(
            f"No PDF attachment link found on {r.url}.\n"
            f"The AD library markup has probably changed. Grep the page for '/blob/' "
            f"and update BLOB_RE in adx/fetch.py -- do NOT hand-construct the URL from a "
            f"template, because the blob filename does not follow one "
            f"(e.g. '2025-23-53.pdf' vs 'EASA_AD__2025_0254_R1.pdf')."
        )

    # An AD page can carry several attachments (the AD, plus corrections/appendices).
    # Prefer the one whose AD_<number> suffix matches the resolved AD; else take the first.
    key = re.sub(r"[^A-Za-z0-9]", "", resolved).upper()
    chosen = next(
        (p for p in paths if key in re.sub(r"[^A-Za-z0-9]", "", p.split("/AD_")[-1]).upper()),
        paths[0],
    )
    if len(paths) > 1:
        print(f"  [!] {resolved}: {len(paths)} attachments on the page; using {chosen.rsplit('/', 2)[-2]}")

    return resolved, r.url, BASE + chosen


def download(ad_ref: str, out_dir: Path) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    s = requests.Session()
    resolved, landing_url, pdf_url = resolve(ad_ref, s)

    r = s.get(pdf_url, headers=UA, timeout=120)
    r.raise_for_status()
    blob = r.content
    if not blob.startswith(b"%PDF"):
        raise RuntimeError(f"{pdf_url} did not return a PDF")

    sha = hashlib.sha256(blob).hexdigest()
    path = out_dir / f"{resolved}.pdf"
    path.write_bytes(blob)

    meta = {
        "requested": ad_ref,
        "resolved": resolved,
        "revision_redirect": resolved != ad_ref,
        "landing_url": landing_url,
        "pdf_url": pdf_url,
        "sha256": sha,
        "bytes": len(blob),
        "path": str(path),
    }
    if meta["revision_redirect"]:
        print(
            f"  [!] {ad_ref} redirected to {resolved} -- you are NOT reading the "
            f"document you asked for. Recorded as {resolved}."
        )
    return meta
