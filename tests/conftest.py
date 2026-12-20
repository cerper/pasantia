import os

os.environ["DATABASE_URL"] = "sqlite:///pytest_movilnet.db"
os.environ["SECRET_KEY"] = "pytest-secret"

import pytest

from app import app
from models.models import Role, db


@pytest.fixture(scope="session")
def flask_app():
    app.config.update(
        TESTING=True,
        WTF_CSRF_ENABLED=False,
    )

    yield app


@pytest.fixture
def client(flask_app):
    with flask_app.app_context():
        db.drop_all()
        db.create_all()

        if not Role.query.filter_by(nombre="Admin").first():
            db.session.add(Role(nombre="Admin"))
        if not Role.query.filter_by(nombre="Usuario").first():
            db.session.add(Role(nombre="Usuario"))
        db.session.commit()

    with flask_app.test_client() as test_client:
        yield test_client

    with flask_app.app_context():
        db.session.remove()
        db.drop_all()
