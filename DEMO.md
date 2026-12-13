# Demo local del portal

Qué se muestra: **el portal solo toma solicitudes.** Luna invita, el cliente simula y envía sus datos, Luna recibe el
aviso, revisa la solicitud con sus alertas, llama y la aprueba o la rechaza. El cobro y la transferencia siguen por fuera
del portal, como siempre. (El checklist completo de cobro existe, pero está oculto: `CHECKLIST_DESEMBOLSO=simple`.)

## 1. Preparar (una sola vez)

Hacen falta **dos cuentas de Google**: una hace de **Luna** (admin) y otra de **cliente**.

```bash
.venv/Scripts/python -m alembic upgrade head        # base al día
.venv/Scripts/python -m app.cli demo                # solicitudes de ejemplo con alertas (solo en desarrollo)
.venv/Scripts/python -m uvicorn app.main:app --reload --log-config logging.json
```
(`--log-config logging.json` tapa el token de los links de invitación en la consola, por si se proyecta la pantalla.)

1. Entrá a http://localhost:8000 con la cuenta que va a hacer de **Luna**, como si fuera cliente (botón "Continuar con Google").
2. Cortá el servidor y obtené su `sub`:
   ```bash
   .venv/Scripts/python -m app.cli sub <email-de-esa-cuenta>
   ```
3. Pegalo en `.env`: `ADMIN_SUBS=<sub>` y volvé a levantar el servidor.
4. Desde ahora, esa cuenta entra al panel por **http://localhost:8000/admin/login**.

> En Google Cloud, el cliente OAuth tiene que tener `http://localhost:8000/auth/callback` como URI de redirección
> y, si la app está "en prueba", las dos cuentas cargadas como usuarios de prueba.

**Justo antes de mostrar:** volvé a entrar al panel por `/admin/login`. La sesión del panel se cierra a los 30 minutos
sin uso; si vence a mitad de la demo, el botón "Iniciar sesión" vuelve al login del panel.

## 2. Guion (unos 10 minutos)

**Ventana normal: Luna.** **Ventana de incógnito: el cliente.**

1. **Luna invita** (`/admin` → Invitaciones): carga el nombre del cliente, quién lo recomienda y el tope.
   Copia el link (o "Abrir WhatsApp": el mensaje no lleva datos personales).
2. **El cliente abre el link** en incógnito → "Entrar con Google" con la cuenta de cliente →
   confirma "Sí, habilitar esta cuenta".
   - Mostrar: abrir el link no lo gasta; si otra cuenta lo intenta usar después, queda registrado.
3. **El cliente simula** en la página de inicio (por ejemplo **$150.000 en 6 cuotas**: ve cuánto paga con su tarjeta),
   toca "Solicitar este adelanto" y completa el formulario con estos **datos ficticios** (válidos y sin chocar con los
   ejemplos; el portal verifica los dígitos del CUIL y del CBU):

   | Campo | Valor |
   |---|---|
   | Nombre y apellido | los de la invitación (si no, aparece una alerta de nombre) |
   | DNI | 32111222 |
   | CUIL | 20-32111222-7 |
   | Fecha de nacimiento | cualquiera de un mayor de 18 |
   | Celular | 11 4000-9999 |
   | Localidad | La Plata, Buenos Aires |
   | CBU | 1430001700000099988874 |
   | Tarjeta | Visa, últimos 4: 1234 |

   Ve "Mis solicitudes" con el estado y el aviso anti-estafas.
4. **Luna la ve en el panel** (`/admin` → Solicitudes). Con SMTP configurado le llega un mail que dice solo el ID.
5. **Las solicitudes de ejemplo** muestran las alertas:
   - **María Gómez**: limpia, sin alertas.
   - **Jorge Ruiz** y **Carlos Díaz** (rechazada): el mismo CBU con otro DNI → **ALTA** (posible cuenta de terceros).
   - **Lucía Fernández**: el nombre coincide solo en parte con el de la invitación → **INFO**, los dos nombres uno al lado del otro.
   - **Ana Torres**: otra cuenta intentó pedir con su DNI → **ALTA** "llamá a la titular". El intento está en
     "Intentos rechazados".
