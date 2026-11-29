import os
from datetime import date
from decimal import Decimal

# Antes de importar la app: base SQLite en memoria para los tests (producción usa PostgreSQL).
os.environ["DATABASE_URL"] = "sqlite+pysqlite:///:memory:"
os.environ["PORTAL_ENTORNO"] = "dev"
os.environ["BASE_URL"] = "http://testserver"
os.environ["SECRET_KEY"] = "clave-de-test-" + "x" * 40
os.environ["GOOGLE_CLIENT_ID"] = "test-client.apps.googleusercontent.com"
os.environ["GOOGLE_CLIENT_SECRET"] = "test-secret"
os.environ["DATOS_CLAVE"] = "q2vOsW7cJ9aCwqk1bE1m7cz3QJ0eV7O4m3bqvK9yJvQ="  # clave Fernet solo para tests
os.environ["DATOS_HMAC_CLAVE"] = "hmac-de-test-" + "y" * 40
os.environ["TOPE_CLIENTE_NUEVO"] = "300000"
os.environ["SIM_MONTO_MIN"] = "10000"
os.environ["SIM_MONTO_MAX"] = "1000000"
os.environ["ADMIN_SUBS"] = "sub-luna, sub-otra-admin"
os.environ["CHECKLIST_DESEMBOLSO"] = "completo"

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.session import Base, get_db
from app.main import app
from app.models import TarjetaTarifa


@pytest.fixture(autouse=True)
def reiniciar_limites():
    from app.core.limites import limitador
    limitador.reiniciar()
    yield
    limitador.reiniciar()


_DB_ACTUAL = []


def db_actual():
    """La sesión de base del test en curso (para ayudas que no la reciben por parámetro)."""
    return _DB_ACTUAL[-1]


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    Sesion = sessionmaker(bind=engine, expire_on_commit=False)
    with Sesion() as sesion:
        _DB_ACTUAL.append(sesion)
        yield sesion
        _DB_ACTUAL.pop()
    engine.dispose()


@pytest.fixture
def tarifas(db):
    for n in (1, 3, 6, 9, 12):
        db.add(TarjetaTarifa(cuotas=n, comision_mp=Decimal("0.0440"), margen=Decimal("0.1500"),
                             vigente_desde=date(2026, 11, 26)))
    db.commit()


@pytest.fixture
def client(db):
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()
