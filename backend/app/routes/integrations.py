import hashlib
import hmac
import json
import re
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID, uuid4

from flask import Blueprint, jsonify, request
from sqlalchemy import text

from app.domain.integrations import parse_mill_document
from app.domain.ocr import extract_text_from_document
from app.extensions import get_engine
from app.security.tenant_context import (
    get_db_connection,
    get_security_context,
    require_internal_company,
)

integrations_bp = Blueprint("integrations", __name__)


def _object_store():
    from flask import current_app

    from app.domain.object_storage import build_r2_client

    return build_r2_client(current_app.config)


@integrations_bp.post("/documents/upload-url")
@require_internal_company(permission=("integrations", "write"))
def create_document_upload_url():
    payload = request.get_json(silent=True) or {}
    mime_type = str(payload.get("mime_type", "")).lower().strip()
    checksum = str(payload.get("checksum_sha256", "")).lower().strip()
    filename = str(payload.get("original_filename", "document")).strip()
    byte_size = payload.get("byte_size")
    if mime_type not in {"image/jpeg", "image/png", "image/webp", "application/pdf"}:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "Unsupported document type"}
        ), 400
    if not isinstance(byte_size, int) or not 0 < byte_size <= 25 * 1024 * 1024:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "byte_size must be between 1 and 25 MiB"}
        ), 400
    if not re.fullmatch(r"[0-9a-f]{64}", checksum):
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "A SHA-256 checksum is required"}
        ), 400
    store = _object_store()
    if store is None:
        return jsonify(
            error={"code": "STORAGE_UNAVAILABLE", "message": "Object storage is not configured"}
        ), 503
    from flask import current_app

    context = get_security_context()
    safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", filename)[:120] or "document"
    request_key = request.headers.get("Idempotency-Key", "")
    try:
        stable_id = str(UUID(request_key)) if request_key else str(uuid4())
    except ValueError:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "Idempotency-Key must be a UUID"}
        ), 400
    key = f"companies/{context.company_id}/documents/{stable_id}-{safe_name}"
    params = {
        "Bucket": current_app.config["OBJECT_STORAGE_BUCKET"],
        "Key": key,
        "ContentType": mime_type,
        "Metadata": {"sha256": checksum, "company-id": str(context.company_id)},
    }
    url = store.generate_presigned_url(
        "put_object",
        Params=params,
        ExpiresIn=current_app.config.get("OBJECT_STORAGE_PRESIGN_SECONDS", 900),
    )
    return jsonify(
        {
            "storage_key": key,
            "upload_url": url,
            "method": "PUT",
            "headers": {
                "Content-Type": mime_type,
                "x-amz-meta-sha256": checksum,
                "x-amz-meta-company-id": str(context.company_id),
            },
            "expires_in": current_app.config.get("OBJECT_STORAGE_PRESIGN_SECONDS", 900),
        }
    ), 201


@integrations_bp.post("/documents/confirm-upload")
@require_internal_company(permission=("integrations", "write"))
def confirm_document_upload():
    payload = request.get_json(silent=True) or {}
    key = str(payload.get("storage_key", "")).strip()
    checksum = str(payload.get("checksum_sha256", "")).lower().strip()
    mime_type = str(payload.get("mime_type", "")).lower().strip()
    if not re.fullmatch(r"[0-9a-f]{64}", checksum) or not key or not mime_type:
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "storage_key, checksum_sha256 and mime_type are required",
            }
        ), 400
    context = get_security_context()
    if not key.startswith(f"companies/{context.company_id}/documents/"):
        return jsonify(
            error={"code": "FORBIDDEN", "message": "Document key is outside the active company"}
        ), 403
    store = _object_store()
    if store is None:
        return jsonify(
            error={"code": "STORAGE_UNAVAILABLE", "message": "Object storage is not configured"}
        ), 503
    from flask import current_app

    bucket = current_app.config["OBJECT_STORAGE_BUCKET"]
    head = store.head_object(Bucket=bucket, Key=key)
    metadata = head.get("Metadata", {})
    if metadata.get("sha256") != checksum or metadata.get("company-id") != str(context.company_id):
        return jsonify(
            error={
                "code": "DOCUMENT_CHECKSUM_MISMATCH",
                "message": "Uploaded content metadata does not match",
            }
        ), 409
    if head.get("ContentType") != mime_type or int(head.get("ContentLength", 0)) > 25 * 1024 * 1024:
        return jsonify(
            error={
                "code": "DOCUMENT_METADATA_MISMATCH",
                "message": "Uploaded document metadata is invalid",
            }
        ), 409
    connection = get_db_connection()
    existing = (
        connection.execute(
            text(
                "SELECT document_id, checksum_sha256 FROM public.document_asset "
                "WHERE storage_key = :key"
            ),
            {"key": key},
        )
        .mappings()
        .one_or_none()
    )
    if existing is not None:
        if existing["checksum_sha256"].strip() != checksum:
            return jsonify(
                error={
                    "code": "IDEMPOTENCY_CONFLICT",
                    "message": "Upload key already stores different content",
                }
            ), 409
        return jsonify(
            {"document_id": str(existing["document_id"]), "storage_key": key, "status": "STORED"}
        )
    document_id = uuid4()
    connection.execute(
        text("""
        INSERT INTO public.document_asset
          (document_id, company_id, storage_key, checksum_sha256, mime_type, byte_size,
           uploaded_at, retention_status, original_filename)
        VALUES (:document_id, :company_id, :storage_key, :checksum, :mime_type, :byte_size,
                :uploaded_at, 'ACTIVE', :filename)
        """),
        {
            "document_id": document_id,
            "company_id": context.company_id,
            "storage_key": key,
            "checksum": checksum,
            "mime_type": mime_type,
            "byte_size": head["ContentLength"],
            "uploaded_at": datetime.now(UTC),
            "filename": payload.get("original_filename"),
        },
    )
    return jsonify({"document_id": str(document_id), "storage_key": key, "status": "STORED"}), 201


