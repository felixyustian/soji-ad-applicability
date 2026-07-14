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

BLOB_RE = re.compile(r'href="(/blob/[^"]+?\.pdf/AD_[^"]+?)"', re.I)
TITLE_RE = re.compile(r"<title>.*?</title>", re.I | re.S)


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

    m = BLOB_RE.search(r.text)
    if not m:
        raise RuntimeError(f"No PDF blob link found on {r.url}")
    pdf_url = BASE + m.group(1)
    return resolved, r.url, pdf_url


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
