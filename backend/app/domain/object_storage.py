"""Shared Cloudflare R2 / S3 object storage utilities with strict company isolation.

Security guarantees:
  - Private bucket access only (short-lived presigned URLs, never public ACLs).
  - Enforces tenant/company key prefix scoping to prevent cross-company access.
  - Enforces strict MIME type and byte-size allowlists.
  - Configures bounded timeouts and standard retries on boto3 clients.
  - Optional Pillow thumbnail & compression helper for fabric catalogue images.
"""

from __future__ import annotations

import hashlib
import io
import re
from typing import Any

from PIL import Image, ImageOps

ALLOWED_DOCUMENT_MIME_TYPES = frozenset(
    {"image/jpeg", "image/png", "image/webp", "application/pdf"}
)
ALLOWED_IMAGE_MIME_TYPES = frozenset({"image/jpeg", "image/png", "image/webp"})
MAX_DOCUMENT_BYTES = 25 * 1024 * 1024
MAX_IMAGE_BYTES = 10 * 1024 * 1024
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def sanitize_filename(raw: str | None, default: str = "document") -> str:
    cleaned = _SAFE_FILENAME_RE.sub("_", str(raw or "").strip()).strip("._")
    return cleaned[:120] or default


def validate_upload_metadata(
    *,
    mime_type: str,
    byte_size: Any,
    checksum_sha256: str,
    images_only: bool = False,
) -> tuple[str, str]:
    """Validate upload MIME, size, and SHA-256 hex checksum."""
    norm_mime = str(mime_type or "").lower().strip()
    norm_sha = str(checksum_sha256 or "").lower().strip()
    allowed = ALLOWED_IMAGE_MIME_TYPES if images_only else ALLOWED_DOCUMENT_MIME_TYPES
    max_bytes = MAX_IMAGE_BYTES if images_only else MAX_DOCUMENT_BYTES
    if norm_mime not in allowed:
        raise ValueError(f"Unsupported file type: {norm_mime or 'unknown'}")
    if (
        not isinstance(byte_size, int)
        or isinstance(byte_size, bool)
        or not 0 < byte_size <= max_bytes
    ):
        raise ValueError(f"byte_size must be between 1 and {max_bytes // (1024 * 1024)} MiB")
    if not _SHA256_RE.match(norm_sha):
        raise ValueError("A valid 64-character lowercase SHA-256 checksum is required")
    return norm_mime, norm_sha


def company_object_prefix(company_id: Any, category: str = "documents") -> str:
    if category not in {"documents", "catalogue", "swatches", "ocr", "invoices", "challans"}:
        raise ValueError("Invalid object storage category")
    return f"companies/{company_id}/{category}/"


def is_company_scoped_key(key: str, company_id: Any, category: str = "documents") -> bool:
    prefix = company_object_prefix(company_id, category)
    normalized = str(key or "").strip()
    return (
        normalized.startswith(prefix)
        and ".." not in normalized
        and "\\" not in normalized
        and len(normalized) > len(prefix)
    )


def build_r2_client(config: Any):
    """Create a hardened boto3 S3 client configured for Cloudflare R2."""
    bucket = str(config.get("OBJECT_STORAGE_BUCKET", "") or "").strip()
    if not bucket:
        return None
    try:
        import boto3
        from botocore.config import Config as BotoConfig
    except ImportError:
        return None
    return boto3.client(
        "s3",
        endpoint_url=config.get("OBJECT_STORAGE_ENDPOINT") or None,
        region_name=config.get("OBJECT_STORAGE_REGION", "auto"),
        aws_access_key_id=config.get("OBJECT_STORAGE_ACCESS_KEY") or None,
        aws_secret_access_key=config.get("OBJECT_STORAGE_SECRET_KEY") or None,
        config=BotoConfig(
            signature_version="s3v4",
            connect_timeout=10,
            read_timeout=25,
            retries={"max_attempts": 3, "mode": "standard"},
        ),
    )


def compress_image_and_thumbnail(
    raw_bytes: bytes,
    *,
    max_dimension: int = 1600,
    thumb_dimension: int = 480,
    quality: int = 84,
) -> dict[str, Any]:
    """Produce EXIF-oriented WebP main image and thumbnail without distorting colour."""
    if not raw_bytes or len(raw_bytes) > MAX_IMAGE_BYTES:
        raise ValueError("Image must be non-empty and at most 10 MiB.")
    with Image.open(io.BytesIO(raw_bytes)) as img:
        oriented = ImageOps.exif_transpose(img)
        if oriented.mode not in ("RGB", "RGBA"):
            oriented = oriented.convert("RGB")
        main = oriented.copy()
        main.thumbnail((max_dimension, max_dimension), Image.Resampling.LANCZOS)
        main_buf = io.BytesIO()
        main.save(main_buf, format="WEBP", quality=quality, method=4)
        main_bytes = main_buf.getvalue()

        thumb = oriented.copy()
        thumb.thumbnail((thumb_dimension, thumb_dimension), Image.Resampling.LANCZOS)
        thumb_buf = io.BytesIO()
        thumb.save(thumb_buf, format="WEBP", quality=80, method=4)
        thumb_bytes = thumb_buf.getvalue()

    return {
        "main_bytes": main_bytes,
        "main_sha256": hashlib.sha256(main_bytes).hexdigest(),
        "main_size": len(main_bytes),
        "main_width": main.width,
        "main_height": main.height,
        "thumb_bytes": thumb_bytes,
        "thumb_sha256": hashlib.sha256(thumb_bytes).hexdigest(),
        "thumb_size": len(thumb_bytes),
        "thumb_width": thumb.width,
        "thumb_height": thumb.height,
        "mime_type": "image/webp",
    }