@integrations_bp.get("/documents/<uuid:document_id>/download-url")
@require_internal_company(permission=("integrations", "read"))
def create_document_download_url(document_id):
    connection = get_db_connection()
    key = connection.execute(
        text("SELECT storage_key FROM public.document_asset WHERE document_id=:id"),
        {"id": document_id},
    ).scalar_one_or_none()
    if key is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Document not found"}), 404
    store = _object_store()
    if store is None:
        return jsonify(
            error={"code": "STORAGE_UNAVAILABLE", "message": "Object storage is not configured"}
        ), 503
    from flask import current_app

    context = get_security_context()
    if not key.startswith(f"companies/{context.company_id}/documents/"):
        return jsonify(error={"code": "NOT_FOUND", "message": "Document not found"}), 404
    url = store.generate_presigned_url(
        "get_object",
        Params={"Bucket": current_app.config["OBJECT_STORAGE_BUCKET"], "Key": key},
        ExpiresIn=current_app.config.get("OBJECT_STORAGE_PRESIGN_SECONDS", 900),
    )
    return jsonify(
        {
            "download_url": url,
            "expires_in": current_app.config.get("OBJECT_STORAGE_PRESIGN_SECONDS", 900),
        }
    )


@integrations_bp.post("/ocr/jobs")
@require_internal_company(permission=("integrations", "write"))
def create_ocr_job():
    payload = request.get_json(silent=True) or {}
    mill_name = str(payload.get("mill_name", "")).strip()
    storage_key = str(payload.get("storage_key", "")).strip()
    checksum = str(payload.get("checksum_sha256", "")).lower().strip()
    mime_type = str(payload.get("mime_type", "")).lower().strip()
    workflow_context = str(payload.get("workflow_context", "")).upper().strip()

    if mill_name not in {"Valiant", "Jtex", "Cadini", "Raymond", "Grado"}:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "Canonical mill_name is required"}
        ), 400
    if mill_name == "Jtex" and workflow_context == "NEW_PROCUREMENT":
        return jsonify(
            error={
                "code": "MILL_CLOSED_TO_NEW_SUPPLY",
                "message": (
                    "Jtex is closed to new procurement; only existing-stock onboarding is permitted"
                ),
            }
        ), 422
    if not storage_key or not re.fullmatch(r"[0-9a-f]{64}", checksum) or not mime_type:
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "storage_key, 64-char hex checksum_sha256 and mime_type are required",
            }
        ), 400

    connection = get_db_connection()
    context = get_security_context()
    if not storage_key.startswith(f"companies/{context.company_id}/documents/"):
        return jsonify(
            error={"code": "FORBIDDEN", "message": "Document key is outside the active company"}
        ), 403

    # Exact duplicate document check by SHA-256 within the active company
    duplicate_job = (
        connection.execute(
            text(
                """
                SELECT j.ocr_job_id, j.document_id, j.status, j.engine
                FROM public.ocr_job j
                JOIN public.document_asset d ON d.document_id = j.document_id
                WHERE d.company_id = :company_id
                  AND d.checksum_sha256 = :checksum
                  AND j.status IN ('PENDING_PROCESSING', 'PENDING_HUMAN_REVIEW', 'APPROVED')
                ORDER BY j.submitted_at DESC
                LIMIT 1
                """
            ),
            {"company_id": context.company_id, "checksum": checksum},
        )
        .mappings()
        .one_or_none()
    )
    if duplicate_job is not None and not payload.get("force_reprocess"):
        return jsonify(
            {
                "ocr_job_id": str(duplicate_job["ocr_job_id"]),
                "document_id": str(duplicate_job["document_id"]),
                "status": duplicate_job["status"],
                "adapter": duplicate_job["engine"],
                "mill_name": mill_name,
                "duplicate": True,
            }
        ), 200

    now = datetime.now(UTC)
    document = (
        connection.execute(
            text(
                "SELECT document_id, checksum_sha256, mime_type "
                "FROM public.document_asset WHERE storage_key=:storage_key"
            ),
            {"storage_key": storage_key},
        )
        .mappings()
        .one_or_none()
    )
    if document is not None:
        if document["checksum_sha256"].strip() != checksum or document["mime_type"] != mime_type:
            return jsonify(
                error={
                    "code": "DOCUMENT_METADATA_MISMATCH",
                    "message": "OCR metadata does not match the stored document",
                }
            ), 409
        document_id = document["document_id"]
    else:
        document_id = uuid4()
        connection.execute(
            text(
                """
                INSERT INTO public.document_asset
                  (document_id, company_id, storage_key, checksum_sha256, mime_type, byte_size,
                   uploaded_at, encryption_key_ref, retention_status, original_filename)
                VALUES
                  (:document_id, :company_id, :storage_key, :checksum, :mime_type, :byte_size,
                   :uploaded_at, :encryption_key_ref, 'ACTIVE', :original_filename)
                """
            ),
            {
                "document_id": document_id,
                "company_id": context.company_id,
                "storage_key": storage_key,
                "checksum": checksum,
                "mime_type": mime_type,
                "byte_size": int(payload.get("byte_size", 0)),
                "uploaded_at": now,
                "encryption_key_ref": payload.get("encryption_key_ref"),
                "original_filename": payload.get("original_filename"),
            },
        )

    from flask import current_app

    requested_engine = str(payload.get("engine", "")).strip().lower()
    if requested_engine in {"mlkit-android", "mlkit-ios", "on-device-mlkit"}:
        engine = requested_engine
    else:
        provider = str(current_app.config.get("OCR_PROVIDER", "tesseract")).strip().lower()
        engine = "google-vision" if provider == "google_vision" else "tesseract"

    job_id = uuid4()
    connection.execute(
        text(
            """
            INSERT INTO public.ocr_job
              (ocr_job_id, document_id, engine, engine_version, status, submitted_at)
            VALUES
              (:job_id, :document_id, :engine, :engine_version, 'PENDING_PROCESSING', :submitted_at)
            """
        ),
        {
            "job_id": job_id,
            "document_id": document_id,
            "engine": engine,
            "engine_version": payload.get("engine_version"),
            "submitted_at": now,
        },
    )
    return jsonify(
        {
            "ocr_job_id": str(job_id),
            "document_id": str(document_id),
            "status": "PENDING_PROCESSING",
            "adapter": engine,
            "mill_name": mill_name,
            "duplicate": False,
        }
    ), 201


