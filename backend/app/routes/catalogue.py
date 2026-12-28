import json
import re
from decimal import Decimal, InvalidOperation
from uuid import uuid4

from flask import Blueprint, current_app, jsonify, request
from sqlalchemy import text

from app.extensions import get_engine
from app.security.idempotency import claim_business_event
from app.security.rate_limit import check_rate_limit
from app.security.tenant_context import (
    get_db_connection,
    get_security_context,
    require_customer_portal,
    require_internal_company,
)

public_catalogue_bp = Blueprint("catalogue", __name__)
catalogue_bp = Blueprint("catalogue_admin", __name__)

_FORBIDDEN_PUBLIC_SPEC_KEYS = {
    "cost",
    "cost_price",
    "unit_cost",
    "purchase_rate",
    "purchase_price",
    "supplier_cost",
    "landing_cost",
    "margin",
    "profit",
    "profit_margin",
    "internal_notes",
    "internal_note",
}


def _sanitize_public_specifications(raw_specs) -> dict:
    if not isinstance(raw_specs, dict):
        return {}
    return {
        key: value
        for key, value in raw_specs.items()
        if str(key).strip().lower() not in _FORBIDDEN_PUBLIC_SPEC_KEYS
    }


def _public_connection(slug: str):
    from flask import current_app

    engine = current_app.extensions["loomstack_engine"]
    if engine is None:
        engine = get_engine(current_app)
    connection = engine.connect()
    transaction = connection.begin()
    connection.execute(text("SELECT set_config('loomstack.public_catalogue_read', 'true', true)"))
    settings = (
        connection.execute(
            text("""
                SELECT company_id, slug, business_name, contact_phone, contact_email,
                       display_prices, display_stock, display_availability,
                       allow_enquiries, allow_customer_accounts
                FROM public.catalogue_settings
                WHERE lower(slug)=lower(:slug)
            """),
            {"slug": slug},
        )
        .mappings()
        .one_or_none()
    )
    if settings is None:
        transaction.rollback()
        connection.close()
        return None, None, None
    connection.execute(
        text("SELECT set_config('loomstack.company_id', :company_id, true)"),
        {"company_id": str(settings["company_id"])},
    )
    return connection, transaction, settings


def _public_settings(connection, company_id):
    return (
        connection.execute(
            text("""
                SELECT company_id, slug, business_name, contact_phone, contact_email,
                       display_prices, display_stock, display_availability,
                       allow_enquiries, allow_customer_accounts
                FROM public.catalogue_settings
                WHERE company_id=:company_id
            """),
            {"company_id": company_id},
        )
        .mappings()
        .one_or_none()
    )


def _availability(connection, company_id, design_id, shade_id, *, public_mode: bool = False):
    if public_mode:
        row = (
            connection.execute(
                text(
                    "SELECT metres, takas, rolls "
                    "FROM public.catalogue_public_availability("
                    ":company_id, :design_id, :shade_id)"
                ),
                {
                    "company_id": company_id,
                    "design_id": design_id,
                    "shade_id": shade_id,
                },
            )
            .mappings()
            .one()
        )
        return {
            "metres": Decimal(str(row["metres"] or 0)),
            "takas": int(row["takas"] or 0),
            "rolls": int(row["rolls"] or 0),
        }
    rows = connection.execute(
        text("""
                SELECT unit_type, unit_status,
                       COALESCE(SUM(measured_metres), 0) AS metres,
                       COUNT(*) AS unit_count
                FROM public.inventory_unit
                WHERE company_id=:company_id
                  AND design_id=:design_id
                  AND (:shade_id IS NULL OR shade_id=:shade_id)
                  AND unit_status='AVAILABLE'
                GROUP BY unit_type, unit_status
            """),
        {
            "company_id": company_id,
            "design_id": design_id,
            "shade_id": shade_id,
        },
    ).mappings()
    result = {"metres": Decimal("0"), "takas": 0, "rolls": 0}
    for row in rows:
        result["metres"] += Decimal(str(row["metres"] or 0))
        if row["unit_type"] == "TAKA":
            result["takas"] += int(row["unit_count"])
        elif row["unit_type"] == "ROLL":
            result["rolls"] += int(row["unit_count"])
    return result


@public_catalogue_bp.get("/public/catalogue/<slug>")
def public_home(slug):
    connection, transaction, settings = _public_connection(slug)
    if connection is None:
        return jsonify(error={"code": "CATALOGUE_NOT_FOUND", "message": "Catalogue not found"}), 404
    try:
        products = connection.execute(
            text("""
                    SELECT catalogue_product_id, design_id, shade_id, description,
                           specifications, search_tags, featured, display_price,
                           display_stock, wholesale_price, published_snapshot,
                           published_at
                    FROM public.catalogue_product
                    WHERE company_id=:company_id
                      AND status='PUBLISHED'
                    ORDER BY featured DESC, published_at DESC
                    LIMIT 12
                """),
            {"company_id": settings["company_id"]},
        ).mappings()
        items = []
        for product in products:
            availability = _availability(
                connection,
                settings["company_id"],
                product["design_id"],
                product["shade_id"],
                public_mode=True,
            )
            snapshot = product["published_snapshot"] or {}
            items.append(
                {
                    "catalogue_product_id": str(product["catalogue_product_id"]),
                    "design_id": str(product["design_id"]),
                    "shade_id": str(product["shade_id"]) if product["shade_id"] else None,
                    "description": product["description"],
                    "featured": product["featured"],
                    "snapshot": snapshot,
                    "availability": (
                        {
                            "metres": str(availability["metres"]),
                            "takas": availability["takas"],
                            "rolls": availability["rolls"],
                        }
                        if settings["display_availability"]
                        else None
                    ),
                    "price": (
                        str(product["wholesale_price"])
                        if settings["display_prices"] and product["display_price"]
                        else None
                    ),
                }
            )
        result = {
            "business": {
                "slug": settings["slug"],
                "name": settings["business_name"],
                "phone": settings["contact_phone"],
                "email": settings["contact_email"],
            },
            "settings": {
                "display_prices": settings["display_prices"],
                "display_stock": settings["display_stock"],
                "display_availability": settings["display_availability"],
                "allow_enquiries": settings["allow_enquiries"],
                "allow_customer_accounts": settings["allow_customer_accounts"],
            },
            "featured": [item for item in items if item["featured"]][:6],
            "newly_added": items[:12],
        }
        transaction.commit()
        return jsonify(result)
    finally:
        connection.close()


