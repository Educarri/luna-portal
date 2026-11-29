# Demo local del portal

Qué se muestra: **el portal solo toma solicitudes.** Luna invita, el cliente simula y envía sus datos, Luna recibe el
aviso, revisa la solicitud con sus alertas, llama y la aprueba o la rechaza. El cobro y la transferencia siguen por fuera
del portal, como siempre. (El checklist completo de cobro existe, pero está oculto: `CHECKLIST_DESEMBOLSO=simple`.)

## 1. Preparar (una sola vez)

Hacen falta **dos cuentas de Google**: una hace de **Luna** (admin) y otra de **cliente**.

```bash
.venv/Scripts/python -m alembic upgrade head        # base al día
.venv/Scripts/python -m app.cli demo                # solicitudes de ejemplo con alertas (solo en desarrollo)
.venv/Scripts/python -m uvicorn app.main:app --reload
```

1. Entrá a http://localhost:8000 con la cuenta que va a hacer de **Luna**, como si fuera cliente (botón "Continuar con Google").
2. Cortá el servidor y obtené su `sub`:
   ```bash
   .venv/Scripts/python -m app.cli sub <email-de-esa-cuenta>
   ```
3. Pegalo en `.env`: `ADMIN_SUBS=<sub>` y volvé a levantar el servidor.
4. Desde ahora, esa cuenta entra al panel por **http://localhost:8000/admin/login**.

> En Google Cloud, el cliente OAuth tiene que tener `http://localhost:8000/auth/callback` como URI de redirección
> y, si la app está "en prueba", las dos cuentas cargadas como usuarios de prueba.

## 2. Guion (unos 10 minutos)

**Ventana normal: Luna.** **Ventana de incógnito: el cliente.**

1. **Luna invita** (`/admin` → Invitaciones): carga el nombre del cliente, quién lo recomienda y el tope.
   Copia el link (o "Abrir WhatsApp": el mensaje no lleva datos personales).
2. **El cliente abre el link** en incógnito → "Entrar con Google" con la cuenta de cliente →
   confirma "Sí, habilitar esta cuenta".
   - Mostrar: abrir el link no lo gasta; si otra cuenta lo intenta usar después, queda registrado.
3. **El cliente simula** en la página de inicio (por ejemplo $100.000 en 6 cuotas: ve cuánto paga con su tarjeta)
   y envía la solicitud con sus datos. Ve "Mis solicitudes" con el estado y el aviso anti-estafas.
4. **Luna la ve en el panel** (`/admin` → Solicitudes). Con SMTP configurado le llega un mail que dice solo el ID.
5. **Las solicitudes de ejemplo** muestran las alertas:
   - **María Gómez**: limpia, sin alertas.
   - **Jorge Ruiz** y **Carlos Díaz** (rechazada): el mismo CBU con otro DNI → **ALTA** (posible cuenta de terceros).
   - **Lucía Fernández**: el nombre coincide solo en parte con el de la invitación → **INFO**, los dos nombres uno al lado del otro.
   - **Ana Torres**: otra cuenta intentó pedir con su DNI → **ALTA** "llamá a la titular". El intento está en
     "Intentos rechazados".
6. **Luna revisa una solicitud**: reconoce cada alerta con una nota (las ALTAS piden justificación), marca la consulta
   a BCRA/ARCA y la llamada, y **aprueba** o **rechaza** con motivo (el cliente no ve el motivo).
7. **El cliente ve el estado** en "Mis solicitudes". Luna sigue por fuera como siempre y al terminar la marca
   **finalizada**. La "Ficha para el backoffice" tiene los datos para cargarla a mano.

## Para tener en cuenta

- Todos los datos de ejemplo son inventados (`@example.com`).
- **Para empezar de cero** (por ejemplo, antes de mostrarla otra vez), con el servidor apagado:
  ```bash
  .venv/Scripts/python -m app.cli demo --reiniciar
  ```
  Vacía la base de desarrollo (salvo las tarifas; la configuración vuelve a los valores por defecto), vuelve a cargar
  los ejemplos y muestra un link de invitación nuevo.
  Las cuentas de Google reales también se borran: al volver a entrar se recrean solas (el `sub` de `ADMIN_SUBS` no cambia).
- Sin `SMTP_*` en `.env` no se manda ningún mail (el resto funciona igual).
- Topes y reglas (espera después de un rechazo, límite diario) se cambian en `/admin/configuracion`.