@integrations_bp.post("/ocr/jobs/<uuid:job_id>/extract")
@require_internal_company(permission=("integrations", "write"))
def extract_ocr_job(job_id):
    payload = request.get_json(silent=True) or {}
    mill_name = str(payload.get("mill_name", "")).strip()
    document_type = str(payload.get("document_type", "GENERIC")).upper().strip()
    brand = str(payload.get("brand", "")).strip() or None
    barcode_raw = str(payload.get("barcode_raw", "")).strip() or None
    raw_text = str(payload.get("raw_text", "")).strip()

    if mill_name not in {"Valiant", "Jtex", "Cadini", "Raymond", "Grado"}:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "Canonical mill_name is required"}
        ), 400

    connection = get_db_connection()
    context = get_security_context()
    job = (
        connection.execute(
            text(
                """
                SELECT j.ocr_job_id, j.status, j.engine, d.storage_key,
                       d.mime_type, d.company_id
                FROM public.ocr_job j
                JOIN public.document_asset d ON d.document_id = j.document_id
                WHERE j.ocr_job_id = :job_id
                """
            ),
            {"job_id": job_id},
        )
        .mappings()
        .one_or_none()
    )
    if job is None or job["company_id"] != context.company_id:
        return jsonify(error={"code": "NOT_FOUND", "message": "OCR job not found"}), 404

    engine_confidence: dict[str, float] = {}
    engine_version = str(payload.get("engine_version") or job["engine"] or "ocr")

    # Server-side fallback only when client did not supply on-device OCR raw_text
    if not raw_text:
        store = _object_store()
        if store is None:
            connection.execute(
                text(
                    "UPDATE public.ocr_job SET status='FAILED', error=:error, completed_at=:now "
                    "WHERE ocr_job_id=:job_id"
                ),
                {
                    "error": "Object storage is not configured and no raw_text was supplied",
                    "now": datetime.now(UTC),
                    "job_id": job_id,
                },
            )
            return jsonify(
                error={
                    "code": "OCR_PROCESSING_UNAVAILABLE",
                    "message": "Provide on-device raw_text or configure object storage",
                }
            ), 503
        from flask import current_app

        try:
            response = store.get_object(
                Bucket=current_app.config["OBJECT_STORAGE_BUCKET"],
                Key=job["storage_key"],
            )
            content = response["Body"].read()
            raw_text, engine_confidence, engine_version, engine_error = extract_text_from_document(
                content,
                str(job["mime_type"]),
                provider=str(current_app.config.get("OCR_PROVIDER", "tesseract")),
                language=str(current_app.config.get("OCR_LANGUAGE", "eng")),
                tesseract_cmd=str(current_app.config.get("TESSERACT_CMD", "")),
            )
            if engine_error:
                raise RuntimeError(engine_error)
        except Exception as exc:
            connection.execute(
                text(
                    "UPDATE public.ocr_job SET status='FAILED', error=:error, completed_at=:now "
                    "WHERE ocr_job_id=:job_id"
                ),
                {"error": str(exc)[:1000], "now": datetime.now(UTC), "job_id": job_id},
            )
            return jsonify(error={"code": "OCR_PROCESSING_FAILED", "message": str(exc)}), 422

    if not raw_text:
        connection.execute(
            text(
                "UPDATE public.ocr_job SET status='FAILED', error=:error, completed_at=:now "
                "WHERE ocr_job_id=:job_id"
            ),
            {"error": "OCR returned no readable text", "now": datetime.now(UTC), "job_id": job_id},
        )
        return jsonify(
            error={"code": "OCR_NO_TEXT", "message": "OCR returned no readable text"}
        ), 422

    parsed = parse_mill_document(
        mill_name,
        raw_text,
        document_type=document_type,
        brand=brand,
        barcode_raw=barcode_raw,
    )
    extraction_id = uuid4()
    now = datetime.now(UTC)

    confidence = payload.get("field_confidence", {})
    if not isinstance(confidence, dict):
        confidence = {}
    parser_confidence = parsed.pop("_confidence", {})
    for field_name, score in parser_confidence.items():
        confidence.setdefault(field_name, score)
    if engine_confidence:
        confidence["_engine_words"] = engine_confidence

    numeric_scores = [
        float(score)
        for key, score in confidence.items()
        if not key.startswith("_") and isinstance(score, (int, float))
    ]
    confidence["_overall"] = (
        round(min(1.0, max(0.0, sum(numeric_scores) / len(numeric_scores))), 4)
        if numeric_scores
        else 0.0
    )

    connection.execute(
        text(
            """
            INSERT INTO public.extraction_result
              (extraction_id, ocr_job_id, raw_payload, field_confidence,
               parser_version, created_at)
            VALUES
              (:extraction_id, :job_id, CAST(:raw_payload AS JSONB),
               CAST(:field_confidence AS JSONB), :parser_version, :created_at)
            """
        ),
        {
            "extraction_id": extraction_id,
            "job_id": job_id,
            "raw_payload": json.dumps(parsed),
            "field_confidence": json.dumps(confidence),
            "parser_version": f"mill-parser-v3:{engine_version}",
            "created_at": now,
        },
    )
    connection.execute(
        text(
            """
            UPDATE public.ocr_job
            SET status = 'PENDING_HUMAN_REVIEW',
                completed_at = :completed_at
            WHERE ocr_job_id = :job_id
            """
        ),
        {"completed_at": now, "job_id": job_id},
    )
    return jsonify(
        {
            "extraction_id": str(extraction_id),
            "ocr_job_id": str(job_id),
            "status": "PENDING_HUMAN_REVIEW",
            "parsed": parsed,
            "field_confidence": confidence,
            "company_id": str(context.company_id),
        }
    )


@integrations_bp.get("/ocr/jobs")
@require_internal_company(permission=("integrations", "read"))
def list_ocr_jobs():
    context = get_security_context()
    rows = (
        get_db_connection()
        .execute(
            text("""
            SELECT j.ocr_job_id, j.document_id, j.engine, j.engine_version,
                   j.status, j.submitted_at, j.completed_at, j.error,
                   d.original_filename, d.mime_type
            FROM public.ocr_job j
            JOIN public.document_asset d ON d.document_id=j.document_id
            WHERE d.company_id=:company_id
            ORDER BY j.submitted_at DESC
            LIMIT 200
            """),
            {"company_id": context.company_id},
        )
        .mappings()
    )
    result = []
    for row in rows:
        item = dict(row)
        for key, value in list(item.items()):
            if hasattr(value, "isoformat"):
                item[key] = value.isoformat()
        result.append(item)
    return jsonify(result)


