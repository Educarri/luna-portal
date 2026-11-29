"""
Configuración del portal. Todo viene de variables de entorno (.env en desarrollo).
"""
import os
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent

ENTORNO = os.getenv("PORTAL_ENTORNO", "dev")
if ENTORNO not in {"dev", "prod"}:
    raise RuntimeError(f"PORTAL_ENTORNO inválido: '{ENTORNO}'. Valores válidos: dev, prod")
ES_PROD = ENTORNO == "prod"

# ── Base de datos ─────────────────────────────────────────────────────────
DATABASE_URL = os.getenv("DATABASE_URL", "")
if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL es obligatorio (ver .env.example)")
# Render/Railway entregan postgres:// ; SQLAlchemy + psycopg 3 necesita postgresql+psycopg://
for _prefijo in ("postgres://", "postgresql://"):
    if DATABASE_URL.startswith(_prefijo):
        DATABASE_URL = "postgresql+psycopg://" + DATABASE_URL[len(_prefijo):]
        break

# ── URL pública y secretos ────────────────────────────────────────────────
BASE_URL = os.getenv("BASE_URL", "" if ES_PROD else "http://localhost:8000").rstrip("/")
if ES_PROD and not BASE_URL.startswith("https://"):
    raise RuntimeError("En producción BASE_URL es obligatorio y tiene que empezar con https://")
SECRET_KEY = os.getenv("SECRET_KEY", "")
if len(SECRET_KEY) < 32:
    raise RuntimeError("SECRET_KEY es obligatorio (32+ caracteres aleatorios, ver .env.example)")

# ── Google OIDC ───────────────────────────────────────────────────────────
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "")
if not GOOGLE_CLIENT_ID or not GOOGLE_CLIENT_SECRET:
    raise RuntimeError("GOOGLE_CLIENT_ID y GOOGLE_CLIENT_SECRET son obligatorios (ver .env.example)")
GOOGLE_REDIRECT_URI = f"{BASE_URL}/auth/callback"
GOOGLE_ISSUERS = {"https://accounts.google.com", "accounts.google.com"}

# ── Sesión ────────────────────────────────────────────────────────────────
# En prod, prefijo __Host-: el navegador exige Secure, path=/ y sin Domain (un subdominio no puede pisarla).
COOKIE_SESION = "__Host-luna_sesion" if ES_PROD else "luna_sesion"
SESION_INACTIVIDAD = timedelta(minutes=30)
SESION_ABSOLUTA = timedelta(hours=12)

# ── /admin ────────────────────────────────────────────────────────────────
# Allowlist por `sub` de Google (nunca por email). Vacía = nadie entra a /admin.
ADMIN_SUBS = frozenset(s.strip() for s in os.getenv("ADMIN_SUBS", "").split(",") if s.strip())
# Google pide volver a autenticarse si el último login tiene más de esto (max_age); se verifica auth_time.
ADMIN_AUTH_MAX_EDAD = timedelta(hours=12)
SESION_ADMIN_INACTIVIDAD = timedelta(minutes=30)
SESION_ADMIN_ABSOLUTA = timedelta(hours=4)

# ── Checklist de desembolso ───────────────────────────────────────────────
# "simple" (demo y operación actual): el portal solo toma solicitudes; Luna revisa alertas, consulta BCRA/ARCA,
# llama, aprueba o rechaza, y el cobro y la transferencia siguen por fuera, como siempre.
# "completo": suma los pasos 3 a 6 (QR, pago acreditado, titular del CBU = CUIL, ID de pago y comprobante).
# El código de los dos modos está siempre; esto solo elige cuál se usa.
CHECKLIST_DESEMBOLSO = os.getenv("CHECKLIST_DESEMBOLSO", "simple")
if CHECKLIST_DESEMBOLSO not in {"simple", "completo"}:
    raise RuntimeError(f"CHECKLIST_DESEMBOLSO inválido: '{CHECKLIST_DESEMBOLSO}'. Valores válidos: simple, completo")

# ── Mail de avisos a Luna (SMTP genérico) ─────────────────────────────────
# Los avisos llevan solo un ID o una cantidad, nunca datos personales. Sin SMTP_HOST no se manda nada.
SMTP_HOST = os.getenv("SMTP_HOST", "")
SMTP_PUERTO = int(os.getenv("SMTP_PUERTO", "587"))
SMTP_SSL = os.getenv("SMTP_SSL", "no").lower() in {"si", "sí", "true", "1"}  # puerto 465; si no, STARTTLS
SMTP_USUARIO = os.getenv("SMTP_USUARIO", "")
SMTP_CLAVE = os.getenv("SMTP_CLAVE", "")
SMTP_REMITENTE = os.getenv("SMTP_REMITENTE", SMTP_USUARIO)
MAIL_AVISOS_PARA = os.getenv("MAIL_AVISOS_PARA", "")

# ── Invitaciones (piloto cerrado) ─────────────────────────────────────────
INVITACION_VIGENCIA = timedelta(days=7)

# ── Cifrado de datos personales ───────────────────────────────────────────
# DATOS_CLAVE: clave Fernet (cifra DNI, CUIL, CBU, etc.). DATOS_HMAC_CLAVE: índice ciego para buscar duplicados.
# Viven solo en el entorno (secretos del hosting), nunca en la base ni en git. Perderlas = perder los datos.
DATOS_CLAVE = os.getenv("DATOS_CLAVE", "")
DATOS_HMAC_CLAVE = os.getenv("DATOS_HMAC_CLAVE", "")
if not DATOS_CLAVE or len(DATOS_HMAC_CLAVE) < 32:
    raise RuntimeError("DATOS_CLAVE y DATOS_HMAC_CLAVE son obligatorios (ver .env.example)")

# ── Negocio ───────────────────────────────────────────────────────────────
ZONA_HORARIA = ZoneInfo("America/Argentina/Buenos_Aires")
IVA = Decimal("0.21")
CUOTAS_PERMITIDAS = (1, 3, 6, 9, 12)
SIM_MONTO_MIN = Decimal(os.getenv("SIM_MONTO_MIN", "10000"))
SIM_MONTO_MAX = Decimal(os.getenv("SIM_MONTO_MAX", "1000000"))
# Tope sugerido al crear una invitación. El tope real es de cada cuenta (Usuario.tope_efectivo) y lo fija Luna.
TOPE_CLIENTE_NUEVO = Decimal(os.getenv("TOPE_CLIENTE_NUEVO", "300000"))
EDAD_MINIMA = 18
# Versión del texto de términos y privacidad que acepta el cliente (cambiarla cuando cambie el texto).
TERMINOS_VERSION = "2026-11-borrador"
