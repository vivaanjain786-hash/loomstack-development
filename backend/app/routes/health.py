from flask import Blueprint, current_app
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

health_bp = Blueprint("health", __name__)


@health_bp.get("/live")
def live():
    return {"status": "alive"}, 200


@health_bp.get("/ready")
def ready():
    try:
        engine = current_app.extensions["loomstack_engine"]
        if engine is None:
            engine = current_app.extensions["loomstack_engine_factory"]()
            current_app.extensions["loomstack_engine"] = engine
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return {"status": "ready", "database": "reachable"}, 200
    except (RuntimeError, SQLAlchemyError):
        current_app.logger.exception("Readiness check failed")
        return {"status": "not_ready", "database": "unavailable"}, 503
