"""
PDF -> text.

Both target ADs are born-digital (Federal Register typesetting; EASA's Word->PDF
template). Their text layer is clean, ordered and complete. Running a VLM over
them would cost ~100x more, be slower, and introduce a transcription error mode
that pdfplumber simply does not have. So: text layer first.

But "these two are born-digital" is not a pipeline invariant -- the brief says
hundreds of new ADs monthly, and older/foreign ADs (and scanned Chinese/Brazilian
CAA adoptions) do arrive as images. So we do not *assume* a text layer, we
*measure* one, and hard-fail into the VLM branch when it's missing. A pipeline
that silently returns 12 characters of text and lets the LLM hallucinate the rest
is worse than one that stops.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

MIN_CHARS_PER_PAGE = 200  # below this, treat the page as image-only


@dataclass
class PageText:
    page_no: int
    text: str

    @property
    def is_scanned(self) -> bool:
        return len(self.text.strip()) < MIN_CHARS_PER_PAGE


class ScannedDocument(RuntimeError):
    """Raised when the text layer is absent -> caller must route to a VLM."""


def extract_text(pdf_path: Path) -> str:
    import pdfplumber

    pages: list[PageText] = []
    with pdfplumber.open(pdf_path) as pdf:
        for i, page in enumerate(pdf.pages, start=1):
            pages.append(PageText(i, page.extract_text() or ""))

    scanned = [p.page_no for p in pages if p.is_scanned]
    if len(scanned) > len(pages) / 2:
        raise ScannedDocument(
            f"{pdf_path.name}: {len(scanned)}/{len(pages)} pages have no usable text "
            f"layer. Route this document to the VLM branch -- do not extract from it."
        )
    if scanned:
        print(f"  [!] {pdf_path.name}: pages {scanned} look image-only; text may be partial.")

    return "\n".join(p.text for p in pages)


def load_or_extract(ad_number: str, pdf_dir: Path, text_dir: Path) -> str:
    """Use the cached .txt if present (keeps the repo runnable offline), else parse the PDF."""
    cached = text_dir / f"{ad_number}.txt"
    if cached.exists():
        return cached.read_text(encoding="utf-8")

    pdf = pdf_dir / f"{ad_number}.pdf"
    if not pdf.exists():
        raise FileNotFoundError(f"No cached text and no PDF for {ad_number}. Run `fetch` first.")

    text = extract_text(pdf)
    text_dir.mkdir(parents=True, exist_ok=True)
    cached.write_text(text, encoding="utf-8")
    return text