@public_catalogue_bp.get("/public/catalogue/<slug>/products")
def public_products(slug):
    connection, transaction, settings = _public_connection(slug)
    if connection is None:
        return jsonify(error={"code": "CATALOGUE_NOT_FOUND", "message": "Catalogue not found"}), 404
    try:
        page = max(1, int(request.args.get("page", "1")))
        limit = min(100, max(1, int(request.args.get("limit", "24"))))
        search = str(request.args.get("search", "")).strip().lower()
        mill = str(request.args.get("mill", "")).strip().lower()
        grade = str(request.args.get("grade", "")).strip().lower()
        available_only = str(request.args.get("available", "true")).lower() == "true"
        rows = connection.execute(
            text("""
                    SELECT catalogue_product_id, design_id, shade_id, description,
                           specifications, search_tags, featured, display_price,
                           display_stock, wholesale_price, published_snapshot, published_at
                    FROM public.catalogue_product
                    WHERE company_id=:company_id AND status='PUBLISHED'
                    ORDER BY featured DESC, published_at DESC
                """),
            {"company_id": settings["company_id"]},
        ).mappings()
        matched_items = []
        for row in rows:
            availability = _availability(
                connection,
                settings["company_id"],
                row["design_id"],
                row["shade_id"],
                public_mode=True,
            )
            is_available = sum(availability.values()) > 0
            snapshot = row["published_snapshot"] or {}
            haystack = " ".join(
                [
                    str(snapshot),
                    " ".join(row["search_tags"] or []),
                    str(row["description"] or ""),
                ]
            ).lower()
            if search and search not in haystack:
                continue
            if mill and mill not in str(snapshot.get("mill_name", "")).lower():
                continue
            if grade and grade not in str(snapshot.get("grade", "")).lower():
                continue
            if available_only and not is_available:
                continue
            matched_items.append(
                {
                    "catalogue_product_id": str(row["catalogue_product_id"]),
                    "design_id": str(row["design_id"]),
                    "shade_id": str(row["shade_id"]) if row["shade_id"] else None,
                    "description": row["description"],
                    "specifications": _sanitize_public_specifications(row["specifications"]),
                    "search_tags": row["search_tags"],
                    "featured": row["featured"],
                    "snapshot": snapshot,
                    "availability": (
                        {
                            "metres": str(availability["metres"]),
                            "takas": availability["takas"],
                            "rolls": availability["rolls"],
                        }
                        if settings["display_availability"]
                        else None
                    ),
                    "price": (
                        str(row["wholesale_price"])
                        if settings["display_prices"] and row["display_price"]
                        else None
                    ),
                }
            )
        start = (page - 1) * limit
        items = matched_items[start : start + limit]
        transaction.commit()
        return jsonify(
            {
                "page": page,
                "limit": limit,
                "total": len(matched_items),
                "items": items,
            }
        )
    except ValueError:
        transaction.rollback()
        return jsonify(error={"code": "INVALID_PAGINATION", "message": "Invalid pagination"}), 400
    finally:
        connection.close()