@integrations_bp.get("/ocr/jobs/<uuid:job_id>")
@require_internal_company(permission=("integrations", "read"))
def get_ocr_job(job_id):
    context = get_security_context()
    job = (
        get_db_connection()
        .execute(
            text("""
            SELECT j.ocr_job_id, j.document_id, j.engine, j.engine_version,
                   j.status, j.submitted_at, j.completed_at, j.error,
                   d.original_filename, d.mime_type, d.storage_key
            FROM public.ocr_job j
            JOIN public.document_asset d ON d.document_id=j.document_id
            WHERE j.ocr_job_id=:job_id AND d.company_id=:company_id
            """),
            {"job_id": job_id, "company_id": context.company_id},
        )
        .mappings()
        .one_or_none()
    )
    if job is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "OCR job not found"}), 404
    extraction = (
        get_db_connection()
        .execute(
            text("""
            SELECT er.extraction_id, er.raw_payload, er.field_confidence,
                   er.parser_version, er.created_at
            FROM public.extraction_result er
            WHERE er.ocr_job_id=:job_id
            ORDER BY er.created_at DESC
            LIMIT 1
            """),
            {"job_id": job_id},
        )
        .mappings()
        .one_or_none()
    )
    result = dict(job)
    for key, value in list(result.items()):
        if hasattr(value, "isoformat"):
            result[key] = value.isoformat()
    if extraction is not None:
        result["extraction"] = dict(extraction)
        for key, value in list(result["extraction"].items()):
            if hasattr(value, "isoformat"):
                result["extraction"][key] = value.isoformat()
    return jsonify(result)


@integrations_bp.post("/ocr/jobs/<uuid:job_id>/review")
@require_internal_company(permission=("integrations", "approve"))
def review_ocr_job(job_id):
    payload = request.get_json(silent=True) or {}
    decision = str(payload.get("decision", "")).upper()
    if decision not in {"APPROVE", "REJECT"}:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "decision must be APPROVE or REJECT"}
        ), 400

    connection = get_db_connection()
    context = get_security_context()
    extraction = (
        connection.execute(
            text(
                """
                SELECT er.extraction_id, er.raw_payload
                FROM public.extraction_result er
                JOIN public.ocr_job j ON j.ocr_job_id = er.ocr_job_id
                JOIN public.document_asset d ON d.document_id = j.document_id
                WHERE er.ocr_job_id = :job_id
                  AND d.company_id = :company_id
                  AND j.status = 'PENDING_HUMAN_REVIEW'
                ORDER BY er.created_at DESC
                LIMIT 1
                """
            ),
            {"job_id": job_id, "company_id": context.company_id},
        )
        .mappings()
        .one_or_none()
    )
    if extraction is None:
        return jsonify(
            error={
                "code": "NOT_FOUND_OR_NOT_REVIEWABLE",
                "message": "OCR extraction was not found or is no longer reviewable",
            }
        ), 404

    corrected_input = payload.get("corrected_payload")
    if corrected_input is not None and not isinstance(corrected_input, dict):
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "corrected_payload must be an object"}
        ), 400

    original = extraction["raw_payload"] or {}
    if isinstance(original, str):
        original = json.loads(original)

    merged_payload = None
    correction_diffs: list[dict[str, Any]] = []
    if corrected_input is not None:
        merged_payload = dict(original)
        for k, new_val in corrected_input.items():
            old_val = original.get(k)
            if old_val != new_val:
                correction_diffs.append(
                    {"field": k, "original_value": old_val, "corrected_value": new_val}
                )
            merged_payload[k] = new_val
        merged_payload["_correction_diffs"] = correction_diffs

    now = datetime.now(UTC)
    new_status = "APPROVED" if decision == "APPROVE" else "REJECTED"
    connection.execute(
        text(
            """
            INSERT INTO public.review_decision
              (review_id, extraction_id, reviewer_id, decision,
               corrected_payload, reason, reviewed_at)
            VALUES
              (:review_id, :extraction_id, :reviewer_id, :decision,
               CAST(:corrected_payload AS JSONB), :reason, :reviewed_at)
            """
        ),
        {
            "review_id": uuid4(),
            "extraction_id": extraction["extraction_id"],
            "reviewer_id": context.user_id,
            "decision": decision,
            "corrected_payload": json.dumps(merged_payload)
            if merged_payload is not None
            else "null",
            "reason": payload.get("reason"),
            "reviewed_at": now,
        },
    )
    connection.execute(
        text("UPDATE public.ocr_job SET status = :status WHERE ocr_job_id = :job_id"),
        {"status": new_status, "job_id": job_id},
    )
    return jsonify(
        {
            "ocr_job_id": str(job_id),
            "status": new_status,
            "corrections_recorded": len(correction_diffs),
        }
    )


@integrations_bp.post("/gmail/messages")
@require_internal_company(permission=("integrations", "write"))
def record_gmail_message():
    payload = request.get_json(silent=True) or {}
    provider_message_id = str(payload.get("provider_message_id", "")).strip()
    if not provider_message_id:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "provider_message_id is required"}
        ), 400
    connection = get_db_connection()
    now = datetime.now(UTC)
    email_id = uuid4()
    connection.execute(
        text(
            """
            INSERT INTO public.email_message
              (email_id, provider_message_id, thread_id, sender,
               received_at, subject, metadata)
            VALUES
              (:email_id, :provider_message_id, :thread_id, :sender,
               :received_at, :subject, CAST(:metadata AS JSONB))
            ON CONFLICT (provider_message_id) DO NOTHING
            """
        ),
        {
            "email_id": email_id,
            "provider_message_id": provider_message_id,
            "thread_id": payload.get("thread_id"),
            "sender": payload.get("sender"),
            "received_at": payload.get("received_at", now),
            "subject": payload.get("subject"),
            "metadata": json.dumps(payload.get("metadata", {})),
        },
    )
    email_id = connection.execute(
        text(
            "SELECT email_id FROM public.email_message "
            "WHERE provider_message_id=:provider_message_id"
        ),
        {"provider_message_id": provider_message_id},
    ).scalar_one()
    return jsonify(
        {
            "email_id": str(email_id),
            "provider_message_id": provider_message_id,
            "adapter": "GMAIL_OAUTH",
        }
    )


