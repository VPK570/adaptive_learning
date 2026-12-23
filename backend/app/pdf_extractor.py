"""Extract text AND images from PDFs for multimodal RAG.

Pipeline:
1. Extract text per page (pypdf)
2. Extract images per page (pypdf /XObject)
3. Validate images via magic bytes (JPEG, PNG, GIF, BMP, WebP)
4. Skip invalid/garbage images (CCITT fax, JPEG2000, LZW, etc.)
5. Store images as base64 in ImageContent dataclass
6. Return: [(page_num, text, ImageContent list), ...]

Images are embedded natively using Nemotron VL — no captioning needed.
"""

import asyncio
import base64
import hashlib
import io
import logging
import re
import time
from dataclasses import dataclass

import pypdf

logger = logging.getLogger(__name__)

PDF_MAGIC = b"%PDF-"
PDF_MIME_TYPES = {"application/pdf", "application/octet-stream"}
# A 15 MB file can still declare tens of thousands of pages; each one costs worker time.
MAX_PDF_PAGES = 2000

# A page with fewer characters than this has no meaningful text layer.
MIN_PAGE_TEXT = 40
# OCR runs page by page; these bound how long one scanned upload can hold the worker.
OCR_DPI = 300
OCR_PAGE_TIMEOUT_S = 60
OCR_MAX_SECONDS = 30 * 60

JPEG_MAGIC = b"\xFF\xD8\xFF"
PNG_MAGIC = b"\x89\x50\x4E\x47"
GIF_MAGIC = b"\x47\x49\x46\x38"
BMP_MAGIC = b"\x42\x4D"
RIFF_MAGIC = b"\x52\x49\x46\x46"
WEBP_MAGIC = b"\x57\x45\x42\x50"

MIME_TYPES = {
    b"\xFF\xD8\xFF": "image/jpeg",
    b"\x89\x50\x4E\x47": "image/png",
    b"\x47\x49\x46\x38": "image/gif",
    b"\x42\x4D": "image/bmp",
}


class PDFValidationError(ValueError):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def validate_pdf_bytes(content: bytes, content_type: str | None = None) -> None:
    """Reject non-PDF, malformed, password-protected, and empty PDFs."""
    if content_type:
        mime = content_type.split(";", 1)[0].strip().lower()
        if mime and mime not in PDF_MIME_TYPES:
            raise PDFValidationError("Only PDF files are supported", 415)
    if not content.startswith(PDF_MAGIC):
        raise PDFValidationError("Invalid PDF file")
    try:
        reader = pypdf.PdfReader(io.BytesIO(content))
        # Files that only restrict printing/copying open with an empty password; accept those.
        if reader.is_encrypted and not reader.decrypt(""):
            raise PDFValidationError("Password-protected PDFs are not supported")
        n_pages = len(reader.pages)
        if n_pages == 0:
            raise PDFValidationError("PDF contains no pages")
        if n_pages > MAX_PDF_PAGES:
            raise PDFValidationError(f"PDF has too many pages ({n_pages}; the limit is {MAX_PDF_PAGES})", 413)
    except PDFValidationError:
        raise
    except Exception as exc:
        logger.warning("Rejected invalid PDF: %s", exc)
        raise PDFValidationError("Invalid or corrupted PDF file") from exc


def detect_mime(data: bytes) -> str | None:
    if len(data) < 4:
        return None
    if data[:3] == JPEG_MAGIC:
        return "image/jpeg"
    if data[:4] == PNG_MAGIC:
        return "image/png"
    if data[:4] == GIF_MAGIC:
        return "image/gif"
    if data[:2] == BMP_MAGIC:
        return "image/bmp"
    if data[:4] == RIFF_MAGIC and data[8:12] == WEBP_MAGIC:
        return "image/webp"
    return None


@dataclass
class ImageContent:
    b64_str: str
    mime_type: str
    valid: bool
    bytes_size: int


@dataclass
class PageContent:
    page_num: int
    text: str
    images: list[ImageContent]


def _resolve(obj):
    """Follow an indirect reference. Plain ``dict.get`` on a pypdf dictionary does not."""
    return obj.get_object() if hasattr(obj, "get_object") else obj


