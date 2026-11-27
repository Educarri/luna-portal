# luna-portal

Portal público de Luna Servicios: los clientes simulan un adelanto en efectivo con tarjeta (vía Mercado Pago)
y envían su solicitud. Contexto, alcance y reglas en [`CLAUDE.md`](CLAUDE.md).

## Estado
- ✅ Scaffold (FastAPI + SQLAlchemy + Alembic + Jinja/HTMX), headers de seguridad.
- ✅ Landing y simulador público `/` con tarifas por cuotas en `tarjeta_tarifa` (4,40 % + IVA MP, 15 % Luna).
- ✅ Login con Google (OIDC + PKCE), sesión en servidor, CSRF.
- ✅ Solicitud (`/solicitud/nueva`): validación de DNI/CUIL/CBU/celular/edad, una activa por DNI y por usuario,
  tope de $300.000 para clientes nuevos, alertas de coincidencias, evidencia de aceptación, datos personales cifrados.
- ✅ "Mis solicitudes" (`/mis-solicitudes`) y términos/privacidad en borrador (`/terminos`).
- ✅ Límite de intentos en simulador, login y envío (en memoria: un solo proceso; para varios, pasar a Redis/base).
- ⏳ `/admin` para Luna, aviso por mail, API de integración v0.

Estados de una solicitud: `enviada` → `en_revision` → `aprobada` → `finalizada` (cobrada y desembolsada), o `rechazada`.
Activas (bloquean otra del mismo DNI/usuario): enviada, en_revision, aprobada.

**Claves**: `DATOS_CLAVE` y `DATOS_HMAC_CLAVE` cifran los datos personales. Si se pierden, los datos no se pueden leer:
guardarlas en un gestor de contraseñas y, en producción, como secretos del hosting.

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
