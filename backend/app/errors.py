from flask import Flask, jsonify


def register_error_handlers(app: Flask) -> None:
    @app.errorhandler(400)
    def bad_request(error):
        msg = getattr(error, "description", None) or "Invalid request"
        return jsonify(error={"code": "BAD_REQUEST", "message": msg}), 400

    @app.errorhandler(401)
    def unauthorized(error):
        msg = getattr(error, "description", None) or "Authentication required"
        return jsonify(error={"code": "UNAUTHORIZED", "message": msg}), 401

    @app.errorhandler(403)
    def forbidden(error):
        msg = getattr(error, "description", None) or "Access denied"
        return jsonify(error={"code": "FORBIDDEN", "message": msg}), 403

    @app.errorhandler(404)
    def not_found(_error):
        return jsonify(error={"code": "NOT_FOUND", "message": "Resource not found"}), 404

    @app.errorhandler(405)
    def method_not_allowed(_error):
        return jsonify(error={"code": "METHOD_NOT_ALLOWED", "message": "Method not allowed"}), 405

    @app.errorhandler(409)
    def conflict(error):
        msg = getattr(error, "description", None) or "Conflict with current resource state"
        return jsonify(error={"code": "CONFLICT", "message": msg}), 409

    @app.errorhandler(429)
    def too_many_requests(error):
        msg = getattr(error, "description", None) or "Too many requests. Please try again later."
        return jsonify(error={"code": "RATE_LIMITED", "message": msg}), 429

    @app.errorhandler(503)
    def service_unavailable(error):
        msg = getattr(error, "description", None) or "Service temporarily unavailable"
        return jsonify(error={"code": "SERVICE_UNAVAILABLE", "message": msg}), 503

    @app.errorhandler(500)
    def internal_error(_error):
        app.logger.exception("Unhandled application error")
        return jsonify(error={"code": "INTERNAL_ERROR", "message": "Internal server error"}), 500
