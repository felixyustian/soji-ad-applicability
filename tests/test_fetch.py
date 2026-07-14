"""
Regression tests for the attachment-link resolver. No network.

These exist because I got this wrong. I wrote BLOB_RE against the *rendered* AD page
and assumed the link was relative (href="/blob/..."). It is absolute. The pipeline
died on the first real `make fetch`.

The AD library's markup is the least stable dependency in this whole project -- it's
a Java web app from ~2010 and nobody guarantees its HTML to me. So the resolver gets
pinned against real markup from both authorities, and the parse is deliberately
quote-agnostic and host-optional rather than anchored on surrounding tags.
"""

from __future__ import annotations

from adx.fetch import BLOB_RE

# Real markup, both authorities. The FAA page emits an absolute URL; the pattern must
# also survive a relative one and single quotes, because I have no promise it won't.
FAA_PAGE = """
<h2>Download attachments:</h2>
<ul><li><a href="https://ad.easa.europa.eu/blob/2025-23-53.pdf/AD_US-2025-23-53_1"
>2025-23-53.pdf (205 kb)</a></li></ul>
"""

EASA_PAGE = """
<ul><li><a href='/blob/EASA_AD__2025_0254_R1.pdf/AD_2025-0254R1_1'>EASA_AD__2025_0254_R1.pdf</a></li></ul>
"""

MULTI_ATTACHMENT_PAGE = """
<a href="https://ad.easa.europa.eu/blob/EASA_AD__2025_0254_R1.pdf/AD_2025-0254R1_1">AD</a>
<a href="https://ad.easa.europa.eu/blob/appendix.pdf/AD_2025-0254R1_2">Appendix</a>
"""


def test_absolute_link_faa():
    assert BLOB_RE.findall(FAA_PAGE) == ["/blob/2025-23-53.pdf/AD_US-2025-23-53_1"]


def test_relative_single_quoted_link_easa():
    assert BLOB_RE.findall(EASA_PAGE) == ["/blob/EASA_AD__2025_0254_R1.pdf/AD_2025-0254R1_1"]


def test_blob_filename_follows_no_template():
    """
    The reason resolve() scrapes the link instead of constructing it: the blob filename
    is '2025-23-53.pdf' for the FAA AD and 'EASA_AD__2025_0254_R1.pdf' for the EASA one.
    Any template you write from one will break on the other.
    """
    faa = BLOB_RE.findall(FAA_PAGE)[0]
    easa = BLOB_RE.findall(EASA_PAGE)[0]
    assert faa.split("/")[2] == "2025-23-53.pdf"
    assert easa.split("/")[2] == "EASA_AD__2025_0254_R1.pdf"


def test_multiple_attachments_are_all_found():
    """An AD page can carry the AD plus appendices; resolve() picks by AD number."""
    hits = BLOB_RE.findall(MULTI_ATTACHMENT_PAGE)
    assert len(hits) == 2
