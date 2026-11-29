"""Migraciones de Alembic sobre un SQLite en memoria (producción usa PostgreSQL)."""
import os
import uuid
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

from app.core.cifrado import cifrar, descifrar, indice_ciego

RAIZ = Path(__file__).resolve().parent.parent


def abortada(exc_info) -> str:
    """Alembic carga la migración como módulo propio: se compara la clase por nombre."""
    assert type(exc_info.value).__name__ == "MigracionAbortada", repr(exc_info.value)
    return str(exc_info.value)


# Con PORTAL_TEST_PG_URL (una base descartable: se borra el esquema public) también corren contra PostgreSQL.
PG_URL = os.environ.get("PORTAL_TEST_PG_URL")


@pytest.fixture(params=["sqlite", "postgresql"])
def conexion(request):
    if request.param == "sqlite":
        engine = create_engine("sqlite+pysqlite:///:memory:", poolclass=StaticPool)
    elif PG_URL:
        engine = create_engine(PG_URL)
        with engine.begin() as con:
            con.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    else:
        pytest.skip("PORTAL_TEST_PG_URL no definida")
    with engine.connect() as con:
        yield con
    engine.dispose()


def migrar(con, accion, revision):
    cfg = Config(str(RAIZ / "alembic.ini"))
    cfg.set_main_option("script_location", str(RAIZ / "alembic"))
    cfg.attributes["connection"] = con
    getattr(command, accion)(cfg, revision)
    con.commit()


def sql_indices(con) -> dict[str, str]:
    if con.dialect.name == "postgresql":
        filas = con.execute(text("SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'solicitud'"))
    else:
        filas = con.execute(text("SELECT name, sql FROM sqlite_master WHERE type='index' AND tbl_name='solicitud'"))
    return {nombre: sql or "" for nombre, sql in filas}


def columnas(con) -> dict[str, bool]:
    """{columna: nullable}"""
    from sqlalchemy import inspect
    return {c["name"]: c["nullable"] for c in inspect(con).get_columns("solicitud")}


def insertar_solicitud_0003(con, cuil: str, dni_como_lo_guardaba: str, estado: str = "enviada",
                            dni_hmac: str | None = None, cuil_cifrado: str | None = None,
                            cbu: str = "2850590940090418135201") -> uuid.UUID:
    usuario_id, solicitud_id = uuid.uuid4(), uuid.uuid4()
    con.execute(text("INSERT INTO usuario (id, google_sub, email, nombre, creado_en) "
                     "VALUES (:id, :sub, 'a@example.com', 'A', CURRENT_TIMESTAMP)"),
                {"id": usuario_id.hex, "sub": f"sub-{usuario_id}"})
    cifrado = {c: cifrar(v) for c, v in {
        "nombre": "Ana", "apellido": "Pérez", "dni": dni_como_lo_guardaba, "cuil": cuil, "fecha_nacimiento": "1984-03-10",
        "telefono": "+5491123456789", "localidad": "La Plata", "cbu": cbu, "ip_origen": "1.2.3.4",
    }.items()}
    if cuil_cifrado is not None:
        cifrado["cuil"] = cuil_cifrado
    con.execute(text("""
        INSERT INTO solicitud (id, usuario_id, estado, creada_en, actualizada_en, modalidad, efectivo, cuotas,
            total_tarjeta, comision_mp, margen, tarifa_vigente_desde, nombre, apellido, dni, cuil, fecha_nacimiento,
            telefono, localidad, cbu, dni_hmac, cbu_hmac, telefono_hmac, tarjeta_marca, tarjeta_ultimos4,
            declaracion_titular, terminos_version, terminos_aceptados_en, ip_origen, user_agent, alertas)
        VALUES (:id, :usuario_id, :estado, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, 'tarjeta_mp', 100000, 6,
            125509, 0.044, 0.15, '2026-11-26', :nombre, :apellido, :dni, :cuil, :fecha_nacimiento,
            :telefono, :localidad, :cbu, :dni_hmac, :cbu_hmac, :telefono_hmac, 'visa', '1234',
            :declaracion, 'v1', CURRENT_TIMESTAMP, :ip_origen, 'ua', '[]')
    """), {"id": solicitud_id.hex, "usuario_id": usuario_id.hex, "estado": estado, "declaracion": True, "cbu_hmac": indice_ciego("cbu", cbu),
           "telefono_hmac": indice_ciego("telefono", "+5491123456789"),
           "dni_hmac": dni_hmac or indice_ciego("dni", dni_como_lo_guardaba), **cifrado})
    con.commit()
    return solicitud_id