def _page_xobjects(page) -> dict:
    resources = _resolve(page.get("/Resources")) or {}
    xobjects = _resolve(resources.get("/XObject")) or {}
    return xobjects if isinstance(xobjects, dict) else {}


def _extract_page_images(page, seen: set[str] | None = None) -> list[ImageContent]:
    """Extract valid images from a single PDF page.

    ``seen`` holds digests of images already taken from this document, so a logo repeated
    on every slide is embedded once instead of using up the per-PDF image budget.
    """
    images: list[ImageContent] = []
    try:
        for key, xobj_ref in _page_xobjects(page).items():
            try:
                xobj = xobj_ref.get_object()
                if xobj.get("/Subtype") != "/Image":
                    continue
                data = xobj.get_data()
                if not isinstance(data, bytes) or len(data) <= 1000:
                    continue
                mime = detect_mime(data)
                if not mime:
                    continue
                if seen is not None:
                    digest = hashlib.sha256(data).hexdigest()
                    if digest in seen:
                        continue
                    seen.add(digest)
                images.append(ImageContent(
                    b64_str=base64.b64encode(data).decode("utf-8"),
                    mime_type=mime,
                    valid=True,
                    bytes_size=len(data),
                ))
            except Exception as e:
                logger.warning(f"Failed to extract image {key} on page {page.page_number}: {e}")
    except Exception as e:
        logger.warning(f"Failed to process resources on page {page.page_number}: {e}")
    return images


def _has_images(page) -> bool:
    """True if the page draws any image, including formats _extract_page_images skips
    (CCITT, JBIG2, JPEG2000), which are what scanners usually produce."""
    try:
        return any(_resolve(x).get("/Subtype") == "/Image" for x in _page_xobjects(page).values())
    except Exception:
        return False


def _sync_extract_all_pages(source: str | bytes) -> tuple[list[PageContent], set[int]]:
    """Every page's text and images, plus the numbers of the pages that draw an image."""
    reader = pypdf.PdfReader(io.BytesIO(source) if isinstance(source, bytes) else source)
    pages: list[PageContent] = []
    with_images: set[int] = set()
    seen: set[str] = set()

    for i, page in enumerate(reader.pages, 1):
        try:
            text = page.extract_text() or ""
        except Exception as e:
            # One damaged page must not lose the rest of the document.
            logger.warning("Could not extract text from page %d: %s", i, e)
            text = ""
        if _has_images(page):
            with_images.add(i)
        pages.append(PageContent(page_num=i, text=f"[Page {i}]\n{text}", images=_extract_page_images(page, seen)))

    return pages, with_images


@dataclass
class Section:
    heading: str
    page_start: int
    page_end: int
    text: str


PAGE_MARKER_RE = re.compile(r"\[Page \d+\]")

# ponytail: simple heading regex — fails on unusual PDF layouts.
# Upgrade to layout-aware detection (pdfminer) if too many false splits.
SECTION_HEADING_RE = re.compile(
    r"^(?:"
    r"(?:[A-Z][A-Z\s]{2,50})|"
    r"(?:(?:Chapter|Module|Unit|Lesson|Section|Part|Topic)\s+\d+[\s:.].*)|"
    r"(?:\d+\.\d+(?:\.\d+)?\s+[A-Z].*)|"
    r"(?:[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,3})"
    r")\s*$"
)


def detect_sections(pages: list[PageContent]) -> list[Section]:
    """Split extracted pages into sections using heading heuristics."""
    lines_with_pages = []
    for page in pages:
        for line in page.text.split("\n"):
            lines_with_pages.append((line.strip(), page.page_num))

    sections: list[Section] = []
    current_heading = "Introduction"
    current_page_start = lines_with_pages[0][1] if lines_with_pages else 1
    current_lines: list[str] = []
    has_body = False  # anything besides headings, page markers and blank lines

    def flush(page_end: int) -> None:
        text = "\n".join(current_lines).strip()
        if text:
            sections.append(Section(
                heading=current_heading, page_start=current_page_start, page_end=page_end, text=text,
            ))

    for line, page_num in lines_with_pages:
        if line and SECTION_HEADING_RE.match(line):
            # Consecutive headings ("Module 2" / "Diode Circuits") open one section, named
            # by the last of them. The line itself stays in the text: the regex also matches
            # short content lines (table cells, list items), which would otherwise be lost.
            if has_body:
                flush(page_num)
                current_lines = []
                current_page_start = page_num
                has_body = False
            current_heading = line
        elif line and not PAGE_MARKER_RE.fullmatch(line):
            has_body = True
        current_lines.append(line)

    if lines_with_pages:
        flush(lines_with_pages[-1][1])
    return sections