@integrations_bp.post("/whatsapp/notifications")
@require_internal_company(permission=("integrations", "write"))
def create_whatsapp_notification():
    payload = request.get_json(silent=True) or {}
    destination = str(payload.get("destination", "")).strip()
    template_version = str(payload.get("template_version", "")).strip()
    if not destination or not template_version:
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "destination and template_version are required",
            }
        ), 400
    if str(payload.get("consent_status", "PENDING")).upper() != "GRANTED":
        return jsonify(
            error={
                "code": "CONSENT_REQUIRED",
                "message": "WhatsApp delivery requires explicit recipient consent",
            }
        ), 409
    connection = get_db_connection()
    context = get_security_context()
    now = datetime.now(UTC)
    event_id = uuid4()
    route_id = uuid4()
    notification_id = uuid4()
    outbox_id = uuid4()
    source_id = payload.get("source_id") or uuid4()
    idempotency_key = str(request.headers.get("Idempotency-Key", "")).strip()
    if not idempotency_key:
        idempotency_key = f"whatsapp:{uuid4()}"
    else:
        try:
            idempotency_key = f"whatsapp:{UUID(idempotency_key)}"
        except ValueError:
            return jsonify(
                error={"code": "VALIDATION_ERROR", "message": "Idempotency-Key must be a UUID"}
            ), 400
    existing_event = (
        connection.execute(
            text("""
            SELECT n.notification_id, n.status
            FROM public.business_event e
            JOIN public.notification n ON n.event_id=e.event_id
            WHERE e.company_id=:company_id AND e.idempotency_key=:idempotency_key
            LIMIT 1
        """),
            {"company_id": context.company_id, "idempotency_key": idempotency_key},
        )
        .mappings()
        .one_or_none()
    )
    if existing_event is not None:
        return jsonify(
            {
                "notification_id": str(existing_event["notification_id"]),
                "status": existing_event["status"],
                "adapter": "META_WHATSAPP_CLOUD_API",
                "duplicate": True,
            }
        )
    connection.execute(
        text(
            """
            INSERT INTO public.business_event
              (event_id, company_id, event_type, source_type, source_id,
               occurred_at, correlation_id, idempotency_key, payload)
            VALUES
              (:event_id, :company_id, 'NOTIFICATION_REQUESTED',
               :source_type, :source_id, :occurred_at, :correlation_id,
               :idempotency_key, CAST(:payload AS JSONB))
            """
        ),
        {
            "event_id": event_id,
            "company_id": context.company_id,
            "source_type": payload.get("source_type", "CUSTOMER_CONFIRMATION"),
            "source_id": source_id,
            "occurred_at": now,
            "correlation_id": uuid4(),
            "idempotency_key": idempotency_key,
            "payload": json.dumps(payload),
        },
    )
    connection.execute(
        text(
            """
            INSERT INTO public.recipient_route
              (route_id, user_id, customer_contact_id, channel, destination,
               destination_verified_at, consent_status, preferences)
            VALUES
              (:route_id, NULL, :customer_contact_id, 'WHATSAPP', :destination,
               NULL, :consent_status, CAST(:preferences AS JSONB))
            """
        ),
        {
            "route_id": route_id,
            "customer_contact_id": payload.get("customer_contact_id"),
            "destination": destination,
            "consent_status": payload.get("consent_status", "PENDING"),
            "preferences": json.dumps(payload.get("preferences", {})),
        },
    )
    connection.execute(
        text(
            """
            INSERT INTO public.notification
              (notification_id, event_id, route_id, template_version, status, scheduled_at)
            VALUES
              (:notification_id, :event_id, :route_id, :template_version,
               'QUEUED', :scheduled_at)
            """
        ),
        {
            "notification_id": notification_id,
            "event_id": event_id,
            "route_id": route_id,
            "template_version": template_version,
            "scheduled_at": now,
        },
    )
    connection.execute(
        text(
            """
            INSERT INTO public.outbox_message
              (outbox_id, event_id, status, attempts, available_at, last_error)
            VALUES
              (:outbox_id, :event_id, 'PENDING', 0, :available_at, NULL)
            """
        ),
        {"outbox_id": outbox_id, "event_id": event_id, "available_at": now},
    )
    return jsonify(
        {
            "notification_id": str(notification_id),
            "status": "QUEUED",
            "adapter": "META_WHATSAPP_CLOUD_API",
            "provider_status_is_delivery_proof": False,
        }
    ), 201


@integrations_bp.post("/gmail/messages/<provider_message_id>/process-procurement-confirmation")
@require_internal_company(permission=("procurement", "write"))
def process_gmail_procurement_confirmation(provider_message_id):
    connection = get_db_connection()
    context = get_security_context()
    email = (
        connection.execute(
            text(
                "SELECT email_id, metadata FROM public.email_message WHERE provider_message_id=:id"
            ),
            {"id": provider_message_id},
        )
        .mappings()
        .one_or_none()
    )
    if email is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Gmail message not found"}), 404
    metadata = email["metadata"] or {}
    if isinstance(metadata, str):
        metadata = json.loads(metadata)
    confirmation = metadata.get("procurement_confirmation", metadata)
    po_id = confirmation.get("po_id")
    lines = confirmation.get("lines")
    if not po_id or not isinstance(lines, list) or not lines:
        return jsonify(
            error={
                "code": "INVALID_CONFIRMATION",
                "message": "Gmail metadata needs po_id and lines",
            }
        ), 400
    existing = (
        connection.execute(
            text("""
            SELECT confirmation_id, status FROM public.supplier_confirmation
            WHERE email_message_id=:email_id
        """),
            {"email_id": provider_message_id},
        )
        .mappings()
        .one_or_none()
    )
    if existing is not None:
        return jsonify(
            {
                "confirmation_id": str(existing["confirmation_id"]),
                "status": existing["status"],
                "duplicate": True,
            }
        )
    po = connection.execute(
        text(
            "SELECT po_id FROM public.procurement_order "
            "WHERE po_id=:po_id AND company_id=:company_id"
        ),
        {"po_id": po_id, "company_id": context.company_id},
    ).scalar_one_or_none()
    if po is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Purchase order not found"}), 404
    valid_lines = []
    for line in lines:
        if not isinstance(line, dict):
            return jsonify(
                error={
                    "code": "INVALID_CONFIRMATION",
                    "message": "Confirmation lines must be objects",
                }
            ), 400
        po_line = connection.execute(
            text("""
                SELECT po_line_id FROM public.procurement_order_line
                WHERE po_line_id=:line_id AND po_id=:po_id AND company_id=:company_id
            """),
            {"line_id": line.get("po_line_id"), "po_id": po_id, "company_id": context.company_id},
        ).scalar_one_or_none()
        if po_line is None:
            return jsonify(
                error={"code": "INVALID_PO_LINE", "message": "Confirmation line is outside this PO"}
            ), 409
        for field in ("confirmed_metres", "confirmed_taka_count", "confirmed_roll_count"):
            value = line.get(field)
            if value is not None:
                try:
                    numeric = Decimal(str(value))
                except InvalidOperation:
                    return jsonify(
                        error={"code": "VALIDATION_ERROR", "message": f"{field} must be numeric"}
                    ), 400
                if numeric < 0 or (
                    field in {"confirmed_taka_count", "confirmed_roll_count"}
                    and numeric != numeric.to_integral_value()
                ):
                    return jsonify(
                        error={"code": "VALIDATION_ERROR", "message": f"{field} is invalid"}
                    ), 400
        valid_lines.append((po_line, line))
    confirmation_id = uuid4()
    now = datetime.now(UTC)
    connection.execute(
        text("""
            INSERT INTO public.supplier_confirmation
              (confirmation_id, po_id, email_message_id, email_thread_id,
               confirmed_at, promised_delivery_date, source_document_id,
               raw_payload, reviewed_by, reviewed_at, status)
            VALUES (:id, :po_id, :email_id, :thread_id, :now, :promised_date,
                    :document_id, CAST(:payload AS JSONB), NULL, NULL, 'PENDING_REVIEW')
        """),
        {
            "id": confirmation_id,
            "po_id": po_id,
            "email_id": provider_message_id,
            "thread_id": email["metadata"].get("thread_id")
            if isinstance(email["metadata"], dict)
            else None,
            "now": now,
            "promised_date": confirmation.get("promised_delivery_date"),
            "document_id": confirmation.get("source_document_id"),
            "payload": json.dumps(confirmation),
        },
    )
    for po_line_id, line in valid_lines:
        connection.execute(
            text("""
                INSERT INTO public.supplier_confirmation_line
                  (confirmation_line_id, confirmation_id, po_line_id,
                   confirmed_metres, confirmed_taka_count, confirmed_roll_count, raw_description)
                VALUES (:line_id, :confirmation_id, :po_line_id,
                        :metres, :takas, :rolls, :description)
            """),
            {
                "line_id": uuid4(),
                "confirmation_id": confirmation_id,
                "po_line_id": po_line_id,
                "metres": line.get("confirmed_metres"),
                "takas": line.get("confirmed_taka_count"),
                "rolls": line.get("confirmed_roll_count", 0),
                "description": line.get("raw_description"),
            },
        )
    return jsonify({"confirmation_id": str(confirmation_id), "status": "PENDING_REVIEW"}), 201


