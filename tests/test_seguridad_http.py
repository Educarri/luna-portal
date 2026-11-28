"""S3 (no-store) y el filtro de logs del token de invitación."""
import json
import logging
import logging.config
from pathlib import Path

import pytest

from app.core.logs import TaparTokenInvitacion, tapar_token
from tests.test_admin import loguear_admin

RAIZ = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("ruta", ["/", "/terminos", "/invitacion/algo", "/invitacion-no-valida", "/admin", "/no-existe"])
def test_no_store_en_todo_lo_que_no_es_static(client, ruta):
    r = client.get(ruta, follow_redirects=False)
    assert r.headers["cache-control"] == "no-store" and r.headers["pragma"] == "no-cache"


def test_static_si_se_puede_cachear(client):
    r = client.get("/static/estilos.css")
    assert r.status_code == 200 and "no-store" not in r.headers.get("cache-control", "")


def test_panel_e_invitacion_creada_no_se_cachean(client, db):
    from tests.test_admin import csrf_actual
    loguear_admin(client)
    assert client.get("/admin/invitaciones").headers["cache-control"] == "no-store"
    r = client.post("/admin/invitaciones", headers={"origin": "http://testserver"}, data={
        "nombre": "Ana", "apellido": "Pérez", "recomendado_por_texto": "Marta", "tope": "100000",
        "csrf_token": csrf_actual(db, client)})
    assert "Copiar link" in r.text and r.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("ruta,esperada", [
    ("/invitacion/AbC-123_xyz", "/invitacion/[token]"),
    ("/invitacion/AbC?x=1", "/invitacion/[token]?x=1"),
    ("/invitacion", "/invitacion"),
    ("/invitacion-no-valida", "/invitacion-no-valida"),
    ("/mis-solicitudes", "/mis-solicitudes"),
])
def test_tapar_token(ruta, esperada):
    assert tapar_token(ruta) == esperada


def test_el_access_log_no_muestra_el_token():
    token = "s3cr3t0-del-link-de-invitacion"
    registro = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                                 ("1.2.3.4:5", "GET", f"/invitacion/{token}", "1.1", 303), None)
    TaparTokenInvitacion().filter(registro)
    assert token not in registro.getMessage() and "/invitacion/[token]" in registro.getMessage()


def test_logging_json_es_valido_y_usa_el_filtro():
    configuracion = json.loads((RAIZ / "logging.json").read_text(encoding="utf-8"))
    logging.config.dictConfig(configuracion)
    try:
        handlers = logging.getLogger("uvicorn.access").handlers
        assert any(isinstance(f, TaparTokenInvitacion) for h in handlers for f in h.filters)
    finally:
        logging.config.dictConfig({"version": 1, "disable_existing_loggers": False})


def test_el_contenedor_arranca_con_un_proceso_y_el_filtro():
    cmd = (RAIZ / "Dockerfile").read_text(encoding="utf-8")
    assert "--workers 1" in cmd and "--log-config logging.json" in cmd