6. **Luna revisa una solicitud** (por ejemplo Jorge Ruiz), en este orden:
   1. En cada alerta escribe qué revisó y toca **"Marcar como revisada"**. Las ALTAS piden una justificación de
      **al menos 20 caracteres** (por ejemplo: "Llamé a Jorge, el CBU es de su hermano: no se transfiere").
   2. **"Marcar paso 1"** (revisé las alertas).
   3. **"Marcar paso 1b"** con una nota obligatoria (qué consultó en BCRA/ARCA).
   4. **"Marcar paso 2"** (llamada).
   5. **"Aprobar solicitud"**, o **"Rechazar solicitud"** con un motivo (el cliente no ve el motivo).
7. **El cliente ve el estado** en "Mis solicitudes". Luna sigue por fuera como siempre y al terminar la marca
   **finalizada**. La "Ficha para el backoffice" tiene los datos para cargarla a mano.

## 3. Demo por internet desde esta PC (ngrok)

Para que Luna entre desde su celular o su PC sin hosting: el portal corre acá y ngrok lo publica con HTTPS en un
dominio fijo. **Solo con datos inventados**: lo que se cargue queda en esta PC, sin backups.

### Preparar (una sola vez)
1. Cuenta gratis en ngrok → `winget install ngrok.ngrok` → `ngrok config add-authtoken <token>` (el token está en el
   panel de ngrok). En el panel, **Domains**: pedir el dominio fijo gratis (`xxxx.ngrok-free.app`).
2. En `.env`: `NGROK_DOMINIO=xxxx.ngrok-free.app`. `BASE_URL` queda en `localhost`: el script lo cambia solo mientras corre.
3. En Google Cloud, en el cliente OAuth: agregar `https://xxxx.ngrok-free.app/auth/callback` como URI de redirección
   (dejar también la de `localhost`) y cargar como usuarios de prueba la cuenta de Luna y las de los clientes de la demo.
4. Si Luna entra al panel con **su** cuenta: que entre una vez como cliente, sacar su `sub` con
   `.venv/Scripts/python -m app.cli sub <email>` y sumarlo a `ADMIN_SUBS` (separado por coma).

### Levantar
Con Docker Desktop abierto, desde la carpeta del portal:
```powershell
powershell -ExecutionPolicy Bypass -File scripts\demo-ngrok.ps1 -Reiniciar   # base limpia con los ejemplos
powershell -ExecutionPolicy Bypass -File scripts\demo-ngrok.ps1              # sin tocar los datos
```
El script levanta PostgreSQL, aplica las migraciones, abre ngrok (ventana minimizada) y el servidor, y muestra el link
del portal y el del panel. **Ctrl+C** corta todo, ngrok incluido: desde ese momento el portal no se ve desde afuera.

### Tener en cuenta
- La primera vez que alguien abre el link, ngrok muestra un aviso propio con el botón **"Visit Site"**: avisarle a Luna.
- La PC tiene que quedar prendida, sin suspenderse y con la ventana del script abierta.
- Corre en modo `dev`: `/docs` queda visible y las cookies no llevan `Secure`. Aceptable para una demo corta con
  datos falsos; **no sirve para el piloto** (para eso, la puesta en línea del plan).
- Los límites de intentos ahora ven la IP real de cada visitante (uvicorn la toma de ngrok, que llega por `127.0.0.1`).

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
- **Si ensayás varias veces el mismo día**, corré `--reiniciar` antes de la demo: el límite diario (10 solicitudes) ya
  cuenta las 5 de ejemplo, y un rechazo hace esperar 7 días a la misma persona o cuenta (el cliente vería
  "No pudimos tomar tu solicitud por la web"). Todo sale desde la misma PC, así que comparte los límites de intentos.
- Si Luna abre un link de invitación en la ventana del panel, ve "Salí del panel para usar una invitación": el link
  se abre siempre en la ventana del cliente.
- `/terminos` dice "BORRADOR": los términos los tiene que redactar el abogado de Luna antes del piloto.
