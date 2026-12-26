import uuid

from flask import Flask, g


def register_middleware(app: Flask) -> None:
    @app.before_request
    def assign_request_id():
        # Do not trust a caller-provided ID as the canonical request ID.
        g.request_id = str(uuid.uuid4())

    @app.after_request
    def add_security_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Request-ID"] = getattr(g, "request_id", "")
        return response
