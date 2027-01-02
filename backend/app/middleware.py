import logging
import time
import uuid

from flask import Flask, g, request

logger = logging.getLogger("loomstack.http")


def register_middleware(app: Flask) -> None:
    @app.before_request
    def assign_request_id():
        # Do not trust a caller-provided ID as the canonical request ID.
        g.request_id = str(uuid.uuid4())
        g.request_started_at = time.perf_counter()

    @app.after_request
    def add_security_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Cache-Control"] = "no-store"
        request_id = getattr(g, "request_id", "")
        response.headers["X-Request-ID"] = request_id
        started = getattr(g, "request_started_at", None)
        duration_ms = round((time.perf_counter() - started) * 1000.0, 2) if started else None
        # Log ONLY non-sensitive metadata: never query strings, bodies, headers, tokens, or OTPs.
        logger.info(
            "http_request id=%s method=%s path=%s status=%s duration_ms=%s",
            request_id,
            request.method,
            request.path,
            response.status_code,
            duration_ms,
        )
        return response