@public_catalogue_bp.get("/public/catalogue/<slug>/products/<uuid:product_id>")
def public_product(slug, product_id):
    connection, transaction, settings = _public_connection(slug)
    if connection is None:
        return jsonify(error={"code": "CATALOGUE_NOT_FOUND", "message": "Catalogue not found"}), 404
    try:
        row = (
            connection.execute(
                text("""
                    SELECT catalogue_product_id, design_id, shade_id, description,
                           specifications, search_tags, featured, display_price,
                           display_stock, wholesale_price, published_snapshot
                    FROM public.catalogue_product
                    WHERE company_id=:company_id
                      AND catalogue_product_id=:product_id
                      AND status='PUBLISHED'
                """),
                {"company_id": settings["company_id"], "product_id": product_id},
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            return jsonify(
                error={"code": "NOT_FOUND", "message": "Published product not found"}
            ), 404
        availability = _availability(
            connection,
            settings["company_id"],
            row["design_id"],
            row["shade_id"],
            public_mode=True,
        )
        images = connection.execute(
            text("""
                    SELECT image_id, document_id, sort_order, cover
                    FROM public.catalogue_product_image
                    WHERE company_id=:company_id
                      AND catalogue_product_id=:product_id
                      AND active=TRUE
                    ORDER BY cover DESC, sort_order, created_at
                """),
            {"company_id": settings["company_id"], "product_id": product_id},
        ).mappings()
        result = {
            "catalogue_product_id": str(row["catalogue_product_id"]),
            "design_id": str(row["design_id"]),
            "shade_id": str(row["shade_id"]) if row["shade_id"] else None,
            "description": row["description"],
            "specifications": _sanitize_public_specifications(row["specifications"]),
            "search_tags": row["search_tags"],
            "featured": row["featured"],
            "snapshot": row["published_snapshot"] or {},
            "images": [dict(image) for image in images],
            "availability": (
                {
                    "metres": str(availability["metres"]),
                    "takas": availability["takas"],
                    "rolls": availability["rolls"],
                }
                if settings["display_availability"]
                else None
            ),
            "price": (
                str(row["wholesale_price"])
                if settings["display_prices"] and row["display_price"]
                else None
            ),
        }
        transaction.commit()
        return jsonify(result)
    finally:
        connection.close()


@public_catalogue_bp.get("/public/catalogue/<slug>/categories")
def public_categories(slug):
    connection, transaction, settings = _public_connection(slug)
    if connection is None:
        return jsonify(error={"code": "CATALOGUE_NOT_FOUND", "message": "Catalogue not found"}), 404
    try:
        rows = connection.execute(
            text("""
                    SELECT category_id, name, sort_order
                    FROM public.catalogue_category
                    WHERE company_id=:company_id AND active=TRUE
                    ORDER BY sort_order, name
                """),
            {"company_id": settings["company_id"]},
        ).mappings()
        transaction.commit()
        return jsonify([dict(row) for row in rows])
    finally:
        connection.close()


@public_catalogue_bp.get("/public/catalogue/<slug>/settings")
def public_settings(slug):
    connection, transaction, settings = _public_connection(slug)
    if connection is None:
        return jsonify(error={"code": "CATALOGUE_NOT_FOUND", "message": "Catalogue not found"}), 404
    try:
        transaction.commit()
        return jsonify(
            {
                "slug": settings["slug"],
                "business_name": settings["business_name"],
                "contact_phone": settings["contact_phone"],
                "contact_email": settings["contact_email"],
                "display_prices": settings["display_prices"],
                "display_stock": settings["display_stock"],
                "display_availability": settings["display_availability"],
                "allow_enquiries": settings["allow_enquiries"],
                "allow_customer_accounts": settings["allow_customer_accounts"],
            }
        )
    finally:
        connection.close()


@public_catalogue_bp.get("/public/catalogue/<slug>/images/<uuid:image_id>")
def public_catalogue_image(slug, image_id):
    connection, transaction, settings = _public_connection(slug)
    if connection is None:
        return jsonify(error={"code": "CATALOGUE_NOT_FOUND", "message": "Catalogue not found"}), 404
    try:
        image = (
            connection.execute(
                text("""
                    SELECT i.document_id, d.storage_key
                    FROM public.catalogue_product_image i
                    JOIN public.document_asset d
                      ON d.document_id=i.document_id
                     AND d.company_id=i.company_id
                    WHERE i.company_id=:company_id
                      AND i.image_id=:image_id
                      AND i.active=TRUE
                """),
                {"company_id": settings["company_id"], "image_id": image_id},
            )
            .mappings()
            .one_or_none()
        )
        if image is None:
            transaction.rollback()
            return jsonify(error={"code": "NOT_FOUND", "message": "Catalogue image not found"}), 404
        from flask import current_app

        try:
            import boto3
        except ImportError:
            transaction.rollback()
            return jsonify(
                error={
                    "code": "STORAGE_UNAVAILABLE",
                    "message": "Object storage SDK is not installed",
                }
            ), 503
        bucket = current_app.config.get("OBJECT_STORAGE_BUCKET")
        if not bucket:
            transaction.rollback()
            return jsonify(
                error={"code": "STORAGE_UNAVAILABLE", "message": "Object storage is not configured"}
            ), 503
        store = boto3.client(
            "s3",
            endpoint_url=current_app.config.get("OBJECT_STORAGE_ENDPOINT") or None,
            region_name=current_app.config.get("OBJECT_STORAGE_REGION", "auto"),
            aws_access_key_id=current_app.config.get("OBJECT_STORAGE_ACCESS_KEY") or None,
            aws_secret_access_key=current_app.config.get("OBJECT_STORAGE_SECRET_KEY") or None,
        )
        url = store.generate_presigned_url(
            "get_object",
            Params={"Bucket": bucket, "Key": image["storage_key"]},
            ExpiresIn=current_app.config.get("OBJECT_STORAGE_PRESIGN_SECONDS", 900),
        )
        transaction.commit()
        return jsonify(
            {
                "url": url,
                "expires_in": current_app.config.get("OBJECT_STORAGE_PRESIGN_SECONDS", 900),
            }
        )
    finally:
        connection.close()


@public_catalogue_bp.post("/public/catalogue/<slug>/enquiries")
def public_submit_enquiry(slug):
    payload = request.get_json(silent=True) or {}
    required = (
        "business_name",
        "gstin",
        "office_location",
        "contact_name",
        "phone",
        "design_id",
        "quantity",
        "quantity_unit",
    )
    missing = [field for field in required if not str(payload.get(field, "")).strip()]
    if missing:
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": f"Missing required fields: {', '.join(missing)}",
            }
        ), 400
    gstin = str(payload["gstin"]).strip().upper()
    if not re.fullmatch(r"[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]", gstin):
        return jsonify(
            error={"code": "VALID_GSTIN_REQUIRED", "message": "A valid GSTIN is required"}
        ), 400
    unit = str(payload["quantity_unit"]).upper()
    if unit not in {"METRE", "TAKA", "ROLL"}:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": "Invalid quantity_unit"}), 400
    try:
        quantity = Decimal(str(payload["quantity"]))
        if not quantity.is_finite() or quantity <= 0:
            raise ValueError
    except (InvalidOperation, TypeError, ValueError):
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "quantity must be positive"}
        ), 400
    if unit in {"TAKA", "ROLL"} and quantity != quantity.to_integral_value():
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "Unit counts must be whole"}
        ), 400

    connection, transaction, settings = _public_connection(slug)
    if connection is None:
        return jsonify(error={"code": "CATALOGUE_NOT_FOUND", "message": "Catalogue not found"}), 404
    if not settings["allow_enquiries"]:
        transaction.rollback()
        connection.close()
        return jsonify(
            error={"code": "ENQUIRIES_DISABLED", "message": "Enquiries are disabled"}
        ), 409

    client_ip = request.headers.get("X-Forwarded-For", request.remote_addr or "unknown").split(",")[
        0
    ].strip()
    allowed = check_rate_limit(
        f"catalogue:enquiry:{slug}:{client_ip}",
        limit=20,
        window_seconds=600,
        redis_url=str(current_app.config.get("REDIS_URL", "")),
    )
    if not allowed:
        transaction.rollback()
        connection.close()
        return jsonify(error={"code": "RATE_LIMITED", "message": "Too many enquiries"}), 429

    idempotency = str(request.headers.get("Idempotency-Key", "")).strip()
    if not idempotency:
        transaction.rollback()
        connection.close()
        return jsonify(
            error={"code": "IDEMPOTENCY_KEY_REQUIRED", "message": "Idempotency-Key is required"}
        ), 400
    try:
        from uuid import UUID

        enquiry_id = UUID(idempotency)
    except ValueError:
        transaction.rollback()
        connection.close()
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "Idempotency-Key must be a UUID"}
        ), 400

    try:
        existing = (
            connection.execute(
                text("""
                    SELECT catalogue_enquiry_id, status
                    FROM public.catalogue_enquiry
                    WHERE catalogue_enquiry_id=:enquiry_id
                      AND company_id=:company_id
                """),
                {"enquiry_id": enquiry_id, "company_id": settings["company_id"]},
            )
            .mappings()
            .one_or_none()
        )
        if existing is not None:
            transaction.commit()
            return jsonify(
                {
                    "catalogue_enquiry_id": str(existing["catalogue_enquiry_id"]),
                    "status": existing["status"],
                    "duplicate": True,
                }
            ), 200

        design = connection.execute(
            text("""
                    SELECT design_id FROM public.fabric_design
                    WHERE design_id=:design_id AND status='ACTIVE'
                """),
            {"design_id": payload["design_id"]},
        ).scalar_one_or_none()
        if design is None:
            transaction.rollback()
            return jsonify(error={"code": "NOT_FOUND", "message": "Fabric design not found"}), 404
        catalogue_product_id = None
        if payload.get("catalogue_product_id"):
            catalogue_product_id = connection.execute(
                text("""
                        SELECT catalogue_product_id
                        FROM public.catalogue_product
                        WHERE catalogue_product_id=:product_id
                          AND company_id=:company_id
                          AND status='PUBLISHED'
                    """),
                {
                    "product_id": payload["catalogue_product_id"],
                    "company_id": settings["company_id"],
                },
            ).scalar_one_or_none()
            if catalogue_product_id is None:
                transaction.rollback()
                return jsonify(
                    error={"code": "NOT_FOUND", "message": "Published product not found"}
                ), 404

        connection.execute(
            text("""
                INSERT INTO public.catalogue_enquiry
                  (catalogue_enquiry_id, company_id, catalogue_product_id, design_id,
                   shade_id, business_name, gstin, office_location, contact_name,
                   phone, email, quantity, quantity_unit, message, status)
                VALUES
                  (:enquiry_id, :company_id, :catalogue_product_id, :design_id,
                   :shade_id, :business_name, :gstin, :office_location, :contact_name,
                   :phone, :email, :quantity, :quantity_unit, :message, 'NEW')
            """),
            {
                "enquiry_id": enquiry_id,
                "company_id": settings["company_id"],
                "catalogue_product_id": catalogue_product_id,
                "design_id": design,
                "shade_id": payload.get("shade_id"),
                "business_name": str(payload["business_name"]).strip(),
                "gstin": gstin,
                "office_location": str(payload["office_location"]).strip(),
                "contact_name": str(payload["contact_name"]).strip(),
                "phone": str(payload["phone"]).strip(),
                "email": str(payload.get("email", "")).strip() or None,
                "quantity": quantity,
                "quantity_unit": unit,
                "message": str(payload.get("message", "")).strip() or None,
            },
        )
        connection.execute(
            text("""
                INSERT INTO public.catalogue_enquiry_activity
                  (activity_id, catalogue_enquiry_id, company_id, activity_type, payload)
                VALUES
                  (:activity_id, :enquiry_id, :company_id, 'ENQUIRY_CREATED',
                   CAST(:payload AS JSONB))
            """),
            {
                "activity_id": uuid4(),
                "enquiry_id": enquiry_id,
                "company_id": settings["company_id"],
                "payload": json.dumps({"source": "PUBLIC_CATALOGUE"}),
            },
        )
        transaction.commit()
        return jsonify(
            {
                "catalogue_enquiry_id": str(enquiry_id),
                "status": "NEW",
                "duplicate": False,
            }
        ), 201
    finally:
        connection.close()


@catalogue_bp.patch("/catalogue/settings")
@require_internal_company(permission=("catalogue", "write"))
def patch_catalogue_settings():
    context = get_security_context()
    payload = request.get_json(silent=True) or {}
    connection = get_db_connection()
    connection.execute(
        text("""
            INSERT INTO public.catalogue_settings
              (company_id, slug, business_name, contact_phone, contact_email,
               display_prices, display_stock, display_availability,
               allow_enquiries, allow_customer_accounts, updated_at, updated_by)
            VALUES
              (:company_id, :slug, :business_name, :phone, :email,
               :display_prices, :display_stock, :display_availability,
               :allow_enquiries, :allow_customer_accounts, now(), :user_id)
            ON CONFLICT (company_id) DO UPDATE SET
              slug=EXCLUDED.slug,
              business_name=EXCLUDED.business_name,
              contact_phone=EXCLUDED.contact_phone,
              contact_email=EXCLUDED.contact_email,
              display_prices=EXCLUDED.display_prices,
              display_stock=EXCLUDED.display_stock,
              display_availability=EXCLUDED.display_availability,
              allow_enquiries=EXCLUDED.allow_enquiries,
              allow_customer_accounts=EXCLUDED.allow_customer_accounts,
              updated_at=now(),
              updated_by=EXCLUDED.updated_by
        """),
        {
            "company_id": context.company_id,
            "slug": str(payload.get("slug", "")).strip().lower(),
            "business_name": str(payload.get("business_name", "")).strip(),
            "phone": str(payload.get("contact_phone", "")).strip() or None,
            "email": str(payload.get("contact_email", "")).strip() or None,
            "display_prices": bool(payload.get("display_prices", False)),
            "display_stock": bool(payload.get("display_stock", True)),
            "display_availability": bool(payload.get("display_availability", True)),
            "allow_enquiries": bool(payload.get("allow_enquiries", True)),
            "allow_customer_accounts": bool(payload.get("allow_customer_accounts", True)),
            "user_id": context.user_id,
        },
    )
    return jsonify({"status": "UPDATED"})


