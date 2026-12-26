import io

from PIL import Image
from pypdf import PdfReader


def extract_text_from_document(
    content: bytes,
    mime_type: str,
    *,
    provider: str,
    language: str,
    tesseract_cmd: str = "",
) -> tuple[str, dict[str, float], str, str | None]:
    if provider == "google_vision":
        return _extract_google_vision(content, mime_type)
    if mime_type == "application/pdf":
        reader = PdfReader(io.BytesIO(content))
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
        if text.strip():
            return text, {}, "pypdf", None
        return "", {}, "pypdf", None
    if mime_type not in {"image/jpeg", "image/png", "image/webp"}:
        raise ValueError("OCR extraction supports PDF and JPEG, PNG or WebP images.")
    return _extract_tesseract(content, language, tesseract_cmd)


def _extract_tesseract(
    content: bytes,
    language: str,
    tesseract_cmd: str,
) -> tuple[str, dict[str, float], str, str | None]:
    try:
        import pytesseract
    except ImportError as exc:
        raise RuntimeError("pytesseract is not installed.") from exc
    if tesseract_cmd:
        pytesseract.pytesseract.tesseract_cmd = tesseract_cmd
    image = Image.open(io.BytesIO(content)).convert("RGB")
    text = pytesseract.image_to_string(image, lang=language)
    data = pytesseract.image_to_data(
        image,
        lang=language,
        output_type=pytesseract.Output.DICT,
    )
    confidences: dict[str, float] = {}
    values = data.get("conf", [])
    words = data.get("text", [])
    for word, confidence in zip(words, values, strict=False):
        normalized = str(word).strip().lower()
        if not normalized:
            continue
        try:
            score = max(0.0, min(1.0, float(confidence) / 100.0))
        except (TypeError, ValueError):
            continue
        confidences[normalized] = max(confidences.get(normalized, 0.0), score)
    return text.strip(), confidences, "tesseract", None


def _extract_google_vision(
    content: bytes,
    mime_type: str,
) -> tuple[str, dict[str, float], str, str | None]:
    try:
        from google.cloud import vision
    except ImportError as exc:
        raise RuntimeError(
            "Google Vision dependencies are not installed."
        ) from exc
    client = vision.ImageAnnotatorClient()
    image = vision.Image(content=content)
    if mime_type == "application/pdf":
        raise RuntimeError(
            "Google Vision asynchronous PDF processing is not configured for this OCR job."
        )
    response = client.text_detection(image=image)
    if response.error.message:
        raise RuntimeError(f"Google Vision OCR failed: {response.error.message}")
    annotations = response.text_annotations
    text = annotations[0].description if annotations else ""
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
                        confidences[word_text] = max(
                            confidences.get(word_text, 0.0),
                            float(
                                getattr(word, "confidence", block_confidence)
                                or block_confidence
                            ),
                        )
    return text.strip(), confidences, "google-vision", None
