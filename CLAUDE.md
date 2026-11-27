# luna-portal — Portal de clientes de Luna Servicios

Portal público donde los clientes de Luna entran con Google, simulan y envían una solicitud.
Las decisiones que afectan a más de un proyecto (contrato, arquitectura) se toman en `C:\Desarrollo_luna` (sesión de arquitectura):
ver `../docs/arquitectura.md`, `../docs/contrato-integracion.md`, `../docs/riesgos-modalidad-tarjeta.md` y `../docs/roadmap.md`.

## Stack
- Python 3, FastAPI, SQLAlchemy 2, Alembic, PostgreSQL (dev con `docker compose`).
- Front server-side: Jinja2 + HTMX, mobile-first, sin build de JS.
- Auth: Google OIDC con Authlib (state, nonce, PKCE); el usuario se identifica por `sub`. La sesión vive en el servidor
  (la cookie `HttpOnly; Secure; SameSite=Lax` lleva solo un id opaco), más CSRF en los forms y en HTMX.
- **Requisitos de seguridad obligatorios: `../docs/requisitos-seguridad-portal.md`** (checklist verificable).
- Tests: pytest + httpx.

## Alcance MVP (fase P2)
1. Login con Google (se guarda solo `google_sub`, email y nombre).
2. Simulador público, modalidad **tarjeta vía MP**: `total = efectivo / (1 − comision_mp × 1,21 − margen)`,
   redondeado hacia arriba al peso. El margen se calcula **sobre el total cobrado**. Tarifas en la tabla `tarjeta_tarifa`
   (cuotas, comisión, margen, vigente_desde), editables en `/admin`. El servidor **siempre recalcula**.
   - Valores iniciales (2026-11-26): comisión MP **4,40% + IVA** (QR con tarjeta de crédito, liberación a 10 días, según tablas
     públicas de marzo de 2026; **confirmar con la cuenta de Luna**) y margen de Luna **15%**. Ejemplo: $100.000 de efectivo → $125.509 en el QR.
   - Cuotas **con interés a cargo del cliente**: la comisión no depende de las cuotas. El simulador muestra el total del QR y aclara que
     "tu tarjeta puede sumar intereses según el plan de cuotas que elijas". La tabla igual se guarda por cuotas, por si se pasa a "sin interés".
3. Solicitud sin pago: resumen de la simulación más los datos (nombre, apellido, DNI, CUIL validado y coherente con el DNI, fecha de nacimiento
   (18 años o más), teléfono, localidad, CBU/CVU propio, marca y últimos 4 dígitos de la tarjeta). Declaración jurada de que tarjeta, DNI y CBU son
   del mismo titular. Consentimiento Ley 25.326 y términos, guardando versión, fecha y hora, IP y user-agent. El email viene de Google: no se pide.
   **Una solicitud activa por DNI/CUIL** (no solo por usuario). Tope de monto configurable para clientes nuevos.
   Alertas de coincidencias por DNI/CUIL, CBU y teléfono entre cuentas, que se muestran en `/admin` y no rechazan solas.
4. "Mis solicitudes" con su estado: `enviada` → `en_revision` → `aprobada` | `rechazada` (`desembolsada` queda en el backoffice).
   Aviso anti-phishing visible: Luna nunca pide pagos por adelantado.
5. `/admin` para Luna: allowlist por `sub` de Google, aprobar o rechazar con nota, editar tarifas y topes, auditoría.
   **Checklist antes de desembolsar** (en `../docs/riesgos-modalidad-tarjeta.md`), cada paso marcado y auditado.
6. Aviso por mail de solicitud nueva, solo con el ID.
7. API de integración v0 (pull del backoffice), según `../docs/contrato-integracion.md`. **No cambiar el contrato desde acá.**

Fuera del MVP: cobrar en la web, validación de identidad, scoring y fotos de DNI.

## Reglas
- Commits **sin `Co-Authored-By` ni referencias a Claude**.
- Montos y fracciones con `Decimal` (nunca `float`). En JSON, como string decimal.
- Secretos (`.env`, client secret de Google, token de servicio) nunca en git. Mantener `.env.example` sin valores reales.
- Datos personales = sensibles: mínimo necesario, nunca en logs ni mails, cifrado en tránsito (y en reposo en la base gestionada).
- Autorización en cada endpoint: un usuario solo ve lo suyo; `/admin` solo para la allowlist; la API de integración solo con el token de servicio.
- Cambios en auth, datos personales o dinero → revisión de `security-specialist` y `fraud-prevention-specialist`. Antes de cerrar una feature → `qa-tester`.
