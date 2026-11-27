# luna-portal

Portal público de Luna Servicios: los clientes simulan un adelanto en efectivo con tarjeta (vía Mercado Pago)
y envían su solicitud. Contexto, alcance y reglas en [`CLAUDE.md`](CLAUDE.md).

## Estado
- ✅ Scaffold (FastAPI + SQLAlchemy + Alembic + Jinja/HTMX), headers de seguridad.
- ✅ Simulador público `/` con tarifas por cuotas en `tarjeta_tarifa` (4,40 % + IVA MP, 15 % Luna).
- ⏳ Login con Google, solicitud, mis solicitudes, `/admin`, aviso por mail, API de integración v0.

## Desarrollo (Windows, Git Bash)
```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt
cp .env.example .env            # completar si hace falta

docker compose up -d            # PostgreSQL en localhost:5433 (requiere Docker Desktop abierto)
.venv/Scripts/python -m alembic upgrade head
.venv/Scripts/python -m uvicorn app.main:app --reload
# → http://localhost:8000
```

Sin Docker, para probar rápido: `DATABASE_URL=sqlite+pysqlite:///portal_dev.db` en `.env`
(solo desarrollo; producción usa PostgreSQL).

## Tests
```bash
.venv/Scripts/python -m pytest -q
```

## Fórmula del simulador
`total = ceil(efectivo / (1 − comisión_mp × 1,21 − margen))`. El margen se calcula sobre el total cobrado.
Ejemplo: $100.000 de efectivo → $125.509 en el QR. Detalle en `app/services/simulador.py`.

Para cambiar tarifas: insertar una fila nueva en `tarjeta_tarifa` con `vigente_desde` posterior (no editar las vigentes).
Más adelante se hará desde `/admin`.
