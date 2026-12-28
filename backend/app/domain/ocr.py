"""Server-side OCR fallback adapter (Tesseract / Google Vision / PDF text).

Primary OCR runs on-device via Android Google ML Kit (ADR-011). This module is
invoked only when a client (e.g., Next.js web dashboard) submits an OCR job
without pre-extracted `raw_text`.
"""

from __future__ import annotations

import io


def extract_text_from_document(
    content: bytes,
    mime_type: str,
    *,
    provider: str = "tesseract",
    language: str = "eng",
    tesseract_cmd: str = "",
) -> tuple[str, dict[str, float], str, str | None]:
    """Return (raw_text, word_confidences, engine_version, error_message)."""
    normalized_provider = (provider or "tesseract").strip().lower()
    normalized_mime = (mime_type or "").strip().lower()

    if normalized_mime == "application/pdf":
        text, error = _extract_pdf_text(content)
        if text or normalized_provider != "google_vision":
            return text, {}, "pypdf", error

    if normalized_provider == "google_vision":
        return _extract_google_vision(content)

    if normalized_mime not in {"image/jpeg", "image/png", "image/webp"}:
        return (
            "",
            {},
            normalized_provider,
            "OCR extraction supports PDF and JPEG, PNG or WebP images.",
        )

    return _extract_tesseract(
        content,
        language=language,
        tesseract_cmd=tesseract_cmd,
    )


def _extract_pdf_text(content: bytes) -> tuple[str, str | None]:
    try:
        from pypdf import PdfReader
    except ImportError:
        return "", "pypdf is not installed for PDF text extraction"
    try:
        reader = PdfReader(io.BytesIO(content))
        pages = [page.extract_text() or "" for page in reader.pages]
        combined = "\n".join(p.strip() for p in pages if p.strip()).strip()
        return combined, None
    except Exception as exc:
        return "", f"PDF extraction failed: {exc}"


def _extract_tesseract(
    content: bytes,
    *,
    language: str,
    tesseract_cmd: str,
) -> tuple[str, dict[str, float], str, str | None]:
    try:
        import pytesseract
        from PIL import Image
    except ImportError:
        return (
            "",
            {},
            "tesseract",
            "pytesseract and Pillow are required for server-side Tesseract OCR",
        )

    if tesseract_cmd:
        pytesseract.pytesseract.tesseract_cmd = tesseract_cmd

    try:
        image = Image.open(io.BytesIO(content)).convert("RGB")
        data = pytesseract.image_to_data(
            image,
            lang=language,
            output_type=pytesseract.Output.DICT,
        )
        confidences: dict[str, float] = {}
        for word, conf in zip(
            data.get("text", []),
            data.get("conf", []),
            strict=False,
        ):
            cleaned = str(word).strip().lower()
            if not cleaned:
                continue
            try:
                score = float(conf)
                if score >= 0:
                    normalized = max(0.0, min(1.0, round(score / 100.0, 3)))
                    confidences[cleaned] = max(confidences.get(cleaned, 0.0), normalized)
            except (TypeError, ValueError):
                continue
        raw_text = pytesseract.image_to_string(image, lang=language).strip()
        version = str(pytesseract.get_tesseract_version())
        return raw_text, confidences, f"tesseract-{version}", None
    except Exception as exc:
        return "", {}, "tesseract", f"Tesseract OCR failed: {exc}"


def _extract_google_vision(
    content: bytes,
) -> tuple[str, dict[str, float], str, str | None]:
    try:
        from google.cloud import vision
    except ImportError:
        return "", {}, "google-vision", "google-cloud-vision is not installed"

    try:
        client = vision.ImageAnnotatorClient()
        response = client.document_text_detection(image=vision.Image(content=content))
        if response.error.message:
            return "", {}, "google-vision", response.error.message
        raw_text = (response.full_text_annotation.text or "").strip()
        confidences: dict[str, float] = {}
        for page in getattr(response.full_text_annotation, "pages", []):
            for block in page.blocks:
                block_confidence = float(getattr(block, "confidence", 0.0) or 0.0)
                for paragraph in block.paragraphs:
                    for word in paragraph.words:
                        word_text = "".join(
                            symbol.text for symbol in word.symbols
                        ).strip().lower()
                        if word_text:
                            score = float(
                                getattr(word, "confidence", block_confidence)
                                or block_confidence
                            )
                            confidences[word_text] = max(
                                confidences.get(word_text, 0.0),
                                max(0.0, min(1.0, score)),
                            )
        return raw_text, confidences, "google-vision-v1", None
    except Exception as exc:
        return "", {}, "google-vision", f"Google Vision OCR failed: {exc}"
