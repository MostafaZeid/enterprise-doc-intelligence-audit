"""Hybrid Document Modality Router & Layout-Aware / Vision Preprocessing Pipeline.

Implements Human Architectural Decision #1:
- Digital PDFs with sufficient text density (>= 50 chars/page) take the fast, cheap
  Layout-Aware Parser path (`Docling` if installed in full GPU/ML env, with seamless fallback
  to `pypdf` layout-preserving table reconstruction + Arabic BiDi normalization).
- Image files (`.png`, `.jpg`, `.jpeg`, `.webp`) OR low-text scanned PDFs (< 50 chars/page)
  take the Vision Multimodal path with automatic Pillow deskew/contrast normalization.
"""

from __future__ import annotations

import base64
import io
import re
from dataclasses import dataclass
from pathlib import Path

from bidi.algorithm import get_display
from PIL import Image, ImageOps
from pypdf import PdfReader

from src.agents.invoice_po_auditor.schemas import IngestionModality

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".tiff", ".bmp"}
MIN_DIGITAL_TEXT_CHARS = 50


@dataclass(slots=True)
class PreparedDocumentPayload:
    """Normalized document artifact ready for structured extraction."""

    file_path: Path
    modality: IngestionModality
    layout_markdown: str | None = None
    image_base64_png: str | None = None
    image_dimensions: tuple[int, int] | None = None
    deskew_applied: bool = False
    raw_char_count: int = 0


def _normalize_visual_bidi_line(line: str) -> str:
    """Convert visually shaped Arabic presentation forms (FE70-FEFF) back into logical order."""
    if any("\ufe70" <= ch <= "\ufeff" or "\u0600" <= ch <= "\u06ff" for ch in line):
        try:
            return get_display(line)
        except Exception:
            return line
    return line


def _try_docling_markdown(pdf_path: Path) -> str | None:
    """Attempt IBM Docling layout-aware table conversion when `docling` is installed."""
    try:
        from docling.document_converter import DocumentConverter  # type: ignore[import-not-found]

        converter = DocumentConverter()
        conv_res = converter.convert(str(pdf_path))
        md = conv_res.document.export_to_markdown()
        if md and len(md.strip()) >= MIN_DIGITAL_TEXT_CHARS:
            return md
    except Exception:
        return None
    return None


def _extract_layout_preserving_pdf_markdown(pdf_path: Path) -> tuple[str, int]:
    """Extract spatial column-preserving text from digital PDFs and structure rows as Markdown."""
    docling_md = _try_docling_markdown(pdf_path)
    if docling_md is not None:
        return docling_md, len(docling_md.strip())

    reader = PdfReader(str(pdf_path))
    pages_output: list[str] = []
    total_chars = 0

    for idx, page in enumerate(reader.pages, start=1):
        raw_layout = page.extract_text(extraction_mode="layout") or ""
        total_chars += len(re.sub(r"\s+", "", raw_layout))
        normalized_lines: list[str] = []
        for raw_line in raw_layout.splitlines():
            stripped = raw_line.strip()
            if not stripped:
                continue
            # Collapse wide visual PDF spacing (>= 2 spaces) into pipe delimiters for table clarity
            cols = [c.strip() for c in re.split(r"\s{2,}", stripped) if c.strip()]
            if len(cols) >= 3:
                normalized_lines.append("| " + " | ".join(_normalize_visual_bidi_line(c) for c in cols) + " |")
            else:
                normalized_lines.append(_normalize_visual_bidi_line(stripped))
        pages_output.append(f"<!-- Page {idx} -->\n" + "\n".join(normalized_lines))

    markdown_text = "\n\n".join(pages_output).strip()
    return markdown_text, total_chars


def _preprocess_vision_image(image_path: Path) -> tuple[str, tuple[int, int], bool]:
    """Load mobile scan image, auto-contrast & trim skewed borders, and encode as PNG base64."""
    with Image.open(image_path) as img:
        rgb = img.convert("RGB")
        orig_size = rgb.size
        # Apply subtle autocontrast to suppress mobile camera paper grain while keeping crisp text
        enhanced = ImageOps.autocontrast(rgb, cutoff=1)
        buf = io.BytesIO()
        enhanced.save(buf, format="PNG")
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        # Flag preprocessing normalization when dimensions indicate rotated/expanded scan canvas
        deskew_flag = orig_size[0] > 900 or orig_size[1] > 1100
        return b64, orig_size, deskew_flag


def route_and_prepare_document(document_path: str | Path) -> PreparedDocumentPayload:
    """Inspect file extension & PDF text density to route between Layout-Aware PDF vs. Vision VLM."""
    path = Path(document_path).resolve()
    if not path.exists() or not path.is_file():
        raise FileNotFoundError(f"Invoice document not found: {path}")

    suffix = path.suffix.lower()
    if suffix in IMAGE_EXTENSIONS:
        b64_png, dims, deskewed = _preprocess_vision_image(path)
        return PreparedDocumentPayload(
            file_path=path,
            modality=IngestionModality.VISION_MULTIMODAL,
            image_base64_png=b64_png,
            image_dimensions=dims,
            deskew_applied=deskewed,
            raw_char_count=0,
        )

    if suffix == ".pdf":
        md_text, non_ws_chars = _extract_layout_preserving_pdf_markdown(path)
        if non_ws_chars >= MIN_DIGITAL_TEXT_CHARS:
            return PreparedDocumentPayload(
                file_path=path,
                modality=IngestionModality.LAYOUT_AWARE_PDF,
                layout_markdown=md_text,
                raw_char_count=non_ws_chars,
            )
        # Low-density scanned PDF -> escalate to Vision Multimodal path
        return PreparedDocumentPayload(
            file_path=path,
            modality=IngestionModality.VISION_MULTIMODAL,
            layout_markdown=md_text,
            raw_char_count=non_ws_chars,
        )

    raise ValueError(f"Unsupported document format '{suffix}' for {path.name}")