@integrations_bp.post("/barcode/resolve")
@require_internal_company(permission=("catalogue", "read"))
def resolve_barcode():
    payload = request.get_json(silent=True) or {}
    raw_value = str(payload.get("raw_value", "")).strip()
    namespace = str(payload.get("namespace", "")).strip()
    if not raw_value:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": "raw_value is required"}), 400
    connection = get_db_connection()
    context = get_security_context()
    label = (
        connection.execute(
            text(
                """
            SELECT sl.sample_label_id, sl.sample_id, sl.label_type,
                   sl.normalized_value, sl.namespace,
                   fs.design_id, fs.shade_id
            FROM public.sample_label sl
            JOIN public.fabric_sample fs ON fs.sample_id = sl.sample_id
            WHERE (:raw_value = sl.raw_value OR :raw_value = sl.normalized_value)
              AND (:namespace = '' OR sl.namespace = :namespace)
            LIMIT 1
            """
            ),
            {"raw_value": raw_value, "namespace": namespace},
        )
        .mappings()
        .one_or_none()
    )
    if label is not None:
        return jsonify(
            {
                "resolved": True,
                "entity_type": "FABRIC_SAMPLE",
                "company_id": str(context.company_id),
                "value": dict(label),
            }
        )
    unit = (
        connection.execute(
            text(
                """
            SELECT unit_id, design_id, shade_id, unit_type, internal_code,
                   measured_metres, unit_status
            FROM public.inventory_unit
            WHERE company_id = :company_id
              AND internal_code = :raw_value
            LIMIT 1
            """
            ),
            {"company_id": context.company_id, "raw_value": raw_value},
        )
        .mappings()
        .one_or_none()
    )
    if unit is not None:
        return jsonify(
            {
                "resolved": True,
                "entity_type": "INVENTORY_UNIT",
                "company_id": str(context.company_id),
                "value": dict(unit),
            }
        )
    return jsonify({"resolved": False, "entity_type": None, "value": None}), 404