@catalogue_bp.get("/catalogue/settings")
@require_internal_company(permission=("catalogue", "read"))
def get_catalogue_settings():
    context = get_security_context()
    row = (
        get_db_connection()
        .execute(
            text("""
                SELECT * FROM public.catalogue_settings
                WHERE company_id=:company_id
            """),
            {"company_id": context.company_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return jsonify(
            {
                "slug": "",
                "business_name": "",
                "display_prices": False,
                "display_stock": True,
                "display_availability": True,
                "allow_enquiries": True,
                "allow_customer_accounts": True,
            }
        )
    return jsonify(dict(row))


@catalogue_bp.post("/catalogue/products/publish")
@require_internal_company(permission=("catalogue", "write"))
def publish_catalogue_product():
    payload = request.get_json(silent=True) or {}
    design_id = payload.get("design_id")
    if not design_id:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": "design_id is required"}), 400
    context = get_security_context()
    connection = get_db_connection()
    canonical = (
        connection.execute(
            text("""
                SELECT d.design_id, d.design_number, d.design_name, d.status,
                       d.mill_id, m.mill_name, d.quality_id, q.quality_name, q.grade,
                       s.shade_id, s.shade_number, s.shade_name
                FROM public.fabric_design d
                JOIN public.mill m ON m.mill_id=d.mill_id
                JOIN public.fabric_quality q ON q.quality_id=d.quality_id
                LEFT JOIN public.fabric_shade s
                  ON s.shade_id=:shade_id AND s.design_id=d.design_id
                WHERE d.design_id=:design_id AND d.status='ACTIVE'
            """),
            {"design_id": design_id, "shade_id": payload.get("shade_id")},
        )
        .mappings()
        .one_or_none()
    )
    if canonical is None:
        return jsonify(
            error={"code": "NOT_FOUND", "message": "Active fabric design not found"}
        ), 404
    product_id = uuid4()
    snapshot = {
        "mill_name": canonical["mill_name"],
        "design_number": canonical["design_number"],
        "design_name": canonical["design_name"],
        "quality_name": canonical["quality_name"],
        "grade": canonical["grade"],
        "shade_number": canonical["shade_number"],
        "shade_name": canonical["shade_name"],
    }
    connection.execute(
        text("""
            INSERT INTO public.catalogue_product
              (catalogue_product_id, company_id, design_id, shade_id, category_id,
               status, published_snapshot, description, specifications, search_tags,
               featured, display_price, display_stock, wholesale_price, published_at)
            VALUES
              (:product_id, :company_id, :design_id, :shade_id, :category_id,
               'PUBLISHED', CAST(:snapshot AS JSONB), :description,
               CAST(:specifications AS JSONB), :search_tags,
               :featured, :display_price, :display_stock, :wholesale_price, now())
            ON CONFLICT (company_id, design_id, shade_id) DO UPDATE SET
              status='PUBLISHED',
              category_id=EXCLUDED.category_id,
              published_snapshot=EXCLUDED.published_snapshot,
              description=EXCLUDED.description,
              specifications=EXCLUDED.specifications,
              search_tags=EXCLUDED.search_tags,
              featured=EXCLUDED.featured,
              display_price=EXCLUDED.display_price,
              display_stock=EXCLUDED.display_stock,
              wholesale_price=EXCLUDED.wholesale_price,
              published_at=now(),
              updated_at=now(),
              archived_at=NULL
            RETURNING catalogue_product_id
        """),
        {
            "product_id": product_id,
            "company_id": context.company_id,
            "design_id": canonical["design_id"],
            "shade_id": canonical["shade_id"],
            "category_id": payload.get("category_id"),
            "snapshot": json.dumps(snapshot),
            "description": str(payload.get("description", "")).strip() or None,
            "specifications": json.dumps(payload.get("specifications", {})),
            "search_tags": list(
                dict.fromkeys(
                    str(tag).strip() for tag in payload.get("search_tags", []) if str(tag).strip()
                )
            ),
            "featured": bool(payload.get("featured", False)),
            "display_price": bool(payload.get("display_price", False)),
            "display_stock": bool(payload.get("display_stock", True)),
            "wholesale_price": payload.get("wholesale_price"),
            "archived_at": None,
        },
    )
    row = connection.execute(
        text("""
                SELECT catalogue_product_id FROM public.catalogue_product
                WHERE company_id=:company_id AND design_id=:design_id
                  AND (:shade_id IS NULL AND shade_id IS NULL OR shade_id=:shade_id)
            """),
        {
            "company_id": context.company_id,
            "design_id": canonical["design_id"],
            "shade_id": canonical["shade_id"],
        },
    ).scalar_one()
    return jsonify({"catalogue_product_id": str(row), "status": "PUBLISHED"}), 201


@catalogue_bp.patch("/catalogue/products/<uuid:product_id>")
@require_internal_company(permission=("catalogue", "write"))
def update_catalogue_product(product_id):
    payload = request.get_json(silent=True) or {}
    context = get_security_context()
    connection = get_db_connection()
    fields = []
    params = {"company_id": context.company_id, "product_id": product_id}
    for key, column in (
        ("description", "description"),
        ("specifications", "specifications"),
        ("search_tags", "search_tags"),
        ("featured", "featured"),
        ("display_price", "display_price"),
        ("display_stock", "display_stock"),
        ("wholesale_price", "wholesale_price"),
        ("category_id", "category_id"),
    ):
        if key in payload:
            if key == "specifications":
                fields.append("specifications=CAST(:specifications AS JSONB)")
                params[key] = json.dumps(payload[key])
            elif key == "search_tags":
                fields.append("search_tags=:search_tags")
                params[key] = [str(tag).strip() for tag in payload[key] if str(tag).strip()]
            else:
                fields.append(f"{column}=:{key}")
                params[key] = payload[key]
    if not fields:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "No supported fields supplied"}
        ), 400
    fields.append("updated_at=now()")
    changed = connection.execute(
        text(f"""
            UPDATE public.catalogue_product
            SET {", ".join(fields)}
            WHERE company_id=:company_id AND catalogue_product_id=:product_id
            RETURNING catalogue_product_id
        """),
        params,
    ).scalar_one_or_none()
    if changed is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Catalogue product not found"}), 404
    return jsonify({"catalogue_product_id": str(changed), "status": "UPDATED"})


@catalogue_bp.post("/catalogue/products/bulk-publish")
@require_internal_company(permission=("catalogue", "write"))
def bulk_publish_catalogue_products():
    payload = request.get_json(silent=True) or {}
    design_ids = payload.get("design_ids")
    if not isinstance(design_ids, list) or not design_ids:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": "design_ids is required"}), 400
    context = get_security_context()
    connection = get_db_connection()
    published = 0
    for design_id in design_ids:
        canonical = (
            connection.execute(
                text("""
                    SELECT d.design_id, d.design_number, d.design_name, d.status,
                           m.mill_name, q.quality_name, q.grade
                    FROM public.fabric_design d
                    JOIN public.mill m ON m.mill_id=d.mill_id
                    JOIN public.fabric_quality q ON q.quality_id=d.quality_id
                    WHERE d.design_id=:design_id AND d.status='ACTIVE'
                """),
                {"design_id": design_id},
            )
            .mappings()
            .one_or_none()
        )
        if canonical is None:
            continue
        snapshot = {
            "mill_name": canonical["mill_name"],
            "design_number": canonical["design_number"],
            "design_name": canonical["design_name"],
            "quality_name": canonical["quality_name"],
            "grade": canonical["grade"],
        }
        connection.execute(
            text("""
                INSERT INTO public.catalogue_product
                  (catalogue_product_id, company_id, design_id, status,
                   published_snapshot, published_at)
                VALUES
                  (:product_id, :company_id, :design_id, 'PUBLISHED',
                   CAST(:snapshot AS JSONB), now())
                ON CONFLICT (company_id, design_id, shade_id) DO UPDATE SET
                  status='PUBLISHED', published_snapshot=EXCLUDED.published_snapshot,
                  published_at=now(), updated_at=now(), archived_at=NULL
            """),
            {
                "product_id": uuid4(),
                "company_id": context.company_id,
                "design_id": canonical["design_id"],
                "snapshot": json.dumps(snapshot),
            },
        )
        published += 1
    return jsonify({"published": published})


@catalogue_bp.post("/catalogue/products/bulk-unpublish")
@require_internal_company(permission=("catalogue", "write"))
def bulk_unpublish_catalogue_products():
    payload = request.get_json(silent=True) or {}
    product_ids = payload.get("catalogue_product_ids")
    if not isinstance(product_ids, list) or not product_ids:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "catalogue_product_ids is required"}
        ), 400
    context = get_security_context()
    changed = (
        get_db_connection()
        .execute(
            text("""
                UPDATE public.catalogue_product
                SET status='UNPUBLISHED', updated_at=now()
                WHERE company_id=:company_id
                  AND catalogue_product_id=ANY(CAST(:ids AS UUID[]))
                RETURNING catalogue_product_id
            """),
            {"company_id": context.company_id, "ids": product_ids},
        )
        .scalars()
    )
    return jsonify({"unpublished": len(list(changed))})


