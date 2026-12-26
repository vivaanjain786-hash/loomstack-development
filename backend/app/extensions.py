from threading import Lock

from flask import Flask
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import ArgumentError


def get_engine(app: Flask) -> Engine:
    with app.extensions["loomstack_engine_lock"]:
        engine = app.extensions["loomstack_engine"]
        if engine is not None:
            return engine

        url = app.config.get("DATABASE_URL", "")
        if not url:
            raise RuntimeError("DATABASE_URL is not configured.")
        expected_role = app.config.get("DATABASE_RUNTIME_ROLE", "loomstack_app")
        try:
            database_url = make_url(url)
        except ArgumentError:
            raise RuntimeError("DATABASE_URL is invalid.") from None
        configured_role = database_url.username
        if not expected_role or expected_role == "neondb_owner" or configured_role != expected_role:
            raise RuntimeError("DATABASE_URL must use the configured restricted runtime role.")

        if database_url.drivername == "postgresql":
            database_url = database_url.set(drivername="postgresql+psycopg")
        engine = create_engine(
            database_url,
            pool_pre_ping=True,
            pool_size=5,
            max_overflow=5,
            pool_recycle=1800,
            echo=app.config.get("SQLALCHEMY_ECHO", False),
            future=True,
        )
        event.listen(
            engine,
            "connect",
            lambda dbapi_connection, connection_record: _validate_connected_role(
                dbapi_connection, connection_record, expected_role
            ),
        )
        app.extensions["loomstack_engine"] = engine
        return engine


def _validate_connected_role(dbapi_connection, connection_record, expected_role: str) -> None:
    if connection_record is None:
        raise RuntimeError("The database runtime connection could not be verified.")

    cursor = dbapi_connection.cursor()
    try:
        cursor.execute(
            """
            SELECT current_user, rolcanlogin, rolsuper, rolbypassrls
            FROM pg_roles
            WHERE rolname = current_user
            """
        )
        role = cursor.fetchone()
    finally:
        cursor.close()

    if role is None:
        raise RuntimeError("The database runtime role could not be verified.")
    _validate_runtime_role(
        name=role[0],
        can_login=role[1],
        is_superuser=role[2],
        bypasses_rls=role[3],
        expected_role=expected_role,
    )


def _validate_runtime_role(
    *,
    name: str,
    can_login: bool,
    is_superuser: bool,
    bypasses_rls: bool,
    expected_role: str,
) -> None:
    if (
        name != expected_role
        or name == "neondb_owner"
        or not can_login
        or is_superuser
        or bypasses_rls
    ):
        raise RuntimeError("The database role is not an approved restricted runtime role.")


def init_extensions(app: Flask) -> None:
    # Engine construction is lazy and serialized; it does not open a connection.
    app.extensions["loomstack_engine"] = None
    app.extensions["loomstack_engine_lock"] = Lock()
    app.extensions["loomstack_engine_factory"] = lambda: get_engine(app)
