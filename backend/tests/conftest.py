import pytest

from app import create_app


@pytest.fixture()
def app():
    application = create_app(
        {
            "TESTING": True,
            "APP_NAME": "LoomStack Test API",
            "DATABASE_URL": "",
        }
    )
    yield application


@pytest.fixture()
def client(app):
    return app.test_client()