@catalogue_bp.post("/catalogue/products/<uuid:product_id>/images")
@require_internal_company(permission=("catalogue", "write"))
def attach_catalogue_image(product_id):
    payload = request.get_json(silent=True) or {}
    document_id = payload.get("document_id")
    if not document_id:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "document_id is required"}
        ), 400
    context = get_security_context()
    connection = get_db_connection()
    product = connection.execute(
        text("""
                SELECT catalogue_product_id FROM public.catalogue_product
                WHERE company_id=:company_id AND catalogue_product_id=:product_id
            """),
        {"company_id": context.company_id, "product_id": product_id},
    ).scalar_one_or_none()
    if product is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Catalogue product not found"}), 404
    document = connection.execute(
        text("""
                SELECT document_id FROM public.document_asset
                WHERE company_id=:company_id AND document_id=:document_id
            """),
        {"company_id": context.company_id, "document_id": document_id},
    ).scalar_one_or_none()
    if document is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Document not found"}), 404
    image_id = uuid4()
    if payload.get("cover"):
        connection.execute(
            text("""
                UPDATE public.catalogue_product_image
                SET cover=FALSE
                WHERE company_id=:company_id AND catalogue_product_id=:product_id
            """),
            {"company_id": context.company_id, "product_id": product_id},
        )
    connection.execute(
        text("""
            INSERT INTO public.catalogue_product_image
              (image_id, catalogue_product_id, company_id, document_id, sort_order, cover, active)
            VALUES
              (:image_id, :product_id, :company_id, :document_id, :sort_order, :cover, TRUE)
        """),
        {
            "image_id": image_id,
            "product_id": product_id,
            "company_id": context.company_id,
            "document_id": document,
            "sort_order": int(payload.get("sort_order", 0)),
            "cover": bool(payload.get("cover", False)),
        },
    )
    return jsonify({"image_id": str(image_id), "status": "ATTACHED"}), 201


@catalogue_bp.get("/catalogue/products/<uuid:product_id>/images")
@require_internal_company(permission=("catalogue", "read"))
def list_catalogue_images(product_id):
    context = get_security_context()
    rows = (
        get_db_connection()
        .execute(
            text("""
                SELECT image_id, catalogue_product_id, document_id,
                       sort_order, cover, active, created_at
                FROM public.catalogue_product_image
                WHERE company_id=:company_id
                  AND catalogue_product_id=:product_id
                  AND active=TRUE
                ORDER BY cover DESC, sort_order, created_at
            """),
            {"company_id": context.company_id, "product_id": product_id},
        )
        .mappings()
    )
    return jsonify([dict(row) for row in rows])


@catalogue_bp.patch("/catalogue/products/<uuid:product_id>/images/<uuid:image_id>")
@require_internal_company(permission=("catalogue", "write"))
def update_catalogue_image(product_id, image_id):
    payload = request.get_json(silent=True) or {}
    context = get_security_context()
    connection = get_db_connection()
    existing = connection.execute(
        text("""
            SELECT image_id FROM public.catalogue_product_image
            WHERE company_id=:company_id
              AND catalogue_product_id=:product_id
              AND image_id=:image_id
              AND active=TRUE
        """),
        {"company_id": context.company_id, "product_id": product_id, "image_id": image_id},
    ).scalar_one_or_none()
    if existing is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Catalogue image not found"}), 404
    if payload.get("cover") is True:
        connection.execute(
            text("""
                UPDATE public.catalogue_product_image
                SET cover=FALSE
                WHERE company_id=:company_id AND catalogue_product_id=:product_id
            """),
            {"company_id": context.company_id, "product_id": product_id},
        )
    updates = []
    params = {"company_id": context.company_id, "product_id": product_id, "image_id": image_id}
    if "sort_order" in payload:
        updates.append("sort_order=:sort_order")
        params["sort_order"] = int(payload["sort_order"])
    if "cover" in payload:
        updates.append("cover=:cover")
        params["cover"] = bool(payload["cover"])
    if not updates:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": "No fields to update"}), 400
    connection.execute(
        text(f"""
            UPDATE public.catalogue_product_image
            SET {", ".join(updates)}
            WHERE company_id=:company_id
              AND catalogue_product_id=:product_id
              AND image_id=:image_id
        """),
        params,
    )
    return jsonify({"image_id": str(image_id), "status": "UPDATED"})


@catalogue_bp.delete("/catalogue/products/<uuid:product_id>/images/<uuid:image_id>")
@require_internal_company(permission=("catalogue", "write"))
def delete_catalogue_image(product_id, image_id):
    context = get_security_context()
    changed = (
        get_db_connection()
        .execute(
            text("""
                UPDATE public.catalogue_product_image
                SET active=FALSE
                WHERE company_id=:company_id
                  AND catalogue_product_id=:product_id
                  AND image_id=:image_id
                RETURNING image_id
            """),
            {
                "company_id": context.company_id,
                "product_id": product_id,
                "image_id": image_id,
            },
        )
        .scalar_one_or_none()
    )
    if changed is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Catalogue image not found"}), 404
    return jsonify({"image_id": str(changed), "status": "DELETED"})