def _page_body(text: str) -> str:
    """Page text without its ``[Page N]`` marker."""
    return PAGE_MARKER_RE.sub("", text).strip()


def _ocr_fallback(pdf_path: str, page_numbers: list[int] | None = None) -> list[PageContent]:
    """OCR scanned pages with pdf2image + pytesseract.

    With ``page_numbers`` each page is rendered, read and released on its own: a whole
    document at 300 dpi is about 25 MB per page and would exhaust the worker's memory.
    Without it the document is rendered in one go.
    """
    try:
        import pytesseract
        from pdf2image import convert_from_path
    except ImportError:
        logger.warning("OCR dependencies not installed — add pytesseract and pdf2image to requirements.txt")
        return []

    def read(img, page_num: int, **kwargs) -> PageContent:
        try:
            text = pytesseract.image_to_string(img, **kwargs)
        except Exception as e:
            logger.warning("OCR failed on page %d: %s", page_num, e)
            text = ""
        return PageContent(page_num=page_num, text=f"[Page {page_num}]\n{text}", images=[])

    if page_numbers is None:
        try:
            images = convert_from_path(pdf_path, dpi=OCR_DPI)
        except Exception as e:
            logger.error("pdf2image failed: %s", e)
            return []
        return [read(img, i) for i, img in enumerate(images, 1)]

    pages = []
    deadline = time.monotonic() + OCR_MAX_SECONDS
    for n, page_num in enumerate(page_numbers):
        if time.monotonic() > deadline:
            logger.warning("OCR time limit reached: %d of %d scanned pages not read", len(page_numbers) - n,
                           len(page_numbers))
            break
        try:
            rendered = convert_from_path(pdf_path, dpi=OCR_DPI, first_page=page_num, last_page=page_num,
                                         grayscale=True, timeout=OCR_PAGE_TIMEOUT_S)
        except Exception as e:
            logger.warning("Could not render page %d for OCR: %s", page_num, e)
            continue
        if rendered:
            pages.append(read(rendered[0], page_num, timeout=OCR_PAGE_TIMEOUT_S))
    return pages


def _pages_needing_ocr(pages: list[PageContent], with_images: set[int]) -> list[int]:
    blank = [p.page_num for p in pages if len(_page_body(p.text)) < MIN_PAGE_TEXT]
    if len(pages) - len(blank) < max(1, len(pages) * 0.3):
        return blank  # mostly scanned (or text drawn as outlines): read every blank page
    # A text document with some scanned pages: only the blank pages that show an image.
    return [n for n in blank if n in with_images]


async def extract_all_pages(source: str | bytes) -> list[PageContent]:
    """Text and images of every page, with OCR for pages that have no text layer.

    Raises PDFValidationError when nothing at all could be read.
    """
    pages, with_images = await asyncio.to_thread(_sync_extract_all_pages, source)

    todo = _pages_needing_ocr(pages, with_images) if isinstance(source, str) else []
    if todo:
        logger.info("Low text yield from pypdf (%d of %d pages) — trying OCR", len(todo), len(pages))
        recovered = 0
        for ocr in await asyncio.to_thread(_ocr_fallback, source, todo):
            body = _page_body(ocr.text)
            page = pages[ocr.page_num - 1]
            if len(body) <= len(_page_body(page.text)):
                continue
            page.text = ocr.text
            recovered += 1
            if len(body) >= MIN_PAGE_TEXT * 5:
                page.images = []  # the image is a scan of the text just read, not a figure
        logger.info("OCR recovered text for %d pages", recovered)

    if not any(p.images or _page_body(p.text) for p in pages):
        raise PDFValidationError("No readable text or images were found in this PDF")
    return pages