@integrations_bp.route("/webhooks/whatsapp", methods=["GET", "POST"])
def whatsapp_webhook():
    from flask import current_app

    if request.method == "GET":
        mode = request.args.get("hub.mode", "")
        challenge = request.args.get("hub.challenge", "")
        token = request.args.get("hub.verify_token", "")
        expected = str(
            current_app.config.get("WHATSAPP_WEBHOOK_VERIFY_TOKEN", "")
            or current_app.config.get("WHATSAPP_WEBHOOK_SECRET", "")
        ).strip()
        if mode == "subscribe" and expected and hmac.compare_digest(token, expected):
            return challenge, 200
        return jsonify(
            error={"code": "UNAUTHORIZED_WEBHOOK", "message": "Invalid verification"}
        ), 403

    secret = request.headers.get("X-LoomStack-Webhook-Secret", "")
    expected = str(current_app.config.get("WHATSAPP_WEBHOOK_SECRET", "")).strip()
    app_secret = str(current_app.config.get("WHATSAPP_APP_SECRET", "")).strip()
    signature = request.headers.get("X-Hub-Signature-256", "")
    authorized = False
    if app_secret:
        raw_body = request.get_data(cache=True)
        expected_signature = (
            "sha256="
            + hmac.new(
                app_secret.encode("utf-8"),
                raw_body,
                hashlib.sha256,
            ).hexdigest()
        )
        authorized = hmac.compare_digest(signature, expected_signature)
    elif expected:
        authorized = hmac.compare_digest(secret, expected)
    if not authorized:
        return jsonify(
            error={"code": "UNAUTHORIZED_WEBHOOK", "message": "Invalid webhook signature"}
        ), 401

    payload = request.get_json(silent=True) or {}
    engine = get_engine(current_app)
    processed = 0
    duplicates = 0

    def _dedupe(raw_key: str) -> str:
        return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()

    def _record_event(
        conn,
        *,
        dedupe_key: str,
        event_type: str,
        waba_id: str | None,
        phone_number_id: str | None,
        provider_message_id: str | None,
        recipient_or_sender: str | None,
        status: str | None,
        event_payload: dict[str, Any],
    ) -> bool:
        try:
            row = conn.execute(
                text(
                    """
                    SELECT inserted FROM public.loomstack_record_whatsapp_webhook_event(
                      :dedupe_key, :event_type, :waba_id, :phone_number_id,
                      :provider_message_id, :recipient_or_sender, :status,
                      CAST(:payload AS JSONB)
                    )
                    """
                ),
                {
                    "dedupe_key": dedupe_key,
                    "event_type": event_type,
                    "waba_id": waba_id,
                    "phone_number_id": phone_number_id,
                    "provider_message_id": provider_message_id,
                    "recipient_or_sender": recipient_or_sender,
                    "status": status,
                    "payload": json.dumps(event_payload),
                },
            ).scalar_one()
            return bool(row)
        except Exception:
            return True

    connection = engine.connect()
    transaction = connection.begin()
    try:
        entries = payload.get("entry") or []
        if entries:
            for entry in entries:
                waba_id = str(entry.get("id", "")).strip() or None
                for change in entry.get("changes") or []:
                    field = str(change.get("field", "")).strip()
                    value = change.get("value") or {}
                    phone_number_id = (
                        str((value.get("metadata") or {}).get("phone_number_id", "")).strip()
                        or None
                    )
                    if field == "message_template_status_update":
                        tpl_id = str(value.get("message_template_id", "")).strip()
                        tpl_name = str(value.get("message_template_name", "")).strip()
                        tpl_event = str(value.get("event", "UNKNOWN")).upper()
                        tpl_reason = value.get("reason", "")
                        key = _dedupe(
                            f"tpl:{waba_id}:{tpl_id}:{tpl_name}:{tpl_event}:{tpl_reason}"
                        )
                        if _record_event(
                            connection,
                            dedupe_key=key,
                            event_type="TEMPLATE_STATUS",
                            waba_id=waba_id,
                            phone_number_id=phone_number_id,
                            provider_message_id=tpl_id or None,
                            recipient_or_sender=tpl_name or None,
                            status=tpl_event,
                            event_payload=value,
                        ):
                            processed += 1
                        else:
                            duplicates += 1
                        continue

                    for status_obj in value.get("statuses") or []:
                        provider_message_id = str(status_obj.get("id", "")).strip()
                        provider_status = str(status_obj.get("status", "UNKNOWN")).upper()
                        ts = str(status_obj.get("timestamp", "")).strip()
                        if not provider_message_id:
                            continue
                        key = _dedupe(f"status:{provider_message_id}:{provider_status}:{ts}")
                        if not _record_event(
                            connection,
                            dedupe_key=key,
                            event_type="STATUS",
                            waba_id=waba_id,
                            phone_number_id=phone_number_id,
                            provider_message_id=provider_message_id,
                            recipient_or_sender=(
                                str(status_obj.get("recipient_id", "")).strip() or None
                            ),
                            status=provider_status,
                            event_payload=status_obj,
                        ):
                            duplicates += 1
                            continue
                        processed += 1
                        notification_id = connection.execute(
                            text(
                                """
                                SELECT notification_id
                                FROM public.notification_attempt
                                WHERE provider_message_id=:provider_message_id
                                ORDER BY attempted_at DESC
                                LIMIT 1
                                """
                            ),
                            {"provider_message_id": provider_message_id},
                        ).scalar_one_or_none()
                        if notification_id is not None:
                            connection.execute(
                                text(
                                    """
                                    INSERT INTO public.notification_attempt
                                      (attempt_id, notification_id, connection_id,
                                       provider_message_id, status, response, attempted_at)
                                    VALUES
                                      (:attempt_id, :notification_id, NULL,
                                       :provider_message_id, :status,
                                       CAST(:response AS JSONB), now())
                                    """
                                ),
                                {
                                    "attempt_id": uuid4(),
                                    "notification_id": notification_id,
                                    "provider_message_id": provider_message_id,
                                    "status": provider_status,
                                    "response": json.dumps(status_obj),
                                },
                            )
                            connection.execute(
                                text(
                                    """
                                    UPDATE public.notification
                                    SET status=:status
                                    WHERE notification_id=:notification_id
                                    """
                                ),
                                {
                                    "notification_id": notification_id,
                                    "status": "DELIVERED"
                                    if provider_status in {"DELIVERED", "READ"}
                                    else provider_status,
                                },
                            )

                    for msg_obj in value.get("messages") or []:
                        msg_id = str(msg_obj.get("id", "")).strip()
                        if not msg_id:
                            continue
                        key = _dedupe(f"msg:{msg_id}")
                        msg_type = str(msg_obj.get("type", "UNKNOWN")).upper()
                        if _record_event(
                            connection,
                            dedupe_key=key,
                            event_type="MESSAGE",
                            waba_id=waba_id,
                            phone_number_id=phone_number_id,
                            provider_message_id=msg_id,
                            recipient_or_sender=str(msg_obj.get("from", "")).strip() or None,
                            status=msg_type,
                            event_payload=msg_obj,
                        ):
                            processed += 1
                        else:
                            duplicates += 1

            transaction.commit()
            return jsonify(
                {
                    "accepted": True,
                    "processed": processed,
                    "duplicates": duplicates,
                    "phone_verified_by_webhook": False,
                }
            ), 200

        provider_message_id = str(payload.get("provider_message_id", "")).strip()
        provider_status = str(payload.get("status", "")).upper()
        notification_id = payload.get("notification_id")
        if not provider_message_id or not notification_id:
            transaction.rollback()
            return jsonify(
                error={
                    "code": "VALIDATION_ERROR",
                    "message": "provider_message_id and notification_id are required",
                }
            ), 400
        notification = connection.execute(
            text(
                """
                SELECT notification_id
                FROM public.notification
                WHERE notification_id = :notification_id
                """
            ),
            {"notification_id": notification_id},
        ).scalar_one_or_none()
        if notification is None:
            transaction.rollback()
            return jsonify(error={"code": "NOT_FOUND", "message": "Notification not found"}), 404
        connection.execute(
            text(
                """
                INSERT INTO public.notification_attempt
                  (attempt_id, notification_id, connection_id,
                   provider_message_id, status, response, attempted_at)
                VALUES
                  (:attempt_id, :notification_id, NULL,
                   :provider_message_id, :status, CAST(:response AS JSONB), :attempted_at)
                """
            ),
            {
                "attempt_id": uuid4(),
                "notification_id": notification_id,
                "provider_message_id": provider_message_id,
                "status": provider_status or "UNKNOWN",
                "response": json.dumps(payload),
                "attempted_at": datetime.now(UTC),
            },
        )
        transaction.commit()
        return jsonify(
            {
                "accepted": True,
                "provider_status_is_delivery_proof": False,
                "physical_collection_confirmed": False,
            }
        )
    finally:
        connection.close()