@catalogue_bp.get("/catalogue/enquiries")
@require_internal_company(permission=("sales", "read"))
def list_catalogue_enquiries():
    context = get_security_context()
    status = str(request.args.get("status", "")).upper()
    params = {"company_id": context.company_id}
    status_filter = ""
    if status:
        status_filter = "AND status=:status"
        params["status"] = status
    rows = (
        get_db_connection()
        .execute(
            text(f"""
                SELECT catalogue_enquiry_id, catalogue_product_id, design_id,
                       shade_id, customer_account_id, business_name, gstin,
                       office_location, contact_name, phone, email, quantity,
                       quantity_unit, message, status, assigned_agent_id,
                       sales_enquiry_id, sales_order_id, created_at, updated_at
                FROM public.catalogue_enquiry
                WHERE company_id=:company_id {status_filter}
                ORDER BY created_at DESC
                LIMIT 200
            """),
            params,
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


@catalogue_bp.get("/catalogue/enquiries/<uuid:enquiry_id>")
@require_internal_company(permission=("sales", "read"))
def get_catalogue_enquiry(enquiry_id):
    context = get_security_context()
    connection = get_db_connection()
    row = (
        connection.execute(
            text("""
                SELECT * FROM public.catalogue_enquiry
                WHERE catalogue_enquiry_id=:enquiry_id
                  AND company_id=:company_id
            """),
            {"enquiry_id": enquiry_id, "company_id": context.company_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Catalogue enquiry not found"}), 404
    notes = connection.execute(
        text("""
                SELECT note_id, author_user_id, note, created_at
                FROM public.catalogue_enquiry_note
                WHERE company_id=:company_id
                  AND catalogue_enquiry_id=:enquiry_id
                ORDER BY created_at
            """),
        {"company_id": context.company_id, "enquiry_id": enquiry_id},
    ).mappings()
    activities = connection.execute(
        text("""
                SELECT activity_id, actor_user_id, activity_type, payload, created_at
                FROM public.catalogue_enquiry_activity
                WHERE company_id=:company_id
                  AND catalogue_enquiry_id=:enquiry_id
                ORDER BY created_at
            """),
        {"company_id": context.company_id, "enquiry_id": enquiry_id},
    ).mappings()
    result = dict(row)
    for key, value in list(result.items()):
        if hasattr(value, "isoformat"):
            result[key] = value.isoformat()
    result["notes"] = [dict(note) for note in notes]
    result["activity"] = [dict(activity) for activity in activities]
    return jsonify(result)


@catalogue_bp.patch("/catalogue/enquiries/<uuid:enquiry_id>")
@require_internal_company(permission=("sales", "write"))
def update_catalogue_enquiry(enquiry_id):
    payload = request.get_json(silent=True) or {}
    allowed = {
        "NEW",
        "CONTACTED",
        "QUOTATION_PENDING",
        "QUOTATION_SENT",
        "CONVERTED",
        "REJECTED",
        "CLOSED",
    }
    status = str(payload.get("status", "")).upper()
    assigned_agent_id = payload.get("assigned_agent_id")
    if status and status not in allowed:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": "Invalid enquiry status"}), 400
    context = get_security_context()
    connection = get_db_connection()
    fields = []
    params = {"company_id": context.company_id, "enquiry_id": enquiry_id}
    if status:
        fields.append("status=:status")
        params["status"] = status
    if "assigned_agent_id" in payload:
        fields.append("assigned_agent_id=:assigned_agent_id")
        params["assigned_agent_id"] = assigned_agent_id
    if not fields:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "No supported fields supplied"}
        ), 400
    fields.append("updated_at=now()")
    changed = connection.execute(
        text(f"""
            UPDATE public.catalogue_enquiry
            SET {", ".join(fields)}
            WHERE company_id=:company_id
              AND catalogue_enquiry_id=:enquiry_id
            RETURNING catalogue_enquiry_id
        """),
        params,
    ).scalar_one_or_none()
    if changed is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Catalogue enquiry not found"}), 404
    connection.execute(
        text("""
            INSERT INTO public.catalogue_enquiry_activity
              (activity_id, catalogue_enquiry_id, company_id, actor_user_id,
               activity_type, payload)
            VALUES
              (:activity_id, :enquiry_id, :company_id, :actor_user_id,
               :activity_type, CAST(:payload AS JSONB))
        """),
        {
            "activity_id": uuid4(),
            "enquiry_id": enquiry_id,
            "company_id": context.company_id,
            "actor_user_id": context.user_id,
            "activity_type": "STATUS_OR_ASSIGNMENT_UPDATED",
            "payload": json.dumps(payload),
        },
    )
    return jsonify({"catalogue_enquiry_id": str(changed), "status": status or "UPDATED"})


@catalogue_bp.post("/catalogue/enquiries/<uuid:enquiry_id>/notes")
@require_internal_company(permission=("sales", "write"))
def add_catalogue_enquiry_note(enquiry_id):
    payload = request.get_json(silent=True) or {}
    note = str(payload.get("note", "")).strip()
    if not note:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": "note is required"}), 400
    context = get_security_context()
    connection = get_db_connection()
    exists = connection.execute(
        text("""
                SELECT 1 FROM public.catalogue_enquiry
                WHERE company_id=:company_id AND catalogue_enquiry_id=:enquiry_id
            """),
        {"company_id": context.company_id, "enquiry_id": enquiry_id},
    ).scalar_one_or_none()
    if exists is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Catalogue enquiry not found"}), 404
    note_id = uuid4()
    connection.execute(
        text("""
            INSERT INTO public.catalogue_enquiry_note
              (note_id, catalogue_enquiry_id, company_id, author_user_id, note)
            VALUES
              (:note_id, :enquiry_id, :company_id, :author_user_id, :note)
        """),
        {
            "note_id": note_id,
            "enquiry_id": enquiry_id,
            "company_id": context.company_id,
            "author_user_id": context.user_id,
            "note": note,
        },
    )
    return jsonify({"note_id": str(note_id), "status": "ADDED"}), 201


@catalogue_bp.post("/catalogue/enquiries/<uuid:enquiry_id>/quotation")
@require_internal_company(permission=("sales", "write"))
def create_catalogue_quotation(enquiry_id):
    payload = request.get_json(silent=True) or {}
    valid_until = payload.get("valid_until")
    context = get_security_context()
    connection = get_db_connection()
    enquiry = (
        connection.execute(
            text("""
                SELECT catalogue_enquiry_id, status
                FROM public.catalogue_enquiry
                WHERE catalogue_enquiry_id=:enquiry_id
                  AND company_id=:company_id
            """),
            {"enquiry_id": enquiry_id, "company_id": context.company_id},
        )
        .mappings()
        .one_or_none()
    )
    if enquiry is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Catalogue enquiry not found"}), 404
    quotation_id = uuid4()
    quotation_number = f"CAT-{uuid4().hex[:10].upper()}"
    connection.execute(
        text("""
            INSERT INTO public.catalogue_quotation
              (quotation_id, catalogue_enquiry_id, company_id, quotation_number,
               status, payload, valid_until, created_by)
            VALUES
              (:quotation_id, :enquiry_id, :company_id, :quotation_number,
               'DRAFT', CAST(:payload AS JSONB), :valid_until, :created_by)
        """),
        {
            "quotation_id": quotation_id,
            "enquiry_id": enquiry_id,
            "company_id": context.company_id,
            "quotation_number": quotation_number,
            "payload": json.dumps(payload),
            "valid_until": valid_until,
            "created_by": context.user_id,
        },
    )
    connection.execute(
        text("""
            UPDATE public.catalogue_enquiry
            SET status='QUOTATION_PENDING', updated_at=now()
            WHERE catalogue_enquiry_id=:enquiry_id AND company_id=:company_id
        """),
        {"enquiry_id": enquiry_id, "company_id": context.company_id},
    )
    connection.execute(
        text("""
            INSERT INTO public.catalogue_enquiry_activity
              (activity_id, catalogue_enquiry_id, company_id, actor_user_id,
               activity_type, payload)
            VALUES
              (:activity_id, :enquiry_id, :company_id, :actor_user_id,
               'QUOTATION_CREATED', CAST(:payload AS JSONB))
        """),
        {
            "activity_id": uuid4(),
            "enquiry_id": enquiry_id,
            "company_id": context.company_id,
            "actor_user_id": context.user_id,
            "payload": json.dumps(
                {"quotation_id": str(quotation_id), "quotation_number": quotation_number}
            ),
        },
    )
    return jsonify(
        {
            "quotation_id": str(quotation_id),
            "quotation_number": quotation_number,
            "status": "DRAFT",
        }
    ), 201


@catalogue_bp.post("/catalogue/enquiries/<uuid:enquiry_id>/convert")
@require_internal_company(permission=("sales", "approve"))
def convert_catalogue_enquiry(enquiry_id):
    payload = request.get_json(silent=True) or {}
    context = get_security_context()
    connection = get_db_connection()
    enquiry = (
        connection.execute(
            text("""
                SELECT catalogue_enquiry_id, company_id, catalogue_product_id, design_id,
                       shade_id, customer_account_id, business_name, gstin,
                       office_location, contact_name, phone, email, quantity,
                       quantity_unit, status, sales_order_id
                FROM public.catalogue_enquiry
                WHERE catalogue_enquiry_id=:enquiry_id AND company_id=:company_id
            """),
            {"enquiry_id": enquiry_id, "company_id": context.company_id},
        )
        .mappings()
        .one_or_none()
    )
    if enquiry is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Catalogue enquiry not found"}), 404
    if enquiry["sales_order_id"] is not None or enquiry["status"] == "CONVERTED":
        return jsonify(
            {
                "sales_order_id": str(enquiry["sales_order_id"]),
                "status": "CONVERTED",
                "duplicate": True,
            }
        )
    if enquiry["status"] in {"REJECTED", "CLOSED"}:
        return jsonify(
            error={"code": "INVALID_STATUS", "message": "Enquiry cannot be converted"}
        ), 409

    customer_account_id = enquiry["customer_account_id"]
    if customer_account_id is None:
        identity = connection.execute(
            text("""
                    SELECT customer_identity_id
                    FROM public.customer_identity
                    WHERE gstin=:gstin
                    LIMIT 1
                """),
            {"gstin": enquiry["gstin"]},
        ).scalar_one_or_none()
        if identity is None:
            identity = uuid4()
            connection.execute(
                text("""
                    INSERT INTO public.customer_identity
                      (customer_identity_id, display_name, legal_name, gstin, identity_status)
                    VALUES
                      (:identity_id, :display_name, :legal_name, :gstin, 'PENDING')
                """),
                {
                    "identity_id": identity,
                    "display_name": enquiry["business_name"],
                    "legal_name": enquiry["business_name"],
                    "gstin": enquiry["gstin"],
                },
            )
        customer_account_id = connection.execute(
            text("""
                    SELECT customer_account_id
                    FROM public.customer_company_account
                    WHERE customer_identity_id=:identity_id
                      AND company_id=:company_id
                """),
            {"identity_id": identity, "company_id": context.company_id},
        ).scalar_one_or_none()
        if customer_account_id is None:
            customer_account_id = uuid4()
            connection.execute(
                text("""
                    INSERT INTO public.customer_company_account
                      (customer_account_id, customer_identity_id, company_id,
                       account_status, credit_days, portal_status)
                    VALUES
                      (:account_id, :identity_id, :company_id,
                       'ACTIVE', 30, 'INACTIVE')
                """),
                {
                    "account_id": customer_account_id,
                    "identity_id": identity,
                    "company_id": context.company_id,
                },
            )
        connection.execute(
            text("""
                UPDATE public.catalogue_enquiry
                SET customer_account_id=:account_id
                WHERE catalogue_enquiry_id=:enquiry_id
                  AND company_id=:company_id
            """),
            {
                "account_id": customer_account_id,
                "enquiry_id": enquiry_id,
                "company_id": context.company_id,
            },
        )

    availability = _availability(
        connection,
        context.company_id,
        enquiry["design_id"],
        enquiry["shade_id"],
    )
    quantity = Decimal(str(enquiry["quantity"]))
    unit = enquiry["quantity_unit"]
    if unit == "METRE" and quantity > availability["metres"]:
        return jsonify(
            error={"code": "INSUFFICIENT_STOCK", "message": "Requested metres are unavailable"}
        ), 409
    if unit == "TAKA" and quantity > availability["takas"]:
        return jsonify(
            error={"code": "INSUFFICIENT_STOCK", "message": "Requested takas are unavailable"}
        ), 409
    if unit == "ROLL" and quantity > availability["rolls"]:
        return jsonify(
            error={"code": "INSUFFICIENT_STOCK", "message": "Requested rolls are unavailable"}
        ), 409

    claim = claim_business_event(
        connection,
        company_id=context.company_id,
        event_type="CATALOGUE_SALES_ORDER_CREATED",
        source_type="SALES_ORDER",
        payload={**payload, "catalogue_enquiry_id": str(enquiry_id)},
    )
    if claim.missing_key:
        return jsonify(
            error={"code": "IDEMPOTENCY_KEY_REQUIRED", "message": "Idempotency-Key must be a UUID"}
        ), 400
    if claim.conflict:
        return jsonify(
            error={"code": "IDEMPOTENCY_CONFLICT", "message": "Conflicting operation"}
        ), 409

    order_id = claim.source_id
    if claim.replay:
        return jsonify({"sales_order_id": str(order_id), "status": "CONVERTED", "duplicate": True})

    version_id = uuid4()
    connection.execute(
        text("""
            INSERT INTO public.sales_order
              (sales_order_id, company_id, customer_account_id, agent_id, status, created_at)
            VALUES
              (:order_id, :company_id, :customer_account_id, :agent_id, 'DRAFT', now())
        """),
        {
            "order_id": order_id,
            "company_id": context.company_id,
            "customer_account_id": customer_account_id,
            "agent_id": enquiry["assigned_agent_id"] or payload.get("agent_id"),
        },
    )
    connection.execute(
        text("""
            INSERT INTO public.sales_order_version
              (order_version_id, sales_order_id, version_no, approval_status)
            VALUES
              (:version_id, :order_id, 1, 'PENDING')
        """),
        {"version_id": version_id, "order_id": order_id},
    )
    line_id = uuid4()
    line_values = {
        "ordered_metres": quantity if unit == "METRE" else None,
        "ordered_taka_count": int(quantity) if unit == "TAKA" else None,
        "ordered_roll_count": int(quantity) if unit == "ROLL" else None,
    }
    rate = Decimal(str(payload.get("rate", "0")))
    if not rate.is_finite() or rate < 0:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "rate must be non-negative"}
        ), 400
    connection.execute(
        text("""
            INSERT INTO public.sales_order_line
              (order_line_id, order_version_id, design_id, shade_id,
               ordered_metres, ordered_taka_count, ordered_roll_count,
               rate, rate_unit, description_snapshot)
            VALUES
              (:line_id, :version_id, :design_id, :shade_id,
               :ordered_metres, :ordered_taka_count, :ordered_roll_count,
               :rate, :rate_unit, :description)
        """),
        {
            "line_id": line_id,
            "version_id": version_id,
            "design_id": enquiry["design_id"],
            "shade_id": enquiry["shade_id"],
            "ordered_metres": line_values["ordered_metres"],
            "ordered_taka_count": line_values["ordered_taka_count"],
            "ordered_roll_count": line_values["ordered_roll_count"],
            "rate": rate,
            "rate_unit": str(payload.get("rate_unit", "PER_METRE")),
            "description": str(payload.get("description", "Catalogue enquiry conversion")),
        },
    )
    sales_enquiry_id = uuid4()
    connection.execute(
        text("""
            INSERT INTO public.sales_enquiry
              (enquiry_id, company_id, customer_account_id, source_channel,
               source_reference, status)
            VALUES
              (:enquiry_id, :company_id, :customer_account_id, 'DIGITAL_CATALOGUE',
               CAST(:reference AS JSONB), 'CONVERTED')
        """),
        {
            "enquiry_id": sales_enquiry_id,
            "company_id": context.company_id,
            "customer_account_id": customer_account_id,
            "reference": json.dumps(
                {"catalogue_enquiry_id": str(enquiry_id), "sales_order_id": str(order_id)}
            ),
        },
    )
    connection.execute(
        text("""
            UPDATE public.catalogue_enquiry
            SET status='CONVERTED', sales_enquiry_id=:sales_enquiry_id,
                sales_order_id=:order_id, updated_at=now()
            WHERE catalogue_enquiry_id=:enquiry_id
              AND company_id=:company_id
        """),
        {
            "sales_enquiry_id": sales_enquiry_id,
            "order_id": order_id,
            "enquiry_id": enquiry_id,
            "company_id": context.company_id,
        },
    )
    connection.execute(
        text("""
            INSERT INTO public.catalogue_enquiry_activity
              (activity_id, catalogue_enquiry_id, company_id, actor_user_id,
               activity_type, payload)
            VALUES
              (:activity_id, :enquiry_id, :company_id, :actor_user_id,
               'CONVERTED_TO_SALES_ORDER', CAST(:payload AS JSONB))
        """),
        {
            "activity_id": uuid4(),
            "enquiry_id": enquiry_id,
            "company_id": context.company_id,
            "actor_user_id": context.user_id,
            "payload": json.dumps({"sales_order_id": str(order_id)}),
        },
    )
    return jsonify(
        {
            "sales_order_id": str(order_id),
            "sales_enquiry_id": str(sales_enquiry_id),
            "status": "CONVERTED",
            "duplicate": False,
        }
    ), 201


@catalogue_bp.get("/catalogue/products")
@require_internal_company(permission=("catalogue", "read"))
def list_admin_catalogue_products():
    context = get_security_context()
    status = str(request.args.get("status", "")).upper()
    params = {"company_id": context.company_id}
    status_filter = ""
    if status:
        status_filter = "AND cp.status=:status"
        params["status"] = status
    rows = (
        get_db_connection()
        .execute(
            text(f"""
                SELECT cp.catalogue_product_id, cp.design_id, cp.shade_id,
                       cp.category_id, cp.status, cp.description,
                       cp.specifications, cp.search_tags, cp.featured,
                       cp.display_price, cp.display_stock, cp.wholesale_price,
                       cp.published_snapshot, cp.created_at, cp.updated_at, cp.published_at
                FROM public.catalogue_product cp
                WHERE cp.company_id=:company_id {status_filter}
                ORDER BY cp.updated_at DESC
                LIMIT 500
            """),
            params,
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


@catalogue_bp.post("/catalogue/categories")
@require_internal_company(permission=("catalogue", "write"))
def create_catalogue_category():
    payload = request.get_json(silent=True) or {}
    name = str(payload.get("name", "")).strip()
    if not name:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": "name is required"}), 400
    context = get_security_context()
    category_id = uuid4()
    get_db_connection().execute(
        text("""
            INSERT INTO public.catalogue_category
              (category_id, company_id, name, sort_order, active)
            VALUES
              (:category_id, :company_id, :name, :sort_order, TRUE)
            ON CONFLICT (company_id, name) DO UPDATE SET
              sort_order=EXCLUDED.sort_order, active=TRUE
            RETURNING category_id
        """),
        {
            "category_id": category_id,
            "company_id": context.company_id,
            "name": name,
            "sort_order": int(payload.get("sort_order", 0)),
        },
    )
    row = (
        get_db_connection()
        .execute(
            text("""
                SELECT category_id, name, sort_order, active
                FROM public.catalogue_category
                WHERE company_id=:company_id AND name=:name
            """),
            {"company_id": context.company_id, "name": name},
        )
        .mappings()
        .one()
    )
    return jsonify(dict(row)), 201


@catalogue_bp.get("/catalogue/categories")
@require_internal_company(permission=("catalogue", "read"))
def list_admin_catalogue_categories():
    context = get_security_context()
    rows = (
        get_db_connection()
        .execute(
            text("""
                SELECT category_id, name, sort_order, active
                FROM public.catalogue_category
                WHERE company_id=:company_id
                ORDER BY sort_order, name
            """),
            {"company_id": context.company_id},
        )
        .mappings()
    )
    return jsonify([dict(row) for row in rows])


@catalogue_bp.get("/catalogue/favourites")
@require_customer_portal
def customer_catalogue_favourites():
    context = get_security_context()
    rows = (
        get_db_connection()
        .execute(
            text("""
                SELECT f.favourite_id, f.catalogue_product_id, cp.published_snapshot,
                       cp.description
                FROM public.catalogue_favourite f
                JOIN public.catalogue_product cp
                  ON cp.catalogue_product_id=f.catalogue_product_id
                 AND cp.company_id=f.company_id
                 AND cp.status='PUBLISHED'
                WHERE f.company_id=:company_id
                  AND f.customer_account_id=:customer_account_id
                ORDER BY f.created_at DESC
            """),
            {
                "company_id": context.company_id,
                "customer_account_id": context.customer_account_id,
            },
        )
        .mappings()
    )
    return jsonify([dict(row) for row in rows])


@catalogue_bp.post("/catalogue/favourites")
@require_customer_portal
def add_catalogue_favourite():
    payload = request.get_json(silent=True) or {}
    product_id = payload.get("catalogue_product_id")
    if not product_id:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "catalogue_product_id is required"}
        ), 400
    context = get_security_context()
    connection = get_db_connection()
    exists = connection.execute(
        text("""
                SELECT catalogue_product_id
                FROM public.catalogue_product
                WHERE catalogue_product_id=:product_id
                  AND company_id=:company_id
                  AND status='PUBLISHED'
            """),
        {"product_id": product_id, "company_id": context.company_id},
    ).scalar_one_or_none()
    if exists is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Published product not found"}), 404
    favourite_id = uuid4()
    connection.execute(
        text("""
            INSERT INTO public.catalogue_favourite
              (favourite_id, company_id, customer_account_id, catalogue_product_id)
            VALUES
              (:favourite_id, :company_id, :customer_account_id, :product_id)
            ON CONFLICT (customer_account_id, catalogue_product_id) DO NOTHING
        """),
        {
            "favourite_id": favourite_id,
            "company_id": context.company_id,
            "customer_account_id": context.customer_account_id,
            "product_id": product_id,
        },
    )
    return jsonify({"catalogue_product_id": str(product_id), "status": "FAVOURITE"})


@catalogue_bp.delete("/catalogue/favourites/<uuid:product_id>")
@require_customer_portal
def delete_catalogue_favourite(product_id):
    context = get_security_context()
    changed = (
        get_db_connection()
        .execute(
            text("""
                DELETE FROM public.catalogue_favourite
                WHERE company_id=:company_id
                  AND customer_account_id=:customer_account_id
                  AND catalogue_product_id=:product_id
                RETURNING favourite_id
            """),
            {
                "company_id": context.company_id,
                "customer_account_id": context.customer_account_id,
                "product_id": product_id,
            },
        )
        .scalar_one_or_none()
    )
    if changed is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Favourite not found"}), 404
    return jsonify({"catalogue_product_id": str(product_id), "status": "REMOVED"})