def test_0004_backfill_de_cuil_hmac_y_dni_canonico(conexion):
    migrar(conexion, "upgrade", "0003")
    # Antes, "01234567" se guardaba tal cual y daba otro HMAC que "1234567".
    sid = insertar_solicitud_0003(conexion, cuil="20012345675", dni_como_lo_guardaba="01234567")

    migrar(conexion, "upgrade", "0004")
    fila = conexion.execute(text("SELECT dni, dni_hmac, cuil_hmac FROM solicitud WHERE id = :id"), {"id": sid.hex}).one()
    assert descifrar(fila.dni) == "1234567"  # la columna también queda en la forma canónica
    assert fila.dni_hmac == indice_ciego("dni", "1234567")
    assert fila.cuil_hmac == indice_ciego("cuil", "20012345675")

    indices = sql_indices(conexion)
    assert "ix_solicitud_cuil_hmac" in indices
    # Los tres índices únicos parciales siguen siendo parciales (el batch de SQLite recrea la tabla).
    for nombre in ("uq_solicitud_activa_cuil", "uq_solicitud_activa_dni", "uq_solicitud_activa_usuario"):
        assert "UNIQUE" in indices[nombre].upper() and "WHERE" in indices[nombre].upper(), nombre

    assert columnas(conexion)["cuil_hmac"] is False  # NOT NULL


def revision_actual(con) -> str:
    return con.execute(text("SELECT version_num FROM alembic_version")).scalar_one()


def test_0004_falla_si_el_dni_canonico_revela_duplicados_activos(conexion):
    migrar(conexion, "upgrade", "0003")
    a = insertar_solicitud_0003(conexion, cuil="20012345675", dni_como_lo_guardaba="01234567")
    b = insertar_solicitud_0003(conexion, cuil="20012345675", dni_como_lo_guardaba="1234567")
    with pytest.raises(RuntimeError) as exc:
        migrar(conexion, "upgrade", "0004")
    mensaje = abortada(exc)
    assert str(a) in mensaje and str(b) in mensaje
    assert "1234567" not in mensaje.replace(str(a), "").replace(str(b), "")  # solo ids, ningún dato
    conexion.rollback()
    assert revision_actual(conexion) == "0003"


def test_0004_duplicados_no_activos_no_bloquean(conexion):
    migrar(conexion, "upgrade", "0003")
    insertar_solicitud_0003(conexion, cuil="20012345675", dni_como_lo_guardaba="01234567", estado="rechazada")
    insertar_solicitud_0003(conexion, cuil="20012345675", dni_como_lo_guardaba="1234567")
    migrar(conexion, "upgrade", "0004")
    assert revision_actual(conexion) == "0004"


def test_0004_aborta_si_la_clave_hmac_no_es_la_que_genero_los_indices(conexion):
    """Con otra DATOS_HMAC_CLAVE se reescribiría todo en silencio: unicidad y alertas quedarían ciegas."""
    import hashlib
    import hmac
    migrar(conexion, "upgrade", "0003")
    otra_clave = hmac.new(b"otra-clave-" + b"z" * 40, b"dni:1234567", hashlib.sha256).hexdigest()
    sid = insertar_solicitud_0003(conexion, cuil="20012345675", dni_como_lo_guardaba="1234567", dni_hmac=otra_clave)
    with pytest.raises(RuntimeError, match="DATOS_HMAC_CLAVE") as exc:
        migrar(conexion, "upgrade", "0004")
    assert str(sid) in abortada(exc)
    conexion.rollback()
    assert revision_actual(conexion) == "0003"
    assert conexion.execute(text("SELECT dni_hmac FROM solicitud")).scalar_one() == otra_clave  # sin tocar


