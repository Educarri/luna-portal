"""
Configuración del portal. Todo viene de variables de entorno (.env en desarrollo).
"""
import os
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

# ── Negocio ───────────────────────────────────────────────────────────────
ZONA_HORARIA = ZoneInfo("America/Argentina/Buenos_Aires")
IVA = Decimal("0.21")
CUOTAS_PERMITIDAS = (1, 3, 6, 9, 12)
SIM_MONTO_MIN = Decimal(os.getenv("SIM_MONTO_MIN", "10000"))
SIM_MONTO_MAX = Decimal(os.getenv("SIM_MONTO_MAX", "1000000"))