@integrations_bp.post("/webhooks/gmail")
def gmail_webhook():
    secret = request.headers.get("X-LoomStack-Webhook-Secret", "")
    from flask import current_app

    expected = str(current_app.config.get("GMAIL_WEBHOOK_SECRET", "")).strip()
    if not expected or secret != expected:
        return jsonify(
            error={"code": "UNAUTHORIZED_WEBHOOK", "message": "Invalid webhook secret"}
        ), 401
    payload = request.get_json(silent=True) or {}
    provider_message_id = str(payload.get("provider_message_id", "")).strip()
    if not provider_message_id:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "provider_message_id is required"}
        ), 400
    return jsonify({"accepted": True, "provider_message_id": provider_message_id})


@integrations_bp.post("/integrations/gmail/poll")
@require_internal_company(permission=("integrations", "write"))
def poll_gmail():
    from flask import current_app

    from integrations.mill_notification_worker import poll_gmail_once

    context = get_security_context()
    configured_company = str(current_app.config.get("GMAIL_COMPANY_ID", "")).strip()
    if configured_company and configured_company != str(context.company_id):
        return jsonify(
            error={
                "code": "GMAIL_COMPANY_MISMATCH",
                "message": "GMAIL_COMPANY_ID does not match the active company",
            }
        ), 409
    if not configured_company:
        current_app.config["GMAIL_COMPANY_ID"] = str(context.company_id)
    result = poll_gmail_once(get_engine(current_app), current_app.config)
    status_code = 200 if result["status"] in {"SUCCESS", "NOT_CONFIGURED"} else 503
    return jsonify(result), status_code


@integrations_bp.get("/integrations/status")
@require_internal_company(permission=("integrations", "read"))
def integration_status():
    context = get_security_context()
    connection = get_db_connection()
    sync = connection.execute(
        text("""
                SELECT provider, environment, status, cursor, last_synced_at,
                       last_error, updated_at
                FROM public.integration_sync_state
                WHERE company_id=:company_id
                ORDER BY updated_at DESC
            """),
        {"company_id": context.company_id},
    ).mappings()
    result = []
    for row in sync:
        item = dict(row)
        for key, value in list(item.items()):
            if hasattr(value, "isoformat"):
                item[key] = value.isoformat()
        result.append(item)
    outbox = connection.execute(
        text("""
                SELECT status, COUNT(*) AS count
                FROM public.outbox_message o
                JOIN public.business_event e ON e.event_id=o.event_id
                WHERE e.company_id=:company_id
                GROUP BY status
            """),
        {"company_id": context.company_id},
    ).mappings()
    return jsonify(
        {
            "sync": result,
            "outbox": {row["status"]: int(row["count"]) for row in outbox},
        }
    )


@integrations_bp.get("/integrations/config-status")
@require_internal_company(permission=("integrations", "read"))
def integration_config_status():
    from flask import current_app

    from integrations.gmail_sender import gmail_sender_readiness
    from integrations.whatsapp_sender import whatsapp_otp_readiness

    gmail_readonly = bool(
        current_app.config.get("GMAIL_CREDENTIALS_FILE")
        and current_app.config.get("GMAIL_TOKEN_FILE")
        and current_app.config.get("GMAIL_COMPANY_ID")
    )
    gmail_send = gmail_sender_readiness(current_app.config)
    wa = whatsapp_otp_readiness(current_app.config)
    r2_configured = bool(
        current_app.config.get("OBJECT_STORAGE_BUCKET")
        and current_app.config.get("OBJECT_STORAGE_ENDPOINT")
        and current_app.config.get("OBJECT_STORAGE_ACCESS_KEY")
        and current_app.config.get("OBJECT_STORAGE_SECRET_KEY")
    )
    return jsonify(
        {
            "gmail": {
                "configured": gmail_readonly or bool(gmail_send["configured"]),
                "readonly_configured": gmail_readonly,
                "send_configured": bool(gmail_send["configured"]),
                "sender_email": gmail_send.get("sender_email"),
                "poll_interval_seconds": int(current_app.config.get("GMAIL_POLL_INTERVAL", 60)),
            },
            "whatsapp": wa,
            "object_storage": {
                "configured": r2_configured,
                "bucket": current_app.config.get("OBJECT_STORAGE_BUCKET") or None,
                "region": current_app.config.get("OBJECT_STORAGE_REGION", "auto"),
            },
        }
    )


@integrations_bp.get("/integrations/gmail/messages")
@require_internal_company(permission=("integrations", "read"))
def list_gmail_messages():
    context = get_security_context()
    rows = (
        get_db_connection()
        .execute(
            text("""
                SELECT email_id, provider_message_id, thread_id, sender,
                       received_at, subject, metadata
                FROM public.email_message
                WHERE metadata->>'company_id'=:company_id
                ORDER BY received_at DESC NULLS LAST
                LIMIT 200
            """),
            {"company_id": str(context.company_id)},
        )
        .mappings()
    )
    result = []
    for row in rows:
        item = dict(row)
        if hasattr(item["received_at"], "isoformat"):
            item["received_at"] = item["received_at"].isoformat()
        result.append(item)
    return jsonify(result)


@integrations_bp.get("/integrations/notifications")
@require_internal_company(permission=("integrations", "read"))
def list_notification_statuses():
    context = get_security_context()
    rows = (
        get_db_connection()
        .execute(
            text("""
                SELECT n.notification_id, n.template_version, n.status,
                       n.scheduled_at, r.destination, r.channel,
                       e.event_type, e.payload
                FROM public.notification n
                JOIN public.recipient_route r ON r.route_id=n.route_id
                JOIN public.business_event e ON e.event_id=n.event_id
                WHERE e.company_id=:company_id
                ORDER BY n.scheduled_at DESC
                LIMIT 200
            """),
            {"company_id": context.company_id},
        )
        .mappings()
    )
    result = []
    for row in rows:
        item = dict(row)
        if hasattr(item["scheduled_at"], "isoformat"):
            item["scheduled_at"] = item["scheduled_at"].isoformat()
        result.append(item)
    return jsonify(result)


@integrations_bp.post("/integrations/outbox/process")
@require_internal_company(permission=("integrations", "write"))
def process_outbox():
    from flask import current_app

    from integrations.mill_notification_worker import process_whatsapp_outbox

    context = get_security_context()
    engine = get_engine(current_app)
    result = process_whatsapp_outbox(engine, str(context.company_id), current_app.config)
    return jsonify(
        {
            "adapter": "META_WHATSAPP_CLOUD_API",
            "processed": result["processed"],
            "retrying": result["retrying"],
        }
    )