@pytest.mark.parametrize("cuil_cifrado", ["no-es-un-token", None])
def test_0004_cuil_ilegible_aborta_con_el_id_y_sin_datos(conexion, cuil_cifrado):
    migrar(conexion, "upgrade", "0003")
    # None → token válido pero con un CUIL corrupto (8 dígitos que no deben aparecer en el mensaje)
    cifrado = cuil_cifrado if cuil_cifrado is not None else cifrar("20X12345675")
    sid = insertar_solicitud_0003(conexion, cuil="20012345675", dni_como_lo_guardaba="1234567", cuil_cifrado=cifrado)
    with pytest.raises(RuntimeError) as exc:
        migrar(conexion, "upgrade", "0004")
    mensaje = abortada(exc)
    assert str(sid) in mensaje and "12345675" not in mensaje
    # No arrastra el error original (InvalidToken o ValueError), que podría mostrar dígitos del CUIL.
    assert exc.value.__cause__ is None
    assert exc.value.__context__ is None or exc.value.__suppress_context__


def test_0004_downgrade(conexion):
    migrar(conexion, "upgrade", "0004")
    migrar(conexion, "downgrade", "0003")
    assert "cuil_hmac" not in columnas(conexion)
    indices = sql_indices(conexion)
    assert "uq_solicitud_activa_cuil" not in indices
    for nombre in ("uq_solicitud_activa_dni", "uq_solicitud_activa_usuario"):
        assert "WHERE" in indices[nombre].upper(), nombre


def test_0004_cbu_viejo_con_digitos_no_ascii_aborta(conexion):
    """Antes de R1 la validación aceptaba dígitos de ancho completo: ese CBU tiene un índice ciego no canónico."""
    migrar(conexion, "upgrade", "0003")
    cbu = "28" + "".join(chr(0xFF10 + int(d)) for d in "50590940090418135201")
    sid = insertar_solicitud_0003(conexion, cuil="20012345675", dni_como_lo_guardaba="1234567", cbu=cbu)
    with pytest.raises(RuntimeError) as exc:
        migrar(conexion, "upgrade", "0004")
    mensaje = abortada(exc)
    assert str(sid) in mensaje and "CBU" in mensaje
    conexion.rollback()
    assert revision_actual(conexion) == "0003"


def test_head_coincide_con_los_modelos(conexion):
    """Después de todas las migraciones, el esquema es el que declaran los modelos (nada olvidado en una migración)."""
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    import app.models  # noqa: F401
    from app.db.session import Base

    migrar(conexion, "upgrade", "head")
    diferencias = compare_metadata(MigrationContext.configure(conexion), Base.metadata)
    assert diferencias == [], diferencias


def test_downgrade_completo_y_vuelta(conexion):
    migrar(conexion, "upgrade", "head")
    migrar(conexion, "downgrade", "base")
    migrar(conexion, "upgrade", "head")
    from alembic.script import ScriptDirectory
    head = ScriptDirectory(str(RAIZ / "alembic")).get_current_head()
    assert revision_actual(conexion) == head


def test_indices_parciales_siguen_parciales_en_head(conexion):
    """Las migraciones que recrean `solicitud` (batch de SQLite) no pueden convertirlos en únicos totales."""
    migrar(conexion, "upgrade", "head")
    indices = sql_indices(conexion)
    for nombre in ("uq_solicitud_activa_dni", "uq_solicitud_activa_cuil", "uq_solicitud_activa_usuario"):
        assert "WHERE" in indices[nombre].upper(), nombre


def test_0007_firma_las_filas_existentes_y_cifra_notas_en_claro(conexion):
    from sqlalchemy.orm import Session

    from app.models import Solicitud
    from app.services.revision import campos_sin_integridad
    migrar(conexion, "upgrade", "0003")
    sid = insertar_solicitud_0003(conexion, cuil="20012345675", dni_como_lo_guardaba="1234567", estado="rechazada")
    migrar(conexion, "upgrade", "0006")
    conexion.execute(text("UPDATE solicitud SET nota_revision = 'nota vieja en claro'"))
    conexion.commit()
    migrar(conexion, "upgrade", "0007")
    nota = conexion.execute(text("SELECT nota_revision FROM solicitud")).scalar_one()
    assert nota.startswith("gAAAAA") and descifrar(nota) == "nota vieja en claro"
    with Session(bind=conexion) as sesion:
        s = sesion.get(Solicitud, sid)
        assert s.integridad_mac and campos_sin_integridad(s) == []
