from flask import Flask

from app.config import Config
from app.errors import register_error_handlers
from app.extensions import init_extensions
from app.middleware import register_middleware
from app.routes.accounting import accounting_bp
from app.routes.accounting_extended import accounting_ext_bp
from app.routes.auth import auth_bp, register_auth
from app.routes.catalogue import catalogue_bp, public_catalogue_bp
from app.routes.core_workflows import core_bp
from app.routes.health import health_bp
from app.routes.integrations import integrations_bp
from app.routes.master import master_bp
from app.routes.notifications import notifications_bp
from app.routes.operations import operations_bp
from app.routes.procurement import procurement_bp
from app.security.tenant_context import register_security


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__)
    app.config.from_object(Config)

    if test_config:
        app.config.update(test_config)

    init_extensions(app)
    register_error_handlers(app)
    register_middleware(app)
    register_security(app)
    register_auth(app)
    app.register_blueprint(health_bp, url_prefix="/api/v1/health")
    app.register_blueprint(master_bp, url_prefix="/api/v1")
    app.register_blueprint(accounting_bp, url_prefix="/api/v1")
    app.register_blueprint(accounting_ext_bp, url_prefix="/api/v1")
    app.register_blueprint(operations_bp, url_prefix="/api/v1")
    app.register_blueprint(core_bp, url_prefix="/api/v1")
    app.register_blueprint(integrations_bp, url_prefix="/api/v1")
    app.register_blueprint(procurement_bp, url_prefix="/api/v1")
    app.register_blueprint(catalogue_bp, url_prefix="/api/v1")
    app.register_blueprint(public_catalogue_bp, url_prefix="/api/v1")
    app.register_blueprint(notifications_bp, url_prefix="/api/v1")
    app.register_blueprint(auth_bp, url_prefix="/api/v1/auth")

    @app.get("/")
    def index():
        return {
            "service": app.config["APP_NAME"],
            "status": "running",
            "api": "/api/v1",
        }, 200

    return app
